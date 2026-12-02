"""
Lapisan izin AJ-Bot: satu tempat yang memutuskan boleh / tanya / tolak.

Modul ini SENGAJA tidak tahu apa-apa soal rich, argparse, atau input user. Ia menerima
fakta (nama tool, argumennya, mode yang sedang aktif) dan mengembalikan putusan. Semua
interaksi — panel konfirmasi, Prompt.ask, ingatan "selalu izinkan" — tetap milik cli.py.

Pemisahan itu yang membuat seluruh matriks mode bisa diuji tanpa jaringan dan tanpa
menyentuh satu pun file sungguhan (lihat test_permissions.py).
"""

import os
import re
from dataclasses import dataclass
from enum import Enum

from core.secret_files import is_secret_path, shell_secret_reason
from core.shell_policy import SYSTEM_TOOLS as _SYSTEM_TOOLS, classify_shell, segments as _segments, workspace_too_broad
from tools.database_tools import classify_db_call
from tools.terminal_tools import classify_command, classify_hard_stop


class Decision(str, Enum):
    ALLOW = "allow"   # jalankan tanpa bertanya
    ASK = "ask"       # tanya user dulu
    DENY = "deny"     # tolak, dan JANGAN tanya user (plan mode)


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    reason: str = ""
    # sticky=False berarti jawaban "s" (selalu izinkan) tidak boleh berlaku untuk
    # putusan ini. Dipakai untuk aksi tanpa undo: sekali diizinkan selamanya berarti
    # hilangnya satu-satunya perlindungan yang kita punya.
    sticky: bool = True

    @property
    def allowed(self) -> bool:
        return self.decision is Decision.ALLOW


@dataclass(frozen=True)
class Mode:
    id: str
    label: str          # tampil di banner & prompt, mis. "⚡ Auto"
    hint: str           # satu baris untuk /mode dan /help
    edits: Decision     # write_file, edit_file, remember_project
    # Tidak ada kolom db_write: query tulis DITOLAK di semua mode (classify_protected_config).
    shell: Decision     # perintah shell yang TIDAK cocok pola bahaya
    db_read: Decision
    dangerous_shell: Decision = Decision.ASK   # cocok DANGEROUS_PATTERNS
    hard_stop: Decision = Decision.ASK         # subset yang tidak bisa dibatalkan
    style: str = "dim"  # warna rich untuk banner & prompt


_A, _K, _D = Decision.ALLOW, Decision.ASK, Decision.DENY

MODES: dict[str, Mode] = {
    "plan": Mode(
        "plan", "📋 Plan",
        "Hanya membaca & menyusun rencana — semua penulisan ditolak.",
        edits=_D, shell=_K, db_read=_A,
        dangerous_shell=_D, hard_stop=_D, style="cyan",
    ),
    "manual": Mode(
        "manual", "🔒 Manual",
        "Konfirmasi untuk SETIAP aksi yang mengubah state.",
        edits=_K, shell=_K, db_read=_K, style="yellow",
    ),
    "normal": Mode(
        "normal", "⚖ Normal",
        "Konfirmasi untuk perubahan file & perintah berisiko.",
        edits=_K, shell=_A, db_read=_A, style="green",
    ),
    "accept-edits": Mode(
        "accept-edits", "✏ Auto Accept",
        "Edit file langsung jalan; shell berisiko tetap ditanya.",
        edits=_A, shell=_A, db_read=_A, style="blue",
    ),
    "auto": Mode(
        "auto", "⚡ Auto",
        "Tanpa konfirmasi. Hanya berhenti pada aksi yang tidak bisa dibatalkan.",
        edits=_A, shell=_A, db_read=_A, style="magenta",
    ),
    "bypass": Mode(
        "bypass", "☠ Bypass",
        "Tanpa rem di dalam proyek. Batas proyek & database baca-saja tetap berlaku.",
        edits=_A, shell=_A, db_read=_A,
        dangerous_shell=_A, hard_stop=_A, style="red",
    ),
}

DEFAULT_MODE = "normal"

