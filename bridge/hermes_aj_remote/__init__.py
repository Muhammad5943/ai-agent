"""
Plugin Hermes: remote coding lewat aj-bot dari HP (Telegram).

    /aj perbaiki bug login di @app/Http/Controllers/AuthController.php
    /aj ws ~/apps/toko          ganti workspace (setara aj-bot -w)
    /aj help                    daftar perintah

Kenapa plugin dan bukan quick_commands: quick_commands tipe exec tidak meneruskan
argumen dan dipotong setelah 30 detik — giliran aj-bot biasa makan beberapa menit.

Pekerjaan dijalankan di thread latar: handler langsung membalas "dimulai", lalu hasil
akhirnya dikirim langsung lewat Bot API Telegram. (Versi pertama memakai tool
send_message milik Hermes; dari thread latar di dalam gateway pengirimannya gagal diam-diam
dan hasil job tidak pernah sampai.) Handler plugin tidak menerima chat id pengirim, jadi tujuannya diambil dari AJBOT_REMOTE_CHAT_ID, TELEGRAM_HOME_CHANNEL,
atau satu-satunya user Telegram yang sudah di-pairing.

aj-bot dijalankan dengan stdin=/dev/null: setiap aksi yang butuh konfirmasi otomatis
DITOLAK (Prompt.ask → EOFError → "tidak"). Mode bypass sengaja tidak bisa dipilih dari HP.
"""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

AJBOT_HOME = Path(os.getenv("AJBOT_HOME", str(Path.home() / "apps" / "ai-agent")))
AJBOT_BIN = os.getenv("AJBOT_BIN", str(Path.home() / ".local" / "bin" / "aj-bot"))
SESSION_FILE = AJBOT_HOME / ".sessions" / "last.json"
STATE_DIR = Path(os.getenv("HERMES_HOME", str(Path.home() / ".hermes"))) / "aj-bot-remote"
STATE_FILE = STATE_DIR / "state.json"
LOG_DIR = STATE_DIR / "logs"
TIMEOUT_S = int(os.getenv("AJBOT_REMOTE_TIMEOUT", "1800"))
# Mode yang boleh dipilih dari HP. bypass tidak ada di sini: dari HP Anda tidak melihat
# apa yang dijalankan sampai giliran selesai.
REMOTE_MODES = {"plan": "plan", "manual": "manual", "normal": "normal",
                "accept": "accept-edits", "accept-edits": "accept-edits", "auto": "auto"}
TELEGRAM_LIMIT = 3800

# Folder yang tidak boleh jadi workspace remote. Paling penting: repo aj-bot sendiri.
# Plugin ini dan aj-bot yang menjalankan job hidup di sana — kalau satu job merusak
# cli.py, remote access ikut mati dan tidak bisa diperbaiki dari HP. Konfigurasi
# Hermes/Claude/OpenClaw dilindungi untuk alasan yang sama.
# Tambahan lewat AJBOT_REMOTE_PROTECTED (dipisah ':').
PROTECTED = [Path(p).expanduser() for p in (
    str(AJBOT_HOME), "~/.hermes", "~/.openclaw", "~/.claude", "~/.claude-profiles",
    "~/.ssh", "~/.config", "~/.local",
    *filter(None, os.getenv("AJBOT_REMOTE_PROTECTED", "").split(":")),
)]

