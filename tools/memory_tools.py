"""
Memori proyek yang bertahan antar sesi.

`core/prompts.py` sudah MEMBACA `AGENTS.md`/`AJBOT.md`/`CLAUDE.md`, tetapi agent tidak
punya cara menulisnya. Akibatnya setiap sesi baru dimulai dari nol: menemukan lagi bahwa
test dijalankan lewat `.venv/bin/python -m pytest`, bahwa entry point-nya `cli.py` dan
bukan `app.py`, bahwa modul tertentu sudah mati. Semua itu fakta yang mahal dicari dan
murah disimpan.

Disimpan sebagai markdown biasa di `<workspace>/.ajbot/PROJECT.md` supaya bisa dibaca,
diedit, dan di-commit user — bukan format biner yang hanya dimengerti agent.
"""

import os
import re
from datetime import date

from tools.base import BaseTool

MEMORY_SUBDIR = ".ajbot"
MEMORY_FILE = "PROJECT.md"

CATEGORIES = {
    "arsitektur": "Arsitektur & alur",
    "konvensi": "Konvensi & gaya",
    "jebakan": "Jebakan & pelajaran",
    "perintah": "Perintah yang dipakai",
}

# Batas jumlah catatan per kategori. Memori proyek ikut masuk ke system prompt, jadi
# nilainya justru dari kepadatannya — daftar yang membengkak berubah jadi beban prefill.
MAX_PER_CATEGORY = 15


def memory_path(workspace_path: str) -> str:
    return os.path.join(os.path.abspath(workspace_path), MEMORY_SUBDIR, MEMORY_FILE)


def read_memory(workspace_path: str) -> str:
    try:
        with open(memory_path(workspace_path), "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _parse_sections(raw: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = ""
    for line in raw.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
        elif line.strip().startswith("- ") and current:
            sections[current].append(line.strip()[2:])
    return sections


def _render(sections: dict[str, list[str]]) -> str:
    out = [
        "# Memori Proyek (AJ-Bot)",
        "",
        "Catatan yang dikumpulkan AJ-Bot selama bekerja di repositori ini. "
        "Isinya ikut dikirim ke model di awal setiap sesi, jadi jaga tetap ringkas. "
        "Silakan edit atau hapus baris yang sudah tidak berlaku.",
        "",
    ]
    for key in CATEGORIES.values():
        entries = sections.get(key)
        if not entries:
            continue
        out.append(f"## {key}")
        for entry in entries:
            out.append(f"- {entry}")
        out.append("")
    for key, entries in sections.items():
        if key in CATEGORIES.values() or not entries:
            continue
        out.append(f"## {key}")
        for entry in entries:
            out.append(f"- {entry}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


class RememberProjectTool(BaseTool):
    @property
    def name(self) -> str:
        return "remember_project"

    @property
    def description(self) -> str:
        return (
            "Menyimpan satu fakta tentang PROYEK INI agar tetap diingat di sesi-sesi berikutnya "
            "(ditulis ke .ajbot/PROJECT.md dan dibaca otomatis saat sesi baru dimulai). "
            "Pakai untuk hal yang mahal ditemukan dan tidak terbaca dari kode sepintas: perintah "
            "menjalankan test/build, keputusan arsitektur, konvensi tim, modul yang sudah mati, "
            "jebakan yang sudah pernah memakan waktu. JANGAN dipakai untuk hal yang jelas dari "
            "membaca kode, atau untuk catatan sementara — gunakan remember_fact untuk itu."
        )

    @property
    def mutates(self) -> bool:
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "fact": {
                    "type": "string",
                    "description": "Satu kalimat padat, mis. 'Test dijalankan dengan .venv/bin/python -m pytest; python sistem gagal impor'.",
                },
                "category": {
                    "type": "string",
                    "enum": list(CATEGORIES.keys()),
                    "description": "arsitektur | konvensi | jebakan | perintah",
                },
            },
            "required": ["fact", "category"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"{kwargs.get('category', '?')}: {str(kwargs.get('fact', ''))[:80]}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        fact = " ".join(str(kwargs.get("fact") or "").split())
        category = str(kwargs.get("category") or "").strip().lower()
        if not fact:
            return "Error: parameter 'fact' wajib diisi."
        if category not in CATEGORIES:
            return (f"Error: category harus salah satu dari {', '.join(CATEGORIES)}. "
                    f"Yang dikirim: '{category}'.")
        if len(fact) > 300:
            return "Error: fakta terlalu panjang (>300 karakter). Padatkan jadi satu kalimat."

        heading = CATEGORIES[category]
        path = memory_path(workspace_path)
        sections = _parse_sections(read_memory(workspace_path))
        entries = sections.setdefault(heading, [])

        normalized = re.sub(r"\W+", " ", fact.lower()).strip()
        for existing in entries:
            if re.sub(r"\W+", " ", existing.lower()).strip() == normalized:
                return "Fakta itu sudah tercatat di memori proyek."

        entries.append(f"{fact}  _(dicatat {date.today().isoformat()})_")
        if len(entries) > MAX_PER_CATEGORY:
            del entries[0]

        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(_render(sections))
        except OSError as e:
            return f"Error: gagal menulis memori proyek ({e})."

        rel = os.path.relpath(path, os.path.abspath(workspace_path))
        return (f"Dicatat ke {rel} di bawah '{heading}'. Fakta ini akan otomatis dimuat "
                f"pada sesi-sesi berikutnya di workspace ini.")
