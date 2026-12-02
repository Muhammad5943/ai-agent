import os
import re
import shutil
import subprocess
import time

from core.secret_files import scrubbed_env

from tools.base import BaseTool, truncate_output
from tools.diagnostics import summarize

SIGPIPE_EXIT = 141

# Pola perintah yang berpotensi merusak / tidak bisa dibatalkan.
# Dipakai oleh layer permission di CLI untuk minta konfirmasi user.
# `rm` hanya dikenali di posisi perintah (awal, setelah ; & | ( atau kutip, atau setelah
# sudo/xargs/...), sehingga `git rm` — yang masih bisa dipulihkan dari index — dan kata
# yang kebetulan berakhiran "rm" tidak ikut.
_CMD_POS = r"(?:^|[;&|(`'\"]\s*|\b(?:sudo|xargs|nohup|time|exec|command)\s+)"

DANGEROUS_PATTERNS: list[tuple[str, str]] = [
    # Flag harus benar-benar flag (token berawalan '-'). Pola lama `-?[a-zA-Z]*[rf]`
    # menganggap `rm buffer.txt` paksa (kata "buf" berakhir 'f') tetapi meloloskan
    # `rm notes.txt` sama sekali.
    (_CMD_POS + r"rm\s+(?:\S+\s+)*?(?:-[a-zA-Z]*[rRf][a-zA-Z]*|--recursive|--force)(?:\s|$)",
     "menghapus file/direktori secara rekursif atau paksa"),
    # `rm` tanpa flag sama permanennya untuk file yang belum di-commit. Tanpa pola ini,
    # model yang ditolak saat `rm -f x` cukup mengulang `rm x` dan lolos di mode auto
    # (uji bidding 24 Okt 2026).
    (_CMD_POS + r"(?:rm|unlink|shred)\s+\S", "menghapus file secara permanen"),
    (r"\bsudo\b", "menjalankan perintah sebagai root"),
    (r"\bmkfs(\.|\s)", "memformat filesystem"),
    (r"\bdd\s+if=", "menulis langsung ke device/disk"),
    (r">\s*/dev/(sd|nvme|hd)", "menulis langsung ke disk"),
    (r"\bchmod\s+(-R\s+)?777\b", "membuka izin file sepenuhnya"),
    (r"\bgit\s+(push\s+.*--force|push\s+-f\b)", "force push ke remote"),
    (r"\bgit\s+reset\s+--hard\b", "membuang perubahan lokal permanen"),
    (r"\bgit\s+clean\s+-[a-zA-Z]*f", "menghapus file untracked"),
    (r"\b(shutdown|reboot|halt|poweroff)\b", "mematikan/merestart sistem"),
    (r"\bkill(all)?\s+-9\b", "membunuh proses secara paksa"),
    (r":\(\)\s*\{.*\}\s*;\s*:", "fork bomb"),
    (r"\bcurl\b[^|]*\|\s*(ba)?sh", "mengeksekusi script dari internet langsung"),
    (r"\bwget\b[^|]*\|\s*(ba)?sh", "mengeksekusi script dari internet langsung"),
    (r"\b(npm|yarn|pnpm)\s+publish\b", "mempublikasikan package"),
    (r"\bdocker\s+(system\s+prune|rm\s+-f)", "menghapus resource docker"),
    (r"\bDROP\s+(TABLE|DATABASE)\b", "menghapus tabel/database"),
]


def classify_command(command: str) -> str | None:
    """
    Mengembalikan alasan bahaya jika perintah cocok pola berisiko, atau None jika aman.
    """
    if not command:
        return None
    for pattern, reason in DANGEROUS_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            return reason
    return None


# Alasan (kolom kedua DANGEROUS_PATTERNS) yang efeknya TIDAK BISA DIBATALKAN, atau yang
# menyentuh dunia di luar workspace ini. Mode `auto` tetap berhenti dan bertanya di sini;
# hanya mode `bypass` (alias --yolo) yang melewatinya.
#
# Dua pola SENGAJA tidak masuk daftar karena masih bisa diperbaiki setelah terjadi:
# "membuka izin file sepenuhnya" (chmod 777) dan "membunuh proses secara paksa" (kill -9).
HARD_STOP_REASONS: set[str] = {
    "menghapus file/direktori secara rekursif atau paksa",
    "menghapus file secara permanen",
    "menjalankan perintah sebagai root",
    "memformat filesystem",
    "menulis langsung ke device/disk",
    "menulis langsung ke disk",
    "force push ke remote",
    "membuang perubahan lokal permanen",
    "menghapus file untracked",
    "mematikan/merestart sistem",
    "fork bomb",
    "mengeksekusi script dari internet langsung",
    "mempublikasikan package",
    "menghapus resource docker",
    "menghapus tabel/database",
}