HELP = """🤖 aj-bot remote

/aj <perintah>      jalankan aj-bot di workspace aktif
/aj -w <path> <perintah>   sekali jalan di workspace lain
/aj ws [path]       lihat / ganti workspace (≈ aj-bot -w)
/aj ls [path]       daftar folder (cari proyek)
/aj mkdir <path>    buat folder (relatif ke workspace, atau ~/...)
/aj take <path>     buat folder + jadikan workspace (seperti take di zsh)
/aj mode [nama]     plan | manual | normal | accept | auto
/aj new             mulai percakapan baru
/aj status          pekerjaan yang sedang jalan
/aj log             20 baris terakhir output
/aj stop            hentikan pekerjaan (bukan /stop — itu milik Hermes)
/aj diff            git status + diff --stat
/aj help            bantuan ini

@path di perintah melampirkan file, mis.
/aj jelaskan @src/app.py
Percakapan berlanjut otomatis selama workspace sama.

🔒 Tidak bisa jadi workspace: repo aj-bot (~/apps/ai-agent),
~/.hermes, ~/.claude*, ~/.openclaw, ~/.ssh, ~/.config, ~/.local."""

_lock = threading.Lock()
_job: dict = {}


# ------------------------------------------------------------------ state

def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2))


def _state() -> dict:
    s = _load_state()
    # Tanpa default: dulu default-nya repo aj-bot sendiri — persis folder yang paling
    # tidak boleh diubah dari HP. Sekarang workspace harus dipilih lewat /aj ws.
    s.setdefault("workspace", "")
    s.setdefault("mode", "auto")
    s.setdefault("fresh", False)
    s.setdefault("job_seq", 0)
    return s


def _resolve_dir(raw: str, base: str) -> Path | None:
    """
    Direktori DI DALAM $HOME, atau None.

    $HOME sendiri juga ditolak: aj-bot menolak menulis di workspace seluas itu, jadi
    job dari HP berjalan beberapa menit lalu berakhir tanpa hasil.
    """
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = Path(base) / p
    p = p.resolve()
    home = Path.home().resolve()
    if not p.is_dir() or home not in p.parents:
        return None
    return p


def _blocked(p: Path) -> str | None:
    """Alasan penolakan bila p berada di (atau sama dengan) folder terlindungi."""
    p = p.resolve()
    for guard in PROTECTED:
        g = guard.resolve()
        if p == g or g in p.parents:
            return (f"🔒 {_short(p)} dilindungi ({_short(g)}) — tidak bisa jadi workspace "
                    f"remote. Kerjakan dari laptop, atau pilih folder proyek lain.")
    return None


def _short(p: str | Path) -> str:
    return str(p).replace(str(Path.home()), "~", 1)


# ------------------------------------------------------------------ kirim balik

def _chat_id() -> str | None:
    for key in ("AJBOT_REMOTE_CHAT_ID", "TELEGRAM_HOME_CHANNEL"):
        if os.getenv(key):
            return os.getenv(key)
    try:
        approved = json.loads((STATE_DIR.parent / "pairing" / "telegram-approved.json").read_text())
        if len(approved) == 1:
            return next(iter(approved))
    except Exception:
        pass
    return None


def _bot_token() -> str | None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if token:
        return token
    try:
        for line in (STATE_DIR.parent / ".env").read_text().splitlines():
            key, _, val = line.partition("=")
            if key.strip() == "TELEGRAM_BOT_TOKEN":
                return val.strip().strip("'\"")
    except OSError:
        pass
    return None


def _telegram(method: str, data: bytes, content_type: str) -> None:
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{_bot_token()}/{method}", data=data,
        headers={"Content-Type": content_type},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        resp.read()


def _send_document(chat: str, path: Path) -> None:
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; "
        f"filename=\"{path.name}\"\r\nContent-Type: text/plain\r\n\r\n"
    ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    _telegram("sendDocument", body, f"multipart/form-data; boundary={boundary}")


def _notify(message: str, attachment: Path | None = None) -> None:
    """Kirim ke Telegram. Kegagalan dicatat ke notify-errors.log, bukan ditelan."""
    chat = _chat_id()
    try:
        if not chat or not _bot_token():
            raise RuntimeError("chat id atau TELEGRAM_BOT_TOKEN tidak ditemukan")
        _telegram("sendMessage",
                  urllib.parse.urlencode({"chat_id": chat, "text": message}).encode(),
                  "application/x-www-form-urlencoded")
        if attachment and attachment.exists():
            _send_document(chat, attachment)
    except Exception as e:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(STATE_DIR / "notify-errors.log", "a") as f:
            f.write(f"{time.strftime('%F %T')} {type(e).__name__}: {e}\n")