# Urutan siklus untuk "/mode next" (dan Shift+Tab). `bypass` dan `manual` sengaja TIDAK
# ikut siklus: mode tanpa rem harus diminta dengan sengaja, bukan kesampaian karena
# menekan tab sekali terlalu banyak — dan mode tersibuk tidak layak dilewati berulang
# saat orang hanya ingin berpindah antara plan dan auto.
CYCLE = ["normal", "accept-edits", "auto", "plan"]

MUTATING_FILE_TOOLS = {"write_file", "edit_file", "remember_project"}
SHELL_TOOLS = {"run_terminal_command", "run_tests", "reproduce_bug"}


def resolve(name: str) -> Mode | None:
    """Mencari mode dari id atau alias yang biasa diketik orang."""
    key = (name or "").strip().lower().replace("_", "-")
    aliases = {
        "safe": "manual",
        "yolo": "bypass",
        "accept": "accept-edits",
        "acceptedits": "accept-edits",
        "accept-edit": "accept-edits",
        "auto-accept": "accept-edits",
        "default": "normal",
    }
    return MODES.get(aliases.get(key, key))


def next_in_cycle(current: Mode) -> Mode:
    """Mode berikutnya dalam siklus. Mode di luar siklus melompat ke awal siklus."""
    try:
        idx = CYCLE.index(current.id)
    except ValueError:
        return MODES[CYCLE[0]]
    return MODES[CYCLE[(idx + 1) % len(CYCLE)]]


# ------------------------------------------------- konfigurasi Claude: terlarang
#
# 17 Oktober 2026, mode bypass: cargo memanggil `cc` untuk linking, tetapi yang
# ketemu duluan di PATH adalah ~/.local/bin/cc — launcher profil Claude Code. Agent
# "memperbaikinya" dengan membuat ~/.claude-profiles/-m64 lalu memindahkan launcher
# itu ke cc.bak, sehingga alias claude-company/claude-self rusak. Konfigurasi Claude
# (akun, login, settings, MCP, launcher) bukan bagian dari proyek mana pun, jadi
# agent DILARANG mengubahnya di semua mode — termasuk bypass, dan tanpa opsi
# "izinkan": user yang memang perlu mengubahnya bisa melakukannya sendiri.

# Komponen path yang menandai wilayah Claude, di mana pun letaknya (home, proyek,
# relatif). '.claude.json' juga mencakup file sementara/backup-nya.
_CLAUDE_COMPONENT = re.compile(r"^(\.claude|\.claude-profiles|\.claude\.json.*|CLAUDE_CONFIG_DIR)$")
# Pasangan direktori induk/anak yang hanya terlarang bersama induknya.
_CLAUDE_NESTED = (
    (".config", "claude"),
    (".local/share", "claude"),     # biner per versi
    (".local/state", "claude"),
)
_CLAUDE_LAUNCHER = re.compile(r"(^|/)\.local/bin/claude[^/]*$")
# Pola yang sama untuk teks perintah shell. Batas kiri mencegah 'foo.claude' ikut kena.
_CLAUDE_IN_SHELL = re.compile(
    r"(^|[\s/'\"=:])("
    r"\.claude(-profiles)?(/|$|[\s'\";|&)])"
    r"|\.claude\.json"
    r"|\.config/claude\b|\.local/(share|state)/claude\b|\.local/bin/claude"
    r"|CLAUDE_CONFIG_DIR"
    r")"
)
# Perintah yang aman walau menyebut path Claude/startup shell. SENGAJA lebih sempit dari
# shell_policy.READ_ONLY_COMMANDS: `sed -i`, `find -delete`, `kill` tidak ada di sini.
_READ_ONLY_COMMANDS = {
    "cat", "ls", "head", "tail", "less", "stat", "file", "wc", "grep", "rg",
    "readlink", "realpath", "which", "type", "echo", "printf", "pwd", "cd",
    "test", "[", "du", "diff", "jq", "tree", "env", "printenv", "claude",
    "source", ".",
}

