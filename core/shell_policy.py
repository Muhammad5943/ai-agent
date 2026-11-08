"""
Batas kerja agent di terminal: HANYA pekerjaan di folder proyeknya sendiri.

Permintaan user, 17 Okt 2026, setelah insiden ~/.local/bin/cc: agent hanya boleh
mengerjakan folder proyeknya. Terminal dipakai untuk alat framework proyek itu (npm,
composer, php artisan, cargo, flutter, ...) — menambah dependency, build, test,
menjalankan aplikasi — bukan untuk mengutak-atik apa pun di luar proyek.

Karena itu modul ini memakai DAFTAR IZIN, bukan daftar larangan. Daftar larangan
selalu bolong (insiden itu memakai `mv` biasa); daftar izin gagal ke arah aman —
perintah yang belum dikenal ditolak dan agent harus meminta user.

Satu fungsi publik: `classify_shell(command, workspace)` → alasan penolakan atau None.
Lapisan izin (core/permissions.py) memanggilnya untuk setiap tool shell, di semua mode.

Ini pencocokan teks perintah, bukan sandbox: script yang ditulis agent lalu dijalankan
(`node seed.js`, `python x.py`) bisa melakukan apa pun yang tidak terlihat di sini.
"""

import os
import re
import shlex

# ---------------------------------------------------------------- penguraian

# Perintah yang hanya membaca atau hanya mengubah state shell itu sendiri.
READ_ONLY_COMMANDS = {
    "cat", "ls", "head", "tail", "less", "more", "stat", "file", "wc", "grep", "egrep",
    "fgrep", "rg", "readlink", "realpath", "which", "type", "echo", "printf", "pwd",
    "test", "[", "du", "df", "diff", "jq", "yq", "tree", "env", "printenv", "claude",
    "find", "sort", "uniq", "cut", "awk", "sed", "tr", "basename", "dirname", "date",
    "whoami", "id", "uname", "hostname", "ps", "free", "uptime", "lsof", "ss", "netstat",
    "sleep", "true", "false", "xxd", "od", "md5sum", "sha1sum", "sha256sum", "column",
    "nl", "rev", "seq", "nproc", "locale", "lsb_release", "ldd", "nm", "objdump",
    "strings", "cmp", "comm", "join", "paste", "fold", "fmt", "expr", "bc",
    "source", ".", "export", "unset", "set", "wait", "jobs", "exit", "kill",
}

# Alat sistem Ubuntu. Mengubah sistem kecuali subperintah pertamanya ada di himpunan baca. Himpunan kosong
# = selalu ditolak.
SYSTEM_TOOLS: dict[str, set[str]] = {
    "apt": {"list", "show", "search", "policy", "depends", "rdepends", "showsrc"},
    "apt-get": set(), "aptitude": {"search", "show"}, "add-apt-repository": set(),
    "dpkg": {"-l", "-L", "-s", "-S", "-p", "--list", "--listfiles", "--status",
             "--search", "--print-architecture", "--get-selections", "--version"},
    "dpkg-reconfigure": set(), "snap": {"list", "info", "find", "version", "connections"},
    "flatpak": {"list", "info", "search", "remotes"},
    "systemctl": {"status", "show", "cat", "list-units", "list-unit-files", "list-timers",
                  "is-active", "is-enabled", "is-failed", "--version"},
    "service": {"--status-all"},
    "update-alternatives": {"--display", "--query", "--list", "--get-selections"},
    "gsettings": {"get", "list-schemas", "list-keys", "list-recursively", "range",
                  "describe", "writable"},
    "dconf": {"read", "list", "dump", "watch"},
    "crontab": {"-l"}, "ufw": {"status"},
    "timedatectl": {"status", "show", "list-timezones"},
    "hostnamectl": {"status"}, "localectl": {"status", "list-locales", "list-keymaps"},
    "chsh": set(), "usermod": set(), "useradd": set(), "userdel": set(), "passwd": set(),
    "groupadd": set(), "update-grub": set(), "update-initramfs": set(),
    "modprobe": set(), "insmod": set(), "rmmod": set(), "ldconfig": set(),
    "sysctl": {"-a", "-n"}, "mount": set(), "umount": set(),
}


