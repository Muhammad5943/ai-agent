"""
Basis pengetahuan debugging yang bertahan lintas sesi DAN lintas proyek.

`remember_project` menyimpan fakta milik satu repositori, dibatasi 15 per kategori, dan
ikut masuk system prompt. Pelajaran debugging berbeda sifatnya: "error X ternyata karena
dua versi React" berlaku di proyek mana pun, dan jumlahnya terus bertambah. Jadi ia
disimpan terpisah di `~/.aj-bot/debug-knowledge.md` dan TIDAK disuntikkan ke prompt —
agent mencarinya sendiri lewat `recall_bug_lessons` saat bertemu bug, sehingga ukuran
basisnya tidak membebani prefill.

Formatnya markdown biasa (satu `## ` per pelajaran) supaya user bisa membaca, mengedit,
dan menghapus pelajaran yang keliru.
"""

import os
import re
from datetime import date

from tools.base import BaseTool

FIELDS = [
    ("signature", "Signature"),
    ("symptom", "Gejala"),
    ("root_cause", "Akar masalah"),
    ("detection", "Cara membuktikan"),
    ("fix", "Perbaikan"),
    ("wrong_paths", "Jalan buntu"),
    ("source", "Sumber"),
    ("tags", "Tag"),
]
LABEL_TO_KEY = {label: key for key, label in FIELDS}

# Pelajaran yang dikembalikan per pencarian. Lebih banyak dari ini jarang relevan dan
# hanya membuat model kecil bingung memilih.
MAX_RESULTS = 5

STOPWORDS = {
    "the", "a", "an", "of", "to", "in", "is", "at", "on", "for", "and", "or", "not",
    "yang", "di", "ke", "dari", "dan", "atau", "ini", "itu", "tidak", "ada", "dengan",
    "error", "bug", "file", "line",
}


def knowledge_path() -> str:
    # Variabel lingkungan dipakai test agar tidak menyentuh basis milik user.
    override = os.environ.get("AJBOT_DEBUG_KB")
    if override:
        return override
    return os.path.join(os.path.expanduser("~"), ".aj-bot", "debug-knowledge.md")


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9_$.]+", text.lower())
    return {w.strip(".") for w in words if len(w.strip(".")) >= 3 and w not in STOPWORDS}