def classify_hard_stop(command: str) -> str | None:
    """
    Alasan bahaya yang TIDAK BISA DIBATALKAN, atau None.

    Dipakai lapisan izin untuk membedakan "berisiko" dari "tidak ada jalan pulang".
    Terikat pada teks alasan di DANGEROUS_PATTERNS, jadi mengubah teks itu akan
    diam-diam melepas rem — test_permissions.py menjaganya (test_hard_stop_reasons_valid).
    """
    reason = classify_command(command)
    return reason if reason in HARD_STOP_REASONS else None


# `perintah &` yang output-nya tidak diarahkan tetap memegang pipa stdout milik tool, jadi
# subprocess.run menunggu sampai proses background itu SELESAI — untuk dev server artinya
# timeout. Eval s16 (23 Nov 2026): `npm run dev -- --port 5173 &` tertahan 30 detik.
_BG_LINE = re.compile(r"(?<![&|>])&[ \t]*$")
_DEV_SERVER = re.compile(r"\b(run\s+(dev|start|serve)|vite|next\s+dev|nuxt\s+dev|"
                         r"webpack\s+serve|ng\s+serve)\b")


# Baris background berupa list/pipe: `cd x && cargo run > a.log &` mem-background SUBSHELL
# list itu, dan redirect hanya kena perintah terakhir — subshell-nya tetap memegang pipa stdout
# tool sampai cargo selesai (revisi #8, eval s28: tertahan 120 s; diukur 5,03 s vs 0,02 s
# untuk `sleep 5`). Seluruh list harus dibungkus `{ …; }` lalu dialihkan.
_LIST_OP = re.compile(r"&&|\|\||;|(?<![|>])\|(?!\|)")


def detach_background(command: str) -> tuple[str, list[str]]:
    """
    Lepaskan tiap baris `... &` dari pipa output tool; output-nya ke log di .ajbot/.
    Baris sederhana yang sudah punya redirect dibiarkan. (perintah, log).
    """
    logs: list[str] = []
    lines = command.split("\n")
    for i, line in enumerate(lines):
        if not _BG_LINE.search(line):
            continue
        body = _BG_LINE.sub("", line).rstrip().rstrip(";").rstrip()
        is_list = bool(_LIST_OP.search(body))
        if ">" in body and not is_list:
            continue
        log = os.path.join(".ajbot", f"bg-{int(time.time() * 1000)}-{len(logs)}.log")
        if is_list:
            lines[i] = f"{{ {body}; }} < /dev/null > {log} 2>&1 &"
        else:
            lines[i] = f"{body} < /dev/null > {log} 2>&1 &"
        logs.append(log)
    if logs:
        lines.insert(0, "mkdir -p .ajbot")
    return "\n".join(lines), logs


