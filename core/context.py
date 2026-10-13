"""
Manajemen context window agent.

Dipisahkan dari `CodingAgent` dengan sengaja: mengukur token, meringkas hasil tool,
dan memangkas riwayat adalah tanggung jawab yang berbeda dari menjalankan ReAct loop —
dan sebelumnya seluruh logika ini tidak menyentuh satu pun atribut `CodingAgent`,
tanda paling kuat bahwa ia bukan miliknya (Single Responsibility).

Dua aturan yang tidak boleh dilanggar modul ini:

1. **Pasangan tool call tidak boleh putus.** Pesan `role:"tool"` HARUS selalu didahului
   `assistant` yang membawa `tool_calls` berisi `tool_call_id`-nya. Riwayat yang putus
   ditolak endpoint OpenAI-compatible dengan HTTP 400, dan di dalam router error itu
   dihitung sebagai kegagalan kandidat sehingga SELURUH rantai habis dan giliran mati.
   Karena itu pemangkasan bekerja pada "unit" (assistant + semua hasil tool-nya),
   bukan pada pesan satuan.

2. **Anggaran harus lebih kecil dari window model yang sedang melayani.** Melebihinya
   tidak memunculkan error apa pun: Ollama diam-diam membuang token TERTUA, yaitu
   system prompt dan permintaan asli user. Itulah bentuk "agent kehilangan context
   lalu berhalusinasi" yang paling sering terjadi.
"""

from __future__ import annotations

import logging

# Perkiraan karakter per token untuk teks campuran kode + bahasa Indonesia. Angka 4
# yang lazim dipakai untuk prosa Inggris terlalu optimistis di sini: kode penuh simbol
# dan bahasa Indonesia banyak dipecah jadi sub-word, jadi memakai 4 membuat kita
# mengira prompt muat padahal tidak.
CHARS_PER_TOKEN = 3.2

# Logger untuk context management
_logger = logging.getLogger(__name__)

_encoder = None
_encoder_ready = False


def _get_encoder():
    """Encoder tiktoken bila terpasang. Sekali gagal, tidak dicoba lagi."""
    global _encoder, _encoder_ready
    if _encoder_ready:
        return _encoder
    _encoder_ready = True
    try:
        import tiktoken

        _encoder = tiktoken.get_encoding("cl100k_base")
    except (ImportError, ModuleNotFoundError) as e:
        _encoder = None
        _logger.warning(f"TikToken tidak tersedia: {e}")
    return _encoder


def count_tokens(text: str) -> int:
    """Jumlah token perkiraan. Akurat bila tiktoken ada, konservatif bila tidak."""
    if not text:
        return 0
    enc = _get_encoder()
    if enc is not None:
        try:
            return len(enc.encode(text, disallowed_special=()))
        except Exception:
            pass
    return int(len(text) / CHARS_PER_TOKEN) + 1


def message_text(msg: dict) -> str:
    """Seluruh teks sebuah pesan, termasuk argumen tool call yang ikut dikirim."""
    parts: list[str] = []
    content = msg.get("content", "")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict):
                if part.get("type") == "text":
                    parts.append(str(part.get("text", "")))
                else:
                    # Gambar base64 tidak dihitung per karakter — biayanya di sisi
                    # model dihitung sebagai sejumlah tetap token visual.
                    parts.append(" " * 1000)
            else:
                parts.append(str(part))
    elif content:
        parts.append(str(content))

    for tc in msg.get("tool_calls") or []:
        parts.append(str(tc.get("name", "")))
        parts.append(str(tc.get("arguments", "")))
    return "\n".join(parts)


def count_message_tokens(msg: dict) -> int:
    # +4 untuk pembungkus peran/pemisah yang ditambahkan template chat tiap model.
    return count_tokens(message_text(msg)) + 4


# --------------------------------------------------------------- peringkasan

def _head_lines(text: str, n: int) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip()][:n]


def _summarize_read_file(content: str) -> str:
    """Path + rentang baris + simbol yang ada di dalamnya."""
    import re

    lines = content.splitlines()
    header = lines[0] if lines else ""
    symbols = []
    for ln in lines:
        m = re.search(r"→\s*(?:async\s+)?(def|class|function|func|type)\s+(\w+)", ln)
        if m:
            symbols.append(m.group(2))
    numbers = [int(m.group(1)) for ln in lines if (m := re.match(r"\s*(\d+)→", ln))]
    span = f"baris {numbers[0]}-{numbers[-1]}" if numbers else "seluruh file"
    sym = f"; berisi: {', '.join(symbols[:12])}" if symbols else ""
    return f"{header}\n[dibaca {span}, {len(lines)} baris{sym}]"


