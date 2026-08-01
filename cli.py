import os
import sys
import json
import argparse
import subprocess
import base64
import platform
import shutil
import time
from datetime import datetime

from dotenv import load_dotenv

try:
    import readline  # noqa: F401  (mengaktifkan history & edit baris di input)
except ImportError:
    pass

from core import CodingAgent, OllamaProvider, OpenAIProvider
from core.config import OLLAMA_BASE_URL
from tools import get_default_registry, classify_command
from tools.todo_tools import state as todo_state
from tools.file_state import tracker as file_tracker

from rich.console import Console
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

console = Console()

SESSION_DIR = os.path.join(SCRIPT_DIR, ".sessions")
READ_ONLY_TOOLS = {
    "list_directory", "glob", "grep", "read_file", "search_code",
    "google_search", "stackoverflow_search", "semantic_search",
    "symbol_search", "todo_write",
}


# --------------------------------------------------------------------- utils

def get_clipboard_image_bytes(timeout_seconds: int = 2) -> bytes:
    """Best-effort pengambilan gambar dari clipboard (xclip/xsel/pngpaste/Pillow)."""
    try:
        if shutil.which("xclip"):
            for t in ("image/png", "image/jpeg", "image/jpg", "image/webp"):
                try:
                    p = subprocess.run(
                        ["xclip", "-selection", "clipboard", "-t", t, "-o"],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout_seconds,
                    )
                    if p.returncode == 0 and p.stdout:
                        return p.stdout
                except subprocess.TimeoutExpired:
                    pass
        if shutil.which("xsel"):
            for t in ("image/png", "image/jpeg", "image/jpg", "image/webp"):
                try:
                    p = subprocess.run(
                        ["xsel", "-b", "-t", t],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout_seconds,
                    )
                    if p.returncode == 0 and p.stdout:
                        return p.stdout
                except subprocess.TimeoutExpired:
                    pass
    except Exception:
        pass

    if platform.system() == "Darwin":
        if shutil.which("pngpaste"):
            try:
                p = subprocess.run(["pngpaste", "-"], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, timeout=timeout_seconds)
                if p.returncode == 0 and p.stdout:
                    return p.stdout
            except subprocess.TimeoutExpired:
                pass
        try:
            p = subprocess.run([sys.executable, "-c", (
                "from PIL import ImageGrab; import io, sys; im=ImageGrab.grabclipboard(); "
                "buf=io.BytesIO(); im.save(buf, 'PNG'); sys.stdout.buffer.write(buf.getvalue())"
            )], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout_seconds)
            if p.returncode == 0 and p.stdout:
                return p.stdout
        except Exception:
            pass

    raise RuntimeError(
        "Tidak dapat membaca gambar dari clipboard. Pasang salah satu: xclip / xsel (Linux), "
        "pngpaste atau Pillow (macOS). Contoh: sudo apt install xclip"
    )


def render_tool_result(name: str, result: str) -> None:
    """Menampilkan hasil tool dengan format yang enak dibaca (diff berwarna, dll)."""
    text = str(result)

    if text.startswith("Error") or text.startswith("Ditolak"):
        console.print(Panel(text[:1500], title=f"❌ {name}", border_style="red"))
        return

    if name == "todo_write":
        console.print(Panel(todo_state.render(), title="📋 Task", border_style="cyan"))
        return

    if name in ("edit_file", "write_file") and "\nDiff:\n" in text:
        header, diff = text.split("\nDiff:\n", 1)
        console.print(f"[green]{header.strip()}[/green]")
        console.print(Syntax(diff[:4000], "diff", theme="ansi_dark", word_wrap=False))
        return

    if name == "run_terminal_command":
        first = text.splitlines()[0] if text else ""
        failed = not first.endswith(": 0")
        snippet = text if len(text) <= 3000 else text[:3000] + "\n... (dipotong)"
        console.print(Panel(snippet, title=f"$ {name}",
                            border_style="red" if failed else "green"))
        return

    snippet = text if len(text) <= 1200 else text[:1200] + f"\n... (+{len(text) - 1200} karakter)"
    console.print(Panel(snippet, title=f"✅ {name}", border_style="dim"))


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