# Pembungkus yang menjalankan perintah lain sebagai argumennya.
# `xargs` sengaja TIDAK di sini: targetnya datang dari stdin, jadi tidak bisa diperiksa.
WRAPPERS = {"env", "nohup", "time", "nice", "ionice", "command", "exec", "stdbuf",
            "timeout", "unbuffer"}


def _split_operators(command: str) -> list[str]:
    """
    Memecah baris shell di `&&`, `||`, `;`, `|`, dan baris baru — kecuali di dalam kutip.

    Dulu dipecah dengan regex polos, sehingga `python3 -c "import x; print(x.v)"` menjadi
    dua perintah dan potongan `print(x.v)"` ditolak sebagai "bukan alat framework". Model
    lalu mengulang perintah yang sama sampai loop guard menghentikan giliran — padahal
    `python -c "...; ..."` adalah langkah debugging paling umum. Isi `sh -c "..."` tetap
    diperiksa: segments() membukanya lagi secara rekursif.
    """
    parts, buf, quote, i = [], [], "", 0
    while i < len(command):
        ch = command[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(command):
                buf.append(command[i + 1])
                i += 1
            elif ch == quote:
                quote = ""
        elif ch == "\\" and i + 1 < len(command):
            buf.append(ch + command[i + 1])
            i += 1
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif command.startswith(("&&", "||"), i):
            parts.append("".join(buf))
            buf = []
            i += 1
        elif ch in ";|\n":
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    if quote:
        # Kutip tidak tertutup: tidak jelas mana argumen dan mana perintah, jadi pakai
        # pemecahan lama yang konservatif (memeriksa lebih banyak, bukan lebih sedikit).
        return re.split(r"&&|\|\||[;|\n]", command)
    parts.append("".join(buf))
    return parts


def segments(command: str) -> list[list[str]]:
    """Kata-kata tiap perintah dalam satu baris shell, pembungkus & `sh -c` dibuka."""
    out: list[list[str]] = []
    # Isi $(...) dan `...` ikut diperiksa sebagai perintah tersendiri.
    for inner in re.findall(r"\$\(([^()]*)\)|`([^`]*)`", command):
        out.extend(segments(inner[0] or inner[1]))
    for segment in _split_operators(command):
        try:
            words = shlex.split(segment)
        except ValueError:
            words = segment.split()
        words = [w for w in words if w != "&"]
        while words:
            # Lewati penugasan variabel di depan perintah (FOO=bar cmd ...).
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
                words = words[1:]
            elif os.path.basename(words[0]) in WRAPPERS and len(words) > 1:
                words = words[1:]
                # Opsi & durasinya: `timeout 30 npm test`, `nice -n 10 cargo build`.
                while words and (words[0].startswith("-")
                                 or re.fullmatch(r"[\d.]+[smhd]?", words[0])):
                    words = words[1:]
            else:
                break
        if not words:
            continue
        # bash -c "sudo ..." — tanpa ini larangan cukup dibungkus satu lapis.
        if os.path.basename(words[0]) in ("sh", "bash", "zsh", "dash") and "-c" in words:
            idx = words.index("-c")
            if idx + 1 < len(words):
                out.extend(segments(words[idx + 1]))
                continue
        out.append(words)
    return out


_REDIRECT = re.compile(r"^(\d*|&)(>>?|>\|)(.*)$")


def _split_redirects(words: list[str]) -> tuple[list[str], list[str]]:
    """Memisahkan target redirect (`> file`, `2>>log`) dari argumen biasa."""
    plain, targets = [], []
    i = 0
    while i < len(words):
        m = _REDIRECT.match(words[i])
        if m and not words[i].startswith(("-", "/", ".")):
            rest = m.group(3)
            if rest.startswith("&"):          # 2>&1
                i += 1
                continue
            if rest:
                targets.append(rest)
            elif i + 1 < len(words):
                targets.append(words[i + 1])
                i += 1
        elif words[i] in ("<", "<<", "<<<") and i + 1 < len(words):
            i += 1
        else:
            plain.append(words[i])
        i += 1
    return plain, targets


# ------------------------------------------------------------------- path

# Workspace kosong (test, pemanggil lama) = akar khayalan: path relatif dianggap di
# dalam, path absolut di luar.
_VIRTUAL_ROOT = "/__workspace__"
_DEVICE_OK = ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty")


def _resolve(arg: str, cwd: str) -> str:
    text = arg.replace("${HOME}", "~").replace("$HOME", "~")
    path = os.path.expanduser(os.path.expandvars(text))
    if not os.path.isabs(path):
        path = os.path.join(cwd, path)
    return os.path.normpath(path)


def _inside(path: str, workspace: str) -> bool:
    return path == workspace or path.startswith(workspace.rstrip("/") + "/")


def _path_args(args: list[str]) -> list[str]:
    """Argumen yang tampak seperti path. Opsi --x=path ikut, URL dan kode tidak."""
    found = []
    for arg in args:
        value = arg.split("=", 1)[1] if arg.startswith("-") and "=" in arg else arg
        if not value or value.startswith("-") or "://" in value or re.search(r"\s", value):
            continue
        found.append(value)
    return found


def _outside(paths: list[str], cwd: str, workspace: str) -> str | None:
    # Teks path DAN path aslinya (symlink diikuti) harus di dalam: `echo x > link/f`
    # dengan link → ~/.hermes tampak di dalam proyek kalau hanya teksnya yang diperiksa.
    ws_real = os.path.realpath(workspace)
    for p in paths:
        if p in _DEVICE_OK:
            continue
        resolved = _resolve(p, cwd)
        if not _inside(resolved, workspace) or not _inside(os.path.realpath(resolved), ws_real):
            return p
    return None


def _link_flags(cmd: str, args: list[str]) -> tuple[bool, bool]:
    """(membuat symlink, membuat hard link) untuk ln / cp."""
    short = "".join(a[1:] for a in args if a.startswith("-") and not a.startswith("--"))
    if cmd == "ln":
        symbolic = "s" in short or "--symbolic" in args
        return symbolic, not symbolic
    if cmd == "cp":
        return ("s" in short or "--symbolic-link" in args,
                "l" in short or "--link" in args)
    return False, False


def _target_dir(args: list[str]) -> str | None:
    """Nilai -t / --target-directory (cp/ln/mv): tujuannya bukan argumen terakhir."""
    for i, a in enumerate(args):
        if a in ("-t", "--target-directory") and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--target-directory="):
            return a.split("=", 1)[1]
        if a.startswith("-t") and not a.startswith("--") and len(a) > 2:
            return a[2:]
    return None


def _link_escape(cmd: str, args: list[str], cwd: str, ws: str) -> str | None:
    """
    Symlink/hard link ke luar proyek. Membaca di luar proyek boleh, tetapi tautan seperti
    itu membuat tulisan berikutnya (write_file, redirect, tulisan aj-bot sendiri ke
    .ajbot/) mendarat di luar proyek — `ln -s ~/.zshrc .ajbot/activity-log.md`.
    """
    symbolic, hard = _link_flags(cmd, args)
    if not (symbolic or hard):
        return None
    tdir = _target_dir(args)
    paths = [p for p in _path_args(args) if p != tdir]
    if tdir:
        sources, dest = paths, tdir
    else:
        sources, dest = paths[:-1], (paths[-1] if paths else ".")
        if cmd == "ln" and len(paths) == 1:     # `ln -s ~/x` → tautan di cwd
            sources, dest = paths, "."
    dest_abs = _resolve(dest, cwd)
    link_dir = dest_abs if os.path.isdir(dest_abs) or tdir else os.path.dirname(dest_abs)
    for src in sources:
        # Target symlink relatif dihitung dari folder tautannya, bukan dari cwd.
        base = link_dir if (symbolic and cmd == "ln") else cwd
        target = os.path.realpath(_resolve(src, base))
        if not _inside(target, os.path.realpath(ws)):
            kind = "symlink" if symbolic else "hard link"
            return (f"`{cmd}` membuat {kind} ke {src}, di luar folder proyek — tulisan lewat "
                    f"tautan itu akan mengubah file di luar proyek. Salin isinya (cp biasa) "
                    f"bila hanya perlu dibaca")
    return None


def workspace_too_broad(workspace: str) -> bool:
    """Home, / atau induk home: "di dalam proyek" jadi tidak berarti apa-apa."""
    if not workspace:
        return False
    ws = os.path.normpath(os.path.abspath(os.path.expanduser(workspace)))
    home = os.path.normpath(os.path.expanduser("~"))
    return ws == "/" or _inside(home, ws)


# ------------------------------------------------------- deteksi framework

# Penanda berkas → alat framework yang boleh dipakai. Di proyek yang belum punya satu
# pun penanda (proyek baru), semua alat boleh supaya `cargo init`/`npm init` bisa jalan.
STACKS: dict[str, tuple[tuple[str, ...], set[str]]] = {
    "node": (("package.json", "deno.json", "deno.jsonc"),
             {"npm", "npx", "pnpm", "pnpx", "yarn", "bun", "bunx", "node", "deno", "tsc",
              "tsx", "ts-node", "vite", "next", "nuxt", "nuxi", "ng", "vue", "eslint",
              "prettier", "jest", "vitest", "playwright", "corepack", "prisma",
              "sequelize", "sequelize-cli", "knex", "typeorm", "drizzle-kit"}),
    "php": (("composer.json", "artisan"),
            {"php", "composer", "phpunit", "pest", "phpstan", "pint", "laravel"}),
    "rust": (("Cargo.toml",), {"cargo", "rustc", "rustfmt", "diesel", "sqlx",
                               "sea-orm-cli", "trunk", "wasm-pack"}),
    "go": (("go.mod",), {"go", "gofmt", "goose", "migrate", "air"}),
    "python": (("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "Pipfile",
                "manage.py"),
               {"python", "python3", "pip", "pip3", "uv", "poetry", "pipenv", "pytest",
                "ruff", "black", "mypy", "flake8", "isort", "django-admin", "flask",
                "uvicorn", "gunicorn", "alembic", "streamlit"}),
    "dart": (("pubspec.yaml",), {"flutter", "dart"}),
    "java": (("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle"),
             {"mvn", "gradle", "java", "javac", "kotlin", "kotlinc"}),
    "dotnet": ((".csproj", ".sln", ".fsproj"), {"dotnet"}),
    "ruby": (("Gemfile",), {"ruby", "bundle", "bundler", "rails", "rake", "rspec"}),
}
_SKIP_DIRS = {".git", "node_modules", "vendor", "target", "build", "dist", ".venv",
              "venv", "__pycache__", ".dart_tool", ".next"}


def detect_stacks(workspace: str) -> set[str]:
    """Stack yang dipakai proyek, dari penanda di akar dan dua tingkat di bawahnya."""
    if not workspace or not os.path.isdir(workspace):
        return set(STACKS)
    names: set[str] = set()
    for root, dirs, files in os.walk(workspace):
        depth = root[len(workspace):].count(os.sep)
        dirs[:] = [] if depth >= 2 else [d for d in dirs if d not in _SKIP_DIRS]
        names.update(files)
    found = {stack for stack, (markers, _) in STACKS.items()
             if any(n == m or (m.startswith(".") and n.endswith(m))
                    for n in names for m in markers)}
    return found or set(STACKS)


def _framework_tools(stacks: set[str]) -> set[str]:
    return set().union(*(STACKS[s][1] for s in stacks))


# ---------------------------------------------- pengecualian di dalam alat framework

# Perintah framework yang MENULIS ke database. Data hanya boleh dibaca (lihat
# tools/database_tools.py); migrasi & seeder dijalankan user sendiri.
_DB_WRITE_COMMANDS = [
    r"\bartisan\s+(migrate(?!:status)\S*|db:seed|db:wipe|db(?=\s|$)|tinker"
    r"|queue:(work|listen|retry|flush)|schedule:(run|work))",
    r"\bprisma\s+(migrate\s+(dev|deploy|reset|resolve)|db\s+(push|seed|execute)|studio)",
    r"\bsequelize(-cli)?\s+db:",
    r"\bknex\s+(migrate:(latest|up|down|rollback|unlock)|seed:run)",
    r"\btypeorm\S*\s+(migration:(run|revert)|schema:(sync|drop)|query)",
    r"\bdrizzle-kit\s+(push|migrate|drop)",
    r"\b(rails|rake)\s+db:(?!migrate:status|version)",
    r"\bmanage\.py\s+(migrate|flush|loaddata|dbshell|shell|createsuperuser|changepassword)\b",
    r"\b(flask\s+db|alembic)\s+(upgrade|downgrade|stamp)\b",
    r"\bdiesel\s+(migration\s+(run|redo|revert)|database\s+(reset|setup))",
    r"\bsqlx\s+(migrate\s+(run|revert)|database\s+(create|drop|reset|setup))",
    r"\bsea-orm-cli\s+migrate(?!\s+(generate|status|init))",
    r"\bdotnet\s+ef\s+database\s+(update|drop)",
    r"^goose\b.*\b(up|up-by-one|up-to|down|down-to|redo|reset)\b",
    r"^migrate\b.*\b(up|down|drop|force|goto)\b",
    r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?\S*(migrat|seed|db:)",
    r"\bcomposer\s+(run(-script)?\s+)?\S*(migrat|seed)",
]

# CLI database langsung: jalannya lewat tool db_query, yang memeriksa query & target.
DB_CLIS = {"mysql", "mariadb", "psql", "pg_dump", "pg_restore", "pg_dumpall", "mongosh",
           "mongo", "mongodump", "mongorestore", "mongoimport", "mongoexport", "sqlite3",
           "redis-cli", "mysqldump", "mariadb-dump", "mysqladmin", "createdb", "dropdb"}


def _global_install(cmd: str, args: list[str], words: list[str], cwd: str,
                    workspace: str, venv_active: bool) -> str | None:
    """Pemasangan yang mendarat di luar proyek (~/.cargo/bin, prefix global, dsb.)."""
    first = args[0] if args else ""
    if cmd in ("npm", "pnpm", "bun", "yarn", "deno") and ("-g" in args or "--global" in args):
        return f"`{cmd}` memasang paket secara global"
    if cmd == "yarn" and first == "global":
        return "`yarn global` memasang paket secara global"
    if cmd in ("npm", "pnpm") and (first in ("config", "set") or args == ["link"]):
        return f"`{cmd} {first}` mengubah konfigurasi global"
    if cmd == "composer" and (first in ("global", "self-update", "selfupdate")
                              or "--global" in args or "-g" in args):
        return f"`composer {first}` mengubah instalasi global"
    if cmd in ("cargo", "go") and first == "install":
        return f"`{cmd} install` memasang biner ke luar proyek (pakai `{cmd} add`/`get`)"
    if cmd in ("flutter", "dart") and (first in ("upgrade", "downgrade", "channel", "config")
                                       or args[:2] == ["pub", "global"]):
        return f"`{cmd} {first}` mengubah SDK atau instalasi global"
    if cmd == "dotnet" and first == "tool" and ("-g" in args or "--global" in args):
        return "`dotnet tool -g` memasang alat secara global"
    if cmd == "uv" and first == "tool":
        return "`uv tool` memasang alat secara global"
    pip = cmd in ("pip", "pip3") or (cmd.startswith("python") and args[:2] == ["-m", "pip"])
    if pip and any(a in ("install", "uninstall") for a in args):
        if "--user" in args or "--break-system-packages" in args:
            return "`pip --user` memasang paket ke luar proyek"
        exe = _resolve(words[0], cwd) if "/" in words[0] else ""
        env_venv = os.environ.get("VIRTUAL_ENV", "")
        in_venv = (venv_active or (exe and _inside(exe, workspace))
                   or (env_venv and _inside(os.path.normpath(env_venv), workspace)))
        if not in_venv:
            return ("`pip install` di luar virtualenv proyek memasang ke luar proyek — "
                    "pakai .venv/bin/pip, `uv add`, atau `poetry add`")
    return None


def _git(args: list[str]) -> str | None:
    sub = next((a for a in args if not a.startswith("-")), "")
    if sub == "push":
        return "`git push` mengirim ke luar proyek — biarkan user yang mendorong"
    if sub == "config" and any(a in ("--global", "--system") for a in args):
        return "`git config --global` mengubah konfigurasi di luar proyek"
    return None


_LOCAL_HOSTS = re.compile(r"^(https?://)?(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(:\d+)?(/|$)")


_HTTP_WRITE_FLAGS = ("-d", "--data", "--data-raw", "--data-binary", "--data-urlencode",
                     "-F", "--form", "--json", "-T", "--upload-file", "--post-data",
                     "--post-file", "--body-data", "--body-file")


def _http(args: list[str]) -> str | None:
    # POST/PUT/DELETE ke API proyek = insert/update/delete lewat aplikasi; sama terlarangnya
    # dengan query tulis langsung.
    method = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-X", "--request",
                                                                          "--method")), "")
    method = method or next((a.split("=", 1)[1] for a in args
                             if a.startswith(("--request=", "--method=", "-X"))
                             and len(a) > 2 and "=" in a), "")
    if method.upper() not in ("", "GET", "HEAD", "OPTIONS") or any(
            a.split("=", 1)[0] in _HTTP_WRITE_FLAGS for a in args):
        return ("request yang mengirim data (POST/PUT/PATCH/DELETE) bisa mengubah data — "
                "agent hanya boleh GET; berikan perintahnya sebagai saran ke user")
    if any(re.fullmatch(r"(POST|PUT|PATCH|DELETE)", a) for a in args):
        return "request POST/PUT/PATCH/DELETE bisa mengubah data — agent hanya boleh GET"
    urls = [a for a in args if not a.startswith("-") and ("://" in a or "localhost" in a
                                                         or re.match(r"^\d+\.\d+", a))]
    outside = [u for u in urls if not _LOCAL_HOSTS.match(u)]
    if outside:
        return f"akses jaringan ke {outside[0]} — hanya localhost (aplikasi proyek) yang boleh"
    return None