def _final_reply(workspace: str, started: float) -> str:
    """Balasan terakhir aj-bot dari file sesinya — lebih bersih dari tail stdout."""
    try:
        if SESSION_FILE.stat().st_mtime < started:
            return ""
        data = json.loads(SESSION_FILE.read_text())
        if data.get("workspace") != workspace:
            return ""
        for m in reversed(data.get("messages", [])):
            if m.get("role") == "assistant" and isinstance(m.get("content"), str) and m["content"].strip():
                return m["content"].strip()
    except Exception:
        pass
    return ""


def _tail(path: Path, lines: int = 20) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


# ------------------------------------------------------------------ job

def _run_job(seq: int, workspace: str, mode: str, resume: bool, prompt: str, log: Path) -> None:
    cmd = [AJBOT_BIN, "-w", workspace, "--mode", mode]
    if resume:
        cmd.append("-c")
    cmd += ["--", prompt]
    env = dict(os.environ, NO_COLOR="1", TERM="dumb", COLUMNS="100", PYTHONUNBUFFERED="1")
    started = time.time()
    status = "selesai ✅"
    with open(log, "w") as out:
        out.write(f"$ {shlex.join(cmd)}\n\n")
        out.flush()
        proc = subprocess.Popen(cmd, cwd=workspace, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, env=env, start_new_session=True)
        with _lock:
            _job.update(proc=proc)
        try:
            code = proc.wait(timeout=TIMEOUT_S)
            if _job.get("stopped"):
                status = "dihentikan ⏹"
            elif code != 0:
                status = f"gagal ❌ (exit {code})"
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait()
            status = f"timeout ⏱ ({TIMEOUT_S // 60} menit)"

    elapsed = int(time.time() - started)
    reply = _final_reply(workspace, started) or _tail(log, 30) or "(tidak ada output)"
    if len(reply) > TELEGRAM_LIMIT:
        reply = reply[:TELEGRAM_LIMIT] + "\n… (lengkapnya di file log)"
    header = f"🤖 aj-bot #{seq} {status} — {elapsed // 60}m{elapsed % 60:02d}s\n📁 {_short(workspace)}\n\n"
    with _lock:
        _job.clear()
    _notify(header + reply, attachment=log)


def _start(prompt: str, workspace_override: str | None = None) -> str:
    with _lock:
        if _job:
            return (f"⏳ Masih mengerjakan #{_job['seq']}: {_job['prompt'][:80]}\n"
                    f"Tunggu, cek /aj log, atau /aj stop.")
    s = _state()
    workspace = s["workspace"]
    if workspace_override:
        d = _resolve_dir(workspace_override, workspace or str(Path.home()))
        if not d:
            return f"❌ Folder tidak ada, di luar HOME, atau HOME itu sendiri: {workspace_override}"
        workspace = str(d)
    if not workspace:
        return "📁 Belum ada workspace. Pilih dulu: /aj ws <folder-proyek> atau /aj take <folder-baru>"
    if _blocked(Path(workspace)):
        return _blocked(Path(workspace))
    if not _resolve_dir(workspace, "/"):
        return (f"❌ Workspace {_short(workspace)} tidak bisa dipakai (tidak ada, atau HOME "
                f"itu sendiri). Ganti dengan /aj ws <folder-proyek>.")

    try:
        last_ws = json.loads(SESSION_FILE.read_text()).get("workspace")
    except Exception:
        last_ws = None
    resume = not s["fresh"] and last_ws == workspace

    s["job_seq"] += 1
    s["fresh"] = False
    _save_state(s)
    seq = s["job_seq"]
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / f"job-{seq}.log"

    with _lock:
        _job.update(seq=seq, prompt=prompt, workspace=workspace, log=log, started=time.time())
    threading.Thread(target=_run_job, args=(seq, workspace, s["mode"], resume, prompt, log),
                     daemon=True, name=f"aj-bot-{seq}").start()
    if not _chat_id():
        note = "\n⚠ Chat tujuan hasil belum diketahui — set AJBOT_REMOTE_CHAT_ID, lalu pantau dengan /aj log."
    else:
        note = ""
    return (f"🚀 #{seq} dimulai di {_short(workspace)} "
            f"(mode {s['mode']}{', lanjut percakapan' if resume else ', percakapan baru'}).\n"
            f"Hasil dikirim ke sini saat selesai. Pantau: /aj log · batalkan: /aj stop{note}")


