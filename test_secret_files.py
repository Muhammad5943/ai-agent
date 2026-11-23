"""
Revisi #5 F0 (xplan/revision-aj-bot-5-figma-mcp.md): file & variabel kredensial tidak
boleh sampai ke model. Tanpa jaringan; workspace sementara di /var/tmp
(lihat catatan sandbox: /tmp sengaja writable, jadi tidak membuktikan apa pun).
"""

import os
import shutil
import tempfile

import pytest

from core.secret_files import is_secret_path, scrubbed_env, shell_secret_reason


@pytest.fixture
def ws():
    root = tempfile.mkdtemp(prefix="ajbot-secret-", dir="/var/tmp")
    with open(os.path.join(root, ".env"), "w") as f:
        f.write("FIGMA_API_KEY=figd_RAHASIA_SEKALI\nDB_HOST=localhost\n")
    with open(os.path.join(root, ".env.example"), "w") as f:
        f.write("FIGMA_API_KEY=\nDB_HOST=\n")
    with open(os.path.join(root, "app.py"), "w") as f:
        f.write("import os\nKEY = os.getenv('FIGMA_API_KEY')\n")
    os.makedirs(os.path.join(root, "certs"))
    with open(os.path.join(root, "certs", "server.pem"), "w") as f:
        f.write("-----BEGIN PRIVATE KEY----- figd_RAHASIA_SEKALI\n")
    yield root
    shutil.rmtree(root, ignore_errors=True)


# ------------------------------------------------------------ pengenalan nama

@pytest.mark.parametrize("path", [
    ".env", ".env.local", ".env.production", "prod.env", "config/.env",
    "server.pem", "tls.key", "id_rsa", "id_ed25519", "credentials.json",
    "service-account-prod.json", ".netrc", ".npmrc", ".git-credentials",
    ".ajbot/mcp.local.json",
])
def test_dikenali_rahasia(path):
    assert is_secret_path(path)


@pytest.mark.parametrize("path", [
    ".env.example", ".env.sample", ".env.template", "id_rsa.pub", "app.py",
    "environment.py", "README.md", ".ajbot/mcp.json", "keyboard.js", "", ".",
])
def test_bukan_rahasia(path):
    assert not is_secret_path(path)


# ----------------------------------------------------------------- tool file

def test_read_file_menolak_env_tapi_boleh_contoh(ws):
    from tools.file_tools import ReadFileTool
    out = ReadFileTool().execute(ws, relative_path=".env")
    assert "figd_RAHASIA" not in out and "kredensial" in out
    out = ReadFileTool().execute(ws, relative_path=".env.example")
    assert "FIGMA_API_KEY" in out


def test_read_file_menolak_path_absolut_dan_bertingkat(ws):
    from tools.file_tools import ReadFileTool
    assert "kredensial" in ReadFileTool().execute(ws, relative_path=os.path.join(ws, ".env"))
    assert "kredensial" in ReadFileTool().execute(ws, relative_path="certs/server.pem")


def test_edit_file_menolak(ws):
    from tools.file_tools import EditFileTool
    out = EditFileTool().execute(ws, relative_path=".env", old_string="localhost",
                                 new_string="db")
    assert "kredensial" in out
    assert "localhost" in open(os.path.join(ws, ".env")).read()


def test_write_file_tidak_menimpa_tapi_boleh_membuat_baru(ws):
    from tools.file_tools import WriteFileTool
    out = WriteFileTool().execute(ws, relative_path=".env", content="X=1\n")
    assert "kredensial" in out
    assert "figd_RAHASIA" in open(os.path.join(ws, ".env")).read()
    out = WriteFileTool().execute(ws, relative_path="sub/.env", content="DB_HOST=localhost\n")
    assert "kredensial" not in out
    assert os.path.exists(os.path.join(ws, "sub", ".env"))


