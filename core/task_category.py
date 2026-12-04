"""
Kategori tugas per giliran — dasar urutan model di router (revisi #4,
xplan/revision-aj-bot-4-task-aware-router.md).

Kenapa terpisah dari `classify_text` di core/agent.py: itu MODE tugas (fix / analyze /
refactor / generate / chat) yang menentukan gerbang verifikasi. Kategori di sini
menjawab pertanyaan lain — model mana yang paling cocok — dan satu permintaan bisa
punya mode "generate" dengan kategori "rab" atau "design". Menggabungkannya berarti
setiap perubahan kata kunci routing berisiko menggeser gerbang bug-fix.

Kontraknya: bila ragu, kembalikan "general", dan "general" berarti urutan rantai
bawaan apa adanya. Salah klasifikasi tidak boleh membuat hasil lebih buruk daripada
sebelum modul ini ada. Kategori juga TIDAK menyempitkan prompt, skill, atau tool —
ia hanya mengubah urutan model.

Deterministik (regex Indonesia + Inggris) supaya bisa diuji tanpa jaringan dan tidak
menambah satu panggilan LLM per giliran. Untuk menambah kategori: tambahkan entri di
`_RULES` (urutan = prioritas) dan aturan urutannya di RouterProvider.ranked().
"""

from __future__ import annotations

import re

CODING_CATEGORIES = ("coding", "debugging", "refactoring", "code_review", "testing",
                     "architecture", "documentation")
NON_CODING_CATEGORIES = ("rab", "design", "media")
CATEGORIES = CODING_CATEGORIES + NON_CODING_CATEGORIES + ("general",)


def _rx(*patterns: str) -> re.Pattern:
    return re.compile("|".join(patterns), re.IGNORECASE)


# Urutan = prioritas. Non-koding didahulukan karena kata kuncinya spesifik ("RAB",
# "AHS", "video") sedangkan kata koding ("buat", "file", "script") muncul juga di
# permintaan RAB ("buatkan script excel untuk RAB").
_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("rab", _rx(
        # "rab_gudang.xlsx": \b tidak memisahkan "rab" dari "_" (revisi #10). Tetap tidak
        # cocok dengan "grab", "Arab", "rabu".
        r"(?<![a-z])rab(?![a-z])", r"\bahsp?\b", r"anggaran\s+biaya", r"rencana\s+anggaran",
        # "harga satuan" polos dulu menarik permintaan POS ("kolom harga satuan produk").
        r"analisa\s+harga\s+satuan", r"harga\s+satuan\s+(pekerjaan|upah|bahan|dasar)", r"\bhspk\b",
        r"\bboq\b", r"bill\s+of\s+quantit",
        r"cost\s+estimat", r"estimasi\s+biaya", r"\bvolume\s+(pekerjaan|beton|galian|bata|besi)",
        r"\bkurva\s*s\b", r"rekap(itulasi)?\s+biaya",
    )),
    ("media", _rx(
        r"\bvideo\b", r"\baudio\b", r"\bmp4\b", r"\bmp3\b", r"\bwav\b", r"\bsubtitle\b",
        r"\bpodcast\b", r"potong\s+(video|lagu|audio)", r"\bmoviepy\b", r"\bffmpeg\b",
    )),
    ("design", _rx(
        # Link desain Figma = permintaan UI, apa pun kalimatnya (revisi #5 F3) — termasuk
        # "perbaiki halaman ini sesuai figma.com/design/..." yang tanpa link akan jatuh ke
        # 'debugging' dan kehilangan prioritas model vision.
        r"figma\.com/(design|file|proto)/",
        r"\bui\b", r"\bux\b", r"landing\s*page", r"\bmock-?up\b", r"\bwireframe\b",
        r"\blogo\b", r"\bposter\b", r"\bbanner\b", r"\bfigma\b", r"\btampilan\b",
        r"\blayout\b", r"\bresponsi(f|ve)\b", r"\bcss\b", r"\btailwind\b",
        r"desain\s+(gambar|visual|halaman|web|website|ui|logo|poster|banner|tampilan|kartu|aplikasi)",
        r"design\s+(a\s+)?(page|website|ui|logo|poster|banner|screen|card)",
        r"\bwarna\b", r"\bfont\b", r"\btipografi\b",
    )),
    ("debugging", _rx(
        r"\bbug\b", r"\berror\b", r"\btraceback\b", r"\bexception\b", r"\bcrash",
        r"\bgagal\b", r"tidak\s+(jalan|berfungsi|bisa)", r"\bdebug", r"\bfix\b", r"perbaiki",
    )),
    ("refactoring", _rx(r"\brefactor", r"\brapikan\b", r"pecah\s+(fungsi|file|modul)",
                        r"\bclean\s*up\b")),
    ("code_review", _rx(r"\breview\b", r"\btinjau\b", r"code\s+review", r"\bperiksa\s+kode")),
    ("testing", _rx(r"\btest\b", r"\btes\b", r"\bpytest\b", r"unit\s*test", r"\bcoverage\b",
                    r"\bpengujian\b")),
    ("architecture", _rx(r"\barsitektur\b", r"\barchitecture\b",
                         r"desain\s+(database|sistem|api|class|kelas|skema)",
                         r"system\s+design", r"design\s+pattern", r"\bskema\s+database\b")),
    ("documentation", _rx(r"\breadme\b", r"\bdokumentasi\b", r"\bdocstring", r"\bdocs?\b",
                          r"\bchangelog\b")),
    ("coding", _rx(
        r"\bkode\b", r"\bcode\b", r"\bfungsi\b", r"\bfunction\b", r"\bclass\b", r"\bscript\b",
        r"\bapi\b", r"\bendpoint\b", r"\bimplement", r"\bpython\b", r"\bjavascript\b",
        r"\btypescript\b", r"\b\w+\.(py|js|ts|tsx|go|rs|php|java|dart)\b",
    )),
)

# "desain database" / "desain arsitektur" itu arsitektur, bukan desain visual.
# Dicek sebelum aturan 'design' agar kata "desain" tidak menariknya ke model vision.
_ARCH_OVER_DESIGN = _rx(r"desain\s+(database|arsitektur|sistem|api|class|kelas|skema)")


def classify_category(text: str | None, has_images: bool = False) -> str:
    """
    Kategori tugas dari teks permintaan user.

    `has_images` tidak memaksa kategori 'design' (screenshot error tetap debugging);
    kebutuhan model vision diteruskan terpisah ke router sebagai `needs_vision`.
    """
    text = (text or "").strip()
    if not text:
        return "general"
    for name, pattern in _RULES:
        if name == "design" and _ARCH_OVER_DESIGN.search(text):
            continue
        if pattern.search(text):
            return name
    return "general"


def messages_have_images(messages: list[dict], lookback: int = 1) -> bool:
    """True bila pesan user terakhir (sampai `lookback` pesan user) membawa gambar."""
    seen = 0
    for msg in reversed(messages or []):
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, list) and any(
            isinstance(part, dict) and part.get("type") == "image_url" for part in content
        ):
            return True
        seen += 1
        if seen >= lookback:
            break
    return False