# ------------------------------------------- startup shell & sistem Ubuntu: terlarang
#
# Permintaan user setelah insiden 17 Okt: ~/.zshrc, ~/.bashrc dan konfigurasi sistem
# juga dikunci. Startup shell dibaca SETIAP terminal yang dibuka — alias atau PATH yang
# salah di sana merusak semua alat user sekaligus (claude-company ikut lewat .zshrc).
# Sistem: insiden yang sama mencoba `apt-get install build-essential`; gagal hanya
# karena tidak ada root. Yang dikunci: semua jalan naik ke root, pengelola paket,
# layanan, dan penulisan ke direktori sistem. MEMBACA tetap boleh (cat /etc/os-release,
# apt list, systemctl status) — tanpa itu agent tidak bisa mendiagnosis apa pun.

# Hanya di home: proyek boleh punya docker/.bashrc sendiri. Cadangan (.zshrc.bak, dsb.)
# ikut terkunci supaya "pulihkan dari backup" pun lewat tangan user.
#
# `.bash_*` dikunci seluruhnya (history, completion, sessions/, ...), bukan hanya nama
# yang dikenal: permintaan user 23 Okt — semua itu dianggap konfigurasi inti laptop.
_SHELL_RC = re.compile(
    r"^\.(zshrc|zshenv|zprofile|zlogin|zlogout|bashrc|bash_[\w.\-]+"
    r"|profile|p10k\.zsh|inputrc)([.\-_~].*)?$"
)
_SHELL_RC_DIRS = (".oh-my-zsh/custom", ".config/environment.d")
_SHELL_RC_IN_SHELL = re.compile(
    r"(^|[\s/'\"=:])\.(zshrc|zshenv|zprofile|zlogin|zlogout|bashrc|bash_[\w.\-]+"
    r"|profile|p10k\.zsh|inputrc)\b"
    r"|\.oh-my-zsh/custom|\.config/environment\.d"
)
_SYSTEM_ROOTS = ("/etc", "/usr", "/boot", "/bin", "/sbin", "/lib", "/lib32", "/lib64",
                 "/opt", "/snap", "/var/lib", "/var/cache", "/sys", "/proc")

# Naik ke root: tidak ada versi "baca saja" yang perlu agent.
_PRIVILEGED = {"sudo", "pkexec", "su", "doas", "run0"}
# Penulis file: target = argumen terakhir (cp/mv/ln/rsync/install) atau semua argumen.
_WRITE_LAST_ARG = {"cp", "mv", "ln", "rsync", "install"}
_WRITE_ANY_ARG = {"rm", "rmdir", "unlink", "chmod", "chown", "chgrp", "touch", "mkdir",
                  "truncate", "tee", "shred", "setfacl", "chattr"}


def _normalize(path: str, workspace: str = "") -> str:
    expanded = os.path.expanduser(os.path.expandvars(str(path)))
    if workspace and not os.path.isabs(expanded):
        expanded = os.path.join(workspace, expanded)
    return os.path.normpath(expanded)


def _protected_path(path: str, workspace: str = "") -> bool:
    if not path:
        return False
    norm = _normalize(path, workspace)
    parts = norm.split(os.sep)
    if any(_CLAUDE_COMPONENT.match(p) for p in parts):
        return True
    for parent, child in _CLAUDE_NESTED:
        if f"/{parent}/{child}/" in norm + "/":
            return True
    if _CLAUDE_LAUNCHER.search(norm):
        return True
    # Profil yang ditunjuk CLAUDE_CONFIG_DIR bisa saja di luar nama-nama di atas.
    custom = os.environ.get("CLAUDE_CONFIG_DIR")
    return bool(custom) and (norm + "/").startswith(os.path.normpath(custom) + "/")


def _shell_rc_path(path: str, workspace: str = "") -> bool:
    """
    Apakah path ini startup shell di home — langsung, di dalam folder seperti
    ~/.bash_sessions/, atau LEWAT SYMLINK. Yang terakhir penting: symlink `link_rc`
    di dalam proyek yang menunjuk ke ~/.bashrc lolos dari pemeriksaan nama, padahal
    menulis ke sana menulis ke ~/.bashrc.
    """
    if not path:
        return False
    norm = _normalize(path, workspace)
    home = os.path.realpath(os.path.expanduser("~"))
    for candidate in {norm, os.path.realpath(norm)}:
        rel = os.path.relpath(candidate, home)
        if rel.startswith(".."):
            continue
        if _SHELL_RC.match(rel.split(os.sep)[0]):
            return True
        if any((rel + "/").startswith(d + "/") for d in _SHELL_RC_DIRS):
            return True
    return False


