import os
import re
import sys

if __name__ == "__main__":
    # Sebelum import lain: exec ulang di dalam bwrap supaya script buatan agent
    # (python x.py, ln -s, ...) tidak bisa menulis ke luar workspace. Lihat core/sandbox.py.
    # Dimuat lewat path, bukan `from core.sandbox`: core/__init__.py meng-import semua
    # provider, dan itu sia-sia dua kali (sebelum dan sesudah exec).
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "ajbot_sandbox", os.path.join(os.path.dirname(os.path.abspath(__file__)), "core", "sandbox.py"))
    _sb = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_sb)
    _sb.reexec_in_sandbox(sys.argv[1:])
import json
import argparse
import subprocess
import platform
import shutil
import time
from datetime import datetime

import requests
from dotenv import load_dotenv

try:
    import readline  # noqa: F401  (mengaktifkan history & edit baris di input)

    # Shift+Tab menyiklus mode, seperti Claude Code. Prompt.ask milik rich berujung ke
    # input(), jadi ikatan readline berlaku. Ini SENGAJA best-effort: tidak semua
    # terminal mengirim \e[Z untuk Shift+Tab, dan libedit (bawaan macOS) memakai
    # sintaks lain. Jalan utamanya tetap /mode next dan /m next.
    readline.parse_and_bind(r'"\e[Z": "/mode next\n"')
    # Ctrl+V tanpa prompt_toolkit: readline tidak bisa memanggil Python saat tombol
    # ditekan, jadi yang disisipkan hanya penanda; gambarnya diambil saat Enter
    # (core/line_input.py). Dengan prompt_toolkit ikatan ini tidak dipakai.
    readline.parse_and_bind(r'"\C-v": "[Gambar] "')
    readline.parse_and_bind("tab: complete")
    # Delimiter bawaan readline memuat '@' dan '/', sehingga completer tidak pernah
    # melihat awalan '@src/ap' utuh. Hanya spasi & kutip yang memisahkan kata.
    readline.set_completer_delims(" \t\n\"'")
except Exception:
    readline = None

from core import CodingAgent, OllamaProvider, OpenAIProvider, RouterProvider, build_router
from core.frontend_context import figma_turn_block, frontend_turn_block
from core.rust_context import rust_turn_block
from core.task_category import NON_CODING_CATEGORIES, classify_category, messages_have_images
from core.agent import ToolDenied
from core.config import OLLAMA_BASE_URL
from core.openai_provider import window_for_model
from core.line_input import ImageLineInput
from core.mentions import expand_mentions, make_completer, slash_menu
from core.permissions import (
    DEFAULT_MODE,
    MODES,
    MUTATING_FILE_TOOLS,
    Decision,
    boundary_instruction,
    classify_protected_config,
    Mode,
    ModeSession,
    evaluate,
    next_in_cycle,
)
from core.permissions import resolve as resolve_mode_name
from core import vision
from core.skills import load_skills, render_skills, select_skills
from core.activity_log import TurnRecorder, ensure_log
from tools import get_default_registry
from tools.mcp_tools import MCPManager
from tools import image_tools, delegate_tools
from tools.todo_tools import state as todo_state
from core.plan_doc import state as plan_state
from tools.file_state import tracker as file_tracker
from tools.bug_hunt import state as bug_state

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Prompt
from rich.status import Status
from rich.syntax import Syntax
from rich.table import Table

# Env: dari CWD dulu, lalu dari direktori aplikasi sebagai fallback (API key global).
load_dotenv()
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_app_env = os.path.join(SCRIPT_DIR, ".env")
if os.path.exists(_app_env):
    load_dotenv(_app_env)

# AJBOT_UI_STDERR=1 dipasang oleh ekstensi VS Code (@aj-bot di Copilot Chat): semua UI
# rich (status, baris ⏺ tool, panel hasil) pindah ke stderr, sehingga stdout hanya berisi
# jawaban model — markdown murni yang bisa dirender langsung oleh panel chat.
console = Console(stderr=os.getenv("AJBOT_UI_STDERR") == "1")


def _open_event_channel():
    """
    Kanal event JSONL untuk ekstensi VS Code, di fd yang disebut AJBOT_EVENT_FD.

    Panel rich ditulis untuk mata manusia; ekstensi butuh path, rentang baris, dan diff
    yang utuh untuk menampilkan file mana yang dibaca dan bagian mana yang diedit —
    menebaknya dari kotak-kotak panel terlalu rapuh.
    """
    fd = os.getenv("AJBOT_EVENT_FD")
    if not fd:
        return None
    try:
        return os.fdopen(int(fd), "w", buffering=1, encoding="utf-8")
    except (OSError, ValueError):
        return None


_events = _open_event_channel()


def emit_event(kind: str, **data) -> None:
    if _events is None:
        return
    try:
        _events.write(json.dumps({"type": kind, **data}, ensure_ascii=False, default=str) + "\n")
    except (OSError, ValueError):
        pass


def _event_args(tool_args: dict) -> dict:
    """Argumen tool untuk event, tanpa isi panjang (content/old_string): diff-nya ada di hasil."""
    return {k: v for k, v in tool_args.items() if not (isinstance(v, str) and len(v) > 300)}

# AJBOT_SESSION_DIR dipakai evals/run_evals.py: puluhan run eval tidak boleh menimpa
# .sessions/last.json milik user (yang dibaca `aj-bot -c`).
SESSION_DIR = os.getenv("AJBOT_SESSION_DIR") or os.path.join(SCRIPT_DIR, ".sessions")
IMAGE_DIR = os.path.join(SCRIPT_DIR, ".images")
# Daftar ekspektasi tool baca. Sejak lapisan izin pindah ke core/permissions.py,
# keputusan sebenarnya diambil dari metadata tool sendiri (BaseTool.mutates) — daftar
# ini tinggal menjadi jaring pengaman yang dipakai test_permissions.py untuk menangkap
# drift antara keduanya. Jangan dipakai lagi sebagai sumber keputusan.
READ_ONLY_TOOLS = {
    "list_directory", "glob", "grep", "read_file",
    "google_search", "stackoverflow_search", "github_issue_search", "fetch_url",
    "semantic_search",
    "symbol_search", "todo_write", "view_image",
    "code_context", "analyze_traceback", "code_check", "fix_plan", "recall_bug_lessons",
    # Semuanya hanya MEMBACA: memetakan struktur, menilai desain, mengunci fakta.
    # Sebelumnya tool seperti ini jatuh ke cabang terakhir needs_approval dan diberi
    # label "mengubah file" di mode --safe — keliru, dan membuat user menyetujui
    # sesuatu yang tidak pernah terjadi.
    "get_codebase_outline", "find_symbols", "code_indexer",
    "repo_map", "impact_analysis", "design_review", "db_schema",
    "db_profile", "remember_fact", "delegate_task",
}

# Frasa bahasa manusia yang berarti "ganti mode". Hanya cocok bila SELURUH baris adalah
# frasa itu — kalau dicocokkan sebagai substring, permintaan sah seperti "buatkan plan
# mode untuk aplikasi absensi" akan dibajak menjadi perpindahan mode.
MODE_PHRASES: dict[str, tuple[str, ...]] = {
    "auto": ("auto mode on", "auto mode nyala", "mode auto", "auto on", "nyalakan auto",
             "nyalakan auto mode", "aktifkan auto mode", "aktifkan auto", "tanpa konfirmasi",
             "jangan tanya lagi", "jangan konfirmasi lagi"),
    "plan": ("plan mode on", "plan mode", "mode plan", "nyalakan plan mode",
             "aktifkan plan mode", "rencana dulu", "jangan diubah dulu"),
    "accept-edits": ("auto accept on", "auto accept", "accept edits", "mode auto accept",
                     "nyalakan auto accept", "aktifkan auto accept", "terima edit otomatis"),
    "manual": ("manual mode", "manual mode on", "mode manual", "manual"),
    "normal": ("normal mode", "mode normal", "auto mode off", "matikan auto mode",
               "matikan auto", "plan mode off", "matikan plan mode", "auto accept off",
               "matikan auto accept"),
}

# Jalan pintas slash. '/m' disediakan karena '/mode next' terlalu panjang untuk dipakai
# berulang, dan karena Shift+Tab tidak bisa diandalkan di semua terminal.
MODE_SHORTCUTS: dict[str, str] = {
    "/auto": "auto", "/plan": "plan", "/accept": "accept-edits",
    "/manual": "manual", "/normal": "normal", "/bypass": "bypass", "/yolo": "bypass",
}


def match_mode_phrase(line: str) -> str | None:
    """Mode yang diminta baris ini, atau None. Cocok hanya untuk baris yang UTUH frasa."""
    key = " ".join(line.lower().strip().strip(".!").split())
    for mode_id, frasa in MODE_PHRASES.items():
        if key in frasa:
            return mode_id
    return None


_IMAGE_EXT_RE = "png|jpe?g|gif|bmp|webp"
# Path gambar yang diketik/di-drag ke terminal: bisa dikutip, di-escape spasinya,
# atau berupa URI file:// (drag & drop dari file manager).
_IMAGE_PATH_RE = re.compile(
    rf"""(?:file://)?(?:'(?P<q1>[^']+\.(?:{_IMAGE_EXT_RE}))'"""
    rf"""|"(?P<q2>[^"]+\.(?:{_IMAGE_EXT_RE}))\""""
    # '\\[ ]' — bukan '\\ ' — karena spasi telanjang diabaikan oleh re.VERBOSE.
    rf"""|(?P<raw>(?:[^\s'"]|\\[ ])+\.(?:{_IMAGE_EXT_RE})))""",
    re.IGNORECASE | re.VERBOSE,
)


# --------------------------------------------------------------------- utils

def get_clipboard_image_bytes(timeout_seconds: int = 3) -> bytes:
    """Best-effort pengambilan gambar dari clipboard (wl-paste/xclip/xsel/pngpaste/Pillow)."""
    mimes = ("image/png", "image/jpeg", "image/jpg", "image/webp")

    def try_run(cmd) -> bytes | None:
        try:
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               timeout=timeout_seconds)
            return p.stdout if p.returncode == 0 and p.stdout else None
        except (subprocess.TimeoutExpired, OSError):
            return None

    if shutil.which("wl-paste"):  # Wayland
        for t in mimes:
            data = try_run(["wl-paste", "--type", t])
            if data:
                return data
    if shutil.which("xclip"):
        for t in mimes:
            data = try_run(["xclip", "-selection", "clipboard", "-t", t, "-o"])
            if data:
                return data
    if shutil.which("xsel"):
        for t in mimes:
            data = try_run(["xsel", "-b", "-t", t])
            if data:
                return data

    if platform.system() == "Darwin":
        if shutil.which("pngpaste"):
            data = try_run(["pngpaste", "-"])
            if data:
                return data
    data = try_run([sys.executable, "-c", (
        "from PIL import ImageGrab; import io, sys; im=ImageGrab.grabclipboard(); "
        "buf=io.BytesIO(); im.save(buf, 'PNG'); sys.stdout.buffer.write(buf.getvalue())"
    )])
    if data:
        return data

    raise RuntimeError(
        "Tidak ada gambar di clipboard (atau alat pembacanya belum terpasang). "
        "Salin dulu gambarnya (mis. screenshot ke clipboard), atau pakai '/img <path-gambar>'. "
        "Linux butuh xclip/wl-clipboard: sudo apt install xclip"
    )


def get_clipboard_text(timeout_seconds: int = 2) -> str:
    """Teks clipboard (untuk Ctrl+V saat isinya bukan gambar), atau "" bila tidak ada."""
    for cmd in (["wl-paste", "--no-newline", "--type", "text/plain"],
                ["xclip", "-selection", "clipboard", "-o"],
                ["xsel", "-b", "-o"],
                ["pbpaste"]):
        if not shutil.which(cmd[0]):
            continue
        try:
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               timeout=timeout_seconds)
        except (subprocess.TimeoutExpired, OSError):
            continue
        if p.returncode == 0 and p.stdout:
            return p.stdout.decode("utf-8", errors="replace")
    return ""


def save_pasted_image(data: bytes) -> str:
    """Menyimpan gambar clipboard ke disk agar bisa dirujuk ulang oleh tool view_image."""
    os.makedirs(IMAGE_DIR, exist_ok=True)
    ext = ".png"
    if data[:3] == b"\xff\xd8\xff":
        ext = ".jpg"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = ".webp"
    # Mikrodetik ikut di nama: dua screenshot yang ditempel dalam detik yang sama
    # (Ctrl+V dua kali) dulu saling menimpa.
    path = os.path.join(IMAGE_DIR, f"paste-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}{ext}")
    with open(path, "wb") as f:
        f.write(data)
    return path


def extract_image_paths(text: str, workspace_path: str) -> tuple[list[str], str]:
    """
    Memisahkan path gambar dari teks input user (hasil paste/drag & drop terminal).

    Returns:
        (daftar path absolut yang benar-benar ada, teks tanpa path tersebut).
    """
    found: list[str] = []
    spans: list[tuple[int, int]] = []
    for m in _IMAGE_PATH_RE.finditer(text or ""):
        raw = m.group("q1") or m.group("q2") or m.group("raw") or ""
        candidate = raw.replace("\\ ", " ").strip().rstrip(".,;:)")
        for base in (candidate, os.path.join(workspace_path, candidate)):
            full = os.path.abspath(os.path.expanduser(base))
            if os.path.isfile(full):
                if full not in found:
                    found.append(full)
                spans.append(m.span())
                break

    remaining = text or ""
    for start, end in reversed(spans):
        remaining = remaining[:start] + remaining[end:]
    return found, " ".join(remaining.split())


def render_tool_result(name: str, result: str) -> None:
    """
    Menampilkan hasil tool dengan format yang enak dibaca (diff berwarna, dll).

    Isi hasil tool selalu di-escape: teks dalam kurung siku (mis. '[nomor baris
    dibuang]') akan ditelan oleh parser markup rich kalau tidak diescape.
    """
    text = str(result)

    if text.startswith("Error") or text.startswith("Ditolak"):
        console.print(Panel(escape(text[:1500]), title=f"❌ {name}", border_style="red"))
        return

    if name == "todo_write":
        console.print(Panel(escape(todo_state.render()), title="📋 Task", border_style="cyan"))
        return

    if name in ("edit_file", "write_file") and "\nDiff:\n" in text:
        header, diff = text.split("\nDiff:\n", 1)
        console.print(f"[green]{escape(header.strip())}[/green]")
        console.print(Syntax(diff[:4000], "diff", theme="ansi_dark", word_wrap=False))
        return

    if name == "run_terminal_command":
        first = text.splitlines()[0] if text else ""
        failed = not first.endswith(": 0")
        snippet = text if len(text) <= 3000 else text[:3000] + "\n... (dipotong)"
        console.print(Panel(escape(snippet), title=f"$ {name}",
                            border_style="red" if failed else "green"))
        return

    snippet = text if len(text) <= 1200 else text[:1200] + f"\n... (+{len(text) - 1200} karakter)"
    console.print(Panel(escape(snippet), title=f"✅ {name}", border_style="dim"))