class RunTerminalCommandTool(BaseTool):
    @property
    def name(self) -> str:
        return "run_terminal_command"

    @property
    def description(self) -> str:
        return (
            "Menjalankan perintah shell di workspace (git, npm, pytest, python, composer, dll). "
            "Gunakan untuk menjalankan test, linter, build, dan memeriksa hasil perubahan kode. "
            "JANGAN gunakan untuk mencari file atau isi file — pakai 'glob' dan 'grep' yang lebih cepat, "
            "dan jangan pakai `cat`/`sed`/`echo >` untuk baca/tulis file — pakai read_file/write_file/edit_file. "
            "Perintah dijalankan dari direktori workspace; gabungkan dengan '&&' bila perlu pindah direktori."
        )

    @property
    def mutates(self) -> bool:
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Perintah shell lengkap yang ingin dijalankan.",
                },
                "timeout": {
                    "type": "integer",
                    "description": "Batas waktu dalam detik (default 120, maksimum 600).",
                },
                "description": {
                    "type": "string",
                    "description": "Penjelasan singkat 5-10 kata tentang tujuan perintah ini.",
                },
            },
            "required": ["command"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        cmd = kwargs.get("command", "?")
        return cmd if len(cmd) <= 120 else cmd[:117] + "..."

    def execute(self, workspace_path: str, **kwargs) -> str:
        command = kwargs.get("command") or kwargs.get("cmd") or kwargs.get("shell_command")
        if not command:
            return "Error: parameter 'command' wajib diisi."
        command, bg_logs = detach_background(command)

        try:
            timeout = int(kwargs.get("timeout") or 120)
        except (TypeError, ValueError):
            timeout = 120
        timeout = max(1, min(timeout, 600))

        try:
            workspace_abs = os.path.abspath(os.path.expanduser(workspace_path))
            executable = shutil.which("bash")
            # pipefail: `bun test | head -50` dulu melaporkan Exit Code 0 walau test-nya
            # gagal — status yang dilihat model adalah milik `head`. Model lalu mengira
            # perintahnya sukses dan mengulang-ulang tanpa memahami kenapa hasilnya aneh.
            script = f"set -o pipefail\n{command}" if executable else command
            result = subprocess.run(
                script,
                shell=True,
                cwd=workspace_abs,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                timeout=timeout,
                executable=executable,
                # Tanpa API key milik AJ-Bot (revisi #5 F0): script proyek tidak butuh
                # key provider LLM kita, dan model bisa mencetaknya lewat script apa pun.
                env=scrubbed_env(),
            )
        except subprocess.TimeoutExpired:
            return (
                f"Error: perintah melebihi batas waktu {timeout} detik dan dihentikan.\n"
                f"Untuk proses lama, naikkan 'timeout' atau jalankan di background (mis. tambahkan '&' "
                f"dan arahkan output ke file log)."
            )
        except Exception as e:
            return f"Error: Gagal menjalankan perintah terminal: {e}"

        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()

        # Ringkasan dihitung dari output UTUH, sebelum truncate_output membuang bagian
        # tengahnya — error yang jatuh di bagian terpotong tetap tercantum di sini.
        summary = (summarize(f"{stdout}\n{stderr}", workspace_abs)
                   if result.returncode not in (0, SIGPIPE_EXIT) else "")
        # Dengan ringkasan di depan, output mentah tinggal rujukan detail; memotongnya
        # lebih pendek menghemat context tanpa kehilangan daftar error.
        out_limit, err_limit = (6000, 6000) if summary else (20000, 10000)

        parts = [f"Exit Code: {result.returncode}"]
        if bg_logs:
            parts.append(
                "Proses background berjalan; output-nya diarahkan ke "
                + ", ".join(bg_logs) + " (baca dengan read_file atau `tail`)."
                + (" Untuk dev server frontend pakai tool `dev_server` — ia memberi URL dan "
                   "tidak perlu dinyalakan ulang setelah edit." if _DEV_SERVER.search(command)
                   else ""))
        if result.returncode == SIGPIPE_EXIT and "|" in command:
            parts.append(
                "(141 = SIGPIPE: perintah di hilir pipe — mis. head — berhenti membaca lebih "
                "dulu. Ini BUKAN tanda perintah utamanya gagal; jalankan tanpa pipe bila "
                "butuh exit code-nya.)"
            )
        if summary:
            parts.append(f"\n{summary}")
        if stdout:
            parts.append(f"\n--- stdout ---\n{truncate_output(stdout, limit=out_limit)}")
        if stderr:
            parts.append(f"\n--- stderr ---\n{truncate_output(stderr, limit=err_limit)}")
        if not stdout and not stderr:
            parts.append("\n(tidak ada output)")
        if result.returncode not in (0, SIGPIPE_EXIT) and not summary:
            parts.append(
                "\n\n[Perintah gagal. Analisis pesan error di atas, perbaiki penyebabnya, lalu jalankan ulang.]"
            )
        return "\n".join(parts)


class ToolRegistry:
    """Registry class untuk mengelola semua tools yang tersedia."""

    def __init__(self):
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool = None, **kwargs):
        """
        Mendaftarkan tool.

        Dua bentuk pemakaian:
            registry.register(MyTool())                              # instance BaseTool
            registry.register(name=..., func=..., description=...)   # fungsi Python biasa
        """
        if tool is None:
            if "name" not in kwargs or "func" not in kwargs:
                raise TypeError("register() butuh instance BaseTool, atau kwargs 'name' dan 'func'.")
            from tools.base import FunctionTool

            tool = FunctionTool(
                name=kwargs["name"],
                func=kwargs["func"],
                description=kwargs.get("description", kwargs["name"]),
                required=kwargs.get("required"),
                optional=kwargs.get("optional"),
                param_schema=kwargs.get("parameters"),
                mutates=kwargs.get("mutates", False),
            )
        self._tools[tool.name] = tool
        return tool

    def unregister(self, name: str) -> BaseTool | None:
        """
        Membuang satu tool dari registry, mengembalikan yang dibuang (None bila tak ada).

        Dipakai saat sebuah mode izin melarang seluruh kategori tool: menghilangkan
        tool-nya dari daftar lebih murah daripada membiarkan model memanggilnya lalu
        ditolak berulang kali — sekaligus menghemat token skema tool.
        """
        return self._tools.pop(name, None)

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def get_all(self) -> list[BaseTool]:
        return list(self._tools.values())

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def to_openai_tools(self) -> list[dict]:
        return [tool.to_openai_tool() for tool in self.get_all()]