def _system_path(path: str, workspace: str = "") -> bool:
    if not path:
        return False
    norm = _normalize(path, workspace)
    return any(norm == r or norm.startswith(r + "/") for r in _SYSTEM_ROOTS)


def _shell_touches_claude(command: str) -> bool:
    return _shell_mentions_and_writes(command, _CLAUDE_IN_SHELL, os.environ.get("CLAUDE_CONFIG_DIR"))


def _shell_touches_rc(command: str, workspace: str = "") -> bool:
    if _shell_mentions_and_writes(command, _SHELL_RC_IN_SHELL):
        return True
    # Symlink ke startup shell: namanya tidak menyebut .bashrc sama sekali, jadi
    # dicek lewat tujuan symlink tiap kata yang berupa path yang ada.
    text = command.replace("${HOME}", "~").replace("$HOME", "~")
    for word in re.findall(r"[^\s'\"<>|;&()]+", text):
        full = _normalize(word, workspace)
        if os.path.islink(full) or os.path.islink(os.path.dirname(full)):
            if _shell_rc_path(full) and _shell_mentions_and_writes(command, re.compile(re.escape(word))):
                return True
    return False


def _shell_mentions_and_writes(command: str, pattern: re.Pattern, literal: str | None = None) -> bool:
    """Perintah yang menyebut wilayah terlarang dan bukan sekadar membacanya."""
    text = command.replace("${HOME}", "~").replace("$HOME", "~")
    if not pattern.search(text) and not (literal and literal in command):
        return False
    # Redirect ke mana pun dalam perintah yang menyebut path terlarang dianggap menulis.
    if re.search(r"(^|[^<>&0-9])>>?|\btee\b", text):
        return True
    return any(words[0] not in _READ_ONLY_COMMANDS for words in _segments(text))


def _shell_changes_system(command: str) -> str | None:
    """Alasan bila perintah mengubah sistem Ubuntu, atau None."""
    roots = "|".join(re.escape(r) for r in _SYSTEM_ROOTS)
    if re.search(rf">>?\s*['\"]?({roots})(/|['\"\s]|$)", command):
        return "menulis ke direktori sistem"
    for words in _segments(command):
        cmd = os.path.basename(words[0])
        args = words[1:]
        if cmd in _PRIVILEGED:
            return f"`{cmd}` menjalankan perintah sebagai root"
        if cmd in _SYSTEM_TOOLS:
            # Opsi global di depan subperintah (systemctl --user restart x) dilewati.
            sub = next((a for a in args if not a.startswith("--user") and a != "--no-pager"), "")
            if sub not in _SYSTEM_TOOLS[cmd] and not (cmd == "apt-get" and "-s" in args):
                return f"`{f'{cmd} {sub}'.strip()}` mengubah konfigurasi sistem"
        paths = [a for a in args if not a.startswith("-")]
        if cmd in _WRITE_LAST_ARG and paths and _system_path(paths[-1]):
            return f"`{cmd}` menulis ke {paths[-1]}"
        if cmd in _WRITE_ANY_ARG and any(_system_path(p) for p in paths):
            return f"`{cmd}` mengubah file sistem"
        if cmd in ("sed", "perl") and any(a.startswith("-i") for a in args) \
                and any(_system_path(p) for p in paths):
            return f"`{cmd} -i` mengubah file sistem"
        if cmd == "dd" and any(a.startswith("of=") and _system_path(a[3:]) for a in args):
            return "`dd` menulis ke direktori sistem"
    return None