# ------------------------------------------------------------------ subcommand

def _cmd_ws(arg: str) -> str:
    s = _state()
    if not arg:
        return f"📁 Workspace: {_short(s['workspace']) or '(belum dipilih)'}\nMode: {s['mode']}"
    d = _resolve_dir(arg, s["workspace"] or str(Path.home()))
    if not d:
        return (f"❌ Folder tidak ada, di luar HOME, atau HOME itu sendiri: {arg}\n"
                f"Pilih folder proyek, mis. /aj ws ~/apps/ai-agent (cari dengan /aj ls ~)")
    if _blocked(d):
        return _blocked(d)
    s["workspace"], s["fresh"] = str(d), True
    _save_state(s)
    return f"📁 Workspace → {_short(d)} (percakapan baru)"


def _make_dir(arg: str) -> tuple[Path | None, str, bool]:
    """mkdir -p di dalam HOME. Mengembalikan (path, pesan error, sudah ada sebelumnya)."""
    if not arg:
        return None, "Pakai: /aj mkdir <path>  atau  /aj take <path>", False
    p = Path(os.path.expanduser(arg))
    if not p.is_absolute():
        p = Path(_state()["workspace"] or Path.home()) / p
    p = p.resolve()
    home = Path.home().resolve()
    if home not in p.parents:
        return None, f"❌ Hanya boleh di dalam HOME: {arg}", False
    if _blocked(p):
        return None, _blocked(p), False
    if p.exists() and not p.is_dir():
        return None, f"❌ Sudah ada sebagai file: {_short(p)}", False
    existed = p.is_dir()
    p.mkdir(parents=True, exist_ok=True)
    return p, "", existed


def _cmd_mkdir(arg: str) -> str:
    d, err, existed = _make_dir(arg)
    if err:
        return err
    return f"📁 {_short(d)} {'sudah ada' if existed else 'dibuat'}.\nJadikan workspace: /aj ws {_short(d)}"


def _cmd_take(arg: str) -> str:
    d, err, _ = _make_dir(arg)
    if err:
        return err
    return _cmd_ws(str(d))


def _cmd_ls(arg: str) -> str:
    s = _state()
    if arg and Path(os.path.expanduser(arg)).resolve() == Path.home().resolve():
        d = Path.home()
    else:
        base = s["workspace"] or str(Path.home())
        d = _resolve_dir(arg, base) if arg else Path(base)
    if not d or not d.is_dir():
        return f"❌ Folder tidak ada / di luar HOME: {arg}"
    names = sorted(p.name + ("/" if p.is_dir() else "") for p in d.iterdir()
                   if not p.name.startswith("."))
    body = "\n".join(names[:80]) + ("\n…" if len(names) > 80 else "")
    return f"📂 {_short(d)}\n{body or '(kosong)'}"


def _cmd_mode(arg: str) -> str:
    s = _state()
    if not arg:
        return f"Mode: {s['mode']}\nPilihan: plan | manual | normal | accept | auto"
    mode = REMOTE_MODES.get(arg.lower())
    if not mode:
        return "❌ Mode tidak dikenal (bypass tidak tersedia dari remote).\nPilihan: plan | manual | normal | accept | auto"
    s["mode"] = mode
    _save_state(s)
    hint = " — aksi yang butuh konfirmasi akan ditolak otomatis" if mode in ("manual", "normal") else ""
    return f"Mode → {mode}{hint}"