def _normalize(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def load_lessons(path: str | None = None) -> list[dict[str, str]]:
    try:
        with open(path or knowledge_path(), "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return []
    lessons: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in raw.splitlines():
        if line.startswith("## "):
            current = {"title": line[3:].strip()}
            lessons.append(current)
            continue
        if current is None:
            continue
        match = re.match(r"- \*\*(.+?)\*\*: ?(.*)", line.strip())
        if match:
            label, value = match.groups()
            if label in LABEL_TO_KEY:
                current[LABEL_TO_KEY[label]] = value.strip()
            elif label == "Terlihat":
                current["seen"] = value.strip()
    return lessons


def _render(lessons: list[dict[str, str]]) -> str:
    out = [
        "# Basis Pengetahuan Debugging (AJ-Bot)",
        "",
        "Pelajaran dari bug yang pernah diselesaikan, dicari lewat `recall_bug_lessons`. "
        "Edit atau hapus pelajaran yang ternyata keliru.",
        "",
    ]
    for lesson in lessons:
        out.append(f"## {lesson['title']}")
        for key, label in FIELDS:
            if lesson.get(key):
                out.append(f"- **{label}**: {lesson[key]}")
        out.append(f"- **Terlihat**: {lesson.get('seen', '')}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def search_lessons(query: str, lessons: list[dict[str, str]]) -> list[tuple[float, dict[str, str]]]:
    """Skor = kata kueri yang muncul di pelajaran, dengan signature & tag dibobot lebih."""
    wanted = _tokens(query)
    if not wanted:
        return []
    results = []
    for lesson in lessons:
        strong = _tokens(" ".join([lesson.get("title", ""), lesson.get("signature", ""),
                                   lesson.get("tags", "")]))
        weak = _tokens(" ".join(lesson.get(k, "") for k in ("symptom", "root_cause")))
        score = 2 * len(wanted & strong) + len(wanted & (weak - strong))
        if score:
            results.append((score / len(wanted), lesson))
    results.sort(key=lambda item: -item[0])
    return results[:MAX_RESULTS]


class RecallBugLessonsTool(BaseTool):
    @property
    def name(self) -> str:
        return "recall_bug_lessons"

    @property
    def description(self) -> str:
        return (
            "Mencari di basis pengetahuan debugging pribadi AJ-Bot (pelajaran dari bug yang "
            "pernah diselesaikan di proyek mana pun). Panggil PALING AWAL setiap kali "
            "menghadapi bug/error, dengan potongan pesan error yang paling khas, nama "
            "library, dan gejalanya. Hasilnya petunjuk, bukan kepastian: tetap buktikan."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Potongan pesan error yang khas + teknologi + gejala, mis. "
                                   "'Objects are not valid as a React child bundle CDN'.",
                },
            },
            "required": ["query"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return str(kwargs.get("query", ""))[:80]

    def execute(self, workspace_path: str, **kwargs) -> str:
        query = str(kwargs.get("query") or "").strip()
        if not query:
            return "Error: parameter 'query' wajib diisi."
        lessons = load_lessons()
        if not lessons:
            return ("Basis pengetahuan debugging masih kosong. Ini bug BARU: debug dari nol, "
                    "lalu catat dengan record_bug_lesson setelah TERVERIFIKASI.")
        hits = search_lessons(query, lessons)
        if not hits:
            return (f"Tidak ada pelajaran yang cocok dari {len(lessons)} pelajaran tersimpan. "
                    "Anggap bug BARU: debug dari nol, lalu catat dengan record_bug_lesson "
                    "setelah TERVERIFIKASI.")
        parts = [f"{len(hits)} pelajaran mirip (dari {len(lessons)}). Uji 'Cara membuktikan' "
                 "lebih dulu; jangan langsung menerapkan 'Perbaikan' tanpa bukti:\n"]
        for score, lesson in hits:
            parts.append(f"### {lesson['title']}  (kecocokan {score:.0%})")
            for key, label in FIELDS:
                if lesson.get(key):
                    parts.append(f"- {label}: {lesson[key]}")
            parts.append("")
        return "\n".join(parts).rstrip()


class RecordBugLessonTool(BaseTool):
    @property
    def name(self) -> str:
        return "record_bug_lesson"

    @property
    def description(self) -> str:
        return (
            "Menyimpan pelajaran dari bug yang SUDAH TERVERIFIKASI terperbaiki ke basis "
            "pengetahuan debugging lintas proyek (~/.aj-bot/debug-knowledge.md). Wajib dipanggil "
            "di akhir debugging bila recall_bug_lessons tidak menemukan pelajaran yang cocok, "
            "atau bila pelajaran lama ternyata kurang/salah (pakai title yang sama untuk "
            "memperbaruinya). Tulis yang BISA DIPAKAI ULANG di proyek lain, bukan nama file proyek."
        )

    @property
    def mutates(self) -> bool:
        return True

    @property
    def parameters(self) -> dict:
        text = {"type": "string"}
        return {
            "type": "object",
            "properties": {
                "title": {**text, "description": "Nama pola bug, singkat & umum, mis. 'Dua versi React di satu halaman'."},
                "signature": {**text, "description": "Potongan pesan error/gejala persis yang khas untuk pola ini."},
                "symptom": {**text, "description": "Apa yang terlihat user/agent."},
                "root_cause": {**text, "description": "Mekanisme penyebab, dijelaskan secara umum."},
                "detection": {**text, "description": "Satu observasi/perintah murah yang MEMBUKTIKAN pola ini."},
                "fix": {**text, "description": "Perbaikan yang benar di sumber masalah."},
                "wrong_paths": {**text, "description": "Pendekatan yang dicoba tapi gagal/menyesatkan (opsional, tapi sangat berharga)."},
                "source": {**text, "description": "URL referensi yang TERBUKTI relevan (issue GitHub, jawaban SO, dokumentasi). Opsional."},
                "tags": {**text, "description": "Kata kunci dipisah koma: bahasa, framework, lapisan (build, env, versi, async, ...)."},
            },
            "required": ["title", "signature", "symptom", "root_cause", "detection", "fix", "tags"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return str(kwargs.get("title", ""))[:80]

    def execute(self, workspace_path: str, **kwargs) -> str:
        lesson = {key: " ".join(str(kwargs.get(key) or "").split()) for key, _ in FIELDS}
        lesson["title"] = " ".join(str(kwargs.get("title") or "").split())
        missing = [k for k in ("title", "signature", "symptom", "root_cause", "detection", "fix")
                   if not lesson[k]]
        if missing:
            return f"Error: parameter wajib kosong: {', '.join(missing)}."
        too_long = [k for k, v in lesson.items() if len(v) > 400]
        if too_long:
            return f"Error: terlalu panjang (>400 karakter): {', '.join(too_long)}. Padatkan."

        path = knowledge_path()
        lessons = load_lessons(path)
        today = date.today().isoformat()
        existing = next((l for l in lessons
                         if _normalize(l["title"]) == _normalize(lesson["title"])
                         or _normalize(l.get("signature", "")) == _normalize(lesson["signature"])),
                        None)
        if existing:
            match = re.match(r"(\d+)x", existing.get("seen", ""))
            count = int(match.group(1)) + 1 if match else 2
            existing.update({k: v for k, v in lesson.items() if v})
            existing["seen"] = f"{count}x, terakhir {today}"
            verb = f"Diperbarui (sudah terlihat {count}x)"
        else:
            lesson["seen"] = f"1x, terakhir {today}"
            lessons.append(lesson)
            verb = "Ditambahkan"

        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(_render(lessons))
        except OSError as e:
            return f"Error: gagal menulis basis pengetahuan ({e})."
        return f"{verb}: '{lesson['title']}' di {path} ({len(lessons)} pelajaran total)."
