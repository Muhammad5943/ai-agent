"""
`aj-bot init` — menyiapkan proyek untuk AJ-Bot (revisi #5 F2,
xplan/revision-aj-bot-5-figma-mcp.md).

Keputusan user: kredensial Figma ditaruh PER PROYEK, disiapkan saat init. Pembagian
filenya:

    .ajbot/mcp.json       konfigurasi server, boleh di-commit, TANPA rahasia
    .env                  FIGMA_API_KEY=figd_... (di-.gitignore)
    .env.example          FIGMA_API_KEY=   (nama variabel saja — ini yang dibaca agent)
    .gitignore            .env, .ajbot/mcp.local.json, .ajbot/mcp-images/

Modul ini murni: tidak bertanya ke user dan tidak mencetak apa pun. Pertanyaan
(pilihan opsi, token tersembunyi) ada di cli.py, supaya logikanya bisa diuji tanpa TTY.
Semua langkah idempoten — init yang dijalankan dua kali tidak menggandakan baris, dan
tidak pernah menimpa nilai yang sudah diisi user kecuali diminta (`force`).

Penulisan `.env` di sini SENGAJA lewat kode CLI, bukan tool agent: F0 melarang agent
membaca/menimpa file kredensial, dan token yang diketik user tidak boleh melewati model.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from core.mcp_client import CONFIG_FILE, read_dotenv

FIGMA_ENV = "FIGMA_API_KEY"

# Opsi B (keputusan user 2026-11-23: seat Figma tidak berbayar). Nama tool diverifikasi
# terhadap figma-developer-mcp 0.13.2. download_figma_images MENULIS file gambar ke
# `localPath`, jadi tidak ditandai read-only — agent harus minta izin.
FIGMA_TOKEN_SERVER = {
    "command": "bunx",
    "args": ["-y", "figma-developer-mcp", "--stdio"],
    "env": {FIGMA_ENV: "${" + FIGMA_ENV + "}"},
    "allowedTools": ["get_figma_data", "download_figma_images"],
    "readOnlyTools": ["get_figma_data"],
}

# Opsi A: server lokal aplikasi Figma desktop (Dev Mode, seat berbayar), tanpa token.
FIGMA_DESKTOP_SERVER = {
    "url": "http://127.0.0.1:3845/mcp",
}

GITIGNORE_LINES = (".env", ".ajbot/mcp.local.json", ".ajbot/mcp-images/")

PAT_HELP = (
    "Buat token di Figma: Settings → Security → Personal access tokens → Generate new "
    "token, scope 'File content: Read-only'. Token diawali 'figd_'."
)


@dataclass
class InitReport:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"+ {p}" for p in self.created]
        out += [f"~ {p}" for p in self.updated]
        out += [f"= {p}" if "(" in p else f"= {p} (sudah ada, dibiarkan)" for p in self.kept]
        out += [f"! {n}" for n in self.notes]
        return out


def _path(ws: str, rel: str) -> str:
    return os.path.join(ws, rel)


def _ensure_project_md(ws: str, report: InitReport) -> None:
    from tools.memory_tools import _render, memory_path

    path = memory_path(ws)
    rel = os.path.relpath(path, ws)
    if os.path.exists(path):
        report.kept.append(rel)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(_render({}))
    report.created.append(rel)


def _ensure_lines(ws: str, rel: str, lines: tuple[str, ...], report: InitReport,
                  header: str = "") -> None:
    """Tambahkan baris yang belum ada di akhir file; isi lama tidak disentuh."""
    path = _path(ws, rel)
    existing = ""
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            existing = f.read()
    present = {ln.strip() for ln in existing.splitlines()}
    missing = [ln for ln in lines if ln not in present]
    if not missing:
        report.kept.append(rel)
        return
    chunk = ""
    if existing and not existing.endswith("\n"):
        chunk += "\n"
    if header and existing:
        chunk += f"\n{header}\n"
    elif header:
        chunk += f"{header}\n"
    chunk += "\n".join(missing) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(chunk)
    (report.updated if existing else report.created).append(rel)


def _set_env_var(ws: str, name: str, value: str, force: bool, report: InitReport) -> None:
    """Pastikan `.env` punya `NAME=`; isi nilainya bila diberikan."""
    rel = ".env"
    path = _path(ws, rel)
    current = read_dotenv(path)
    if name in current and not force and (current[name] or not value):
        state = "sudah terisi" if current[name] else "masih kosong"
        report.kept.append(f"{rel} ({name} {state})")
        return
    lines: list[str] = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    new_line = f"{name}={value}"
    replaced = False
    for i, ln in enumerate(lines):
        key = ln.split("=", 1)[0].removeprefix("export ").strip()
        if "=" in ln and not ln.lstrip().startswith("#") and key == name:
            lines[i] = new_line
            replaced = True
    if not replaced:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("# Figma Personal Access Token untuk MCP (lihat .ajbot/mcp.json)")
        lines.append(new_line)
    existed = os.path.exists(path)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    (report.updated if existed else report.created).append(
        f"{rel} ({name} {'diisi' if value else 'kosong — isi token Anda'})")


def _ensure_mcp_server(ws: str, name: str, server: dict, force: bool,
                       report: InitReport) -> None:
    path = _path(ws, CONFIG_FILE)
    data: dict = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            report.notes.append(f"{CONFIG_FILE} tidak valid ({e}) — tidak diubah, perbaiki manual")
            return
        if not isinstance(data, dict):
            report.notes.append(f"{CONFIG_FILE} bukan objek JSON — tidak diubah")
            return
    servers = data.setdefault("mcpServers", {})
    if name in servers and not force:
        report.kept.append(f"{CONFIG_FILE} (server '{name}')")
        return
    existed = os.path.exists(path)
    servers[name] = server
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    (report.updated if existed else report.created).append(f"{CONFIG_FILE} (server '{name}')")


def init_project(workspace: str, figma: str | None = None, token: str = "",
                 force: bool = False) -> InitReport:
    """
    Siapkan proyek. `figma`: None (tanpa Figma), "token" (opsi B, default user),
    atau "desktop" (opsi A). `token` diisi bila user mengetiknya saat init.
    """
    ws = os.path.abspath(os.path.expanduser(workspace))
    report = InitReport()
    _ensure_project_md(ws, report)

    if figma == "token":
        _ensure_mcp_server(ws, "figma", FIGMA_TOKEN_SERVER, force, report)
        _set_env_var(ws, FIGMA_ENV, token.strip(), force or bool(token.strip()), report)
        _ensure_lines(ws, ".env.example", (f"{FIGMA_ENV}=",), report)
        if not token.strip() and not read_dotenv(_path(ws, ".env")).get(FIGMA_ENV):
            report.notes.append(f"Isi {FIGMA_ENV} di .env. {PAT_HELP}")
    elif figma == "desktop":
        _ensure_mcp_server(ws, "figma", FIGMA_DESKTOP_SERVER, force, report)
        report.notes.append("Buka aplikasi Figma desktop → Dev Mode → aktifkan "
                            "'Enable desktop MCP server' (butuh seat Dev/Full berbayar).")
    elif figma is not None:
        raise ValueError(f"opsi figma tidak dikenal: {figma!r} (pakai 'token' atau 'desktop')")

    _ensure_lines(ws, ".gitignore", GITIGNORE_LINES, report, header="# AJ-Bot")
    return report


def verify_figma_token(token: str, timeout: float = 15.0) -> tuple[bool, str]:
    """
    Cek token langsung ke API Figma (GET /v1/me). Server MCP sendiri tidak memvalidasi
    token saat start — tanpa cek ini, token salah baru ketahuan di tengah tugas agent.
    """
    import httpx

    if not token:
        return False, f"{FIGMA_ENV} kosong"
    try:
        resp = httpx.get("https://api.figma.com/v1/me",
                         headers={"X-Figma-Token": token}, timeout=timeout)
    except httpx.HTTPError as e:
        return False, f"tidak bisa menghubungi api.figma.com: {e}"
    if resp.status_code == 200:
        try:
            who = resp.json().get("handle") or resp.json().get("email") or "?"
        except ValueError:
            who = "?"
        return True, f"token valid (akun: {who})"
    if resp.status_code in (401, 403):
        return False, f"token ditolak Figma (HTTP {resp.status_code}). {PAT_HELP}"
    return False, f"jawaban tak terduga dari Figma: HTTP {resp.status_code}"
