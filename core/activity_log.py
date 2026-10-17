"""
Log aktivitas AJ-Bot per workspace: `<workspace>/.ajbot/activity-log.md`.

Setiap kali aj-bot dijalankan, file ini dipastikan ada (dibuat bila belum), dan setiap
giliran ditambahkan satu entri: permintaan user, tool yang dipakai, file yang diubah,
kesalahan yang terjadi, dan hasil akhirnya. Saat sesi berikutnya dimulai, ringkasan
log — terutama KESALAHAN yang sudah pernah terjadi — ikut masuk system prompt, supaya
agent tidak mengulang jalan buntu yang sama dan tidak mengerjakan ulang pekerjaan yang
sudah selesai.

Berbeda dengan `memories.md` (skill opsional yang harus dipanggil model) dan
`remember_project` (fakta yang dipilih model), log ini ditulis oleh CLI sendiri, jadi
tidak bergantung pada model yang ingat untuk mencatat. Formatnya markdown biasa: user
boleh membaca, mengedit, atau menghapus entri yang keliru.
"""

import os
import re
from datetime import datetime

HEADER = (
    "# Log Aktivitas AJ-Bot\n\n"
    "Dicatat otomatis oleh aj-bot setiap giliran. Dibaca kembali di awal setiap sesi\n"
    "sebagai acuan: kesalahan yang tercatat di sini tidak boleh diulang, dan pekerjaan\n"
    "yang sudah selesai tidak perlu dikerjakan ulang. Boleh diedit atau dihapus manual.\n"
)

# Entri yang dipertahankan di disk. Lebih tua dari ini jarang relevan, dan file yang
# terus membesar membuat parsing di setiap startup makin lambat.
MAX_ENTRIES = 300
# Anggaran karakter yang disuntikkan ke system prompt.
PROMPT_BUDGET = 3500
RECENT_IN_PROMPT = 5
ERRORS_IN_PROMPT = 12

# Tool yang hasilnya menandakan file berubah (sama dengan core.agent.MUTATING_TOOLS).
WRITE_TOOLS = {"write_file", "edit_file"}


def log_path(workspace_path: str) -> str:
    # Variabel lingkungan dipakai test agar tidak menyentuh log milik user.
    override = os.environ.get("AJBOT_ACTIVITY_LOG")
    if override:
        return override
    return os.path.join(workspace_path, ".ajbot", "activity-log.md")


def ensure_log(workspace_path: str) -> str:
    """Membuat file log bila belum ada. Return path-nya ('' bila gagal ditulis)."""
    path = log_path(workspace_path)
    if os.path.isfile(path):
        return path
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(HEADER)
    except OSError:
        return ""
    return path


def _one_line(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(text)).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