def classify_protected_config(name: str, tool_args: dict, workspace: str = "") -> str | None:
    """
    Alasan penolakan bila tool ini keluar dari batas kerja agent, atau None. Batasnya:

    - konfigurasi Claude Code, startup shell (~/.zshrc, ~/.bashrc, ...), sistem Ubuntu;
    - terminal hanya untuk alat framework proyek di dalam folder proyek (shell_policy);
    - database hanya DIBACA — query tulis ditolak, agent memberi saran syntax saja.
      (Batas "hanya database proyek" ditegakkan di tools/database_tools.py, karena
      target koneksinya baru diketahui saat .env proyek dibaca.)
    """
    if name == "db_query":
        why = classify_db_call(tool_args.get("db_type", ""), tool_args.get("query", ""))
        if why:
            return (f"query ini mengubah database ({why}) — agent hanya boleh membaca "
                    f"(SELECT); tuliskan query-nya sebagai saran untuk user")
        return None
    if name in SHELL_TOOLS:
        command = str(tool_args.get("command", ""))
        secret = shell_secret_reason(command) if command else None
        if secret:
            return f"{secret} — isinya akan terkirim ke provider LLM"
        if _shell_touches_claude(command):
            return "perintah ini menyentuh konfigurasi Claude Code"
        if _shell_touches_rc(command, workspace):
            return "perintah ini mengubah startup shell (~/.zshrc, ~/.bashrc, ~/.profile, ~/.p10k.zsh, ~/.bash_*)"
        system = _shell_changes_system(command)
        if system:
            return f"perintah ini mengubah sistem Ubuntu: {system}"
        scope = classify_shell(command, workspace) if command else None
        return f"perintah ini di luar batas proyek: {scope}" if scope else None
    if name in MUTATING_FILE_TOOLS and workspace_too_broad(workspace):
        return f"workspace '{workspace}' terlalu luas (home atau /) — jalankan aj-bot dari folder proyek"
    for key in ("relative_path", "path", "file_path", "file", "target", "destination"):
        value = tool_args.get(key, "")
        if _protected_path(value, workspace):
            return f"'{value}' adalah konfigurasi Claude Code"
        if _shell_rc_path(value, workspace):
            return f"'{value}' adalah startup shell user"
        if _system_path(value, workspace):
            return f"'{value}' adalah file sistem Ubuntu"
    return None


def boundary_instruction(name: str, reason: str) -> str:
    """
    Pesan untuk MODEL saat batas kerja menolak sebuah tool. Disesuaikan jenisnya supaya
    model tidak mencari jalan memutar: query tulis → beri saran syntax; perintah di luar
    proyek → berhenti dan minta user.
    """
    head = f"'{name}' TIDAK dijalankan: {reason}. Larangan ini berlaku di semua mode."
    if name == "db_query":
        return (f"{head} Agent hanya boleh MEMBACA database proyek (SELECT/SHOW/EXPLAIN). "
                f"Jangan mencoba lewat terminal, ORM, script, atau API. Tuliskan query "
                f"perubahannya dalam blok kode (sesuai dialek: MySQL/MariaDB, PostgreSQL, "
                f"SQLite, MongoDB, Redis) beserta dampaknya, sebagai saran untuk dijalankan "
                f"user sendiri.")
    return (f"{head} Agent hanya bekerja di folder proyek: alat framework proyek, git "
            f"lokal, dan file di dalam proyek. Konfigurasi Claude Code, startup shell (~/.zshrc, ~/.bashrc, ~/.profile, "
            f"~/.p10k.zsh, ~/.bash_*), "
            f"sistem Ubuntu (sudo, apt, /etc, /usr), install global, migrasi/seeder, dan "
            f"database lain tidak boleh disentuh dengan cara apa pun — jangan mencari jalan "
            f"memutar. Membaca tetap boleh. Bila langkah ini memang perlu, BERHENTI dan "
            f"tuliskan perintah persisnya untuk dijalankan user sendiri.")


def _secret_path_arg(name: str, tool_args: dict, workspace: str) -> str | None:
    for key in ("relative_path", "path", "file_path", "file", "target", "destination"):
        value = tool_args.get(key)
        if not isinstance(value, str) or not is_secret_path(value):
            continue
        if name == "write_file":
            full = value if os.path.isabs(value) else os.path.join(workspace or ".", value)
            if not os.path.exists(full):
                continue
        return (f"'{value}' adalah file kredensial — isinya tidak boleh dibaca atau diubah "
                f"agent karena terkirim ke provider LLM; minta user menanganinya sendiri")
    return None