HELP_TEXT = """[bold cyan]AJ-Bot — Coding Agent CLI[/bold cyan]

[bold]Pemakaian[/bold]
  aj-bot                      Mode interaktif
  aj-bot "perbaiki bug X"     Sekali jalan (one-shot)

[bold]Opsi[/bold]
  -w, --workspace PATH   Direktori kerja (default: direktori sekarang)
  -p, --provider NAME    ollama | openrouter | nvidia (default: ollama)
  -m, --model NAME       Nama model
  -t, --temperature N    Temperature (default 0.1)
      --max-tokens N     Maksimum token output (default 4096)
      --max-iterations N Maksimum langkah agent per giliran (default 50)
      --safe             Minta konfirmasi untuk SETIAP perubahan file & perintah
      --yolo             Jalankan semuanya tanpa konfirmasi
      --no-extras        Nonaktifkan tool tambahan (web search, semantic index)
  -c, --continue         Lanjutkan sesi terakhir

[bold]Perintah dalam sesi[/bold]
  /help        Bantuan ini            /tools    Daftar tool yang aktif
  /clear       Kosongkan riwayat      /todo     Lihat daftar task
  /cost        Statistik giliran      /paste    Ambil gambar dari clipboard
  /save        Simpan sesi            /cwd      Lihat workspace
  exit, quit   Keluar

[bold]Yang bisa dilakukan[/bold]
  • Menganalisis & memperbaiki bug lintas file (baca kode dulu, bukan menebak)
  • Membuat fitur baru, refactor, dan menulis test
  • Menjalankan test/linter/build, membaca errornya, lalu memperbaiki sendiri
  • Menjelaskan bagian kode mana pun dengan rujukan file:baris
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


# ---------------------------------------------------------------------- args

def parse_args():
    parser = argparse.ArgumentParser(description="AJ-Bot Coding Agent CLI", add_help=False)
    parser.add_argument("prompt", nargs="*", default=None,
                        help="Prompt sekali jalan. Kosongkan untuk mode interaktif.")
    parser.add_argument("-w", "--workspace", default=".")
    parser.add_argument("-p", "--provider", choices=["ollama", "openrouter", "nvidia"], default="ollama")
    parser.add_argument("-m", "--model", default=None)
    parser.add_argument("-t", "--temperature", type=float, default=0.1)
    parser.add_argument("--max-tokens", type=int, default=4096)
    parser.add_argument("--max-iterations", type=int, default=50)
    parser.add_argument("--safe", action="store_true", help="Konfirmasi setiap aksi yang mengubah state")
    parser.add_argument("--yolo", action="store_true", help="Tanpa konfirmasi sama sekali")
    parser.add_argument("--no-extras", action="store_true")
    parser.add_argument("-c", "--continue", dest="resume", action="store_true")
    parser.add_argument("-l", "--lang", choices=["id", "en", "auto"], default="auto")
    parser.add_argument("-h", "--help", action="store_true")
    return parser.parse_args()


def build_provider(provider_name: str, model_name: str | None):
    if provider_name == "ollama":
        return OllamaProvider(OLLAMA_BASE_URL), model_name or "qwen2.5-coder:14b-instruct"
    if provider_name == "openrouter":
        api_key = os.getenv("OPENROUTER_API_KEY")
        if not api_key:
            console.print("[red]Error: OPENROUTER_API_KEY belum diset.[/red]")
            sys.exit(1)
        provider = OpenAIProvider(base_url="https://openrouter.ai/api/v1",
                                  api_key=api_key, provider_name="OpenRouter")
        return provider, model_name or "qwen/qwen-2.5-coder-32b-instruct"
    api_key = os.getenv("NVIDIA_API_KEY")
    if not api_key:
        console.print("[red]Error: NVIDIA_API_KEY belum diset.[/red]")
        sys.exit(1)
    provider = OpenAIProvider(base_url="https://integrate.api.nvidia.com/v1",
                              api_key=api_key, provider_name="NVIDIA NIM")
    return provider, model_name or "nvidia/llama-3.1-nemotron-70b-instruct"


# ---------------------------------------------------------------------- main

def main():
    args = parse_args()
    if args.help:
        console.print(HELP_TEXT)
        sys.exit(0)

    workspace_path = os.path.abspath(os.path.expanduser(args.workspace))
    if not os.path.isdir(workspace_path):
        console.print(f"[red]Error: workspace '{workspace_path}' tidak ada.[/red]")
        sys.exit(1)

    llm_provider, model_name = build_provider(args.provider, args.model)
    tool_registry = get_default_registry(include_extras=not args.no_extras)
    agent = CodingAgent(provider=llm_provider, tool_registry=tool_registry)

    # --- state UI streaming ---
    active_status: list = [None]
    approvals = {"always": set(), "denied_all": False}
    turn_stats = {"tools": 0, "started": 0.0}

    def stop_status():
        if active_status[0]:
            active_status[0].stop()
            active_status[0] = None

    def start_status(label="🤖 Berpikir..."):
        stop_status()
        active_status[0] = Status(f"[bold yellow]{label}[/bold yellow]", console=console)
        active_status[0].start()

    def needs_approval(name: str, tool_args: dict) -> str | None:
        """Mengembalikan alasan perlu konfirmasi, atau None jika boleh langsung jalan."""
        if args.yolo or name in approvals["always"]:
            return None
        if name in READ_ONLY_TOOLS:
            return None
        if name == "run_terminal_command":
            danger = classify_command(str(tool_args.get("command", "")))
            if danger:
                return f"perintah ini {danger}"
            return "menjalankan perintah shell" if args.safe else None
        if args.safe:
            return "mengubah file"
        return None

    def _emit(text: str):
        sys.stdout.write(text)
        sys.stdout.flush()

    stream_filter = StreamFilter(_emit)

    def on_chunk(delta: str):
        stop_status()
        stream_filter.feed(delta)

    def on_tool_start(name: str, tool_args: dict):
        stream_filter.flush()
        if stream_filter.printed_any:
            print()
        stream_filter.reset()
        stop_status()

        tool = tool_registry.get(name)
        summary = tool.preview(workspace_path, **tool_args) if tool else json.dumps(tool_args)[:120]
        console.print(f"[bold yellow]⏺ {name}[/bold yellow] [dim]{summary}[/dim]")

        reason = needs_approval(name, tool_args)
        if reason:
            console.print(Panel(
                f"[bold]{name}[/bold]\n{json.dumps(tool_args, ensure_ascii=False, indent=2)[:900]}\n\n"
                f"[yellow]Perlu konfirmasi: {reason}.[/yellow]",
                title="🔐 Izin diperlukan", border_style="yellow",
            ))
            try:
                choice = Prompt.ask(
                    "[bold]Jalankan?[/bold] [y]a / [t]idak / [s]elalu untuk tool ini",
                    choices=["y", "t", "s"], default="y",
                )
            except (KeyboardInterrupt, EOFError):
                choice = "t"
            if choice == "t":
                console.print("[red]Dibatalkan.[/red]")
                return False
            if choice == "s":
                approvals["always"].add(name)

        turn_stats["tools"] += 1
        start_status(f"🔧 {name}...")
        return True

    def on_tool_end(name: str, result: str):
        stop_status()
        render_tool_result(name, result)
        start_status()

    # --- riwayat percakapan ---
    messages: list[dict] = []
    if args.resume:
        messages = load_session()
        if messages:
            console.print(f"[dim]Melanjutkan sesi terakhir ({len(messages)} pesan).[/dim]")

    def run_turn() -> bool:
        """Menjalankan satu giliran agent. Return False bila dibatalkan user."""
        turn_stats["tools"] = 0
        turn_stats["started"] = time.time()
        stream_filter.reset()
        start_status()
        try:
            new_messages = agent.run(
                messages=messages,
                model=model_name,
                workspace_path=workspace_path,
                temperature=args.temperature,
                max_tokens=args.max_tokens,
                max_iterations=args.max_iterations,
                on_chunk=on_chunk,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end,
            )
            messages.extend(new_messages)
            stream_filter.flush()
            print()
            return True
        except KeyboardInterrupt:
            console.print("\n[yellow]⏹ Dihentikan. Riwayat sampai titik ini tetap tersimpan.[/yellow]")
            return False
        except Exception as e:
            console.print(f"\n[red]Error: {type(e).__name__}: {e}[/red]")
            return False
        finally:
            stop_status()
            save_session(messages, workspace_path, model_name)

    def attach_clipboard_image() -> bool:
        try:
            img = get_clipboard_image_bytes()
        except Exception as e:
            console.print(f"[red]Gagal mengambil gambar: {e}[/red]")
            return False
        b64 = base64.b64encode(img).decode("utf-8")
        messages.append({"role": "user", "content": [
            {"type": "text", "text": "[gambar dari clipboard]"},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ]})
        console.print("[dim]Gambar dari clipboard dilampirkan.[/dim]")
        return True

    # ------------------------------------------------------------ one-shot
    prompt_text = " ".join(args.prompt) if args.prompt else ""
    if prompt_text.strip():
        if prompt_text.strip().lower() in ("/paste", "/paste-image", "/pastepng"):
            if not attach_clipboard_image():
                sys.exit(1)
        else:
            messages.append({"role": "user", "content": prompt_text})
        run_turn()
        return

    # ---------------------------------------------------------- interaktif
    console.print(Panel(
        f"Workspace : [bold green]{workspace_path}[/bold green]\n"
        f"Provider  : [bold]{args.provider}[/bold]\n"
        f"Model     : [bold cyan]{model_name}[/bold cyan]\n"
        f"Tools     : [bold]{len(tool_registry.get_all())}[/bold] aktif"
        f"{'  [red](YOLO: tanpa konfirmasi)[/red]' if args.yolo else ''}"
        f"{'  [yellow](SAFE: konfirmasi tiap aksi)[/yellow]' if args.safe else ''}\n"
        f"Ketik [bold cyan]/help[/bold cyan] untuk bantuan, [bold red]exit[/bold red] untuk keluar.",
        title="🤖 AJ-Bot Coding Agent", border_style="green",
    ))

    while True:
        try:
            user_input = Prompt.ask("\n[bold blue]You[/bold blue]").strip()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Sampai jumpa![/yellow]")
            break

        if not user_input:
            continue

        low = user_input.lower()

        if low in ("exit", "quit", "keluar", "/exit", "/quit"):
            save_session(messages, workspace_path, model_name)
            console.print("[yellow]Sampai jumpa![/yellow]")
            break
        if low in ("/help", "--help", "-h", "help", "bantuan"):
            console.print(HELP_TEXT)
            continue
        if low == "/clear":
            messages.clear()
            todo_state.items.clear()
            file_tracker.reset()
            console.print("[dim]Riwayat dikosongkan.[/dim]")
            continue
        if low == "/tools":
            table = Table(title="Tools aktif", show_lines=False)
            table.add_column("Nama", style="cyan")
            table.add_column("Fungsi")
            for t in tool_registry.get_all():
                table.add_row(t.name, t.description.split(".")[0])
            console.print(table)
            continue
        if low == "/todo":
            console.print(Panel(todo_state.render(), title="📋 Task", border_style="cyan"))
            continue
        if low == "/cost":
            stats = agent.last_stats or {}
            console.print(
                f"[dim]Giliran terakhir: {stats.get('iterations', 0)} iterasi, "
                f"{stats.get('tool_calls', 0)} pemanggilan tool. "
                f"Riwayat: {len(messages)} pesan.[/dim]"
            )
            continue
        if low == "/cwd":
            console.print(f"[dim]{workspace_path}[/dim]")
            continue
        if low == "/save":
            save_session(messages, workspace_path, model_name)
            console.print(f"[dim]Sesi disimpan ke {session_path()}[/dim]")
            continue
        if low in ("/paste", "/paste-image", "/pastepng"):
            if not attach_clipboard_image():
                continue
        else:
            messages.append({"role": "user", "content": user_input})

        console.print("\n[bold magenta]AJ-Bot[/bold magenta]:")
        run_turn()


if __name__ == "__main__":
    main()