class TurnRecorder:
    """Mengumpulkan apa yang terjadi dalam satu giliran, lalu menuliskannya ke log."""

    def __init__(self):
        self.reset("")

    def reset(self, request: str) -> None:
        self.request = request
        self.tools: dict[str, int] = {}
        self.files: list[str] = []
        self.errors: list[str] = []
        self._pending_args: dict = {}

    def tool_start(self, name: str, args: dict) -> None:
        self._pending_args = args or {}
        self.tools[name] = self.tools.get(name, 0) + 1

    def tool_denied(self, name: str, reason: str) -> None:
        self.add_error(f"{name} ditolak: {reason}")

    def tool_end(self, name: str, result: str) -> None:
        text = str(result)
        args = self._pending_args
        target = args.get("path") or args.get("file_path") or args.get("command") or ""
        label = f"{name}({_one_line(target, 80)})" if target else name

        failed = text.startswith(("Error", "Ditolak"))
        if name == "run_terminal_command":
            first = text.splitlines()[0] if text else ""
            failed = failed or not first.endswith(": 0")
        if failed:
            # Untuk perintah shell, "Exit Code: 1" saja tidak menjelaskan apa-apa; isi
            # stderr-lah yang membedakan satu kegagalan dari yang lain.
            if "RINGKASAN ERROR" in text:
                # Ringkasan dari tools/diagnostics.py sudah memuat file:baris tiap error.
                code = text.splitlines()[0]
                body = text.split("RINGKASAN ERROR", 1)[1].split("\nLANGKAH", 1)[0]
                text = f"{code}: RINGKASAN ERROR{body}"
            elif "--- stderr ---" in text:
                code = text.splitlines()[0]
                text = f"{code}: {text.split('--- stderr ---', 1)[1]}"
            self.add_error(f"{label} → {_one_line(text, 220)}")
        elif name in WRITE_TOOLS:
            path = args.get("path") or args.get("file_path")
            if path and path not in self.files:
                self.files.append(path)
        self._pending_args = {}

    def add_error(self, line: str) -> None:
        # Kesalahan identik dalam satu giliran (model mencoba hal yang sama berulang)
        # cukup dicatat sekali.
        if line not in self.errors:
            self.errors.append(line)

    def render(self, status: str, model: str, summary: str) -> str:
        icon = {"selesai": "✅", "dibatalkan": "⏹", "error": "❌"}.get(status, "•")
        if status == "selesai" and self.errors:
            icon = "⚠️"
        lines = [
            f"\n## {datetime.now().strftime('%Y-%m-%d %H:%M')} · {icon} {status}",
            f"- **Permintaan**: {_one_line(self.request, 300) or '(kosong)'}",
            f"- **Model**: {model}",
        ]
        if self.tools:
            used = ", ".join(f"{n} ×{c}" if c > 1 else n for n, c in self.tools.items())
            lines.append(f"- **Tool**: {used}")
        if self.files:
            lines.append(f"- **File diubah**: {', '.join(self.files)}")
        for err in self.errors[:8]:
            lines.append(f"- **Kesalahan**: {err}")
        if summary:
            lines.append(f"- **Hasil**: {_one_line(summary, 400)}")
        return "\n".join(lines) + "\n"

    def write(self, workspace_path: str, status: str, model: str, summary: str) -> None:
        if not self.request:
            return
        path = ensure_log(workspace_path)
        if not path:
            return
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(self.render(status, model, summary))
            _trim(path)
        except OSError:
            pass


def _split(raw: str) -> tuple[str, list[str]]:
    """Memisah header dan entri (setiap entri diawali '## ')."""
    parts = re.split(r"(?m)^(?=## )", raw)
    return parts[0], [p for p in parts[1:] if p.strip()]


def _trim(path: str) -> None:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()
    head, entries = _split(raw)
    if len(entries) <= MAX_ENTRIES:
        return
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "".join(entries[-MAX_ENTRIES:]))


def render_for_prompt(workspace_path: str) -> str:
    """Ringkasan log untuk system prompt: kesalahan unik + beberapa entri terakhir."""
    try:
        with open(log_path(workspace_path), "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return ""
    _, entries = _split(raw)
    if not entries:
        return ""

    # Kesalahan dikelompokkan supaya yang terjadi berulang kali terlihat sebagai pola,
    # bukan baris duplikat yang memakan anggaran prompt.
    counts: dict[str, int] = {}
    order: list[str] = []
    for entry in entries:
        for match in re.finditer(r"(?m)^- \*\*Kesalahan\*\*: (.+)$", entry):
            key = match.group(1).strip()
            if key not in counts:
                order.append(key)
            counts[key] = counts.get(key, 0) + 1
    recent_errors = order[-ERRORS_IN_PROMPT:]

    out = []
    if recent_errors:
        out.append("### Kesalahan yang sudah pernah terjadi — JANGAN diulang")
        for err in recent_errors:
            times = f" (terjadi {counts[err]}×)" if counts[err] > 1 else ""
            out.append(f"- {err}{times}")
    out.append("\n### Aktivitas terakhir")
    for entry in entries[-RECENT_IN_PROMPT:]:
        kept = [
            line for line in entry.strip().splitlines()
            if not line.startswith("- **Kesalahan**")
        ]
        out.append("\n".join(kept))

    text = "\n".join(out)
    if len(text) > PROMPT_BUDGET:
        text = text[:PROMPT_BUDGET] + "\n… (dipotong)"
    return text