def evaluate(mode: Mode, name: str, tool_args: dict, *,
             is_read_only, always_allow: set[str] | frozenset[str],
             workspace: str = "") -> Verdict:
    """
    Putusan untuk satu pemanggilan tool.

    is_read_only: callable(name) -> bool. Disuntikkan, bukan diimpor, supaya sumber
        kebenarannya (hari ini: BaseTool.mutates) bisa berpindah tanpa mengubah modul ini.
    always_allow: nama tool yang sudah dijawab "s" (selalu izinkan) di sesi ini.

    URUTAN PEMERIKSAAN PENTING dan tidak boleh diacak:

      1. Tool baca — tidak pernah perlu izin, DAN tidak boleh ikut ditolak plan mode.
         Plan mode justru bergantung pada tool baca untuk bisa menyusun rencana.
      2. Batas kerja (classify_protected_config) — DENY di semua mode termasuk `bypass`:
         konfigurasi di luar proyek, terminal di luar alat framework, query tulis.
      3. Putusan DENY — harus menang atas "selalu izinkan" yang mungkin disetujui user
         SEBELUM ia masuk plan mode.
      4. always_allow — persetujuan sticky user.
      5. Tabel mode.
    """
    # 0 — file kredensial (revisi #5 F0): ditolak bahkan untuk tool BACA, karena justru
    # membaca yang membocorkan isinya ke provider LLM. Tool file utama juga menolaknya
    # sendiri (frontend lain tidak lewat sini); ini menutup tool lain yang menerima path
    # (code_check, view_image, ...). Membuat file kredensial baru tetap boleh.
    secret_arg = _secret_path_arg(name, tool_args, workspace)
    if secret_arg:
        return Verdict(Decision.DENY, secret_arg, sticky=False)

    # 1 — sebelum apa pun yang lain: membaca selalu boleh
    if is_read_only(name):
        return Verdict(Decision.ALLOW)

    # 2 — batas kerja: ditolak di semua mode, termasuk bypass dan "selalu izinkan"
    protected = classify_protected_config(name, tool_args, workspace)
    if protected:
        return Verdict(
            Decision.DENY,
            f"{protected} — agent tidak boleh mengubahnya; minta user melakukannya sendiri",
            sticky=False,
        )

    verdict = _by_mode(mode, name, tool_args)

    # 3 — penolakan mengalahkan persetujuan sticky
    if verdict.decision is Decision.DENY:
        return verdict

    # 4
    if name in always_allow:
        return Verdict(Decision.ALLOW)

    # 5
    return verdict


def _by_mode(mode: Mode, name: str, tool_args: dict) -> Verdict:
    """Putusan menurut tabel mode saja, tanpa carve-out dan tanpa persetujuan sticky."""
    if name in SHELL_TOOLS:
        command = str(tool_args.get("command", ""))
        hard = classify_hard_stop(command)
        if hard:
            return Verdict(mode.hard_stop,
                           f"perintah ini {hard} dan TIDAK BISA DIBATALKAN",
                           sticky=False)
        danger = classify_command(command)
        if danger:
            return Verdict(mode.dangerous_shell, f"perintah ini {danger}")
        return Verdict(mode.shell, "menjalankan perintah shell")

    if name == "db_query":
        # Query tulis sudah ditolak classify_protected_config sebelum sampai ke sini.
        return Verdict(mode.db_read, "membaca database")

    if name in MUTATING_FILE_TOOLS:
        return Verdict(mode.edits, "mengubah file")

    # Tool yang tidak dikenal DAN tidak read-only: ikut aturan penulisan. Default aman —
    # tool baru yang lupa diberi metadata akan ditanyakan, bukan dijalankan diam-diam.
    return Verdict(mode.edits, f"menjalankan '{name}'")