def _cmd_status() -> str:
    with _lock:
        job = dict(_job)
    s = _state()
    base = f"📁 {_short(s['workspace']) or '(belum dipilih)'} · mode {s['mode']}"
    if not job:
        return f"💤 Tidak ada pekerjaan berjalan.\n{base}"
    el = int(time.time() - job["started"])
    return f"⏳ #{job['seq']} berjalan {el // 60}m{el % 60:02d}s\n{job['prompt'][:200]}\n{base}"


def _cmd_log() -> str:
    with _lock:
        log = _job.get("log")
    if not log:
        logs = sorted(LOG_DIR.glob("job-*.log"), key=lambda p: p.stat().st_mtime) if LOG_DIR.exists() else []
        if not logs:
            return "Belum ada log."
        log = logs[-1]
    return f"📜 {log.name}\n" + (_tail(log, 20)[-TELEGRAM_LIMIT:] or "(kosong)")


def _cmd_stop() -> str:
    with _lock:
        proc = _job.get("proc")
        if not proc:
            return "💤 Tidak ada pekerjaan berjalan."
        _job["stopped"] = True
    try:
        os.killpg(proc.pid, signal.SIGINT)  # aj-bot menangani Ctrl+C & menyimpan sesi
    except ProcessLookupError:
        pass
    return "⏹ Sinyal berhenti dikirim."


def _cmd_diff() -> str:
    ws = _state()["workspace"]
    if not ws:
        return "📁 Belum ada workspace. Pilih dulu: /aj ws <folder-proyek>"
    try:
        st = subprocess.run(["git", "status", "--short"], cwd=ws, capture_output=True, text=True, timeout=15)
        df = subprocess.run(["git", "diff", "--stat"], cwd=ws, capture_output=True, text=True, timeout=15)
    except Exception as e:
        return f"❌ {e}"
    if st.returncode != 0:
        return f"❌ {st.stderr.strip() or 'bukan repo git'}"
    out = (st.stdout.strip() or "(bersih)") + ("\n\n" + df.stdout.strip() if df.stdout.strip() else "")
    return f"📁 {_short(ws)}\n{out[:TELEGRAM_LIMIT]}"


def handle(raw: str) -> str:
    raw = (raw or "").strip()
    head, _, rest = raw.partition(" ")
    sub, rest = head.lower(), rest.strip()
    if sub in ("", "help", "bantuan", "/", "?"):
        return HELP
    if sub in ("ws", "cd", "workspace"):
        return _cmd_ws(rest)
    if sub == "mkdir":
        return _cmd_mkdir(rest)
    if sub == "take":
        return _cmd_take(rest)
    if sub == "ls":
        return _cmd_ls(rest)
    if sub == "mode":
        return _cmd_mode(rest)
    if sub in ("new", "baru", "reset"):
        s = _state()
        s["fresh"] = True
        _save_state(s)
        return "🆕 Perintah berikutnya memulai percakapan baru."
    if sub == "status":
        return _cmd_status()
    if sub == "log":
        return _cmd_log()
    if sub in ("stop", "berhenti"):
        return _cmd_stop()
    if sub == "diff":
        return _cmd_diff()
    if sub in ("-w", "--workspace"):
        path, _, prompt = rest.partition(" ")
        if not path or not prompt.strip():
            return "Pakai: /aj -w <path> <perintah>"
        return _start(prompt.strip(), workspace_override=path)
    return _start(raw)


def register(ctx) -> None:
    ctx.register_command(
        "aj",
        handler=handle,
        description="Remote coding: jalankan aj-bot di workspace (/aj help)",
        args_hint="<perintah | help | ws | status | stop>",
    )