class StreamFilter:
    """
    Menyaring aliran teks model sebelum ditampilkan.

    Model lokal sering menulis pemanggilan tool sebagai blok ```json mentah.
    Blok itu sudah dirender rapi sebagai baris '⏺ nama_tool', jadi versi mentahnya
    disembunyikan. Blok kode biasa (```python dst.) tetap ditampilkan utuh.
    """

    FENCE_INFO = {"json", "tool_call", "tool"}

    def __init__(self, emit):
        self._emit = emit
        self.buf = ""
        self.fence_buf = ""
        self.suppressing = False
        self.printed_any = False

    @staticmethod
    def _is_tool_call(text: str) -> bool:
        low = text.lower()
        return ('"tool"' in low or '"name"' in low) and (
            '"arguments"' in low or '"parameters"' in low or '"relative_path"' in low
        )

    def _out(self, text: str):
        if text:
            self.printed_any = True
            self._emit(text)

    def feed(self, delta: str):
        self.buf += delta
        while True:
            if self.suppressing:
                j = self.buf.find("```")
                if j == -1:
                    # Tahan backtick di ujung: fence penutup bisa tiba sepotong-sepotong.
                    hold = 2 if self.buf.endswith("``") else 1 if self.buf.endswith("`") else 0
                    cut = len(self.buf) - hold
                    self.fence_buf += self.buf[:cut]
                    self.buf = self.buf[cut:]
                    return
                self.fence_buf += self.buf[:j]
                self.buf = self.buf[j + 3:]
                self.suppressing = False
                if not self._is_tool_call(self.fence_buf):
                    self._out(f"```json\n{self.fence_buf}```")
                self.fence_buf = ""
                continue

            i = self.buf.find("```")
            if i == -1:
                # Tahan backtick di ujung buffer: bisa jadi awal fence yang belum utuh.
                hold = 2 if self.buf.endswith("``") else 1 if self.buf.endswith("`") else 0
                cut = len(self.buf) - hold
                self._out(self.buf[:cut])
                self.buf = self.buf[cut:]
                return

            self._out(self.buf[:i])
            self.buf = self.buf[i:]
            nl = self.buf.find("\n")
            if nl == -1:
                return  # tunggu sisa baris info fence
            info = self.buf[3:nl].strip().lower()
            if info in self.FENCE_INFO:
                self.suppressing = True
                self.fence_buf = ""
                self.buf = self.buf[nl + 1:]
            else:
                self._out(self.buf[:nl + 1])
                self.buf = self.buf[nl + 1:]

    def flush(self):
        if self.suppressing:
            if not self._is_tool_call(self.fence_buf):
                self._out(f"```json\n{self.fence_buf}")
            self.fence_buf = ""
            self.suppressing = False
        self._out(self.buf)
        self.buf = ""

    def reset(self):
        self.buf = ""
        self.fence_buf = ""
        self.suppressing = False
        self.printed_any = False


# Raw string: '\[' adalah escape milik markup rich, bukan escape Python.
HELP_TEXT = r"""[bold cyan]AJ-Bot — Coding Agent CLI[/bold cyan]

[bold]Pemakaian[/bold]
  aj-bot                      Mode interaktif
  aj-bot "perbaiki bug X"     Sekali jalan (one-shot)
  aj-bot init [--figma]       Siapkan proyek: .ajbot/, Figma MCP + token di .env
                              (--figma-desktop: lewat aplikasi Figma desktop)

[bold]Opsi[/bold]
  -w, --workspace PATH   Direktori kerja (default: direktori sekarang)
  -p, --provider NAME    auto | ollama | openrouter | groq | nvidia (default: auto)
                         auto = pakai model cloud gratis dulu, turun ke Ollama
                         lokal saat kuotanya habis, naik lagi setelah reset harian
  -m, --model NAME       Nama model (di mode auto: model Ollama-nya saja)
      --quota            Lihat sisa kuota tiap provider lalu keluar
  -t, --temperature N    Temperature (default: 0.1, atau 0.7 untuk gemma/thinking)
      --vision-model M   Model pembaca gambar bila model utama buta gambar
      --thinking         Nyalakan mode berpikir model (default mati; kalau nyala,
                         reasoning panjang bisa membuat jawaban keluar kosong)
      --max-tokens N     Maksimum token output (default 4096 lokal, 16000 cloud)
      --max-iterations N Maksimum langkah agent per giliran (default 50)
      --mode NAME        Mode izin (lihat bagian "Mode izin" di bawah)
      --safe             Alias --mode manual      --yolo   Alias --mode bypass
      --plan             Alias --mode plan
      --no-extras        Nonaktifkan tool tambahan (web search, semantic index)
      --no-mcp           Jangan jalankan server MCP dari .ajbot/mcp.json
  -c, --continue         Lanjutkan sesi terakhir

[bold]Perintah dalam sesi[/bold]
  /help        Bantuan ini            /tools    Daftar tool yang aktif
  /clear       Kosongkan riwayat      /todo     Lihat daftar task
  /cost        Statistik giliran      /vision   Status dukungan gambar
  /models      Model & kecocokan VRAM /quota    Sisa kuota tiap provider
  /mcp         Status MCP proyek; tanpa mcp.json → ditawari membuatnya
               (/mcp add figma | figma-desktop, /mcp reload)
  /init \[figma|figma-desktop]  Siapkan proyek (.ajbot/, Figma MCP) tanpa keluar sesi
  /save        Simpan sesi            /cwd      Lihat workspace
  /skills      Daftar skill           /skill <nama>  Paksa satu skill aktif
  /compact     Ringkas sesi panjang   /context  Pemakaian context window
  /paste       Tempel gambar (Ctrl+V) /img <path>   Kirim file gambar
  /mode        Mode izin & cara ganti /m next   Siklus mode berikutnya
  /            Menu singkat semua perintah (Tab melengkapi nama perintah)
  exit, quit   Keluar

[bold]Sebut file dengan @[/bold]
  [dim]jelaskan @core/agent.py[/dim]  isi file ikut terlampir
  [dim]@src/[/dim]                    daftar isi folder ikut terlampir
  [dim]@"nama berspasi.md"[/dim]      path yang mengandung spasi
  Tab melengkapi path relatif ke workspace; path di luar workspace ditolak.
  Gambar (@shot.png) dikirim sebagai lampiran gambar.
  Berlaku juga untuk one-shot: [dim]aj-bot "review @cli.py"[/dim]

[bold]Mode izin[/bold]
  Mode menentukan kapan AJ-Bot berhenti bertanya. Bisa diganti KAPAN SAJA di tengah
  sesi — dengan slash command, atau dengan kalimat biasa seperti [dim]auto mode on[/dim].

  [cyan]📋 Plan[/cyan]         /plan     Analisa logika + rencana ke file .md. Penulisan kode ditolak.
  [yellow]🔒 Manual[/yellow]       /manual   Konfirmasi untuk SETIAP aksi yang mengubah state.
  [green]⚖ Normal[/green]       /normal   Bawaan: tanya untuk perubahan file & perintah berisiko.
  [blue]✏ Auto Accept[/blue]  /accept   Edit file langsung jalan; shell berisiko tetap ditanya.
  [magenta]⚡ Auto[/magenta]         /auto     Tanpa konfirmasi, kecuali aksi yang tidak bisa dibatalkan.
  [red]☠ Bypass[/red]       /bypass   Tanpa rem di dalam proyek. Setara --yolo lama.

  Kalimat yang dikenali: [dim]auto mode on · plan mode on · auto accept on · manual mode
  · auto mode off[/dim] (harus berdiri sendiri sebagai satu baris utuh).
  [bold]/mode save[/bold] menyimpan mode ke [dim]<workspace>/.ajbot/settings.json[/dim]
  supaya sesi berikutnya langsung memakainya. Mode bypass tidak bisa disimpan.

  [bold]Plan mode[/bold] menganalisa logika kode yang ada (dengan bukti file:baris), lalu
  menulis rencananya sebagai markdown biasa ke [dim]<workspace>/xplan/[/dim] bila ada, atau
  [dim].ajbot/plans/[/dim] — atur sendiri lewat [dim]plan_dir[/dim] di .ajbot/settings.json.
  Tidak ada tampilan rencana khusus: yang Anda dapat adalah file .md yang bisa dibaca,
  di-commit, dan disunting seperti file lain. Setelah disetujui lewat /auto atau /accept,
  rencananya diserahkan sebagai tugas dan riwayat perencanaan diringkas.

  [bold]Rencana terstruktur[/bold]: tiap langkah ditulis sebagai [dim]### [ ] L1. Judul[/dim] dengan
  kolom File, Ubah, Selesai bila, Verifikasi. Path diperiksa ke disk dan rencana yang
  kurang lengkap diperbaiki sekali otomatis. Saat eksekusi, AJ-Bot mengerjakan satu
  langkah demi satu dan mencentang [dim][x][/dim] di dokumennya.
  [bold]/plan run <file.md>[/bold]  lanjutkan rencana (juga dari sesi lain); langkah [x] dilewati
  [bold]/plan status[/bold]         progres rencana yang sedang dieksekusi

  [bold]Log aktivitas[/bold] dibuat otomatis di [dim]<workspace>/.ajbot/activity-log.md[/dim]
  setiap aj-bot dijalankan. Tiap giliran mencatat permintaan, tool, file yang diubah,
  dan kesalahan. Sesi berikutnya membaca ringkasannya supaya kesalahan yang sama tidak
  diulang dan pekerjaan yang sudah selesai tidak dikerjakan ulang. Boleh diedit manual.

  Yang TIDAK PERNAH dilewati mode apa pun (batas kerja agent):
  [dim]• database hanya DIBACA (SELECT), hanya database di .env proyek — query tulis
    ditolak, agent memberi saran syntax-nya saja
  • terminal hanya untuk alat framework proyek (npm, composer, php artisan, cargo,
    flutter, ...), git lokal, dan file di dalam folder proyek — tanpa migrasi/seeder,
    tanpa install global, tanpa git push
  • konfigurasi Claude Code, startup shell (~/.zshrc, ~/.bashrc, ~/.profile,
    ~/.p10k.zsh, semua ~/.bash_*, juga lewat symlink), dan sistem Ubuntu (sudo, apt, /etc)[/dim]
  Yang hanya dilewati bypass: perintah tanpa undo ([dim]rm -rf, mkfs, dd, git push
  --force, git reset --hard, git clean -f, curl|sh, npm publish, shutdown[/dim]).

[bold]Skill (playbook otomatis)[/bold]
  Skill adalah prosedur kerja dalam file markdown yang ikut dikirim ke model hanya
  saat relevan — mis. skill [bold]debugging[/bold] menyala saat Anda menyebut error/bug,
  skill [bold]optimal-code[/bold] saat menyebut refactor/performa/implementasi, dan
  skill [bold]solid-design[/bold] (prinsip S.O.L.I.D + aturan agar perbaikan tidak
  merusak fungsi lain) saat Anda minta membuat fungsi, generate kode, atau fixing.
  Tambahkan skill sendiri: buat file .md di [dim]<workspace>/.ajbot/skills/[/dim] dengan
  front matter [dim]name / description / triggers[/dim].

[bold]Gambar (untuk debugging dari screenshot)[/bold]
  [bold]Ctrl+V[/bold]                     Tempel screenshot dari clipboard ke baris input —
                             muncul [dim]\[Gambar #1][/dim]; bisa beberapa kali, lalu ketik
                             pertanyaan dan Enter. Alt+V bila terminal memakai Ctrl+V.
  /paste \[instruksi]        Ambil gambar dari clipboard lalu analisis
  /img <path> \[instruksi]   Analisis file gambar
  Tulis/drag path gambar di kalimat biasa juga otomatis terdeteksi, mis.
    [dim]kenapa error ini? ~/Pictures/error.png[/dim]
  Agent juga punya tool [bold]view_image[/bold] untuk melihat gambar sendiri.

[bold]Yang bisa dilakukan[/bold]
  • Memetakan struktur proyek yang sudah diperingkat lewat [bold]repo_map[/bold] — dimuat
    otomatis di awal sesi, jadi agent tidak mulai dari buta
  • Menjawab "kalau saya ubah ini, apa saja yang ikut rusak?" lewat [bold]impact_analysis[/bold]
  • Menilai desain S.O.L.I.D dengan ANGKA lewat [bold]design_review[/bold] (panjang fungsi,
    kompleksitas McCabe, kelompok tanggung jawab dalam satu kelas)
  • Mendelegasikan eksplorasi berat ke sub-agent lewat [bold]delegate_task[/bold], supaya
    puluhan ribu token hasil pencarian tidak membebani percakapan Anda
  • Memahami sebuah fungsi utuh sebelum mengubahnya — kontrak, callee, dan siapa
    pemanggilnya — lewat tool [bold]code_context[/bold]
  • Membedah traceback dalam satu langkah dengan [bold]analyze_traceback[/bold], lalu
    memverifikasi hasil editnya dengan [bold]code_check[/bold] / [bold]run_tests[/bold]
  • Memetakan skema & relasi database ([bold]db_schema[/bold]) dan memprofilkan isi data
    ([bold]db_profile[/bold]: NULL, kardinalitas, sebaran nilai)
  • Membuat fitur baru, refactor, dan menulis test
  • Membaca screenshot error/mockup UI dan menindaklanjutinya di kode
  • Menjelaskan bagian kode mana pun dengan rujukan file:baris

[bold]Yang menjaga agent tetap jujur[/bold]
  • Anggaran context dihitung dari window model yang sedang melayani — prompt tidak
    pernah lagi melewatinya diam-diam (cek dengan [bold]/context[/bold])
  • Klaim "sudah selesai" setelah mengubah file ditolak bila belum ada verifikasi
    yang lulus
  • Fakta penting dikunci lewat [bold]remember_fact[/bold] (wajib bersumber file:baris)
    dan tetap ada meski hasil tool aslinya dipangkas
  • Database hanya dibaca: INSERT/UPDATE/DELETE/DDL ditolak di mode APA PUN —
    termasuk auto dan bypass; agent menuliskan query-nya sebagai saran
"""


# ------------------------------------------------------------------ sessions

def session_path() -> str:
    os.makedirs(SESSION_DIR, exist_ok=True)
    return os.path.join(SESSION_DIR, "last.json")


def save_session(messages: list[dict], workspace: str, model: str) -> None:
    try:
        with open(session_path(), "w", encoding="utf-8") as f:
            json.dump(
                {"saved_at": datetime.now().isoformat(), "workspace": workspace,
                 "model": model, "messages": messages},
                f, ensure_ascii=False,
            )
    except Exception:
        pass