# ------------------------------------------------------- instruksi khusus mode
#
# Blok-blok di bawah dikirim lewat `turn_extra` (core/agent.py:527), BUKAN disisipkan ke
# system prompt: apa pun yang berubah di awal prompt membatalkan prefix cache Ollama
# untuk seluruh percakapan. turn_extra ditaruh di ujung, jadi menambahkannya tiap giliran
# tetap ramah cache.
#
# Konsekuensi lain dari turn_extra: isinya IKUT TERSIMPAN sebagai riwayat. Itu sebabnya
# ada tiga blok, bukan satu — lihat turn_instruction().

PLAN_BLOCK = """\
=== MODE: PLAN ===
Anda sedang dalam mode perencanaan. Tool yang MENULIS dinonaktifkan dan akan ditolak:
write_file, edit_file, remember_project, serta query database yang mengubah data.

Tugas Anda: MENGANALISA kode yang ada, lalu menulis rencana — untuk perbaikan bug, fitur
baru, maupun perintah lain. Bukan menebak dari nama file — baca kodenya dengan read_file /
grep / code_context / impact_analysis sampai Anda tahu bagaimana ia bekerja sekarang dan
di mana perubahan harus menempel.

Rencana ini dibaca DUA pihak: user (harus paham tanpa membaca kode) dan Anda sendiri saat
eksekusi (langkahnya di-parse mesin). Tulis dalam markdown dengan judul PERSIS seperti ini:

## Tujuan
1-3 kalimat: apa yang user dapat setelah rencana ini selesai, dengan bahasa user.

## Analisa
Bagaimana kode bekerja SEKARANG dan titik sambungnya, dengan file:baris untuk tiap klaim.
Untuk bug: di mana logikanya salah. Jangan menulis baris yang belum Anda baca.

## Keputusan
Pilihan desain + alasannya, dan opsi yang ditolak. Hal yang belum dikonfirmasi user tulis
dengan awalan `ASUMSI:`.

## Langkah
Satu blok per langkah, urut, kecil (satu tujuan yang bisa diverifikasi). Format WAJIB:

### [ ] L1. Judul imperatif singkat
- File: `path/relatif.py` (ubah), `path/baru.py` (baru)   ← `-` bila tanpa file
- Ubah: fungsi/kelas apa dan perilaku persisnya
- Selesai bila: kondisi yang bisa diamati
- Verifikasi: perintah konkret (mis. `pytest tests/test_x.py -k nama`) atau `code_check path`
- Bergantung pada: L? yang harus SELESAI lebih dulu (opsional; hanya langkah
  bernomor lebih kecil — bukan "langkah berikutnya")

## Kriteria Selesai
Daftar `- [ ]` yang membuktikan SELURUH tujuan tercapai.

## Risiko & Dampak
Apa yang ikut terpengaruh dan apa yang bisa rusak.

## Pertanyaan untuk User
Hanya hal yang benar-benar harus diputuskan user; tulis `-` bila tidak ada.

Path di kolom File akan diperiksa ke disk: file yang tidak ada wajib ditandai `(baru)`.
Setelah itu berhenti. Jangan menulis implementasi lengkapnya — user akan menyetujui
rencananya lebih dulu, lalu memberi Anda mode yang boleh menulis. Rencana Anda otomatis
disimpan sebagai file markdown, jadi tulislah supaya utuh dibaca sendiri.

Kalau Anda merasa harus menulis file untuk bisa menjawab, itu tanda rencananya belum
selesai: tulis rencananya, bukan filenya."""


# Pengingat satu baris untuk giliran plan mode berikutnya. Mengirim ulang PLAN_BLOCK utuh
# tiap giliran akan menumpuk ~200 token duplikat di riwayat tanpa menambah informasi —
# masalah yang sama yang membuat skill hanya dikirim sekali per sesi (cli.py run_turn).
PLAN_REMINDER = (
    "=== MODE: PLAN masih aktif — tool penulisan tetap ditolak. Susun atau perbarui "
    "rencananya, jangan mengeksekusinya. ==="
)