def _summarize_grep(content: str) -> str:
    """Pola + daftar file:baris tanpa isi barisnya."""
    import re

    hits = []
    for ln in content.splitlines():
        m = re.match(r"\s*([\w./\\-]+\.\w+):(\d+)", ln)
        if m:
            hits.append(f"{m.group(1)}:{m.group(2)}")
    if not hits:
        return "\n".join(_head_lines(content, 6))
    shown = ", ".join(hits[:25])
    more = f" (+{len(hits) - 25} lagi)" if len(hits) > 25 else ""
    return f"[{len(hits)} kecocokan] {shown}{more}"


def _summarize_listing(content: str) -> str:
    lines = [ln for ln in content.splitlines() if ln.strip()]
    shown = "\n".join(lines[:10])
    more = f"\n[+{len(lines) - 10} entri lagi]" if len(lines) > 10 else ""
    return shown + more


def _summarize_terminal(content: str) -> str:
    """Perintah + exit code + ekor stderr — bagian yang menentukan langkah berikutnya."""
    lines = content.splitlines()
    head = "\n".join(lines[:3])
    tail = "\n".join([ln for ln in lines if ln.strip()][-6:])
    return f"{head}\n...\n{tail}"


def _summarize_code_context(content: str) -> str:
    keep = []
    for ln in content.splitlines():
        stripped = ln.strip()
        if stripped.startswith(("===", "##", "Kontrak", "Pemanggil", "Memanggil",
                                "McCabe", "Aliran", "⚠", "def ", "class ")):
            keep.append(ln)
        if len(keep) >= 20:
            break
    return "\n".join(keep) or "\n".join(_head_lines(content, 10))


def _summarize_db(content: str) -> str:
    lines = content.splitlines()
    keep = [ln for ln in lines[:6]]
    return "\n".join(keep) + (f"\n[+{len(lines) - 6} baris hasil]" if len(lines) > 6 else "")


_SUMMARIZERS = {
    "read_file": _summarize_read_file,
    "grep": _summarize_grep,
    "search_code": _summarize_grep,
    "glob": _summarize_listing,
    "list_directory": _summarize_listing,
    "get_codebase_outline": _summarize_listing,
    "find_symbols": _summarize_listing,
    "repo_map": _summarize_listing,
    "run_terminal_command": _summarize_terminal,
    "run_tests": _summarize_terminal,
    "code_context": _summarize_code_context,
    "analyze_traceback": _summarize_code_context,
    "impact_analysis": _summarize_code_context,
    "design_review": _summarize_code_context,
    "db_query": _summarize_db,
    "db_schema": _summarize_db,
    "db_profile": _summarize_db,
}

# Hasil tool yang lebih pendek dari ini tidak layak diringkas — biaya kehilangan
# detailnya lebih besar daripada token yang dihemat.
MIN_SUMMARIZE_CHARS = 700


def summarize_tool_result(name: str, content: str) -> str:
    """
    Ringkasan mekanis sebuah hasil tool (tanpa memanggil LLM — itu mahal di model lokal).

    Yang dipertahankan adalah bagian yang benar-benar dipakai model untuk memutuskan
    langkah berikutnya: lokasi, nama simbol, jumlah, status. Isi lengkapnya dibuang.
    """
    content = str(content or "")
    if len(content) < MIN_SUMMARIZE_CHARS:
        return content

    fn = _SUMMARIZERS.get(name)
    try:
        body = fn(content) if fn else "\n".join(_head_lines(content, 8))
    except Exception:
        body = content[:600]

    if len(body) >= len(content):
        return content
    return (
        f"{body}\n"
        f"[RINGKASAN OTOMATIS — hasil lengkap '{name}' ({len(content)} karakter) dibuang "
        f"dari context untuk menghemat window. Panggil ulang tool ini bila detail penuhnya "
        f"benar-benar dibutuhkan; pemanggilan ulang itu diizinkan.]"
    )


# ------------------------------------------------------------------- unit

class Unit:
    """
    Satu satuan riwayat yang tidak boleh dipecah.

    Bentuknya salah satu dari:
      - assistant(tool_calls=[a,b]) + tool(a) + tool(b)   → unit tool call
      - satu pesan lain (system / user / assistant biasa)
    """

    __slots__ = ("messages", "pinned", "kind")

    def __init__(self, messages: list[dict], pinned: bool, kind: str):
        self.messages = messages
        self.pinned = pinned
        self.kind = kind

    def tokens(self) -> int:
        return sum(count_message_tokens(m) for m in self.messages)

    def tool_call_ids(self) -> list[str]:
        ids = []
        for m in self.messages:
            if m.get("role") == "tool" and m.get("tool_call_id"):
                ids.append(m["tool_call_id"])
        return ids