def load_session() -> list[dict]:
    try:
        with open(session_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("messages", [])
    except Exception:
        return []


def _permintaan_user(messages: list[dict], batas: int = 400) -> list[str]:
    """Permintaan asli user dari riwayat — instruksi mode & blok skill tidak ikut."""
    from core.context import is_real_user_message

    hasil = []
    for msg in messages:
        if not is_real_user_message(msg):
            continue
        isi = msg.get("content", "")
        if isinstance(isi, list):
            isi = " ".join(str(p.get("text", "")) for p in isi if isinstance(p, dict))
        teks = " ".join(str(isi).split())
        if teks:
            hasil.append(teks[:batas])
    return hasil


def _balasan_assistant_terakhir(messages: list[dict]) -> str:
    for msg in reversed(messages):
        if msg.get("role") == "assistant" and str(msg.get("content", "")).strip():
            return str(msg["content"]).strip()
    return ""


def _rencana_terakhir(messages: list[dict]) -> str:
    """
    Balasan assistant terakhir yang BERBENTUK rencana.

    Di plan mode user juga bertanya biasa ("kenapa pilih opsi A?"). Sebelum revisi #9
    jawaban pertanyaan itu menimpa dokumen rencana dan ikut diserahkan sebagai tugas.
    Bila tidak ada balasan yang berbentuk rencana sama sekali, balasan terakhir dipakai
    apa adanya (perilaku lama, rencana teks bebas).
    """
    from core.plan_doc import looks_like_plan

    for msg in reversed(messages):
        if msg.get("role") == "assistant":
            teks = str(msg.get("content", "")).strip()
            if teks and looks_like_plan(teks):
                return teks
    return _balasan_assistant_terakhir(messages)


# Awalan teks yang ditulis provider/router sebagai "jawaban" saat request gagal total.
_AWALAN_ERROR_PROVIDER = (
    "Error API:",
    "Error: tidak ada provider yang bisa dipakai",
    "Error: semua provider gagal",
)


def gagal_karena_provider(pesan_baru: list[dict]) -> bool:
    """True bila jawaban terakhir giliran ini adalah error provider, bukan jawaban model."""
    return _balasan_assistant_terakhir(pesan_baru).startswith(_AWALAN_ERROR_PROVIDER)


def slugify(text: str, limit: int = 48) -> str:
    """Nama file yang aman dari sepotong kalimat. Kosong -> 'rencana'."""
    bersih = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return (bersih[:limit].rstrip("-") or "rencana")


def plan_dir(workspace_path: str) -> str:
    """
    Direktori tempat dokumen rencana ditulis.

    Urutan: `plan_dir` di .ajbot/settings.json, lalu direktori `xplan/` bila proyek ini
    sudah memakainya (repo AJ-Bot sendiri begitu), lalu .ajbot/plans/ sebagai bawaan.
    Yang dicari bukan tempat "paling benar", tapi tempat yang sudah dipakai user —
    dokumen rencana tidak ada gunanya kalau tercecer di direktori yang tak pernah dibuka.
    """
    dari_settings = load_settings(workspace_path).get("plan_dir")
    if dari_settings:
        return os.path.join(workspace_path, str(dari_settings))
    if os.path.isdir(os.path.join(workspace_path, "xplan")):
        return os.path.join(workspace_path, "xplan")
    return os.path.join(workspace_path, ".ajbot", "plans")


def render_plan_document(permintaan: list[str], rencana: str, *,
                         model: str, tanggal: str) -> str:
    """Isi dokumen rencana. Sengaja markdown biasa — bukan format khusus AJ-Bot."""
    judul = permintaan[0] if permintaan else "Rencana"
    bagian = [
        f"# Rencana: {judul}",
        "",
        f"**Dibuat:** {tanggal}  ",
        f"**Model:** {model}  ",
        "**Mode:** plan (tidak ada file yang diubah saat rencana ini disusun)",
        "",
    ]
    if len(permintaan) > 1:
        bagian += ["## Permintaan", ""]
        bagian += [f"{i}. {r}" for i, r in enumerate(permintaan, 1)]
        bagian.append("")
    bagian += ["---", "", rencana.strip(), ""]
    return "\n".join(bagian)


def build_plan_handoff(messages: list[dict], label: str,
                       dokumen: str = "", plan=None) -> str | None:
    """
    Menyusun satu pesan serah-terima "rencana disetujui", atau None bila belum ada
    rencana untuk diserahkan.

    KENAPA riwayat plan mode DIBUANG, bukan cuma dibantah — ini terukur, bukan selera:
    satu blok pembatalan di ujung prompt KALAH melawan riwayat plan mode. Diuji hidup
    pada qwen2.5-coder:14b — setelah /auto, model mengulang teks rencananya berkali-kali
    dan tidak pernah menulis file; sesi bersih dengan model, hardware, dan permintaan
    yang sama persis langsung menulis file dengan benar. Yang mengikat model bukan
    kurangnya instruksi baru, melainkan banyaknya teks lama yang berkata "keluarkan
    rencana": PLAN_BLOCK, pengingatnya, pesan penolakan tool, dan rencana yang ditulis
    model sendiri.

    Yang dipertahankan: permintaan asli user dan teks rencana terakhir — dua hal yang
    tidak bisa ditemukan ulang tanpa biaya. Sisanya dibuang.

    `plan` (core.plan_doc.Plan) diisi bila dokumennya berformat langkah `L1..Ln`: yang
    diserahkan lalu ringkasan terstruktur dari DOKUMEN di disk — termasuk suntingan user
    sebelum menyetujui — bukan teks mentah yang dipotong 6000 karakter.
    """
    if plan is not None and getattr(plan, "steps", None):
        return _handoff_terstruktur(_permintaan_user(messages), label, dokumen, plan)

    permintaan = _permintaan_user(messages)
    rencana = _rencana_terakhir(messages)
    if not rencana:
        return None

    bagian = [f"=== RENCANA DISETUJUI — MODE SEKARANG: {label} ==="]
    if permintaan:
        bagian.append("")
        bagian.append("Permintaan asli saya:")
        bagian.extend(f"  {i}. {r}" for i, r in enumerate(permintaan[:5], 1))
    bagian += [
        "",
        "Rencana yang SUDAH SAYA SETUJUI (Anda yang menyusunnya):",
        "",
        rencana[:6000],
        "",
        "Sekarang LAKSANAKAN rencana itu. Mode perencanaan sudah berakhir dan tool "
        "penulisan sudah aktif kembali.",
        "  1. Baca ulang tiap file sebelum mengubahnya (read_file), lalu ubah dengan "
        "edit_file atau write_file.",
        "  2. Verifikasi hasilnya dengan code_check atau run_tests.",
        "  3. Laporkan singkat apa yang berubah, sebagai file:baris.",
        "",
        "JANGAN menawarkan, menulis ulang, atau meringkas rencananya lagi — rencananya "
        "sudah disetujui. Langkah berikutnya adalah mengubah file, bukan menulis teks.",
    ]
    if dokumen:
        bagian += [
            "",
            f"Rencana ini juga tersimpan di {dokumen} — jangan menulis ulang isinya ke "
            f"file lain, dan jangan menyunting dokumen itu kecuali saya meminta.",
        ]
    return "\n".join(bagian)


def _handoff_terstruktur(permintaan: list[str], label: str, dokumen: str, plan) -> str:
    from core.plan_doc import render_brief

    selesai, total = plan.progress()
    bagian = [f"=== RENCANA DISETUJUI — MODE SEKARANG: {label} ==="]
    if permintaan:
        bagian += ["", "Permintaan asli saya:"]
        bagian += [f"  {i}. {r}" for i, r in enumerate(permintaan[:5], 1)]
    bagian += ["", f"Rencana yang SUDAH SAYA SETUJUI ({total} langkah"
               + (f", {selesai} sudah selesai sebelumnya" if selesai else "") + "):", "",
               render_brief(plan), ""]
    aktif = plan.next_step()
    bagian += [
        "Sekarang LAKSANAKAN rencana itu, satu langkah demi satu langkah"
        + (f", mulai dari {aktif.id}" if aktif else "") + ":",
        "  1. todo_write: tandai langkah itu in_progress. Pakai awalan ID-nya persis "
        "('L1. ...') — statusnya disalin otomatis ke dokumen rencana.",
        "  2. Baca file di kolom File, lalu ubah HANYA sesuai kolom Ubah.",
        "  3. Jalankan perintah di kolom Verifikasi. Tandai completed hanya bila kondisi "
        "'Selesai bila' terbukti; kalau gagal, perbaiki dulu — jangan lompat ke langkah lain.",
        "  4. Setelah langkah terakhir, cek Kriteria selesai, lalu laporkan singkat per "
        "langkah sebagai file:baris.",
        "",
        "Keputusan di rencana sudah disetujui. Kalau di tengah jalan ternyata ada langkah "
        "yang salah atau mustahil, BERHENTI dan jelaskan ke saya — jangan mengganti "
        "rencananya diam-diam. JANGAN menawarkan, menulis ulang, atau meringkas rencananya "
        "lagi; langkah berikutnya adalah mengubah file, bukan menulis teks.",
    ]
    if dokumen:
        bagian += [
            "",
            f"Dokumen lengkapnya ada di {dokumen} — jangan menulis ulang isinya ke file "
            f"lain, dan jangan menyunting dokumen itu kecuali saya meminta.",
        ]
    return "\n".join(bagian)


def compact_history(messages: list[dict]) -> str:
    """
    Meringkas sesi berjalan jadi satu pesan pembuka.

    Katup pelepas manual untuk sesi yang sangat panjang. Yang dipertahankan adalah
    hal yang tidak bisa ditemukan ulang tanpa biaya: permintaan-permintaan user,
    file yang benar-benar diubah, dan fakta yang sudah dikunci. Isi hasil tool
    dibuang seluruhnya — itu bisa dibaca ulang kapan saja, dan justru itulah yang
    memakan hampir seluruh window.
    """
    from core.context import is_real_user_message

    requests, edited, commands = [], [], []
    for msg in messages:
        if is_real_user_message(msg):
            content = msg.get("content", "")
            if isinstance(content, list):
                content = " ".join(
                    str(p.get("text", "")) for p in content if isinstance(p, dict)
                )
            text = " ".join(str(content).split())
            if text:
                requests.append(text[:200])
        elif msg.get("role") == "assistant":
            for tc in msg.get("tool_calls") or []:
                argumen = tc.get("arguments") or {}
                if not isinstance(argumen, dict):
                    continue
                if tc.get("name") in ("edit_file", "write_file"):
                    path = argumen.get("relative_path")
                    if path and path not in edited:
                        edited.append(str(path))
                elif tc.get("name") in ("run_terminal_command", "run_tests"):
                    cmd = argumen.get("command") or argumen.get("scope")
                    if cmd and cmd not in commands:
                        commands.append(str(cmd)[:80])

    parts = ["[RINGKASAN SESI SEBELUMNYA — dibuat lewat /compact]", ""]
    if requests:
        parts.append("Yang saya minta sejauh ini:")
        parts.extend(f"  {i}. {r}" for i, r in enumerate(requests[-8:], 1))
        parts.append("")
    if edited:
        parts.append(f"File yang sudah Anda ubah ({len(edited)}): " + ", ".join(edited[-15:]))
    if commands:
        parts.append("Perintah/test yang sudah dijalankan: " + "; ".join(commands[-6:]))
    if todo_state.items:
        parts.append("")
        parts.append("Daftar tugas terakhir:")
        parts.append(todo_state.render())
    facts = todo_state.render_facts()
    if facts:
        parts.append("")
        parts.append("Fakta terkunci (sudah dibuktikan, jangan ditebak ulang):")
        parts.append(facts)
    parts.append("")
    parts.append(
        "Isi hasil tool dari sesi sebelumnya sudah dibuang untuk mengosongkan context. "
        "Kalau butuh detail sebuah file, baca ulang dengan read_file — jangan mengandalkan ingatan."
    )
    return "\n".join(parts)


# ------------------------------------------------------------------ mode izin

def settings_path(workspace_path: str) -> str:
    return os.path.join(workspace_path, ".ajbot", "settings.json")


def load_settings(workspace_path: str) -> dict:
    try:
        with open(settings_path(workspace_path), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_mode_setting(workspace_path: str, mode: Mode) -> bool:
    """
    Menyimpan mode ke <workspace>/.ajbot/settings.json.

    `bypass` sengaja TIDAK boleh disimpan: mode tanpa rem tidak boleh menjadi keadaan
    yang Anda lupa sedang aktif — ia harus diminta ulang tiap sesi.
    """
    if mode.id == "bypass":
        console.print("[red]Mode 'bypass' tidak boleh disimpan.[/red] "
                      "[dim]Minta ulang tiap sesi dengan --yolo atau /bypass.[/dim]")
        return False
    data = load_settings(workspace_path)
    data["mode"] = mode.id
    try:
        os.makedirs(os.path.dirname(settings_path(workspace_path)), exist_ok=True)
        with open(settings_path(workspace_path), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as e:
        console.print(f"[red]Gagal menyimpan: {e}[/red]")
        return False
    console.print(f"[dim]Mode {mode.label} disimpan ke {settings_path(workspace_path)}[/dim]")
    return True


def resolve_startup_mode(args, workspace_path: str) -> Mode:
    """
    Mode saat sesi dimulai.

    Presedensi (yang paling menang di atas): flag CLI, env AJBOT_MODE,
    <workspace>/.ajbot/settings.json, lalu DEFAULT_MODE.

    Flag yang bertentangan dilaporkan, bukan dimenangkan diam-diam — perilaku lama
    membuat `--safe --yolo` berjalan sebagai yolo tanpa sepatah kata pun.
    """
    dari_flag = [m for flag, m in (("safe", "manual"), ("yolo", "bypass"), ("plan", "plan"))
                 if getattr(args, flag, False)]
    if args.mode:
        dari_flag.append(args.mode)
    unik = sorted(set(dari_flag))
    if len(unik) > 1:
        console.print(f"[red]Mode bertentangan: {', '.join(unik)}. Pilih satu.[/red]")
        sys.exit(2)
    if unik:
        return MODES[unik[0]]

    for sumber, nilai in (("AJBOT_MODE", os.getenv("AJBOT_MODE")),
                          ("settings.json", load_settings(workspace_path).get("mode"))):
        if not nilai:
            continue
        mode = resolve_mode_name(str(nilai))
        if mode:
            return mode
        console.print(f"[yellow]Mode '{nilai}' dari {sumber} tidak dikenal — diabaikan.[/yellow]")

    return MODES[DEFAULT_MODE]


def show_modes(active: Mode) -> None:
    table = Table(title="Mode izin", show_lines=False)
    table.add_column("", style="green", width=2)
    table.add_column("Mode", style="cyan")
    table.add_column("Perintah")
    table.add_column("Artinya")
    for mode in MODES.values():
        table.add_row("→" if mode.id == active.id else "", mode.label,
                      f"/mode {mode.id}", mode.hint)
    console.print(table)
    console.print(
        "[dim]/mode next (atau /m next) untuk siklus normal → auto accept → auto → plan.\n"
        "Frasa biasa juga dikenali: 'auto mode on', 'plan mode on', 'auto accept on', "
        "'manual mode'.\n/mode save menyimpan mode ini ke .ajbot/settings.json.[/dim]"
    )


# ---------------------------------------------------------------------- init

def _ask_figma_option(default: str = "token") -> str | None:
    """Pertanyaan interaktif opsi Figma. None = tanpa Figma."""
    console.print(
        "[bold]Pakai desain Figma sebagai acuan UI?[/bold]\n"
        "  [cyan]t[/cyan]  ya, lewat token (Framelink — bisa dipakai di plan Figma apa pun)\n"
        "  [cyan]d[/cyan]  ya, lewat aplikasi Figma desktop (Dev Mode, seat berbayar, tanpa token)\n"
        "  [cyan]n[/cyan]  tidak"
    )
    pilihan = Prompt.ask("Pilihan", choices=["t", "d", "n"],
                         default={"token": "t", "desktop": "d"}.get(default, "n"))
    return {"t": "token", "d": "desktop"}.get(pilihan)


def run_init(workspace: str, figma: str | None, force: bool = False,
             interactive: bool = True, check: bool = True) -> int:
    """
    Menjalankan init proyek + cek koneksi. Return kode keluar (0 = siap dipakai).

    Token diketik dengan input tersembunyi dan ditulis ke .env oleh kode ini — tidak
    pernah melewati model (revisi #5 F0/F2).
    """
    import getpass

    from core.mcp_client import read_dotenv
    from core.project_init import FIGMA_ENV, PAT_HELP, init_project, verify_figma_token

    token = ""
    env_now = read_dotenv(os.path.join(workspace, ".env")).get(FIGMA_ENV, "")
    if figma == "token" and interactive and (force or not env_now):
        console.print(f"[dim]{PAT_HELP}[/dim]")
        try:
            token = getpass.getpass("Token Figma (tidak ditampilkan; kosongkan untuk isi nanti): ")
        except (EOFError, KeyboardInterrupt):
            token = ""

    try:
        report = init_project(workspace, figma=figma, token=token, force=force)
    except (OSError, ValueError) as e:
        console.print(f"[red]Init gagal: {escape(str(e))}[/red]")
        return 1
    console.print(f"[bold green]✓ Proyek disiapkan:[/bold green] {escape(workspace)}")
    for line in report.lines():
        style = "yellow" if line.startswith("!") else "dim"
        console.print(f"  [{style}]{escape(line)}[/{style}]")

    if not figma or not check:
        return 0

    ok = True
    if figma == "token":
        token_now = read_dotenv(os.path.join(workspace, ".env")).get(FIGMA_ENV, "")
        if token_now:
            with console.status("[dim]memeriksa token ke api.figma.com...[/dim]"):
                valid, msg = verify_figma_token(token_now)
            console.print(f"  {'[green]✓' if valid else '[red]✗'} Figma: {escape(msg)}"
                          f"{'[/green]' if valid else '[/red]'}")
            ok = ok and valid
        else:
            ok = False

    manager = MCPManager(workspace)
    with console.status("[dim]🔌 mencoba menyalakan server MCP (pertama kali bisa ~1 menit "
                        "karena bunx mengunduh paket)...[/dim]"):
        manager.start()
    console.print(escape(manager.report()))
    ok = ok and bool(manager.tools)
    manager.close()
    if ok:
        console.print("[bold green]Siap.[/bold green] Jalankan [cyan]aj-bot[/cyan] di folder ini, "
                      "lalu tempel link figma.com/design/... beserta permintaan UI-nya.")
    else:
        console.print("[yellow]Belum siap sepenuhnya — lihat catatan di atas, lalu jalankan "
                      "[cyan]aj-bot init --figma[/cyan] lagi (aman diulang).[/yellow]")
    return 0 if ok else 2


def init_command(argv: list[str]) -> int:
    """`aj-bot init [--figma | --figma-desktop | --no-figma] [-w PATH] [--force] [--no-check]`."""
    parser = argparse.ArgumentParser(prog="aj-bot init",
                                     description="Siapkan proyek untuk AJ-Bot (.ajbot/, Figma MCP)")
    parser.add_argument("-w", "--workspace", default=".")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--figma", dest="figma", action="store_const", const="token",
                       help="Figma lewat Personal Access Token (Framelink MCP)")
    group.add_argument("--figma-desktop", dest="figma", action="store_const", const="desktop",
                       help="Figma lewat MCP server aplikasi desktop (Dev Mode)")
    group.add_argument("--no-figma", dest="figma", action="store_const", const="none")
    parser.add_argument("--force", action="store_true",
                        help="timpa konfigurasi server 'figma' dan token yang sudah ada")
    parser.add_argument("--no-check", action="store_true",
                        help="lewati cek token & koneksi MCP")
    args = parser.parse_args(argv)
    workspace = os.path.abspath(os.path.expanduser(args.workspace))
    if not os.path.isdir(workspace):
        console.print(f"[red]Error: workspace '{workspace}' tidak ada.[/red]")
        return 1
    interactive = sys.stdin.isatty()
    figma = args.figma
    if figma is None:
        figma = _ask_figma_option() if interactive else None
    elif figma == "none":
        figma = None
    return run_init(workspace, figma, force=args.force, interactive=interactive,
                    check=not args.no_check)


# ---------------------------------------------------------------------- args

def parse_args():
    parser = argparse.ArgumentParser(description="AJ-Bot Coding Agent CLI", add_help=False)
    parser.add_argument("prompt", nargs="*", default=None,
                        help="Prompt sekali jalan. Kosongkan untuk mode interaktif.")
    parser.add_argument("-w", "--workspace", default=".")
    parser.add_argument("-p", "--provider",
                        choices=["auto", "ollama", "openrouter", "groq", "nvidia"], default="auto")
    parser.add_argument("-m", "--model", default=None)
    parser.add_argument("-t", "--temperature", type=float, default=None)
    parser.add_argument("--vision-model", default=None,
                        help="Model untuk menganalisis gambar bila model utama tidak bisa melihat.")
    parser.add_argument("--thinking", action="store_true",
                        help="Nyalakan & tampilkan mode berpikir model (default: dimatikan, "
                             "karena reasoning panjang membuat jawaban/tool call keluar kosong).")
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--max-iterations", type=int, default=50)
    parser.add_argument("--mode", choices=list(MODES), default=None,
                        help="Mode izin: " + " | ".join(MODES))
    # Tiga alias di bawah dipertahankan, bukan di-deprecate: sudah dipakai di skrip
    # dan kebiasaan. Perilakunya identik dengan mode padanannya.
    parser.add_argument("--safe", action="store_true", help="Alias --mode manual")
    parser.add_argument("--yolo", action="store_true", help="Alias --mode bypass")
    parser.add_argument("--plan", action="store_true", help="Alias --mode plan")
    parser.add_argument("--no-extras", action="store_true")
    parser.add_argument("--no-mcp", action="store_true",
                        help="jangan jalankan server MCP dari .ajbot/mcp.json")
    parser.add_argument("-c", "--continue", dest="resume", action="store_true")
    parser.add_argument("--quota", action="store_true",
                        help="Tampilkan sisa kuota tiap provider lalu keluar")
    parser.add_argument("-r", "--role", choices=["planner", "researcher", "coder"], default="coder",
                        help="Peran Sub-Agent (planner: analisis/rencana, researcher: pencarian, coder: penulisan kode)")
    parser.add_argument("-l", "--lang", choices=["id", "en", "auto"], default="auto")
    parser.add_argument("-h", "--help", action="store_true")
    return parser.parse_args()


def default_temperature(model: str) -> float:
    """
    Temperature default per keluarga model.

    Model coding instruct paling akurat di suhu sangat rendah, tetapi model
    gemma/thinking justru terjebak mengulang kalimat & pemanggilan tool yang sama
    saat suhunya mendekati 0 — jadi keluarga itu diberi suhu rekomendasi vendornya.
    """
    # Nama vendor dibuang lebih dulu: model cloud datang ber-namespace ('z-ai/glm-5.2',
    # 'google/gemma-4-31b-it:free'), sehingga pencocokan awalan pada nama utuh tidak
    # pernah kena dan seluruh keluarga ini diam-diam berjalan di suhu 0,1 — persis suhu
    # yang membuat mereka mengulang tool call yang sama sampai giliran dihentikan.
    low = (model or "").lower().rsplit("/", 1)[-1]
    if low.startswith(("gemma", "qwen3", "deepseek-r1", "minimax", "step-")):
        return 0.7
    # GLM-N adalah model coding/reasoning yang stabil pada suhu rendah. Suhu 0.7
    # membuat alat, diff, dan penalaran teknis lebih mudah berulang tanpa sebab.
    return 0.1


def gpu_placement(model_name: str) -> str | None:
    """
    Seberapa besar bagian model yang benar-benar jalan di GPU, menurut Ollama.

    Ini pembeda terbesar antara agent yang terasa responsif dan yang terasa
    menggantung: model yang tidak muat VRAM menghitung prefill di CPU, dan prefill
    itulah yang memakan waktu (terukur 9,2k token = 21 detik pada qwen2.5-coder:7b yang
    73% jalan di CPU, versus 5,3 detik pada model yang penuh di GPU).
    Mengembalikan None bila modelnya belum dimuat atau Ollama tidak bisa dihubungi.
    """
    try:
        resp = requests.get(f"{OLLAMA_BASE_URL}/api/ps", timeout=3)
        resp.raise_for_status()
        for m in resp.json().get("models", []):
            if m.get("name") != model_name and m.get("model") != model_name:
                continue
            total = m.get("size") or 0
            vram = m.get("size_vram") or 0
            if not total:
                return None
            pct = round(vram / total * 100)
            gib = total / 1024 ** 3
            return f"{pct}% GPU / {100 - pct}% CPU ({gib:.1f} GB, konteks {m.get('context_length', '?')})"
    except Exception:
        return None
    return None


def build_provider(provider_name: str, model_name: str | None, think: bool = False,
                   on_event=None):
    if provider_name == "auto":
        # Rantai berjenjang: model cloud gratis dulu, Ollama sebagai jaring pengaman
        # yang tidak bisa kehabisan kuota. Nama model dipegang tiap kandidat sendiri,
        # jadi yang dikembalikan ke agent hanya penanda.
        router = build_router(OLLAMA_BASE_URL, think=think,
                              ollama_model=model_name, on_event=on_event)
        return router, "auto"
    if provider_name == "ollama":
        # Sama dengan tingkat `ollama` di rantai: -m, lalu AJBOT_OLLAMA_MODEL, lalu default.
        from core.model_router import DEFAULT_OLLAMA_MODEL
        return (OllamaProvider(OLLAMA_BASE_URL, think=think),
                (model_name or os.getenv("AJBOT_OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL).strip())
    if provider_name == "openrouter":
        api_key = os.getenv("OPENROUTER_API_KEY")
        if not api_key:
            console.print("[red]Error: OPENROUTER_API_KEY belum diset.[/red]")
            sys.exit(1)
        model = model_name or "qwen/qwen-2.5-coder-32b-instruct"
        provider = OpenAIProvider(base_url="https://openrouter.ai/api/v1",
                                  api_key=api_key, provider_name="OpenRouter",
                                  context_window=window_for_model(model))
        return provider, model
    if provider_name == "groq":
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            console.print("[red]Error: GROQ_API_KEY belum diset.[/red]")
            sys.exit(1)
        model = model_name or "openai/gpt-oss-120b"
        provider = OpenAIProvider(base_url="https://api.groq.com/openai/v1",
                                  api_key=api_key, provider_name="Groq",
                                  context_window=window_for_model(model))
        return provider, model
    api_key = os.getenv("NVIDIA_API_KEY")
    if not api_key:
        console.print("[red]Error: NVIDIA_API_KEY belum diset.[/red]")
        sys.exit(1)
    # context_window wajib diisi seperti di router: tanpa itu jatuh ke default 32k,
    # dan setelah dipotong keluaran 16k + skema tool, anggaran riwayat lebih kecil dari
    # system prompt — setiap hasil tool langsung dibuang dan agent membaca ulang tanpa akhir.
    # nemotron-3-super EOL 3 Okt 2026 (410). Ultra adalah model yang dipakai semua eval.
    model = model_name or "nvidia/nemotron-3-ultra-550b-a55b"
    provider = OpenAIProvider(base_url="https://integrate.api.nvidia.com/v1",
                              api_key=api_key, provider_name="NVIDIA NIM",
                              context_window=window_for_model(model))
    return provider, model


def show_quota(router) -> None:
    """Sisa kuota tiap tingkat dalam rantai fallback."""
    if router is None:
        console.print("[dim]Kuota hanya berlaku di mode auto (-p auto).[/dim]")
        return
    table = Table(title="Rantai provider", show_lines=False)
    table.add_column("", style="green", width=2)
    table.add_column("Provider", style="cyan")
    table.add_column("Model")
    table.add_column("Pakai hari ini", justify="right")
    table.add_column("Status")
    for row in router.status_rows():
        used = "tak terbatas" if row["limit"] is None else f"{row['used']}/{row['limit']}"
        table.add_row(
            "→" if row["active"] else "",
            row["label"],
            row["model"],
            used,
            f"[green]{row['state']}[/green]" if row["ready"] else f"[yellow]{row['state']}[/yellow]",
        )
    console.print(table)
    console.print(
        "[dim]Angka pemakaian hanya sabuk pengaman lokal; yang menentukan sebenarnya "
        "adalah balasan 429 dari provider.\n"
        "Kuota harian (Gemini, OpenRouter, GitHub) terisi lagi tengah malam di zona "
        "waktu masing-masing. Kredit NVIDIA NIM tidak pulih sendiri — karena itu "
        "tingkat NIM ditaruh di bawah tingkat harian.[/dim]"
    )


# ---------------------------------------------------------------------- main

def main():
    # `aj-bot init ...` punya opsinya sendiri (--figma, --force) yang tidak dikenal
    # parser utama, jadi dicegat sebelum parse_args — kalau tidak, "init" terbaca
    # sebagai prompt one-shot.
    if sys.argv[1:2] == ["init"]:
        sys.exit(init_command(sys.argv[2:]))
    args = parse_args()
    if args.help:
        console.print(HELP_TEXT)
        sys.exit(0)

    workspace_path = os.path.abspath(os.path.expanduser(args.workspace))
    if not os.path.isdir(workspace_path):
        console.print(f"[red]Error: workspace '{workspace_path}' tidak ada.[/red]")
        sys.exit(1)

    llm_provider, model_name = build_provider(args.provider, args.model, think=args.thinking)
    router = llm_provider if isinstance(llm_provider, RouterProvider) else None

    # Tanpa --max-tokens: 4096 untuk Ollama (output memakan num_ctx yang sama dengan
    # riwayat), dan batas yang lebih longgar untuk cloud, tempat token berpikir model
    # reasoning ikut dihitung sebagai output. Angka dari user selalu dipakai apa adanya.
    if args.max_tokens is None:
        cloud_tokens = int(os.getenv("AJBOT_CLOUD_MAX_TOKENS", "16000"))
        if router:
            router.cloud_min_output = cloud_tokens
        args.max_tokens = 4096 if args.provider in ("auto", "ollama") else cloud_tokens

    if args.quota:
        show_quota(router)
        sys.exit(0)

    def active_model() -> str:
        """Model yang benar-benar melayani sekarang (di mode auto bisa berpindah)."""
        return router.active.model if router else model_name

    def active_is_local() -> bool:
        return router.active.local if router else args.provider == "ollama"

    def current_temperature() -> float:
        # Dihitung per giliran, bukan sekali di awal: di mode auto model aktif bisa
        # berpindah dari qwen-coder (suhu 0.1) ke gemma/glm yang justru terjebak
        # mengulang kalimat pada suhu mendekati nol.
        if args.temperature is not None:
            return args.temperature
        return default_temperature(active_model())

    temperature = current_temperature()
    tool_registry = get_default_registry(include_extras=not args.no_extras)

    # --- MCP (revisi #5 F1): server dari .ajbot/mcp.json milik PROYEK ---
    # Proyek tanpa file itu tidak menjalankan apa pun. Kredensial dirujuk sebagai
    # ${VAR} dan di-resolve dari .env proyek oleh core/mcp_client.py — tidak pernah
    # masuk konteks model.
    mcp_manager = MCPManager(workspace_path)
    if not args.no_mcp and os.path.exists(os.path.join(workspace_path, ".ajbot", "mcp.json")):
        with console.status("[dim]🔌 menyalakan server MCP...[/dim]"):
            for mcp_tool in mcp_manager.start():
                tool_registry.register(mcp_tool)

    def muat_ulang_mcp() -> None:
        """Hentikan server MCP lama, baca ulang .ajbot/mcp.json, daftarkan tool barunya."""
        nonlocal mcp_manager
        for lama in mcp_manager.tools:
            tool_registry.unregister(lama.name)
        mcp_manager.close()
        mcp_manager = MCPManager(workspace_path)
        if os.path.exists(os.path.join(workspace_path, ".ajbot", "mcp.json")):
            with console.status("[dim]🔌 memuat ulang server MCP...[/dim]"):
                for mcp_tool in mcp_manager.start():
                    tool_registry.register(mcp_tool)
        console.print(escape(mcp_manager.report()))

    def siapkan_mcp(figma: str | None) -> None:
        """Init proyek (mcp.json + token di .env) lalu langsung muat servernya di sesi ini."""
        if figma is None:
            console.print("[dim]Dibatalkan — tidak ada yang diubah.[/dim]")
            return
        run_init(workspace_path, figma, interactive=True, check=False)
        muat_ulang_mcp()
    agent = CodingAgent(provider=llm_provider, tool_registry=tool_registry, subagent_role=args.role)

    # --- log aktivitas: dibuat saat inisialisasi, ditambah satu entri tiap giliran ---
    # Dibuat SEBELUM giliran pertama karena system prompt membacanya untuk mengingatkan
    # model akan kesalahan dari sesi sebelumnya (core/activity_log.py).
    activity_file = ensure_log(workspace_path)
    if not activity_file:
        console.print("[yellow]⚠ Log aktivitas tidak bisa dibuat di .ajbot/ — "
                      "giliran sesi ini tidak akan tercatat.[/yellow]")
    turn_log = TurnRecorder()

    # --- skill: playbook yang hanya dikirim ke model saat relevan ---
    available_skills = load_skills(workspace_path)
    skill_state: dict = {"forced": set()}

    # --- kemampuan melihat gambar ---
    # Dicek per pesan, bukan sekali di awal: di mode auto model aktif berpindah antar
    # provider. Dulu semua model cloud dianggap bisa melihat gambar, padahal nemotron,
    # gpt-oss, glm, dan model teks lain tidak — NIM menjawab gambar mentah dengan HTTP
    # 500. Model yang buta gambar menerima deskripsi dari model vision lokal.
    def model_sees_images() -> bool:
        if active_is_local():
            return vision.supports_vision(active_model(), OLLAMA_BASE_URL)
        return vision.cloud_model_sees_images(active_model())

    vision_pick = {"model": args.vision_model or os.getenv("AJBOT_VISION_MODEL"), "tried": False}

    def blind_vision_model() -> str | None:
        """Model vision Ollama untuk model utama yang buta gambar; dicari sekali saja."""
        if not vision_pick["model"] and not vision_pick["tried"]:
            vision_pick["tried"] = True
            vision_pick["model"] = vision.pick_vision_model(OLLAMA_BASE_URL)
            image_tools.configure(base_url=OLLAMA_BASE_URL, model=vision_pick["model"])
        return vision_pick["model"]

    if not model_sees_images():
        blind_vision_model()
    image_tools.configure(base_url=OLLAMA_BASE_URL, model=vision_pick["model"],
                          native=model_sees_images)

    # --- state UI streaming ---
    active_status: list = [None]
    approvals = {"always": set()}
    # Mode izin hidup di state sesi, bukan di objek argparse — itulah yang membuatnya
    # bisa diganti di tengah percakapan lewat /mode tanpa keluar dari CLI.
    sesi_mode = ModeSession(resolve_startup_mode(args, workspace_path))
    turn_stats = {"tools": 0, "started": 0.0}
    speed_hint_shown = [False]
    budget_warned = [False]

    def stop_status():
        if active_status[0]:
            active_status[0].stop()
            active_status[0] = None

    def start_status(label="🤖 Berpikir..."):
        stop_status()
        active_status[0] = Status(f"[bold yellow]{label}[/bold yellow]", console=console)
        active_status[0].start()

    def router_event(level: str, msg: str) -> None:
        """
        Notifikasi perpindahan provider dari router.

        Spinner dimatikan dulu: Status milik rich menggambar ulang barisnya sendiri,
        jadi mencetak di atasnya tanpa berhenti akan mengacak tampilan. Setelah pesan
        keluar, spinner dinyalakan lagi karena giliran agent belum selesai.
        """
        was_running = active_status[0] is not None
        stop_status()
        style = {"warn": "yellow", "info": "cyan"}.get(level, "dim")
        console.print(f"[{style}]{msg}[/{style}]")
        if was_running:
            start_status()

    if router:
        router.on_event = router_event

    def is_read_only(name: str) -> bool:
        """
        Apakah tool ini hanya membaca?

        Sumber kebenarannya adalah metadata tool sendiri (BaseTool.mutates), bukan
        daftar yang dirawat tangan: READ_ONLY_TOOLS pernah salah menandai tool baca
        sebagai pengubah file, dan daftar semacam itu selalu tertinggal dari registry.
        Tool yang tidak dikenal TIDAK PERNAH dianggap aman.
        """
        tool = tool_registry.get(name)
        return bool(tool) and not tool.mutates

    def needs_approval(name: str, tool_args: dict):
        """Putusan izin untuk satu pemanggilan tool, menurut mode yang sedang aktif."""
        return evaluate(
            sesi_mode.mode, name, tool_args,
            is_read_only=is_read_only,
            always_allow=approvals["always"],
            workspace=workspace_path,
        )

    # Path dokumen rencana untuk sesi plan yang sedang berjalan. Distabilkan supaya
    # penyempurnaan rencana di giliran kedua memperbarui dokumen yang SAMA, bukan
    # menaburkan file baru tiap giliran.
    plan_doc = {"path": ""}

    def simpan_dokumen_rencana() -> str:
        """
        Menulis rencana terakhir ke file markdown. Mengembalikan path, atau "" bila
        belum ada rencana untuk disimpan.

        Ditulis oleh CLI, bukan lewat tool: mode plan menolak semua tool penulisan, dan
        memberi satu pengecualian di lapisan izin berarti melubangi jaminan "plan mode
        tidak mengubah apa pun". Selain itu model lokal sering gagal memanggil tool
        dengan benar — dokumen rencana tidak boleh bergantung pada itu.
        """
        from core.plan_doc import looks_like_plan

        rencana = _rencana_terakhir(messages)
        if not rencana:
            return ""
        # Balasan percakapan biasa tidak boleh menimpa rencana yang sudah ada di disk.
        if plan_doc["path"] and os.path.exists(plan_doc["path"]) \
                and not looks_like_plan(rencana):
            return plan_doc["path"]
        permintaan = _permintaan_user(messages)
        direktori = plan_dir(workspace_path)

        if not plan_doc["path"]:
            tanggal = datetime.now().strftime("%Y-%m-%d")
            dasar = f"{tanggal}-{slugify(permintaan[0] if permintaan else '')}"
            calon = os.path.join(direktori, f"{dasar}.md")
            # Sesi plan lain di hari yang sama dengan topik yang sama tidak boleh
            # menimpa dokumen yang sudah ada di disk.
            urut = 2
            while os.path.exists(calon):
                calon = os.path.join(direktori, f"{dasar}-{urut}.md")
                urut += 1
            plan_doc["path"] = calon

        isi = render_plan_document(
            permintaan, rencana,
            model=active_model(), tanggal=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )
        try:
            os.makedirs(direktori, exist_ok=True)
            with open(plan_doc["path"], "w", encoding="utf-8") as f:
                f.write(isi)
        except OSError as e:
            console.print(f"[red]Gagal menulis dokumen rencana: {e}[/red]")
            return ""
        return plan_doc["path"]

    def rel(path: str) -> str:
        if not path:
            return ""
        try:
            return os.path.relpath(path, workspace_path)
        except ValueError:
            return path

    def muat_rencana(path: str):
        """
        Menjadikan dokumen di `path` rencana yang sedang dieksekusi: langkahnya masuk
        daftar tugas (dengan status dari kotak centang dokumen) dan papan status agent.
        Mengembalikan Plan, atau None bila dokumennya tidak berformat langkah L1..Ln.
        """
        try:
            rencana = plan_state.load(path)
        except OSError as e:
            console.print(f"[red]Gagal membaca rencana: {e}[/red]")
            plan_state.clear()
            return None
        if not rencana.steps:
            plan_state.clear()
            return None
        todo_state.items = plan_state.todo_items()
        return rencana

    def periksa_rencana(path: str) -> tuple[list[str], list[str]]:
        """(kekurangan, pertanyaan untuk user) dari dokumen rencana di disk."""
        from core.plan_doc import parse, validate
        try:
            with open(path, "r", encoding="utf-8") as f:
                rencana = parse(f.read())
        except OSError:
            return [], []
        return validate(rencana, workspace_path), rencana.questions()

    def set_mode(mode: Mode) -> None:
        """Berpindah mode di tengah sesi, dengan pemberitahuan yang tidak bisa dilewatkan."""
        keluar_dari_plan = sesi_mode.refuses_writes
        if not sesi_mode.switch(mode):
            console.print(f"[dim]Mode tetap {mode.label}.[/dim]")
            return

        # Keluar dari plan mode = rencana disetujui. Riwayat plan mode diserahkan
        # sebagai SATU pesan rencana-disetujui, dan teks yang mengikat model pada
        # "keluarkan rencana" dibuang (lihat build_plan_handoff).
        # Masuk plan mode = sesi rencana baru, jadi dokumennya juga baru.
        if sesi_mode.refuses_writes:
            plan_doc["path"] = ""
            plan_state.clear()

        if keluar_dari_plan and not sesi_mode.refuses_writes:
            # Dokumen di disk yang diserahkan, bukan teks di riwayat: user boleh
            # menyunting rencananya sebelum menyetujui, dan suntingan itu harus menang.
            rencana = muat_rencana(plan_doc["path"]) if plan_doc["path"] else None
            serah = build_plan_handoff(messages, mode.label, rel(plan_doc["path"]), rencana)
            if serah:
                sebelumnya = len(messages)
                messages.clear()
                messages.append({"role": "user", "content": serah})
                # Teks skill ikut terbuang bersama riwayat, jadi catatan "sudah
                # terkirim" harus direset — kalau tidak, playbook-nya tidak akan
                # pernah dikirim lagi di sesi ini.
                skill_state["sent"] = set()
                sesi_mode.clear_exit_notice()
                console.print(
                    f"[dim]📋 Rencana diserahkan sebagai tugas. {sebelumnya} pesan riwayat "
                    f"plan mode diringkas jadi 1 — instruksi & penolakan mode plan dibuang "
                    f"supaya tidak lagi mengikat model. Fakta terkunci tetap utuh.[/dim]"
                )
        console.print(
            f"Mode → [{mode.style}]{mode.label}[/{mode.style}] [dim]— {mode.hint}[/dim]"
        )
        if mode.id in ("auto", "bypass"):
            console.print("[dim]Ctrl+C menghentikan giliran yang sedang berjalan.[/dim]")
        if mode.id == "bypass":
            console.print(
                "[red]⚠ Bypass: `rm -rf`, `git push --force`, dan `curl | sh` berjalan "
                "TANPA konfirmasi.[/red]"
            )

    def _emit(text: str):
        sys.stdout.write(text)
        sys.stdout.flush()

    stream_filter = StreamFilter(_emit)

    def on_chunk(delta: str):
        stop_status()
        stream_filter.feed(delta)

    thinking_shown = [False]

    def on_thinking(delta: str):
        """Reasoning model thinking: ditampilkan redup, terpisah dari jawaban."""
        if not args.thinking:
            return
        stop_status()
        if not thinking_shown[0]:
            thinking_shown[0] = True
            console.print("[dim italic]— berpikir —[/dim italic]")
        sys.stdout.write(f"\033[2m{delta}\033[0m")
        sys.stdout.flush()

    def on_tool_start(name: str, tool_args: dict):
        stream_filter.flush()
        if stream_filter.printed_any or thinking_shown[0]:
            print()
        stream_filter.reset()
        thinking_shown[0] = False
        stop_status()

        tool = tool_registry.get(name)
        summary = tool.preview(workspace_path, **tool_args) if tool else json.dumps(tool_args)[:120]
        # summary memuat path/argumen mentah: tanpa escape, segmen seperti [id] pada
        # app/products/[id]/page.tsx dibaca Rich sebagai tag dan hilang dari layar.
        console.print(f"[bold yellow]⏺ {escape(name)}[/bold yellow] [dim]{escape(summary)}[/dim]")
        emit_event("tool_start", name=name, args=_event_args(tool_args), summary=summary)

        turn_log.tool_start(name, tool_args)
        verdict = needs_approval(name, tool_args)
        mode = sesi_mode.mode

        protected = classify_protected_config(name, tool_args, workspace_path)
        if verdict.decision is Decision.DENY and protected:
            # Bukan soal mode: larangan ini berlaku di semua mode. Pesan plan mode di
            # bawah akan menyuruh model "menyusun rencana" — salah alamat di sini.
            emit_event("tool_denied", name=name, reason=protected)
            console.print(f"[red]⊘ {name} ditolak[/red] [dim]({protected})[/dim]")
            turn_log.tool_denied(name, protected)
            raise ToolDenied(boundary_instruction(name, protected))

        if verdict.decision is Decision.DENY:
            emit_event("tool_denied", name=name, reason=f"mode {mode.label}: {verdict.reason}")
            # Penolakan tidak melibatkan user sama sekali: mode ini SUDAH menyatakan
            # jawabannya. Pesannya dilempar sebagai ToolDenied supaya model menerima
            # alasan yang spesifik (core/agent.py:892) — bukan penolakan generik yang
            # membuatnya mencoba jalan lain lalu ditolak lagi.
            console.print(
                f"[{mode.style}]⊘ {name} ditahan mode {mode.label}[/{mode.style}] "
                f"[dim]({verdict.reason})[/dim]"
            )
            turn_log.tool_denied(name, f"mode {mode.label}: {verdict.reason}")
            raise ToolDenied(
                f"Mode {mode.label} aktif — '{name}' TIDAK dijalankan ({verdict.reason}). "
                f"Anda sedang menyusun rencana, bukan mengeksekusinya. Lanjutkan dengan "
                f"tool BACA (read_file, grep, code_context, repo_map, impact_analysis) "
                f"untuk mengumpulkan fakta, lalu tulis rencana akhir sebagai teks: file "
                f"mana yang akan diubah, perubahan apa, dan cara memverifikasinya. "
                f"JANGAN memanggil tool penulisan lagi selama mode ini aktif."
            )

        if verdict.decision is Decision.ASK:
            console.print(Panel(
                f"[bold]{escape(name)}[/bold]\n{escape(json.dumps(tool_args, ensure_ascii=False, indent=2)[:900])}\n\n"
                f"[yellow]Perlu konfirmasi: {escape(verdict.reason)}.[/yellow]",
                title="🔐 Izin diperlukan", border_style="yellow",
            ))
            # "selalu izinkan" tidak ditawarkan untuk putusan non-sticky (SQL destruktif,
            # perintah tanpa undo): persetujuan permanen di sana berarti melepas satu-
            # satunya perlindungan yang kita punya.
            opsi = ["y", "t"] + (["s"] if verdict.sticky else [])
            teks = "[bold]Jalankan?[/bold] [y]a / [t]idak" + (
                " / [s]elalu untuk tool ini" if verdict.sticky else "")
            try:
                choice = Prompt.ask(teks, choices=opsi, default="y")
            except (KeyboardInterrupt, EOFError):
                choice = "t"
            if choice == "t":
                console.print("[red]Dibatalkan.[/red]")
                emit_event("tool_denied", name=name, reason=f"perlu konfirmasi: {verdict.reason}")
                return False
            if choice == "s":
                approvals["always"].add(name)

        turn_stats["tools"] += 1
        start_status(f"🔧 {name}...")
        return True

    def on_tool_end(name: str, result: str):
        stop_status()
        turn_log.tool_end(name, result)
        emit_event("tool_end", name=name, result=str(result)[:12000])
        render_tool_result(name, result)
        start_status()

    # --- delegasi sub-agent ---
    #
    # Sub-agent berjalan dengan context KOSONG dan terpisah, lalu dibuang. Itulah
    # seluruh gunanya: hasil eksplorasi yang belasan ribu token tidak pernah menyentuh
    # percakapan utama. Yang kembali hanya laporan akhirnya.
    def run_subagent(role: str, task: str, hint: str) -> str:
        sub_registry = get_default_registry(
            include_extras=not args.no_extras, include_delegate=False
        )
        # Tool MCP ikut ke sub-agent, tetapi hanya yang membaca: researcher yang
        # mengambil data Figma itu wajar, sub-agent yang menulis ke server luar tidak.
        for mcp_tool in mcp_manager.tools:
            if not mcp_tool.mutates:
                sub_registry.register(mcp_tool)
        # Sub-agent tidak boleh jadi pintu belakang. Lapisan izin memang sudah menolak
        # penulisannya lewat sub_tool_start, tetapi model kecil yang MELIHAT write_file
        # di daftar tool akan mencobanya, ditolak, lalu mencoba lagi sampai loop guard
        # memutus giliran — belasan iterasi terbuang. Membuang tool-nya dari registry
        # lebih murah, lebih jelas, dan sekaligus memotong token skema tool.
        tanpa_tulis = sesi_mode.refuses_writes
        if tanpa_tulis:
            dibuang = [n for n in sorted(MUTATING_FILE_TOOLS)
                       if sub_registry.unregister(n) is not None]
            if dibuang:
                console.print(
                    f"[dim]  ↳ mode {sesi_mode.mode.label}: sub-agent dijalankan "
                    f"tanpa {', '.join(dibuang)}[/dim]"
                )
        # Sub-agent penalaran (planner/reviewer) berhak atas model terkuat yang masih
        # punya kuota, sementara researcher yang memanggil API belasan kali sebaiknya
        # jatuh ke yang tercepat. Di luar mode auto, providernya sama dengan agent utama.
        sub_provider = router.for_role(role) if router else llm_provider
        sub_agent = CodingAgent(provider=sub_provider, tool_registry=sub_registry,
                                subagent_role=role, is_subagent=True)

        prompt = task
        if hint:
            prompt += f"\n\nFakta yang sudah diketahui agent utama:\n{hint}"
        if tanpa_tulis:
            prompt += (
                "\n\nMODE PLAN aktif: Anda TIDAK boleh mengubah apa pun — tool penulisan "
                "sudah dilepas dari daftar tool Anda. Kumpulkan fakta dan laporkan temuan "
                "beserta rekomendasi; jangan mencoba mengeksekusi perbaikannya."
            )
        prompt += (
            "\n\nJawab dengan laporan akhir yang padat dan berdiri sendiri. Sebutkan lokasi "
            "sebagai file:baris. Jangan menyertakan proses pencarian Anda — hanya kesimpulannya."
        )

        stop_status()
        console.print(f"[dim]  ↳ sub-agent {role} bekerja di context terpisah...[/dim]")

        def sub_tool_start(name: str, tool_args: dict):
            # Izin tetap ditegakkan: peran reviewer boleh menjalankan `git diff`, dan
            # jalur itu memakai run_terminal_command yang sama dengan agent utama.
            # Sub-agent tidak boleh menjadi pintu belakang bagi mode yang menolak.
            if not needs_approval(name, tool_args).allowed:
                return on_tool_start(name, tool_args)
            console.print(f"[dim]    · {role}: {name}[/dim]")
            tool = tool_registry.get(name)
            emit_event("tool_start", name=name, args=_event_args(tool_args), sub=role,
                       summary=tool.preview(workspace_path, **tool_args) if tool else "")
            return True

        history = sub_agent.run(
            messages=[{"role": "user", "content": prompt}],
            model=model_name,
            workspace_path=workspace_path,
            temperature=current_temperature(),
            max_tokens=args.max_tokens,
            max_iterations=min(15, args.max_iterations),
            on_tool_start=sub_tool_start,
        )
        stats = sub_agent.last_stats or {}
        console.print(
            f"[dim]  ↳ sub-agent {role} selesai "
            f"({stats.get('tool_calls', 0)} tool, {stats.get('iterations', 0)} iterasi) — "
            f"context utama tidak ikut terbebani[/dim]"
        )
        start_status()

        for msg in reversed(history):
            if msg.get("role") == "assistant" and str(msg.get("content", "")).strip():
                return str(msg["content"])
        return ""

    delegate_tools.configure(run_subagent)

    # --- riwayat percakapan ---
    messages: list[dict] = []
    if args.resume:
        messages = load_session()
        if messages:
            console.print(f"[dim]Melanjutkan sesi terakhir ({len(messages)} pesan).[/dim]")
            # Skill yang teksnya sudah ada di riwayat yang dipulihkan tidak perlu
            # dikirim lagi — riwayat itu tetap dikirim ke model.
            riwayat = " ".join(str(m.get("content", "")) for m in messages)
            skill_state["sent"] = {
                s.name for s in available_skills if f"### Skill: {s.name}" in riwayat
            }

    def inject_repo_map() -> None:
        """
        Menyuntikkan peta struktur proyek satu kali di awal sesi.

        Ditaruh sebagai pesan pertama dan TIDAK pernah berubah sepanjang sesi, jadi
        prefix cache tetap utuh — aturan yang sama dengan blok skill. Nilainya: agent
        tidak lagi memulai buta, dan pertanyaan arsitektural bisa dijawab tanpa
        membaca puluhan file lebih dulu.
        """
        if os.getenv("AJBOT_REPO_MAP", "1") == "0" or messages:
            return
        try:
            from tools.repo_map import RepoMapTool, looks_like_project
        except Exception:
            return

        # Direktori yang bukan akar proyek tidak dipetakan otomatis. Kejadian nyata:
        # `aj-bot` dijalankan dari `$HOME`, lalu pemetaan menelusuri seluruh isi rumah
        # user dan sesi tidak pernah sampai ke prompt. Agent tetap bisa memanggil
        # `repo_map` sendiri bila memang dibutuhkan.
        if not looks_like_project(workspace_path):
            console.print(
                f"[dim]🗺  peta proyek dilewati — {escape(workspace_path)} tidak tampak "
                f"seperti akar proyek (tidak ada .git/package.json/pyproject.toml/...).\n"
                f"   Jalankan aj-bot dari direktori proyek, atau pakai -w <path>.[/dim]"
            )
            return

        started = time.time()
        try:
            with console.status("[dim]Memetakan struktur proyek...[/dim]"):
                peta = RepoMapTool().execute(workspace_path, max_symbols=45)
        except KeyboardInterrupt:
            console.print("[dim]🗺  pemetaan dibatalkan — sesi tetap jalan tanpa peta.[/dim]")
            return
        except Exception as e:
            console.print(f"[dim]Peta proyek dilewati: {e}[/dim]")
            return
        if peta.startswith("Tidak ada") or peta.startswith("Error"):
            return
        messages.append({
            "role": "user",
            "content": (
                f"{peta}\n\n[Peta di atas dibuat otomatis saat sesi dimulai sebagai orientasi. "
                f"Bukan permintaan — tunggu instruksi saya berikutnya. Peta ini bisa usang bila "
                f"kode berubah; verifikasi dengan read_file sebelum mengandalkan detailnya.]"
            ),
        })
        messages.append({
            "role": "assistant",
            "content": "Peta proyek diterima. Siap menerima instruksi.",
        })
        console.print(
            f"[dim]🗺  peta proyek dimuat ({time.time() - started:.1f}s) — "
            f"ketik /context untuk melihat pemakaian window[/dim]"
        )

    def recent_user_text(limit: int = 2) -> str:
        """
        Teks permintaan user terakhir — dasar pemilihan skill.

        Memakai is_real_user_message, bukan filter sendiri. Banyak hal tersimpan sebagai
        pesan berperan 'user' tanpa pernah diminta user: blok skill, peta repositori di
        awal sesi, instruksi mode, dorongan [SISTEM], dan papan status. Semuanya penuh
        kata kunci — sebelum ini, peta repositori sendiri sudah cukup untuk menyalakan
        skill yang tidak relevan di giliran pertama, tiap sesi.
        """
        from core.context import is_real_user_message

        texts = []
        for msg in reversed(messages):
            if not is_real_user_message(msg):
                continue
            content = msg.get("content", "")
            if isinstance(content, list):
                content = " ".join(str(part) for part in content)
            texts.append(str(content))
            if len(texts) >= limit:
                break
        return "\n".join(texts)

    def show_models() -> None:
        """
        Daftar model Ollama beserta perkiraan apakah muat di VRAM.

        Alasan perintah ini ada: penentu kecepatan terbesar bukan ukuran parameter,
        tetapi apakah bobot model + KV cache masih muat di VRAM. Model yang tumpah
        ke CPU membuat prefill (membaca prompt) berkali-kali lebih lambat, dan itu
        yang paling terasa pada agent karena setiap giliran membaca prompt panjang.
        """
        # Di mode auto, Ollama tetap tingkat terakhir rantai — daftar ini tetap
        # relevan karena ke sanalah agent turun saat semua kuota gratis habis.
        if args.provider != "ollama" and router is None:
            console.print(f"[dim]Provider aktif: {args.provider} (bukan Ollama lokal).[/dim]")
            return
        try:
            resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
            resp.raise_for_status()
            models = resp.json().get("models", [])
        except Exception as e:
            console.print(f"[red]Tidak bisa membaca daftar model: {e}[/red]")
            return

        total_gib = None
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5,
            )
            if out.returncode == 0 and out.stdout.strip():
                total_gib = int(out.stdout.strip().split("\n")[0]) / 1024
        except Exception:
            total_gib = None

        # Patokannya VRAM TOTAL, bukan yang bebas saat ini: sebagian besar VRAM sedang
        # terpakai justru oleh model yang aktif, dan menghitung dari sisa akan menyatakan
        # semua model "tidak muat". Cadangan ~2 GB untuk KV cache + pemakaian desktop.
        budget = (total_gib - 2.0) if total_gib else None
        rows = []
        for m in models:
            size_gib = (m.get("size") or 0) / 1024 ** 3
            if not size_gib:
                continue
            if budget is None:
                verdict = ""
            elif size_gib <= budget:
                verdict = "[green]penuh di GPU → cepat[/green]"
            elif size_gib <= budget * 1.3:
                verdict = "[yellow]sebagian ke CPU[/yellow]"
            else:
                verdict = "[red]banyak di CPU → lambat[/red]"
            rows.append((size_gib, m.get("name", "?"), verdict))

        rows.sort()
        console.print("[bold]Model Ollama terpasang[/bold]")
        if total_gib is not None:
            console.print(
                f"[dim]VRAM {total_gib:.1f} GB — anggaran bobot ~{budget:.1f} GB "
                f"(sisanya KV cache konteks {os.getenv('OLLAMA_NUM_CTX', '32768')} & desktop)[/dim]"
            )
        local_model = active_model() if active_is_local() else (
            router.candidates[-1].model if router else model_name
        )
        for size_gib, name, verdict in rows:
            mark = "→" if name == local_model else " "
            console.print(f" {mark} {escape(name[:40]):40s} {size_gib:5.1f} GB  {verdict}")
        placement = gpu_placement(local_model)
        if placement:
            console.print(f"[dim]Model lokal: {local_model} — {placement}[/dim]")
        console.print(
            "[dim]Ganti model: keluar lalu jalankan mis. "
            "[bold]aj-bot -m qwen2.5-coder:7b[/bold][/dim]"
        )

    def report_speed() -> None:
        """
        Menjelaskan ke mana waktu sebuah giliran habis, dan hanya bila memang lambat.

        Ditampilkan sekali per sesi saja: sekadar informasi diagnostik, bukan sesuatu
        yang perlu dibaca user setiap giliran. Yang dicari adalah kasus prefill
        mendominasi — tandanya model tidak muat di VRAM, dan itu satu-satunya hal yang
        benar-benar bisa user ubah (ganti model atau kecilkan konteks).
        """
        stats = agent.last_stats or {}
        prefill = stats.get("prefill_s", 0) or 0
        gen = stats.get("gen_s", 0) or 0
        if prefill + gen < 20 or speed_hint_shown[0]:
            return
        console.print(
            f"[dim]⏱ prefill {prefill:.0f}s ({stats.get('in_tokens', 0)} token) + "
            f"generate {gen:.0f}s ({stats.get('out_tokens', 0)} token)[/dim]"
        )
        speed_hint_shown[0] = True
        placement = gpu_placement(active_model()) if active_is_local() else None
        if not placement or placement.startswith(("100%", "99%")):
            return
        # Penempatan di CPU memperlambat prefill DAN generate sekaligus, jadi petunjuk
        # ini tidak dibatasi pada kasus prefill yang dominan.
        console.print(
            f"[dim]   Penyebabnya penempatan: {active_model()} hanya {placement.split(' /')[0]} "
            f"di GPU, sisanya dihitung CPU.\n"
            f"   Model yang muat penuh di VRAM terukur ~4x lebih cepat membaca prompt dan "
            f"~2x lebih cepat menulis. Ketik [bold]/models[/bold] untuk melihat mana yang muat.[/dim]"
        )

    def report_verification() -> None:
        """
        Memberi tahu user ketika kode berubah tanpa verifikasi yang lulus.

        Ini disengaja tidak bergantung pada laporan model: kebiasaan paling merusak
        kepercayaan pada coding agent adalah menutup giliran dengan "sudah diperbaiki"
        padahal tidak ada satu pun pemeriksaan yang lulus. Statusnya diambil dari
        catatan eksekusi tool, jadi tidak bisa dilebih-lebihkan oleh model.
        """
        stats = agent.last_stats or {}
        data_changed = stats.get("data_changed") or []
        if data_changed:
            # Dari disk, bukan dari jawaban model (eval s12: baris uji masuk ke CSV user
            # dan jawabannya diam). Diperingatkan walau kodenya lulus verifikasi.
            console.print(
                f"[yellow]⚠ File data berubah di giliran ini padahal tidak disebut di "
                f"permintaan: {escape(', '.join(data_changed[:5]))}[/yellow]\n"
                f"[dim]  Periksa isinya (git diff) sebelum dipakai.[/dim]"
            )
        if not stats.get("mutated") or stats.get("verified"):
            return
        fail = str(stats.get("verify_fail") or "")
        if fail and stats.get("test_disputed"):
            console.print(
                f"[yellow]⚠ Test masih GAGAL — menurut model, test-nya yang keliru (lihat "
                f"penjelasannya di atas). Periksa perhitungannya sendiri sebelum mengubah test "
                f"atau memakai perubahan ini.[/yellow]\n[dim]  {escape(fail[:300])}[/dim]"
            )
        elif fail:
            console.print(
                f"[yellow]⚠ Kode diubah, dan verifikasi terakhir GAGAL — perubahan ini "
                f"belum terbukti benar.[/yellow]\n[dim]  {escape(fail[:300])}[/dim]"
            )
        else:
            console.print(
                "[yellow]⚠ Kode diubah tanpa verifikasi yang lulus di giliran ini.[/yellow]\n"
                "[dim]  Minta 'jalankan code_check dan test' sebelum memakai perubahan ini.[/dim]"
            )

    def run_turn(interaktif: bool = True) -> bool:
        """
        Menjalankan satu giliran agent. Return False bila dibatalkan user.

        interaktif=False untuk jalur one-shot: di sana tawaran "/auto untuk menyetujui"
        tidak ada gunanya karena prosesnya langsung berakhir.
        """
        turn_stats["tools"] = 0
        turn_stats["started"] = time.time()
        turn_log.reset(recent_user_text(limit=1))
        status = "error"
        stream_filter.reset()
        thinking_shown[0] = False
        if router:
            # Melepas ikatan sticky: giliran baru boleh naik lagi ke provider terbaik
            # yang kuotanya sudah pulih, sementara di DALAM satu giliran providernya
            # dipertahankan agar langkah-langkah agent tidak saling bertentangan.
            #
            # Kategori tugas (revisi #4) hanya mengubah URUTAN model giliran ini —
            # prompt, skill, dan tool tetap sama. "general" = rantai bawaan apa adanya.
            butuh_vision = messages_have_images(messages)
            kategori = classify_category(recent_user_text(limit=1), has_images=butuh_vision)
            router.begin_turn(category=kategori, needs_vision=butuh_vision)
            if butuh_vision or kategori in NON_CODING_CATEGORIES:
                console.print(f"[dim]🧭 kategori: {kategori}"
                              f"{' + gambar' if butuh_vision else ''} → urutan model disesuaikan[/dim]")

        already = skill_state.setdefault("sent", set())
        deferred_skills: list = []
        active_skills = select_skills(
            available_skills, recent_user_text(), skill_state["forced"],
            already_sent=already, dropped=deferred_skills,
        )
        # Hanya skill yang BELUM pernah dikirim di sesi ini yang diikutkan: teks skill
        # yang sudah terkirim masih ada di riwayat percakapan, jadi model tetap
        # memegangnya. Mengirim ulang satu playbook berarti ~1.100 token prefill lagi
        # (���≈2,5 detik pada qwen2.5-coder:7b) tanpa menambah informasi apa pun.
        fresh = [s for s in active_skills if s.name not in already]
        already.update(s.name for s in fresh)
        if active_skills:
            labels = [
                f"{s.name}" if s in fresh else f"{s.name}[dim] (di konteks)[/dim]"
                for s in active_skills
            ]
            console.print(f"[dim]🧠 skill: {', '.join(labels)}[/dim]")
        if deferred_skills:
            console.print(
                f"[dim]   ditunda (anggaran skill penuh, menyusul giliran berikutnya): "
                f"{', '.join(s.name for s in deferred_skills)}[/dim]"
            )

        def konteks_frontend() -> str:
            """Blok Figma bila ada link; bila tidak, blok stack untuk giliran kategori design."""
            teks = recent_user_text(limit=1)
            nama_tool = [t.name for t in tool_registry.get_all()]
            blok = figma_turn_block(teks, workspace_path, nama_tool)
            if not blok and classify_category(teks) == "design":
                blok = frontend_turn_block(workspace_path, nama_tool)
            return blok

        def konteks_rust() -> str:
            """
            Versi crate terkunci + cara verifikasi Rust (revisi #8 F3). Dikirim sekali per sesi
            seperti skill — blok ini tersimpan di riwayat; dikirim ulang hanya bila isinya
            berubah (mis. Cargo.lock diperbarui). Tidak untuk giliran RAB/desain/media.
            """
            if classify_category(recent_user_text(limit=1)) in NON_CODING_CATEGORIES:
                return ""
            blok = rust_turn_block(workspace_path)
            kunci = f"rust-context:{hash(blok)}"
            if not blok or kunci in already:
                return ""
            already.add(kunci)
            return blok

        start_status()
        try:
            new_messages = agent.run(
                messages=messages,
                model=model_name,
                workspace_path=workspace_path,
                temperature=current_temperature(),
                max_tokens=args.max_tokens,
                max_iterations=args.max_iterations,
                on_chunk=on_chunk,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end,
                on_thinking=on_thinking,
                # Instruksi mode ditaruh SEBELUM skill: kalau keduanya bertabrakan
                # (skill solid-design menyuruh menulis kode, plan mode melarang), yang
                # dibaca lebih dulu adalah batas mode.
                # Blok Figma (revisi #5 F3) terakhir: fileKey/nodeId & stack proyek yang
                # dihitung deterministik — paling dekat dengan permintaan user.
                turn_extra="\n\n".join(
                    blok for blok in (
                        sesi_mode.begin_turn(), render_skills(fresh), konteks_rust(), konteks_frontend(),
                    ) if blok
                ),
            )
            messages.extend(new_messages)
            stream_filter.flush()
            print()
            # Window yang terlalu sempit dilaporkan sekali per sesi. Diam di sini berarti
            # mengulang bug aslinya: prompt melewati window, model memotong token tertua,
            # dan user melihatnya sebagai agent yang berhalusinasi.
            if agent.budget_warning and not budget_warned[0]:
                budget_warned[0] = True
                console.print(f"[yellow]⚠ {agent.budget_warning}[/yellow]")
            report_speed()
            report_verification()
            # Ringkasan giliran untuk pembaca mesin (ekstensi VS Code, evals/run_evals.py):
            # mode tugas & keadaan bukti tidak boleh ditebak dari teks jawaban model.
            _st = agent.last_stats or {}
            emit_event("turn_end", model=active_model(), **{k: _st.get(k) for k in (
                "task_mode", "task_mode_initial", "design_gated", "mutated", "verified", "tested",
                "verify_fail", "test_disputed", "iterations", "tool_calls",
                "prefill_s", "gen_s", "in_tokens", "out_tokens",
                "data_changed", "data_gated", "contract_nudged", "claim_nudged", "claim_rechecked", "install_gated")})
            status = "selesai"
            return True
        except KeyboardInterrupt:
            console.print("\n[yellow]⏹ Dihentikan. Riwayat sampai titik ini tetap tersimpan.[/yellow]")
            status = "dibatalkan"
            return False
        except Exception as e:
            console.print(f"\n[red]Error: {type(e).__name__}: {e}[/red]")
            turn_log.add_error(f"giliran gagal → {type(e).__name__}: {e}")
            return False
        finally:
            stop_status()
            # Progres todo_write berawalan L<n> disalin ke kotak centang dokumen
            # rencana — dokumen itu yang dibaca user, dan yang dimuat ulang /plan run.
            if plan_state.active:
                berubah = plan_state.sync_from_todos(todo_state.items)
                if berubah:
                    selesai, total = plan_state.plan.progress()
                    console.print(
                        f"[cyan]📋 Rencana {rel(plan_state.path)}: {selesai}/{total} langkah "
                        f"selesai[/cyan] [dim](diperbarui: {', '.join(berubah)})[/dim]"
                    )
            save_session(messages, workspace_path, model_name)
            ringkasan = _balasan_assistant_terakhir(messages) if status == "selesai" else ""
            turn_log.write(workspace_path, status, active_model(), ringkasan)

    def jalankan_giliran(interaktif: bool = True) -> bool:
        """
        run_turn + pasca-proses plan mode: simpan dokumen, validasi formatnya, dan
        SATU putaran perbaikan otomatis bila rencananya belum bisa dieksekusi.

        Kenapa perbaikan otomatis, bukan sekadar peringatan: kekurangan yang dilaporkan
        di sini (langkah tanpa Verifikasi, path yang tidak ada di disk) justru yang
        membuat eksekusi meleset, dan modelnya masih memegang seluruh analisa di
        context. Dibatasi satu kali supaya model lemah tidak berputar.
        """
        ok = run_turn(interaktif)
        if not ok or not sesi_mode.refuses_writes:
            return ok
        berkas = simpan_dokumen_rencana()
        if not berkas:
            return ok
        kurang, _ = periksa_rencana(berkas)
        if kurang:
            console.print(
                f"[yellow]📋 Rencana belum bisa dieksekusi dengan tepat ({len(kurang)} "
                f"kekurangan) — AJ-Bot memperbaikinya sekali:[/yellow]"
            )
            for k in kurang[:8]:
                console.print(f"[dim]  • {escape(k)}[/dim]")
            messages.append({"role": "user", "content": (
                "[SISTEM] Rencana Anda belum memenuhi format yang bisa dieksekusi:\n"
                + "\n".join(f"- {k}" for k in kurang[:12])
                + "\n\nTulis ulang rencana LENGKAP (semua bagian, bukan hanya yang "
                "diperbaiki) dengan kekurangan di atas sudah dibereskan. Baca file dulu "
                "bila perlu memastikan path. Tetap jangan mengubah file apa pun."
            )})
            console.print("\n[bold magenta]AJ-Bot[/bold magenta]:")
            ok = run_turn(interaktif)
            if not ok:
                return ok
            berkas = simpan_dokumen_rencana() or berkas
            kurang, _ = periksa_rencana(berkas)
        console.print(
            f"[cyan]📄 Rencana ditulis ke[/cyan] [bold]{rel(berkas)}[/bold]"
        )
        _, tanya = periksa_rencana(berkas)
        if kurang:
            console.print(
                f"[yellow]⚠ Masih ada {len(kurang)} kekurangan format — rencana tetap bisa "
                f"disetujui, tapi langkah yang kurang lengkap dieksekusi dengan tebakan:[/yellow]"
            )
            for k in kurang[:8]:
                console.print(f"[dim]  • {escape(k)}[/dim]")
        if tanya:
            console.print("[bold yellow]❓ Rencana ini butuh keputusan Anda dulu:[/bold yellow]")
            for t in tanya[:6]:
                console.print(f"  • {escape(t)}")
            console.print("[dim]Jawab dengan mengetik biasa — rencananya akan diperbarui.[/dim]")
        # Inilah yang mengubah plan mode dari "mode yang melarang" menjadi gerbang
        # persetujuan: rencana selesai, dan jalan keluarnya disebutkan di tempat user
        # pasti melihatnya.
        if interaktif:
            console.print(
                "[dim]Rencana selesai. Setujui dengan[/dim] [magenta]/auto[/magenta] "
                "[dim](laksanakan tanpa konfirmasi),[/dim] [blue]/accept[/blue] "
                "[dim](edit otomatis, shell berisiko tetap ditanya), atau[/dim] "
                "[green]/normal[/green] [dim](konfirmasi tiap perubahan file). "
                "Masih ingin merencanakan: lanjutkan mengetik saja. Lain kali bisa "
                "dilanjutkan dengan[/dim] [cyan]/plan run " + escape(rel(berkas)) + "[/cyan]"
            )
        else:
            console.print(
                "[dim]Rencana selesai — tidak ada file yang diubah. Laksanakan "
                "dengan:[/dim] [magenta]aj-bot --mode auto \"/plan run "
                + escape(rel(berkas)) + "\"[/magenta]"
            )
        return ok

    def attach_images(paths: list[str], prompt: str) -> bool:
        """
        Melampirkan gambar ke percakapan.

        Model yang punya kapabilitas vision menerima gambarnya langsung. Model buta
        gambar (mis. qwen2.5-coder) tidak bisa — untuk itu gambar dideskripsikan lebih
        dulu oleh model vision terpisah dan yang masuk ke riwayat adalah teksnya,
        supaya agent tetap bisa bekerja dengan isi gambar.
        """
        loaded: list[tuple[str, str]] = []
        for p in paths:
            try:
                b64, size = vision.load_image(p)
            except (OSError, ValueError) as e:
                console.print(f"[red]Gagal membaca '{p}': {e}[/red]")
                continue
            loaded.append((b64, p))
            image_tools.allow_path(p)
            console.print(f"[dim]🖼  {p} ({size / 1024:.0f} KB)[/dim]")
        if not loaded:
            return False

        instruction = prompt.strip() or (
            "Analisis gambar terlampir. Kutip pesan error/teks yang terlihat, lalu "
            "hubungkan dengan kode di workspace ini dan jelaskan penyebabnya."
        )
        listing = "\n".join(f"- {p}" for _, p in loaded)

        if model_sees_images():
            content = [{"type": "text", "text": (
                f"{instruction}\n\nFile gambar (sudah terlampir langsung di pesan ini — "
                f"lihat sendiri, tidak perlu memanggil view_image):\n{listing}"
            )}]
            for b64, p in loaded:
                ext = os.path.splitext(p)[1].lower().lstrip(".") or "png"
                mime = "jpeg" if ext in ("jpg", "jpeg") else ext
                content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/{mime};base64,{b64}"},
                })
            messages.append({"role": "user", "content": content})
            return True

        # Jalur fallback: minta model vision mendeskripsikan gambarnya lebih dulu.
        vision_model = blind_vision_model()
        if not vision_model:
            console.print(
                f"[red]Model '{active_model()}' tidak bisa melihat gambar dan tidak ada model vision "
                f"terpasang.[/red] [dim]Pasang salah satu (mis. `ollama pull qwen2.5-vl:7b`) "
                f"atau jalankan dengan -m qwen2.5-vl:26b.[/dim]"
            )
            return False

        console.print(f"[dim]Model '{active_model()}' tidak bisa melihat gambar — "
                      f"dianalisis dulu oleh '{vision_model}'...[/dim]")
        start_status(f"👁  {vision_model} membaca gambar...")
        try:
            described = vision.describe_b64_images(
                [b64 for b64, _ in loaded], question=instruction,
                model=vision_model, base_url=OLLAMA_BASE_URL,
            )
        finally:
            stop_status()
        if described.startswith("Error"):
            console.print(f"[red]{described}[/red]")
            return False

        console.print(Panel(escape(described[:2000]),
                            title="👁 Hasil analisis gambar", border_style="magenta"))
        messages.append({"role": "user", "content": (
            f"{instruction}\n\nFile gambar:\n{listing}\n\n"
            f"Isi gambar tersebut (hasil pembacaan model vision, perlakukan sebagai fakta — "
            f"tidak perlu memanggil view_image lagi untuk file ini):\n{described}"
        )})
        return True

    def attach_clipboard_image(prompt: str = "") -> bool:
        try:
            img = get_clipboard_image_bytes()
        except Exception as e:
            console.print(f"[red]{e}[/red]")
            return False
        path = save_pasted_image(img)
        console.print(f"[dim]Gambar clipboard disimpan ke {path}[/dim]")
        return attach_images([path], prompt)

    def queue_user_message(text: str, images: list[str] | None = None) -> bool:
        """
        Menyiapkan satu pesan user, termasuk gambar.

        Gambar bisa masuk lewat tiga cara: '/paste' (clipboard), '/img <path>', atau
        path gambar yang ikut tertulis di kalimat biasa — yang terakhir menangani
        drag & drop file ke terminal, karena terminal menuliskannya sebagai path.
        """
        stripped = text.strip()
        head, _, rest = stripped.partition(" ")
        head = head.lower()

        if head in ("/paste", "/paste-image", "/pastepng") and not images:
            return attach_clipboard_image(rest.strip())

        if head in ("/img", "/image", "/gambar"):
            paths, leftover = extract_image_paths(rest, workspace_path)
            if not paths:
                console.print(
                    "[red]Tidak ada file gambar yang ditemukan.[/red] "
                    "[dim]Pakai: /img <path-gambar> [instruksi][/dim]"
                )
                return False
            return attach_images(paths, leftover)

        text, attached, missing = expand_mentions(text, workspace_path)
        if attached:
            console.print(f"[dim]📎 {escape(', '.join(attached))}[/dim]")
        # '@staticmethod' di kode yang ditempel bukan salah ketik path — hanya sebutan
        # yang tampak seperti path yang dilaporkan.
        missing = [m for m in missing if "/" in m or "." in m]
        if missing:
            console.print(f"[yellow]@ tidak ditemukan di workspace: {escape(', '.join(missing))}[/yellow]")

        paths, leftover = extract_image_paths(text, workspace_path)
        # Gambar Ctrl+V lebih dulu: penandanya [Gambar #1], #2, ... mengikuti urutan itu.
        paths = list(images or []) + [p for p in paths if p not in (images or [])]
        if paths:
            return attach_images(paths, leftover)

        messages.append({"role": "user", "content": text})
        return True

    def siapkan_eksekusi_rencana(arg: str) -> bool:
        """
        `/plan run <file.md>`: memuat rencana dari disk (bisa dari sesi lain) dan
        menyerahkannya sebagai tugas. Langkah yang sudah dicentang [x] dilewati.
        """
        arg = arg.strip().strip("\"'").lstrip("@")
        if not arg:
            console.print("[dim]Penggunaan: /plan run <file-rencana.md>[/dim]")
            return False
        path = arg if os.path.isabs(arg) else os.path.join(workspace_path, arg)
        if not os.path.isfile(path):
            kandidat = os.path.join(plan_dir(workspace_path), arg)
            path = kandidat if os.path.isfile(kandidat) else path
        if not os.path.isfile(path):
            console.print(f"[red]File rencana tidak ditemukan: {escape(arg)}[/red]")
            return False
        if sesi_mode.refuses_writes:
            console.print(
                "[yellow]Mode plan menolak penulisan — pindah dulu ke /auto, /accept, atau "
                "/normal, lalu jalankan /plan run lagi.[/yellow]"
            )
            return False
        rencana = muat_rencana(path)
        if rencana is None:
            console.print(
                f"[red]{escape(rel(path))} tidak berisi langkah berformat "
                f"`### [ ] L1. Judul` — tidak bisa dieksekusi per langkah.[/red] [dim]Susun "
                f"ulang lewat /plan, atau lampirkan sebagai teks biasa: @{escape(rel(path))}[/dim]"
            )
            return False
        kurang, tanya = periksa_rencana(path)
        for k in kurang[:8]:
            console.print(f"[yellow]  ⚠ {escape(k)}[/yellow]")
        if tanya:
            console.print(
                f"[yellow]  ❓ Rencana masih punya {len(tanya)} pertanyaan terbuka — "
                f"AJ-Bot akan berhenti bila langkahnya bergantung pada jawaban itu.[/yellow]"
            )
        selesai, total = rencana.progress()
        if selesai == total:
            console.print(f"[green]Semua {total} langkah di {escape(rel(path))} sudah selesai.[/green]")
            return False
        plan_doc["path"] = path
        messages.append({"role": "user", "content": build_plan_handoff(
            messages, sesi_mode.mode.label, rel(path), rencana)})
        skill_state["sent"] = set()
        console.print(
            f"[cyan]📋 Melaksanakan {escape(rel(path))}[/cyan] [dim]({selesai}/{total} "
            f"langkah sudah selesai; mulai dari {rencana.next_step().id})[/dim]"
        )
        return True

    def tampilkan_status_rencana() -> None:
        if not plan_state.active:
            console.print("[dim]Tidak ada rencana yang sedang dieksekusi. "
                          "Susun dengan /plan, atau lanjutkan dengan /plan run <file.md>.[/dim]")
            return
        from core.plan_doc import render_step
        selesai, total = plan_state.plan.progress()
        isi = "\n\n".join(render_step(s) for s in plan_state.plan.steps)
        console.print(Panel(escape(isi), border_style="cyan",
                            title=f"📋 {escape(rel(plan_state.path))} — {selesai}/{total} selesai"))

    # ------------------------------------------------------------ one-shot
    prompt_text = " ".join(args.prompt) if args.prompt else ""
    if prompt_text.strip():
        inject_repo_map()
        if prompt_text.strip().lower().startswith("/plan run"):
            if not siapkan_eksekusi_rencana(prompt_text.strip()[len("/plan run"):]):
                sys.exit(1)
        elif not queue_user_message(prompt_text):
            sys.exit(1)
        sebelum = len(messages)
        # Exit code bukan 0 bila giliran gagal: script/CI yang memanggil aj-bot
        # tidak bisa membaca layar, hanya kode keluarnya.
        if not jalankan_giliran(interaktif=False) or gagal_karena_provider(messages[sebelum:]):
            sys.exit(1)
        return

    # ---------------------------------------------------------- interaktif
    vision_note = "gambar: native" if model_sees_images() else (
        f"gambar: lewat {vision_pick['model']}" if vision_pick["model"] else "gambar: tidak didukung"
    )
    if router:
        ready = {r["name"]: r["ready"] for r in router.status_rows()}
        chain = " → ".join(
            f"[bold cyan]{c.label}[/bold cyan]" if ready.get(c.name)
            else f"[dim]{c.label}[/dim]"
            for c in router.candidates
        )
        provider_line = f"Rantai    : {chain}\n"
        model_line = (
            f"Model     : [bold cyan]{router.candidates[0].model}[/bold cyan] "
            f"[dim](temp {temperature}, {vision_note}; /quota untuk sisa kuota)[/dim]\n"
        )
    else:
        provider_line = f"Provider  : [bold]{args.provider}[/bold]\n"
        model_line = (
            f"Model     : [bold cyan]{model_name}[/bold cyan] "
            f"[dim](temp {temperature}, {vision_note})[/dim]\n"
        )
    console.print(Panel(
        f"Workspace : [bold green]{workspace_path}[/bold green]\n"
        f"{provider_line}"
        f"{model_line}"
        f"Tools     : [bold]{len(tool_registry.get_all())}[/bold] aktif\n"
        + (f"MCP       : [dim]{escape(mcp_manager.summary().removeprefix('MCP: '))} — /mcp untuk detail[/dim]\n"
           if mcp_manager.summary() else "")
        + f"Log       : [dim]{escape(os.path.relpath(activity_file, workspace_path)) if activity_file else '(tidak aktif)'}[/dim]\n"
        f"Mode      : [{sesi_mode.mode.style}]{sesi_mode.mode.label}"
        f"[/{sesi_mode.mode.style}] [dim]— {sesi_mode.mode.hint}[/dim]\n"
        + ("Sandbox   : [green]🔒 bwrap[/green] [dim]— hanya workspace yang bisa ditulis[/dim]\n"
           if os.getenv("AJBOT_IN_SANDBOX") == "1" else
           "Sandbox   : [yellow]⚠ tidak aktif[/yellow] [dim]— script agent bisa menulis ke luar workspace[/dim]\n")
        + f"Ketik [bold cyan]/help[/bold cyan] untuk bantuan, [bold red]exit[/bold red] untuk keluar.",
        title="🤖 AJ-Bot Coding Agent", border_style="green",
    ))

    if sesi_mode.mode.id == "bypass":
        console.print(
            "[red]⚠ Mode bypass: tidak ada konfirmasi untuk apa pun kecuali SQL "
            "destruktif — termasuk `rm -rf` dan `git push --force`.[/red] "
            "[dim]Ctrl+C menghentikan giliran yang sedang berjalan.[/dim]"
        )

    inject_repo_map()

    completer = make_completer(workspace_path, MODE_SHORTCUTS)
    if readline:
        try:
            readline.set_completer(completer)
        except Exception:
            pass
    reader = ImageLineInput(
        grab_image=get_clipboard_image_bytes, save_image=save_pasted_image,
        grab_text=get_clipboard_text, complete=completer,
        notify=lambda msg: console.print(f"[yellow]{escape(msg)}[/yellow]"),
    )

    while True:
        try:
            # Mode ikut di prompt: di mode auto tidak ada lagi panel konfirmasi yang
            # mengingatkan Anda sedang berjalan tanpa rem, jadi penanda itu pindah ke
            # tempat yang pasti Anda lihat sebelum mengetik permintaan berikutnya.
            aktif = sesi_mode.mode
            with console.capture() as cap:
                console.print(
                    f"\n[bold blue]You[/bold blue] [{aktif.style}]{aktif.label}[/{aktif.style}]: ",
                    end="",
                )
            user_input, pasted_images = reader.read(cap.get())
            user_input = user_input.strip()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Sampai jumpa![/yellow]")
            break

        if not user_input:
            continue

        low = user_input.lower()

        # Handle empty input (just Enter pressed) - treat as continue/thinking signal
        if not low:
            # If we have conversation history, ask the agent to continue/thinking
            if messages:
                # Add a system prompt to encourage continuation
                messages.append({"role": "system", "content": "Continue your previous thought or provide additional insights based on the current context."})
                # Process as normal - this will trigger the agent to respond
                low = "continue"
            else:
                # No history, just show a friendly message
                console.print("[dim]Tekan Enter untuk melanjutkan atau ketik pesan baru...[/dim]")
                continue

        if low in ("exit", "quit", "keluar", "/exit", "/quit"):
            save_session(messages, workspace_path, model_name)
            console.print("[yellow]Sampai jumpa![/yellow]")
            break
        if low in ("/help", "--help", "-h", "help", "bantuan"):
            console.print(HELP_TEXT)
            continue
        if low == "/":
            console.print(Panel(escape(slash_menu()), title="Perintah", border_style="cyan"))
            continue
        if low == "/clear":
            messages.clear()
            todo_state.reset()
            plan_state.clear()
            file_tracker.reset()
            bug_state.reset()
            # Teks skill ikut terhapus bersama riwayat, jadi catatan "sudah terkirim"
            # harus direset — kalau tidak, skill tidak akan pernah dikirim lagi.
            skill_state["sent"] = set()
            console.print("[dim]Riwayat dikosongkan.[/dim]")
            continue
        if low == "/mcp" or low.startswith("/mcp "):
            # /mcp            status; bila proyek belum punya mcp.json → tawarkan membuatnya
            # /mcp add figma  buat konfigurasi Figma (token) / figma-desktop
            # /mcp reload     baca ulang .ajbot/mcp.json tanpa keluar sesi
            sub = low.split()[1:]
            opsi_figma = {"figma": "token", "token": "token", "figma-desktop": "desktop",
                          "desktop": "desktop"}
            if sub[:1] == ["reload"]:
                muat_ulang_mcp()
            elif sub[:1] == ["add"]:
                pilihan = sub[1] if len(sub) > 1 else ""
                siapkan_mcp(opsi_figma[pilihan] if pilihan in opsi_figma else _ask_figma_option())
            elif not mcp_manager.status and not mcp_manager.config_error:
                console.print(
                    "Proyek ini belum punya [cyan].ajbot/mcp.json[/cyan]. AJ-Bot bisa membuatkannya "
                    "sekarang: konfigurasi server ditulis ke mcp.json (aman di-commit), token "
                    "diketik tersembunyi dan disimpan di .env proyek (di-.gitignore).")
                siapkan_mcp(_ask_figma_option(default="token"))
            else:
                console.print(escape(mcp_manager.report()))
                console.print("[dim]/mcp add figma — tambah Figma · /mcp reload — baca ulang "
                              "mcp.json[/dim]")
            continue
        if low == "/init" or low.startswith("/init "):
            # Init dari dalam sesi: sama dengan `aj-bot init`, lalu server MCP dimuat
            # ulang supaya tool Figma langsung tersedia tanpa keluar dari sesi.
            arg = low.split(maxsplit=1)[1] if " " in low else ""
            opsi = {"figma": "token", "token": "token", "figma-desktop": "desktop",
                    "desktop": "desktop", "none": None, "tanpa": None}
            figma = opsi[arg] if arg in opsi else _ask_figma_option()
            if figma is None:
                run_init(workspace_path, None, interactive=True, check=False)
            else:
                siapkan_mcp(figma)
            continue
        if low == "/tools":
            table = Table(title="Tools aktif", show_lines=False)
            table.add_column("Nama", style="cyan")
            table.add_column("Fungsi")
            for t in tool_registry.get_all():
                table.add_row(t.name, t.description.split(".")[0])
            console.print(table)
            continue
        if low in ("/skills", "/skill") or low.startswith("/skill "):
            arg = user_input.split(maxsplit=1)[1].strip().lower() if " " in user_input else ""
            if arg:
                names = {s.name.lower(): s.name for s in available_skills}
                if arg in ("off", "none", "mati", "reset"):
                    skill_state["forced"].clear()
                    console.print("[dim]Skill paksa dimatikan — kembali ke pemilihan otomatis.[/dim]")
                elif arg in names:
                    forced = skill_state["forced"]
                    if names[arg] in forced:
                        forced.discard(names[arg])
                        console.print(f"[dim]Skill '{names[arg]}' tidak lagi dipaksa aktif.[/dim]")
                    else:
                        forced.add(names[arg])
                        # Dipaksa aktif = user ingin playbook-nya ditegakkan sekarang,
                        # jadi kirim ulang teksnya meski pernah terkirim di sesi ini.
                        skill_state.setdefault("sent", set()).discard(names[arg])
                        console.print(f"[dim]Skill '{names[arg]}' dipaksa aktif untuk giliran berikutnya.[/dim]")
                else:
                    console.print(
                        f"[red]Skill '{escape(arg)}' tidak ada.[/red] "
                        f"[dim]Pilihan: {', '.join(s.name for s in available_skills) or '(kosong)'}[/dim]"
                    )
                continue
            # Tanpa argumen: tampilkan daftarnya. Sebelumnya cabang ini tidak pernah
            # tercapai — 'continue' di atas berada di dalam `if arg:` sementara kode
            # daftarnya ditaruh SETELAH blok /role, jadi mengetik '/skills' polos jatuh
            # ke bawah dan dikirim ke model sebagai pertanyaan biasa.
            if not available_skills:
                console.print(
                    f"[dim]Belum ada skill. Letakkan file .md di {escape(os.path.join(SCRIPT_DIR, 'skills'))} "
                    f"atau di {escape(os.path.join(workspace_path, '.ajbot', 'skills'))}.[/dim]"
                )
                continue
            table = Table(title="Skill tersedia", show_lines=False)
            table.add_column("Nama", style="cyan")
            table.add_column("Status")
            table.add_column("Fungsi")
            for s in available_skills:
                if s.name in skill_state["forced"]:
                    status = "[green]dipaksa aktif[/green]"
                elif s.always:
                    status = "selalu"
                else:
                    status = "otomatis"
                table.add_row(s.name, status, s.description or "-")
            console.print(table)
            console.print(
                "[dim]Skill dimuat otomatis saat kata kuncinya muncul di permintaan Anda. "
                "Pakai /skill <nama> untuk memaksa aktif, /skill off untuk mematikan paksaan.[/dim]"
            )
            continue
        if low in ("/role", "/roles") or low.startswith("/role "):
            arg = user_input.split(maxsplit=1)[1].strip().lower() if " " in user_input else ""
            if arg in ("planner", "researcher", "coder", "reviewer"):
                agent = CodingAgent(provider=llm_provider, tool_registry=tool_registry, subagent_role=arg)
                console.print(f"[bold cyan]Ganti Peran Sub-Agent:[/bold cyan] [green]{agent.role.display_name}[/green]")
            else:
                current_role = agent.role.display_name if agent.role else "Coder Agent (Default)"
                console.print(f"[bold cyan]Peran Aktif:[/bold cyan] {current_role}")
                console.print("[dim]Penggunaan: /role <planner | researcher | coder | reviewer>[/dim]")
            continue

        if low in ("/mode", "/m") or low.startswith(("/mode ", "/m ")):
            arg = user_input.split(maxsplit=1)[1].strip().lower() if " " in user_input else ""
            if not arg:
                show_modes(sesi_mode.mode)
            elif arg == "next":
                set_mode(next_in_cycle(sesi_mode.mode))
            elif arg == "save":
                save_mode_setting(workspace_path, sesi_mode.mode)
            else:
                target = resolve_mode_name(arg)
                if target:
                    set_mode(target)
                else:
                    console.print(
                        f"[red]Mode '{escape(arg)}' tidak ada.[/red] "
                        f"[dim]Pilihan: {', '.join(MODES)}[/dim]"
                    )
            continue

        # `/plan` polos = pindah mode (MODE_SHORTCUTS); dengan argumen = kelola rencana.
        if low.startswith("/plan "):
            sub = user_input.split(maxsplit=2)
            aksi = sub[1].lower() if len(sub) > 1 else ""
            if aksi in ("run", "jalankan", "lanjut"):
                if siapkan_eksekusi_rencana(sub[2] if len(sub) > 2 else ""):
                    console.print("\n[bold magenta]AJ-Bot[/bold magenta]:")
                    jalankan_giliran()
            elif aksi == "status":
                tampilkan_status_rencana()
            else:
                console.print("[dim]Penggunaan: /plan (masuk mode plan) · /plan run <file.md> · "
                              "/plan status[/dim]")
            continue

        if low in MODE_SHORTCUTS:
            set_mode(MODES[MODE_SHORTCUTS[low]])
            continue

        # Frasa bahasa manusia ("auto mode on") diperiksa SETELAH semua slash command
        # dan SEBELUM pesan dikirim ke model: kalimatnya tidak pernah menghabiskan token
        # dan tidak mengotori riwayat percakapan.
        frasa = match_mode_phrase(user_input)
        if frasa:
            set_mode(MODES[frasa])
            continue

        if low == "/compact":
            if len(messages) < 4:
                console.print("[dim]Riwayat masih pendek — belum perlu diringkas.[/dim]")
                continue
            summary = compact_history(messages)
            before = len(messages)
            messages.clear()
            messages.append({"role": "user", "content": summary})
            skill_state["sent"] = set()
            console.print(Panel(summary, title="🗜 Ringkasan sesi", border_style="cyan"))
            console.print(
                f"[dim]{before} pesan → 1 ringkasan. Fakta terkunci dan daftar tugas tetap "
                f"utuh; detail hasil tool dibuang.[/dim]"
            )
            continue

        if low == "/context":
            stats = agent.last_stats or {}
            window = getattr(llm_provider, "context_window", 0)
            used = stats.get("context_used", 0)
            budget = stats.get("context_budget", 0)
            console.print(
                f"[dim]Window model aktif : {window} token ({active_model()})\n"
                f"Anggaran riwayat   : {budget} token\n"
                f"Terpakai giliran ini: {used} token"
                + (f" ({used / budget * 100:.0f}% anggaran)" if budget else "") + "\n"
                f"Dipangkas          : {stats.get('context_trimmed', 0)} unit\n"
                f"Fakta terkunci     : {len(todo_state.facts)}[/dim]"
            )
            if budget and used > budget * 0.85:
                console.print("[yellow]Riwayat mendekati batas — pertimbangkan /compact.[/yellow]")
            continue

        if low == "/todo":
            console.print(Panel(escape(todo_state.render()), title="📋 Task", border_style="cyan"))
            if todo_state.facts:
                console.print(Panel(todo_state.render_facts(),
                                    title="📌 Fakta terkunci", border_style="green"))
            continue
        if low == "/cost":
            stats = agent.last_stats or {}
            console.print(
                f"[dim]Giliran terakhir: {stats.get('iterations', 0)} iterasi, "
                f"{stats.get('tool_calls', 0)} pemanggilan tool. "
                f"Riwayat: {len(messages)} pesan.[/dim]"
            )
            if stats.get("prefill_s") or stats.get("gen_s"):
                console.print(
                    f"[dim]Waktu model  : prefill {stats['prefill_s']}s "
                    f"({stats.get('in_tokens', 0)} token masuk) + "
                    f"generate {stats['gen_s']}s ({stats.get('out_tokens', 0)} token keluar)[/dim]"
                )
            placement = gpu_placement(active_model()) if active_is_local() else None
            if placement:
                console.print(f"[dim]Penempatan   : {placement}[/dim]")
            continue
        if low == "/models":
            show_models()
            continue
        if low in ("/quota", "/kuota"):
            show_quota(router)
            continue
        if low == "/cwd":
            console.print(f"[dim]{workspace_path}[/dim]")
            continue
        if low == "/save":
            save_session(messages, workspace_path, model_name)
            console.print(f"[dim]Sesi disimpan ke {session_path()}[/dim]")
            continue
        if low == "/vision":
            console.print(
                f"[dim]Model utama : {active_model()} "
                f"({'bisa melihat gambar' if model_sees_images() else 'buta gambar'})\n"
                f"Model vision: {(blind_vision_model() if not model_sees_images() else vision_pick['model']) or '(tidak ada / tidak diperlukan)'}\n"
                f"Cara pakai  : /paste \\[instruksi]  •  /img <path> \\[instruksi]  •  "
                f"tulis path gambar langsung di kalimat[/dim]"
            )
            continue

        if not queue_user_message(user_input, pasted_images):
            continue

        console.print("\n[bold magenta]AJ-Bot[/bold magenta]:")
        jalankan_giliran()


if __name__ == "__main__":
    main()
