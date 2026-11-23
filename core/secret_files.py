"""
File & variabel rahasia yang tidak boleh sampai ke model (revisi #5 F0,
xplan/revision-aj-bot-5-figma-mcp.md).

Kenapa perlu: di `-p auto` setiap hasil tool dikirim ke provider LLM pihak ketiga.
Audit revisi #4 menemukan `read_file('.env')` lolos tanpa hambatan, begitu juga
`cat .env` dan `printenv` di terminal — yang terakhir bahkan membocorkan API key milik
AJ-Bot sendiri, karena proses terminal mewarisi env yang dimuat dari `.env` AJ-Bot.
Revisi #5 akan menaruh token Figma di `.env` proyek, jadi celah ini wajib ditutup dulu.

Tiga lapisan, masing-masing menutup jalur yang berbeda:
  1. `is_secret_path` — dipakai tool file (read/edit/write/grep/search/code_context).
     Dicek DI DALAM tool, bukan hanya di lapisan izin CLI, supaya Streamlit, sub-agent,
     dan frontend lain ikut terlindungi.
  2. `shell_secret_reason` — perintah terminal yang menyebut file rahasia atau
     mencetak seluruh environment. Dipanggil dari core/permissions.py.
  3. `scrubbed_env` — env untuk subprocess tool, tanpa key rahasia milik AJ-Bot.

Yang sengaja TIDAK dicakup:
  - Isi `.gitignore`. Di sana juga ada log, build, dan cache yang sah dibaca saat debugging;
    menolak semuanya membuat agent buta. Daftar di sini adalah file yang hampir pasti
    berisi kredensial.
  - Mention `@.env` dari user sendiri: itu keputusan eksplisit user.
  - Script yang ditulis agent lalu dijalankan (`python baca.py`) — tidak terlihat dari
    teks perintah. Lapisan 3 membatasi kerusakannya untuk key milik AJ-Bot.
"""

from __future__ import annotations

import fnmatch
import os
import re

# Template contoh tanpa nilai asli — justru inilah yang harus dibaca agent untuk tahu
# nama variabel yang dibutuhkan proyek.
_ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist", ".defaults")

_SECRET_NAME_PATTERNS = (
    ".env", ".env.*", "*.env",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "*.jks",
    "id_rsa", "id_rsa.*", "id_dsa", "id_ecdsa", "id_ecdsa.*", "id_ed25519", "id_ed25519.*",
    "credentials.json", "credentials*.json", "service-account*.json", "*-credentials.json",
    "client_secret*.json", ".netrc", ".pgpass", ".pypirc", ".npmrc", ".git-credentials",
    "mcp.local.json",
)

# Glob untuk ripgrep (pola `!` = kecualikan). Disusun dari daftar di atas.
RG_EXCLUDE_GLOBS = tuple(f"!{p}" for p in _SECRET_NAME_PATTERNS)


def is_secret_path(path: str) -> bool:
    """True bila nama file ini hampir pasti berisi kredensial."""
    if not path:
        return False
    name = os.path.basename(os.path.normpath(str(path))).lower()
    if not name or name in (".", ".."):
        return False
    if name.endswith(".pub"):  # kunci publik SSH
        return False
    if (name.startswith(".env") or name.endswith(".env")) and name.endswith(_ENV_TEMPLATE_SUFFIXES):
        return False
    return any(fnmatch.fnmatch(name, p) for p in _SECRET_NAME_PATTERNS)


def secret_refusal(path: str, action: str = "membaca") -> str:
    """Pesan penolakan untuk model: alasan + jalan yang benar, supaya tidak memutar."""
    return (
        f"Error: '{path}' adalah file kredensial — agent tidak boleh {action}nya, karena "
        f"isinya ikut terkirim ke provider LLM. Untuk tahu NAMA variabel yang dibutuhkan, "
        f"baca file contoh (.env.example) atau kode yang memakainya. Bila nilainya perlu "
        f"diubah, tuliskan baris persisnya untuk diisi user sendiri. Jangan mencoba lewat "
        f"terminal atau script."
    )


# --------------------------------------------------------------------- terminal

# Perintah yang mencetak SELURUH environment bila dipanggil tanpa argumen.
_ENV_DUMPERS = {"env", "printenv", "export", "set", "declare"}


def shell_secret_reason(command: str) -> str | None:
    """Alasan menolak perintah terminal ini, atau None."""
    from core.shell_policy import segments

    try:
        parsed = segments(command)
    except Exception:
        parsed = [command.split()]
    for words in parsed:
        if not words:
            continue
        cmd = os.path.basename(words[0])
        args = words[1:]
        # `set -euo pipefail` dan `export -n X` itu sah; yang mencetak semuanya hanya
        # bentuk tanpa argumen (atau env/printenv yang argumennya opsi saja).
        dumps = not args or (cmd in ("env", "printenv")
                             and all(a.startswith("-") for a in args))
        if cmd in _ENV_DUMPERS and dumps:
            return f"`{cmd}` tanpa argumen mencetak seluruh environment, termasuk API key"
        if cmd == "printenv" and any(_looks_secret_var(a) for a in args):
            return "`printenv` membaca variabel kredensial"
        for arg in args:
            # Argumen bisa berupa path, glob, atau opsi=path (--env-file=.env).
            candidate = arg.split("=", 1)[1] if arg.startswith("-") and "=" in arg else arg
            if candidate.startswith("-"):
                continue
            if is_secret_path(candidate):
                return f"perintah ini menyentuh file kredensial '{candidate}'"
    # Ekspansi variabel kredensial ($NVIDIA_API_KEY, ${FIGMA_API_KEY}).
    for var in re.findall(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)", command):
        if _looks_secret_var(var):
            return f"perintah ini membaca variabel kredensial ${var}"
    return None


_SECRET_VAR = re.compile(r"(API_?KEY|TOKEN|SECRET|PASSWORD|PASSWD|PRIVATE_KEY|CREDENTIALS?)$",
                         re.IGNORECASE)


def _looks_secret_var(name: str) -> bool:
    return bool(_SECRET_VAR.search(name or ""))


# ------------------------------------------------------------------ environment

_APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_APP_ENV = os.path.join(_APP_DIR, ".env")


def _app_secret_keys(env_path: str = _APP_ENV) -> set[str]:
    """Nama variabel kredensial yang dimuat AJ-Bot dari `.env`-nya sendiri."""
    keys: set[str] = set()
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name = line.split("=", 1)[0].removeprefix("export ").strip()
                if _looks_secret_var(name):
                    keys.add(name)
    except OSError:
        pass
    return keys


def scrubbed_env(base: dict | None = None, env_path: str = _APP_ENV) -> dict:
    """
    Salinan environment untuk subprocess tool, tanpa key kredensial milik AJ-Bot.

    Hanya key yang berasal dari `.env` AJ-Bot yang dibuang. Variabel milik shell user
    atau proyek tetap diteruskan — script proyek mungkin memang membutuhkannya, dan
    proyek membaca rahasianya sendiri dari `.env` proyek, bukan dari env AJ-Bot.
    """
    env = dict(os.environ if base is None else base)
    for key in _app_secret_keys(env_path):
        env.pop(key, None)
    return env