# Awalan pesan yang secara teknis berperan 'user' tetapi BUKAN permintaan asli user:
# blok skill, dorongan sistem, hasil tool jalur fallback teks, dan instruksi mode izin.
#
# "=== MODE" menutup seluruh blok dari core/permissions.py (PLAN_BLOCK, PLAN_REMINDER,
# PLAN_EXIT_BLOCK). Ketiganya dikirim lewat turn_extra, dan turn_extra berperan 'user' —
# tanpa awalan ini, larangan plan mode ikut terhitung sebagai "yang diminta user":
# ia akan muncul di ringkasan /compact, di papan status, dan ikut di-pin saat riwayat
# dipangkas. Pesan serah-terima "=== RENCANA DISETUJUI" SENGAJA tidak masuk daftar:
# isinya memang kehendak user (rencana yang ia setujui), dan setelah riwayat plan mode
# diringkas ia satu-satunya jangkar yang harus tetap di-pin dan tetap memicu skill.
_PSEUDO_USER_PREFIXES = ("## Skill aktif", "[SISTEM]", "[HASIL TOOL", "## Status Kerja",
                         "=== MODE", "=== Peta Repositori")


def is_real_user_message(msg: dict) -> bool:
    if msg.get("role") != "user":
        return False
    content = msg.get("content", "")
    if isinstance(content, list):
        return True  # pesan bergambar selalu datang dari user
    return not str(content).lstrip().startswith(_PSEUDO_USER_PREFIXES)


def build_units(messages: list[dict]) -> list[Unit]:
    units: list[Unit] = []
    i = 0
    while i < len(messages):
        msg = messages[i]
        role = msg.get("role")

        if role == "assistant" and msg.get("tool_calls"):
            group = [msg]
            j = i + 1
            while j < len(messages) and messages[j].get("role") == "tool":
                group.append(messages[j])
                j += 1
            units.append(Unit(group, pinned=False, kind="tool_call"))
            i = j
            continue

        if role == "tool":
            # Yatim sejak awal (riwayat lama yang sudah rusak). Dibungkus sendiri dan
            # ditandai agar dibuang lebih dulu, bukan diteruskan ke provider.
            units.append(Unit([msg], pinned=False, kind="orphan"))
            i += 1
            continue

        pinned = role == "system" or is_real_user_message(msg)
        units.append(Unit([msg], pinned=pinned, kind=role or "other"))
        i += 1
    return units


# ------------------------------------------------------------ ContextManager