# Penulis file yang boleh dipakai di DALAM folder proyek.
_WRITERS_LAST_ARG = {"cp", "ln"}           # sumber boleh di luar, tujuan wajib di dalam
_WRITERS = {"mkdir", "touch", "mv", "rm", "rmdir", "chmod", "tar", "unzip", "zip", "gzip",
            "gunzip", "tee", "truncate", "patch", "unlink"}


# Penghapus yang bisa mengosongkan proyek sekaligus.
_REMOVERS = {"rm", "rmdir", "mv", "unlink"}


def _wipes_workspace(cmd: str, args: list[str], cwd: str, ws: str) -> str | None:
    """
    Menolak penghapusan folder proyek itu sendiri, atau seluruh isinya lewat glob.

    "Di dalam proyek" mencakup folder proyek itu sendiri, sehingga `rm -rf <workspace>`
    lolos semua pemeriksaan path. Kejadian nyata (25 Okt 2026, toko-online Rust, --yolo):
    setelah compile error berulang, model memutuskan "mulai dari awal" dengan
    `rm -rf /home/muhammad/toko-online-rust && mkdir ...` — seluruh kode yang sudah ditulis
    hilang tanpa bisa dikembalikan, dan giliran habis sebelum proyeknya dibangun ulang.
    """
    if cmd not in _REMOVERS:
        return None
    for p in _path_args(args):
        target = _resolve(p, cwd)
        whole = target == ws or (
            os.path.basename(p) in ("*", ".*") and os.path.dirname(target) == ws)
        if whole:
            return (f"`{cmd} {p}` menghapus/memindahkan SELURUH folder proyek — tidak bisa "
                    f"dibatalkan. Perbaiki error yang ada di file yang bermasalah; kalau "
                    f"memang perlu mulai ulang, tanyakan ke user dulu")
    return None


