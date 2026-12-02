"""
Sebutan `@path` di pesan user, dan pelengkapan Tab untuk `/perintah` dan `@path`.

`@src/app.py` di tengah kalimat berarti "lihat file ini": isinya dilampirkan ke pesan
sehingga model tidak perlu memanggil read_file dulu hanya untuk tahu apa yang dimaksud.
`@src/` (folder) melampirkan daftar isinya. Gambar tidak dilampirkan sebagai teks — `@`
dibuang dan path-nya dibiarkan, supaya jalur lampiran gambar yang sudah ada
(extract_image_paths) yang menanganinya.

Path di luar workspace ditolak: ini juga dipakai dari HP lewat Hermes, dan `@~/.ssh/id_rsa`
tidak boleh berakhir di prompt yang dikirim ke provider cloud.
"""

from __future__ import annotations

import os
import re

# @ harus di awal kata, supaya alamat email (user@host) tidak dianggap sebutan.
# Bentuk berkutip @"nama berspasi.txt" untuk path yang mengandung spasi.
MENTION_RE = re.compile(r'(?<![\w@])@(?:"(?P<q>[^"]+)"|(?P<raw>[^\s"\'`,;()]+))')

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
MAX_FILE_CHARS = 60_000
MAX_DIR_ENTRIES = 200
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "vendor", "dist", "build"}

# Perintah yang dikenali loop interaktif cli.py. Dirawat di sini, bukan di-parse dari
# HELP_TEXT, karena completer harus tahu nama persisnya.
SLASH_COMMANDS = {
    "/help": "Bantuan lengkap",
    "/tools": "Daftar tool aktif",
    "/clear": "Kosongkan riwayat",
    "/todo": "Daftar task",
    "/cost": "Statistik giliran terakhir",
    "/vision": "Status dukungan gambar",
    "/mcp": "Status MCP; tanpa mcp.json → buatkan (add figma, reload)",
    "/init": "Siapkan proyek (.ajbot/, Figma MCP)",
    "/models": "Model & kecocokan VRAM",
    "/quota": "Sisa kuota tiap provider",
    "/save": "Simpan sesi",
    "/cwd": "Lihat workspace",
    "/skills": "Daftar skill",
    "/skill": "Paksa satu skill aktif: /skill <nama>",
    "/role": "Ganti peran sub-agent: /role <planner|researcher|coder|reviewer>",
    "/compact": "Ringkas sesi panjang",
    "/context": "Pemakaian context window",
    "/paste": "Tempel gambar dari clipboard",
    "/img": "Kirim file gambar: /img <path>",
    "/mode": "Mode izin: /mode <nama> | next | save",
    "/plan": "Mode plan · /plan run <file.md> · /plan status",
    "/manual": "Mode manual",
    "/normal": "Mode normal",
    "/accept": "Mode auto accept",
    "/auto": "Mode auto",
    "/bypass": "Mode bypass",
    "/exit": "Keluar",
}


def _inside(path: str, workspace: str) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(workspace)]) \
            == os.path.realpath(workspace)
    except ValueError:
        return False


def resolve_mention(raw: str, workspace: str) -> str | None:
    """Path absolut untuk satu sebutan, atau None bila tidak ada / di luar workspace."""
    candidate = raw.rstrip(".,:!?")
    full = os.path.abspath(os.path.join(workspace, os.path.expanduser(candidate)))
    if not os.path.exists(full) or not _inside(full, workspace):
        return None
    return full


def _read_text(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_FILE_CHARS + 1)
    except OSError:
        return None
    if b"\0" in data[:4096]:
        return None  # biner
    text = data.decode("utf-8", errors="replace")
    if len(text) > MAX_FILE_CHARS:
        text = text[:MAX_FILE_CHARS] + "\n... [dipotong — pakai read_file untuk sisanya]"
    return text


def _list_dir(path: str) -> str:
    entries = []
    for name in sorted(os.listdir(path)):
        if name in SKIP_DIRS:
            continue
        entries.append(name + ("/" if os.path.isdir(os.path.join(path, name)) else ""))
        if len(entries) >= MAX_DIR_ENTRIES:
            entries.append("...")
            break
    return "\n".join(entries) or "(kosong)"


def expand_mentions(text: str, workspace: str) -> tuple[str, list[str], list[str]]:
    """
    Mengganti `@path` di teks dengan path biasa dan melampirkan isinya di bawah pesan.

    Returns:
        (teks baru, path relatif yang dilampirkan, sebutan yang tidak ditemukan)
    """
    attached: list[str] = []
    missing: list[str] = []
    blocks: list[str] = []

    def repl(m: re.Match) -> str:
        raw = m.group("q") or m.group("raw")
        full = resolve_mention(raw, workspace)
        if not full:
            missing.append(raw)
            return m.group(0)
        rel = os.path.relpath(full, workspace)
        # Gambar diserahkan ke jalur lampiran gambar: cukup buang '@'-nya.
        if full.lower().endswith(IMAGE_EXTS):
            return f'"{full}"' if " " in full else full
        if rel not in attached:
            if os.path.isdir(full):
                blocks.append(f"### Isi folder {rel}/\n```\n{_list_dir(full)}\n```")
            else:
                body = _read_text(full)
                if body is None:
                    blocks.append(f"### {rel}\n(file biner — tidak dilampirkan)")
                else:
                    blocks.append(f"### {rel}\n```\n{body}\n```")
            attached.append(rel)
        return rel

    new_text = MENTION_RE.sub(repl, text or "")
    if blocks:
        new_text += (
            "\n\n---\nFile yang disebut user (isi saat ini, tidak perlu read_file lagi "
            "kecuali butuh bagian yang dipotong):\n\n" + "\n\n".join(blocks)
        )
    return new_text, attached, missing


def complete_path(prefix: str, workspace: str) -> list[str]:
    """Kandidat pelengkapan untuk teks setelah '@' (relatif ke workspace)."""
    head, tail = os.path.split(prefix)
    base = os.path.join(workspace, head)
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    out = []
    for name in names:
        if not name.startswith(tail) or name in SKIP_DIRS:
            continue
        if name.startswith(".") and not tail.startswith("."):
            continue
        rel = os.path.join(head, name)
        out.append(rel + ("/" if os.path.isdir(os.path.join(base, name)) else ""))
    return out


def make_completer(workspace: str, extra_commands=()):
    """Completer readline: `/` → nama perintah, `@` → path di workspace."""
    commands = sorted(set(SLASH_COMMANDS) | set(extra_commands))
    cache: dict = {"text": None, "matches": []}

    def completer(text: str, state: int):
        if state == 0 or cache["text"] != text:
            if text.startswith("@"):
                matches = ["@" + p for p in complete_path(text[1:], workspace)]
            elif text.startswith("/"):
                matches = [c for c in commands if c.startswith(text.lower())]
            else:
                matches = []
            cache.update(text=text, matches=matches)
        matches = cache["matches"]
        return matches[state] if state < len(matches) else None

    return completer


def slash_menu() -> str:
    """Daftar singkat perintah, ditampilkan saat user mengetik '/' saja."""
    width = max(len(c) for c in SLASH_COMMANDS)
    lines = [f"  {c.ljust(width)}  {d}" for c, d in SLASH_COMMANDS.items()]
    lines.append(f"  {'@path'.ljust(width)}  Lampirkan file/folder, mis. @src/app.py (Tab melengkapi)")
    return "\n".join(lines)