PLAN_EXIT_BLOCK = """\
=== MODE BERUBAH: PLAN → {label} ===
Instruksi "MODE: PLAN" di pesan-pesan sebelumnya SUDAH TIDAK BERLAKU — termasuk larangan
menulis dan setiap penolakan tool yang tercatat di riwayat ini. User sudah menyetujui
rencana Anda.

Sekarang LAKSANAKAN rencana itu: baca ulang file yang akan diubah sebelum mengeditnya,
lakukan perubahannya, lalu verifikasi dengan code_check atau run_tests. Jangan menawarkan
rencana lagi dan jangan meminta persetujuan ulang."""


def turn_instruction(mode: Mode, *, plan_turns: int = 0,
                     left_plan: bool = False) -> str:
    """
    Instruksi tambahan khusus mode untuk SATU giliran, atau string kosong.

    plan_turns: berapa giliran sudah berjalan sejak masuk mode yang menolak penulisan.
        0 berarti giliran pertama — saat itu instruksi penuh yang dikirim.
    left_plan: True hanya untuk giliran PERTAMA setelah keluar dari mode itu.

    Kenapa `left_plan` perlu: turn_extra ikut tersimpan sebagai riwayat, jadi PLAN_BLOCK
    dari giliran-giliran sebelumnya masih terbaca model setelah user menyetujui rencana.
    Tanpa pembatalan eksplisit, gejalanya adalah agent yang terus menawarkan rencana
    padahal sudah disuruh melaksanakannya.
    """
    if mode.edits is Decision.DENY:
        return PLAN_BLOCK if plan_turns <= 0 else PLAN_REMINDER
    if left_plan:
        return PLAN_EXIT_BLOCK.format(label=mode.label)
    return ""


class ModeSession:
    """
    Mode yang sedang aktif, beserta pelacak yang dibutuhkan instruksi per giliran.

    Kenapa ini kelas dan bukan beberapa variabel di cli.py: urutan state-nya adalah
    bagian yang paling mudah salah dan paling sulit dilihat. Bug di sini tidak muncul
    sebagai error — hanya sebagai agent yang terus menawarkan rencana padahal sudah
    disuruh melaksanakannya, atau sebaliknya menulis file di mode yang melarangnya.
    Sebagai kelas, seluruh urutannya bisa diuji tanpa menjalankan CLI.
    """

    def __init__(self, mode: Mode):
        self.mode = mode
        self._plan_turns = 0
        self._exit_pending = False

    @property
    def refuses_writes(self) -> bool:
        """Mode ini MENOLAK penulisan, bukan sekadar menanyakannya."""
        return self.mode.edits is Decision.DENY

    def switch(self, mode: Mode) -> bool:
        """
        Berpindah mode. Return False bila modenya sama — tidak ada yang berubah.

        Masuk ke mode yang menolak penulisan mengirim ulang instruksi penuh DAN membuang
        pembatalan yang mungkin masih menunggu: tanpa itu, satu perpindahan bolak-balik
        (plan → auto → plan tanpa giliran di antaranya) akan mengirim larangan dan
        pembatalannya sekaligus di giliran berikutnya.
        """
        sebelum = self.mode
        if mode.id == sebelum.id:
            return False
        self.mode = mode
        if self.refuses_writes:
            self._plan_turns = 0
            self._exit_pending = False
        elif sebelum.edits is Decision.DENY:
            self._exit_pending = True
        return True

    def clear_exit_notice(self) -> None:
        """
        Menandai bahwa pembatalan instruksi plan sudah disampaikan lewat jalur lain
        (serah-terima rencana di cli.py), jadi giliran berikutnya tidak mengirimnya lagi.
        """
        self._exit_pending = False

    def begin_turn(self) -> str:
        """
        Instruksi tambahan untuk giliran yang baru dimulai, dan pembaruan pelacaknya.

        Punya efek samping — panggil tepat sekali per giliran, jangan untuk mengintip.
        """
        blok = turn_instruction(
            self.mode, plan_turns=self._plan_turns, left_plan=self._exit_pending,
        )
        if self.refuses_writes:
            self._plan_turns += 1
        else:
            self._exit_pending = False
        return blok