# --------------------------------------------------------------- keputusan

def classify_shell(command: str, workspace: str = "") -> str | None:
    """Alasan menolak perintah ini, atau None bila masih di dalam batas kerja proyek."""
    ws = (os.path.normpath(os.path.abspath(os.path.expanduser(workspace)))
          if workspace else _VIRTUAL_ROOT)
    if workspace and workspace_too_broad(workspace):
        broad = f"workspace '{ws}' terlalu luas (home atau /) — jalankan aj-bot dari folder proyek"
    else:
        broad = None
    stacks = detect_stacks(workspace) if workspace else set(STACKS)
    tools = _framework_tools(stacks)
    cwd = ws
    venv_active = False

    for raw in segments(command):
        words, redirects = _split_redirects(raw)
        bad = _outside(redirects, cwd, ws)
        if bad:
            return f"menulis ke {bad}, di luar folder proyek"
        if redirects and broad:
            return broad
        if not words:
            continue
        cmd = os.path.basename(words[0])
        args = words[1:]
        text = " ".join(words)

        if cmd in ("cd", "pushd"):
            target = args[0] if args else "~"
            cwd = _resolve(target, cwd) if target != "-" else cwd
            continue
        if cmd in ("source", ".") and args and args[0].endswith("bin/activate"):
            venv_active = _inside(_resolve(args[0], cwd), ws)
            continue
        if cmd in DB_CLIS:
            return (f"`{cmd}` membuka database langsung — pakai tool db_query (hanya SELECT, "
                    f"hanya database proyek)")

        if cmd == "xargs":
            inner = next((os.path.basename(a) for a in args if not a.startswith("-")), "echo")
            if inner not in READ_ONLY_COMMANDS or inner in ("kill", "sed"):
                return f"`xargs {inner}` — target dari stdin tidak bisa diperiksa; pakai daftar path eksplisit"
            continue
        if cmd in SYSTEM_TOOLS:
            # Hanya subperintah baca (apt list, systemctl status); sisanya ditolak di
            # core/permissions.py dengan alasan yang lebih spesifik.
            sub = next((a for a in args if not a.startswith("--user") and a != "--no-pager"), "")
            if sub in SYSTEM_TOOLS[cmd]:
                continue
            return f"`{f'{cmd} {sub}'.strip()}` mengubah konfigurasi sistem"
        if cmd in READ_ONLY_COMMANDS:
            if cmd == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok", "-okdir",
                                           "-fprint", "-fprintf", "-fls") for a in args):
                return "`find -delete/-exec` dapat mengubah file — pakai tool file proyek"
            if cmd == "sed" and any(a.startswith("-i") or a == "--in-place" for a in args):
                bad = _outside(_path_args(args), cwd, ws)
                if bad or not _inside(cwd, ws):
                    return f"`sed -i` mengubah {bad or 'file'} di luar folder proyek"
            if cmd == "sort" and any(a.startswith("-o") for a in args):
                return "`sort -o` menulis file — pakai redirect ke file di dalam proyek"
            continue

        # Semua di bawah ini menulis atau menjalankan sesuatu: wajib di dalam proyek.
        if broad:
            return broad
        if not _inside(cwd, ws):
            return f"`{cmd}` dijalankan di {cwd}, di luar folder proyek"

        if cmd in _WRITERS_LAST_ARG:
            paths = _path_args(args)
            tdir = _target_dir(args)
            bad = _outside([tdir] if tdir else paths[-1:], cwd, ws)
            if bad:
                return f"`{cmd}` menulis ke {bad}, di luar folder proyek"
            link = _link_escape(cmd, args, cwd, ws)
            if link:
                return link
            continue
        if cmd in _WRITERS:
            bad = _outside(_path_args(args), cwd, ws)
            if bad:
                return f"`{cmd}` mengubah {bad}, di luar folder proyek"
            wipe = _wipes_workspace(cmd, args, cwd, ws)
            if wipe:
                return wipe
            continue
        if cmd == "git":
            reason = _git(args) or (_outside(_path_args(args), cwd, ws) and
                                    f"`git` menyentuh path di luar folder proyek")
            if reason:
                return reason
            continue
        if cmd in ("curl", "wget", "http", "https", "xh"):
            reason = _http(args)
            if reason:
                return reason
            bad = _outside([a for a in _path_args(args) if "://" not in a
                            and not _LOCAL_HOSTS.match(a)], cwd, ws)
            if bad:
                return f"`{cmd}` menulis ke {bad}, di luar folder proyek"
            continue

        for pattern in _DB_WRITE_COMMANDS:
            if re.search(pattern, text):
                return (f"`{text[:60]}` menulis ke database (migrasi/seeder/shell DB) — agent "
                        f"hanya boleh membaca data; berikan perintahnya sebagai saran ke user")

        is_framework = cmd in tools or (cmd.startswith("python") and "python" in stacks)
        local_exe = "/" in words[0] and _inside(_resolve(words[0], cwd), ws)
        script = (cmd in ("bash", "sh", "zsh") and args
                  and _inside(_resolve(args[0], cwd), ws))
        build_file = (cmd in ("make", "just", "task")
                      and any(os.path.isfile(os.path.join(cwd, f)) for f in
                              ("Makefile", "makefile", "GNUmakefile", "justfile",
                               "Justfile", "Taskfile.yml", "Taskfile.yaml")))
        if not (is_framework or local_exe or script or build_file):
            known = ", ".join(sorted(stacks))
            return (f"`{cmd}` bukan alat framework proyek ini (stack: {known}) — di terminal "
                    f"agent hanya boleh memakai alat framework, git lokal, dan file di dalam "
                    f"folder proyek")

        reason = _global_install(cmd, args, words, cwd, ws, venv_active)
        if reason:
            return reason
        bad = _outside(_path_args(args), cwd, ws)
        if bad:
            return f"`{cmd}` menyentuh {bad}, di luar folder proyek"
    return None