class ContextManager:
    """
    Menjaga percakapan tetap muat di window model.

    budget_tokens: batas keras jumlah token prompt. Dihitung pemanggil dari
        `provider.context_window` dikurangi cadangan untuk output & skema tool.
    keep_units: berapa unit terakhir yang selalu utuh — inilah konteks langsung
        yang sedang dikerjakan model.
    """

    def __init__(self, budget_tokens: int, keep_units: int = 3):
        self.budget_tokens = max(2000, int(budget_tokens))
        self.keep_units = keep_units
        self.last_report: dict = {}

    def fit(self, messages: list[dict]) -> tuple[list[dict], list[str]]:
        """
        Mengembalikan (pesan yang muat di anggaran, tool_call_id yang isinya hilang).

        Daftar id yang dikembalikan dipakai pemanggil untuk melonggarkan loop guard:
        pemanggilan tool yang hasilnya sudah dibuang dari context WAJIB boleh diulang,
        kalau tidak agent terkunci di antara dua aturan yang saling bertentangan.
        """
        units = build_units(messages)
        total = sum(u.tokens() for u in units)
        evicted: list[str] = []

        # Riwayat yatim selalu dibuang, berapa pun anggarannya: ia tidak berguna bagi
        # model dan membuat sebagian provider menolak seluruh permintaan.
        orphans = [u for u in units if u.kind == "orphan"]
        if orphans:
            for u in orphans:
                evicted.extend(u.tool_call_ids())
            units = [u for u in units if u.kind != "orphan"]
            total = sum(u.tokens() for u in units)

        if total <= self.budget_tokens:
            self.last_report = {"total": total, "budget": self.budget_tokens,
                                "summarized": 0, "dropped": 0}
            return self._flatten(units), evicted

        protected = self._protected_index(units)
        summarized = dropped = 0

        # Tahap 1 — ringkas hasil tool dari unit tertua.
        for idx, unit in enumerate(units):
            if total <= self.budget_tokens:
                break
            if unit.pinned or idx >= protected or unit.kind != "tool_call":
                continue
            before = unit.tokens()
            changed = self._summarize_unit(unit)
            if not changed:
                continue
            summarized += 1
            evicted.extend(unit.tool_call_ids())
            total -= before - unit.tokens()

        # Tahap 2 — buang unit tertua seutuhnya (assistant + seluruh hasil tool-nya).
        if total > self.budget_tokens:
            keep: list[Unit] = []
            for idx, unit in enumerate(units):
                if total > self.budget_tokens and not unit.pinned and idx < protected:
                    total -= unit.tokens()
                    evicted.extend(unit.tool_call_ids())
                    dropped += 1
                    continue
                keep.append(unit)
            units = keep

        # Tahap 3 — upaya terakhir: pesan user lama ikut dipangkas, dua yang terbaru
        # tetap utuh karena di situlah permintaan yang sedang dikerjakan berada.
        if total > self.budget_tokens:
            user_units = [u for u in units if u.pinned and u.kind == "user"]
            for unit in user_units[:-2]:
                if total <= self.budget_tokens:
                    break
                msg = unit.messages[0]
                text = str(msg.get("content", ""))
                if len(text) <= 400:
                    continue
                before = unit.tokens()
                unit.messages[0] = {**msg, "content": text[:400] + "\n[... permintaan lama dipangkas]"}
                total -= before - unit.tokens()

        # Tahap 4 — pemotongan keras, termasuk pada unit terbaru yang tadinya dilindungi.
        # Dibutuhkan karena SATU hasil tool bisa lebih besar daripada seluruh anggaran
        # (riwayat sesi lama, atau file yang sangat panjang): tanpa tahap ini, aturan
        # "tiga unit terakhir selalu utuh" justru menjadi jalan keluarnya prompt melewati
        # window — bentuk kegagalan yang sama persis dengan yang kita hilangkan.
        if total > self.budget_tokens:
            total = self._hard_truncate(units, total)

        self.last_report = {"total": total, "budget": self.budget_tokens,
                            "summarized": summarized, "dropped": dropped,
                            "over_budget": total > self.budget_tokens}
        return self._flatten(units), evicted

    # ------------------------------------------------------------- internal

    def _protected_index(self, units: list[Unit]) -> int:
        """Indeks batas: unit di posisi ini ke atas tidak boleh disentuh."""
        return max(1, len(units) - self.keep_units)

    def _hard_truncate(self, units: list[Unit], total: int) -> int:
        """
        Memotong isi pesan apa adanya sampai muat, dari yang tertua.

        System prompt tidak pernah disentuh: ia berisi seluruh aturan kerja, dan
        memangkasnya berarti mengembalikan persis masalah yang kita perbaiki.
        """
        budget = self.budget_tokens
        for unit in units:
            for idx, msg in enumerate(unit.messages):
                if total <= budget:
                    return total
                if msg.get("role") == "system":
                    continue
                content = msg.get("content")
                if not isinstance(content, str) or len(content) < 1_500:
                    continue

                before = count_message_tokens(msg)
                keep_tokens = max(150, before - (total - budget))
                keep_chars = int(keep_tokens * CHARS_PER_TOKEN)
                if keep_chars >= len(content):
                    continue
                unit.messages[idx] = {**msg, "content": (
                    content[:keep_chars]
                    + f"\n\n[... {len(content) - keep_chars} karakter dipotong: tidak muat di "
                      f"context window model. Panggil ulang tool ini bila detailnya dibutuhkan.]"
                )}
                total -= before - count_message_tokens(unit.messages[idx])
        return total

    @staticmethod
    def _summarize_unit(unit: Unit) -> bool:
        """Meringkas seluruh hasil tool dalam unit. True bila ada yang benar-benar mengecil."""
        changed = False
        for i, msg in enumerate(unit.messages):
            if msg.get("role") != "tool":
                continue
            content = str(msg.get("content", ""))
            short = summarize_tool_result(msg.get("name", ""), content)
            if len(short) < len(content):
                # Disalin, tidak diubah di tempat: dict yang sama juga dipegang
                # riwayat percakapan milik pemanggil, dan memangkasnya in-place
                # akan menghapus data yang masih dibutuhkan sesi.
                unit.messages[i] = {**msg, "content": short}
                changed = True
        return changed

    @staticmethod
    def _flatten(units: list[Unit]) -> list[dict]:
        out: list[dict] = []
        for unit in units:
            out.extend(unit.messages)
        return out


def validate_pairing(messages: list[dict]) -> list[str]:
    """
    Memeriksa keutuhan pasangan tool call. Mengembalikan daftar pelanggaran (kosong = sehat).

    Dipakai unit test sebagai regression guard, dan bisa dipakai saat debugging riwayat.
    """
    problems: list[str] = []
    open_ids: set[str] = set()
    for i, msg in enumerate(messages):
        role = msg.get("role")
        if role == "assistant" and msg.get("tool_calls"):
            open_ids = {tc.get("id") for tc in msg["tool_calls"] if tc.get("id")}
        elif role == "tool":
            tid = msg.get("tool_call_id")
            if tid and tid not in open_ids:
                problems.append(f"pesan {i}: tool_call_id '{tid}' tanpa assistant.tool_calls sebelumnya")
        elif role in ("user", "system"):
            open_ids = set()
    return problems
