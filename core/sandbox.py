"""Sandbox OS (bubblewrap) untuk aj-bot yang dijalankan di laptop: CLI & VS Code.

Kebijakan teks di core/shell_policy.py dan tools/file_tools.py menutup jalur yang
TERLIHAT (write_file lewat symlink, `ln -s ~/.x`, `echo > link/...`). Ia tidak bisa
melihat isi `python x.py` atau `node build.js` yang ditulis agent sendiri — script
seperti itu bebas membuat symlink atau menulis ke mana saja di HOME. Satu-satunya
penutup yang jujur adalah di level OS, sama seperti job remote (bridge/hermes_aj_remote).

Profil lokal berbeda dari remote, karena di sini user duduk di depan layarnya sendiri:
  - Seluruh filesystem tetap TERBACA (aturan aj-bot: baca di luar workspace boleh),
    env tidak dibersihkan (key provider dari shell user tetap dipakai).
  - Yang bisa DITULIS hanya: workspace, /tmp, state aj-bot (~/.aj-bot, .sessions,
    .images di repo), dan cache paket (npm, cargo, pip, gradle, ...).
  - PID namespace + /proc baru: tanpa ini `/proc/<pid>/root/home/...` milik proses
    di luar sandbox adalah jalan keluar penuh ke filesystem yang bisa ditulis.
  - /run/user disembunyikan kecuali socket Wayland (clipboard Ctrl+V): bus dbus sesi,
    systemd --user (`systemd-run --user` = jalan keluar), socket IPC VS Code,
    ssh-agent, keyring tidak terlihat. Socket docker/lxd/containerd juga.

Dipanggil di baris paling awal cli.py, sebelum import berat: proses Python
di-exec ulang di dalam bwrap. Ekstensi VS Code (chat & terminal) menjalankan
`aj-bot` yang sama, jadi tertutup lewat jalur yang sama; fd event (AJBOT_EVENT_FD)
ikut diwariskan.

Variabel:
  AJBOT_SANDBOX=off       matikan (mis. butuh `docker` dari agent)
  AJBOT_SANDBOX=require   tolak jalan bila bwrap tidak ada / gagal (default: peringatan)
  AJBOT_SANDBOX_RW=a:b    path tambahan yang boleh ditulis
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

MARK = "AJBOT_IN_SANDBOX"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Relatif ke HOME; dipasang hanya bila ada. Cache paket: tanpa ini npm/cargo/pip gagal.
HOME_RW = [".aj-bot", ".npm", ".gradle", ".pub-cache", ".cargo/registry", ".cargo/git",
           ".bun/install/cache", "go/pkg/mod", ".cache/pip", ".cache/uv", ".cache/go-build",
           ".cache/node-gyp", ".cache/composer", ".cache/typescript", ".cache/pnpm",
           ".local/share/pnpm", ".cache/yarn", ".yarn", ".cache/deno", ".android",
           ".dartServer", ".cache/ms-playwright", ".cache/puppeteer",
           "development/flutter/bin/cache",
           # Revisi #7: flutter/dart MENULIS konfigurasi & sesi telemetri di sini setiap jalan.
           # Read-only → `flutter test` crash "Failed to set file modification time …
           # .dart-tool/dart-flutter-telemetry-session.json" (eval s22, 28 Nov 2026), lalu
           # agent mengakali dengan HOME=<workspace> dan mengotori repo user.
           ".dart-tool", ".flutter", ".config/flutter", ".flutter-devtools", ".dart"]
REPO_RW = [".sessions", ".images"]
HIDE_DIRS = ["/run/user", "/run/dbus"]
HIDE_FILES = ["/run/docker.sock", "/var/run/docker.sock", "/var/snap/lxd/common/lxd/unix.socket",
              "/run/snapd.socket", "/run/containerd/containerd.sock", "/run/podman/podman.sock"]


def mode() -> str:
    v = os.getenv("AJBOT_SANDBOX", "on").strip().lower()
    if v in ("off", "0", "false", "no"):
        return "off"
    return "require" if v == "require" else "on"


def workspace_from_argv(argv: list[str]) -> str:
    """-w/--workspace dari argv tanpa argparse (dipanggil sebelum cli.py meng-import apa pun)."""
    ws = "."
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            break
        if a in ("-w", "--workspace") and i + 1 < len(argv):
            ws = argv[i + 1]
            i += 1
        elif a.startswith("--workspace="):
            ws = a.split("=", 1)[1]
        elif a.startswith("-w") and len(a) > 2 and not a.startswith("--"):
            ws = a[2:]
        i += 1
    return os.path.abspath(os.path.expanduser(ws))


def _covers_home(workspace: str, home: str) -> bool:
    ws = os.path.realpath(workspace)
    return ws == os.sep or os.path.realpath(home).startswith(ws.rstrip(os.sep) + os.sep) \
        or ws == os.path.realpath(home)


def build_args(bwrap: str, workspace: str, *, home: str | None = None,
               extra_rw: list[str] | None = None, cwd: str | None = None) -> list[str]:
    """Argumen bwrap (tanpa perintah). Workspace di-bind lewat path aslinya; bila user
    mengetik path symlink, symlink itu (ikut ter-ro-bind dari /) menunjuk ke sana."""
    home = home or os.path.expanduser("~")
    a = [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
         "--unshare-pid", "--unshare-ipc", "--die-with-parent",
         "--bind", "/tmp", "/tmp"]

    def bind(flag: str, src: str, dst: str | None = None):
        if os.path.lexists(src):
            a.extend([flag, src, dst or src])

    for d in HIDE_DIRS:
        if os.path.isdir(d):
            a.extend(["--tmpfs", d])
    # Clipboard (wl-paste / xclip lewat Xwayland) tetap jalan: hanya socket display
    # dan cookie X-nya yang dikembalikan ke /run/user/<uid>.
    rt = os.getenv("XDG_RUNTIME_DIR", "")
    if rt and os.path.isdir(rt):
        a.extend(["--dir", rt, "--chmod", "0700", rt])
        wl = os.getenv("WAYLAND_DISPLAY", "")
        if wl:
            bind("--ro-bind", wl if os.path.isabs(wl) else os.path.join(rt, wl))
        xa = os.getenv("XAUTHORITY", "")
        if xa.startswith(rt.rstrip("/") + "/"):
            bind("--ro-bind", xa)
    for f in sorted({os.path.realpath(f) for f in HIDE_FILES}):     # /var/run → /run
        if os.path.exists(f) and not os.path.isdir(f):
            a.extend(["--ro-bind", "/dev/null", f])

    for rel in HOME_RW:
        bind("--bind", os.path.join(home, rel))
    for rel in REPO_RW:
        bind("--bind", os.path.join(REPO, rel))
    for p in extra_rw if extra_rw is not None else \
            [p for p in os.getenv("AJBOT_SANDBOX_RW", "").split(":") if p]:
        bind("--bind", os.path.abspath(os.path.expanduser(p)))
    # Workspace terakhir: bind ini harus menang atas ro-bind induknya.
    real = os.path.realpath(workspace)
    a.extend(["--bind", real, real])
    a.extend(["--chdir", cwd or os.getcwd()])
    return a


def _warn(msg: str) -> None:
    sys.stderr.write(f"\033[33maj-bot: {msg}\033[0m\n")


def reexec_in_sandbox(argv: list[str]) -> None:
    """Exec ulang cli.py di dalam bwrap. Kembali (tanpa sandbox) hanya bila dimatikan,
    sudah di dalam sandbox, atau bwrap tidak tersedia dan mode bukan `require`."""
    if os.getenv(MARK) == "1":
        return
    m = mode()
    if m == "off":
        return
    if any(a in ("-h", "--help", "--quota") for a in argv):
        return
    workspace = workspace_from_argv(argv)
    if not os.path.isdir(workspace):
        return          # cli.py yang melaporkan workspace tidak ada

    def give_up(why: str) -> None:
        if m == "require":
            _warn(f"{why} — AJBOT_SANDBOX=require, aj-bot tidak dijalankan.")
            sys.exit(1)
        _warn(f"{why} — berjalan TANPA sandbox: script buatan agent bisa menulis "
              "ke luar workspace. Pasang: sudo apt install bubblewrap")

    bwrap = shutil.which("bwrap")
    if not bwrap:
        return give_up("bubblewrap (bwrap) tidak terpasang")
    for d in [os.path.expanduser("~/.aj-bot")] + [os.path.join(REPO, r) for r in REPO_RW]:
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
    args = build_args(bwrap, workspace)
    # Probe dulu: kernel/AppArmor bisa melarang user namespace. Lebih baik jalan dengan
    # peringatan daripada aj-bot mati dengan pesan bwrap yang membingungkan.
    try:
        probe = subprocess.run(args + ["--", "true"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10)
        err = probe.stderr.decode(errors="replace").strip()
        ok = probe.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as e:
        ok, err = False, str(e)
    if not ok:
        return give_up(f"sandbox bwrap gagal dibuat ({err.splitlines()[-1] if err else 'kode bukan nol'})")
    if _covers_home(workspace, os.path.expanduser("~")):
        _warn(f"workspace {workspace} memuat seluruh HOME — sandbox tidak melindungi apa pun "
              "di dalamnya. Jalankan aj-bot dari folder proyek.")

    os.environ[MARK] = "1"
    os.execv(bwrap, args + ["--", sys.executable, os.path.abspath(sys.argv[0]), *argv])