@pytest.mark.parametrize("pakai_rg", [True, False])
def test_grep_tidak_mencetak_isi_kredensial(ws, monkeypatch, pakai_rg):
    from tools import discovery_tools
    if not pakai_rg:
        monkeypatch.setattr(discovery_tools.shutil, "which", lambda _: None)
    elif not shutil.which("rg"):
        pytest.skip("ripgrep tidak terpasang")
    out = discovery_tools.GrepTool().execute(ws, pattern="RAHASIA|FIGMA_API_KEY")
    assert "figd_RAHASIA" not in out
    assert "app.py" in out, "file biasa tetap dicari"
    out = discovery_tools.GrepTool().execute(ws, pattern="RAHASIA", path=".env")
    assert "kredensial" in out and "figd_RAHASIA" not in out


def test_search_code_melewati_kredensial(ws):
    from tools.search_tools import SearchCodeTool
    out = SearchCodeTool().execute(ws, query="FIGMA_API_KEY")
    assert "figd_RAHASIA" not in out and "app.py" in out


def test_code_context_menolak(ws):
    from tools.code_context import CodeContextTool
    out = CodeContextTool().execute(ws, path=".env")
    assert "figd_RAHASIA" not in out


# ------------------------------------------------------------------ terminal

@pytest.mark.parametrize("cmd", [
    "cat .env", "head -5 .env.local", "grep KEY .env", "cp .env /var/tmp/x",
    "less certs/server.pem", "docker run --env-file=.env img", "printenv", "env",
    "export", "echo $NVIDIA_API_KEY", "curl -H \"X-Figma-Token: ${FIGMA_API_KEY}\" x",
    "printenv GROQ_API_KEY", "ls && cat config/.env",
])
def test_shell_ditolak(cmd):
    assert shell_secret_reason(cmd), cmd


@pytest.mark.parametrize("cmd", [
    "cat .env.example", "ls -la", "set -euo pipefail", "python app.py",
    "env FOO=1 python app.py", "printenv PATH", "echo $HOME", "grep -r getenv src/",
])
def test_shell_dibiarkan(cmd):
    assert shell_secret_reason(cmd) is None, cmd


def test_lapisan_izin_menolak_di_semua_mode(ws):
    from core.permissions import MODES, Decision, evaluate
    for mode in MODES.values():
        v = evaluate(mode, "read_file", {"relative_path": ".env"},
                     is_read_only=lambda n: True, always_allow={"read_file"}, workspace=ws)
        assert v.decision is Decision.DENY, mode
        v = evaluate(mode, "run_terminal_command", {"command": "cat .env"},
                     is_read_only=lambda n: False, always_allow={"run_terminal_command"},
                     workspace=ws)
        assert v.decision is Decision.DENY, mode
        v = evaluate(mode, "read_file", {"relative_path": ".env.example"},
                     is_read_only=lambda n: True, always_allow=set(), workspace=ws)
        assert v.decision is Decision.ALLOW


# --------------------------------------------------------------- environment

def test_env_subprocess_tanpa_key_milik_ajbot(tmp_path):
    app_env = tmp_path / ".env"
    app_env.write_text("NVIDIA_API_KEY=nv-123\nexport GROQ_API_KEY=g\nAJBOT_CHAIN=gemini\n"
                       "# OPENAI_API_KEY=x\n")
    base = {"NVIDIA_API_KEY": "nv-123", "GROQ_API_KEY": "g", "AJBOT_CHAIN": "gemini",
            "PATH": "/usr/bin", "OPENAI_API_KEY": "milik-shell-user"}
    env = scrubbed_env(base, env_path=str(app_env))
    assert "NVIDIA_API_KEY" not in env and "GROQ_API_KEY" not in env
    assert env["AJBOT_CHAIN"] == "gemini", "bukan kredensial"
    assert env["PATH"] == "/usr/bin"
    assert env["OPENAI_API_KEY"] == "milik-shell-user", "hanya key dari .env AJ-Bot yang dibuang"


def test_terminal_tidak_mewarisi_key_ajbot(ws, monkeypatch):
    from core import secret_files
    from tools.terminal_tools import RunTerminalCommandTool
    monkeypatch.setenv("NVIDIA_API_KEY", "nv-bocor")
    monkeypatch.setattr(secret_files, "_app_secret_keys", lambda *_: {"NVIDIA_API_KEY"})
    out = RunTerminalCommandTool().execute(ws, command="python3 -c \"import os;print(os.environ.get('NVIDIA_API_KEY','KOSONG'))\"")
    assert "nv-bocor" not in out and "KOSONG" in out
