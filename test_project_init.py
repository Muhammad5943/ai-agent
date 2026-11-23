"""
Revisi #5 F2 (xplan/revision-aj-bot-5-figma-mcp.md): `aj-bot init`.

Yang paling dijaga: init aman diulang (tidak menggandakan baris, tidak menimpa token
atau server lain milik user), token hanya masuk `.env`, dan `.env.example` +
`.gitignore` ikut disiapkan supaya agent tahu nama variabelnya tanpa melihat nilainya.
"""

import json
import os
import shutil
import stat
import tempfile

import pytest

from core.mcp_client import load_config, read_dotenv
from core.project_init import (
    FIGMA_DESKTOP_SERVER, FIGMA_ENV, GITIGNORE_LINES, init_project, verify_figma_token,
)


@pytest.fixture
def ws():
    root = tempfile.mkdtemp(prefix="ajbot-init-", dir="/var/tmp")
    yield root
    shutil.rmtree(root, ignore_errors=True)


def read(ws, rel):
    with open(os.path.join(ws, rel), encoding="utf-8") as f:
        return f.read()


def test_tanpa_figma_hanya_project_md_dan_gitignore(ws):
    r = init_project(ws)
    assert os.path.exists(os.path.join(ws, ".ajbot", "PROJECT.md"))
    assert not os.path.exists(os.path.join(ws, ".ajbot", "mcp.json"))
    assert not os.path.exists(os.path.join(ws, ".env"))
    for line in GITIGNORE_LINES:
        assert line in read(ws, ".gitignore").splitlines()
    assert ".gitignore" in r.created


def test_figma_token_menyiapkan_semua_file(ws):
    r = init_project(ws, figma="token", token="figd_abc123")
    assert read_dotenv(os.path.join(ws, ".env"))[FIGMA_ENV] == "figd_abc123"
    assert stat.S_IMODE(os.stat(os.path.join(ws, ".env")).st_mode) == 0o600
    assert f"{FIGMA_ENV}=" in read(ws, ".env.example").splitlines()
    assert "figd_abc123" not in read(ws, ".env.example")
    cfg = json.loads(read(ws, ".ajbot/mcp.json"))
    assert "figd_" not in json.dumps(cfg), "token tidak boleh masuk mcp.json"
    (server,) = load_config(ws)
    assert server.env[FIGMA_ENV] == "figd_abc123", "${VAR} di-resolve dari .env proyek"
    assert server.allowed_tools == ["get_figma_data", "download_figma_images"]
    assert server.read_only_tools == ["get_figma_data"]
    assert not any(n.startswith("Isi ") for n in r.notes)


def test_figma_tanpa_token_memberi_petunjuk(ws):
    r = init_project(ws, figma="token")
    assert read_dotenv(os.path.join(ws, ".env"))[FIGMA_ENV] == ""
    assert any("Personal access tokens" in n for n in r.notes)


def test_diulang_tidak_menggandakan_dan_tidak_menimpa(ws):
    init_project(ws, figma="token", token="figd_pertama")
    gi, ex = read(ws, ".gitignore"), read(ws, ".env.example")
    r = init_project(ws, figma="token")
    assert read(ws, ".gitignore") == gi and read(ws, ".env.example") == ex
    assert read_dotenv(os.path.join(ws, ".env"))[FIGMA_ENV] == "figd_pertama"
    assert r.created == [] and r.updated == []
    assert read(ws, ".env").count(FIGMA_ENV) == 1


def test_token_baru_mengganti_yang_lama(ws):
    init_project(ws, figma="token", token="figd_lama")
    init_project(ws, figma="token", token="figd_baru")
    assert read_dotenv(os.path.join(ws, ".env"))[FIGMA_ENV] == "figd_baru"
    assert read(ws, ".env").count(FIGMA_ENV) == 1


def test_isi_lama_env_gitignore_dan_server_lain_dipertahankan(ws):
    with open(os.path.join(ws, ".env"), "w") as f:
        f.write("DATABASE_URL=postgres://lokal\nexport FIGMA_API_KEY=\n")
    with open(os.path.join(ws, ".gitignore"), "w") as f:
        f.write("node_modules/\n.env")  # tanpa newline di akhir
    os.makedirs(os.path.join(ws, ".ajbot"))
    with open(os.path.join(ws, ".ajbot", "mcp.json"), "w") as f:
        json.dump({"mcpServers": {"github": {"command": "gh-mcp"}}}, f)

    init_project(ws, figma="token", token="figd_x")
    env = read_dotenv(os.path.join(ws, ".env"))
    assert env == {"DATABASE_URL": "postgres://lokal", FIGMA_ENV: "figd_x"}
    gi = read(ws, ".gitignore").splitlines()
    assert gi[:2] == ["node_modules/", ".env"] and gi.count(".env") == 1
    assert ".ajbot/mcp-images/" in gi
    servers = json.loads(read(ws, ".ajbot/mcp.json"))["mcpServers"]
    assert set(servers) == {"github", "figma"}


def test_server_figma_milik_user_tidak_ditimpa_kecuali_force(ws):
    os.makedirs(os.path.join(ws, ".ajbot"))
    custom = {"mcpServers": {"figma": {"command": "server-saya"}}}
    with open(os.path.join(ws, ".ajbot", "mcp.json"), "w") as f:
        json.dump(custom, f)
    init_project(ws, figma="token", token="figd_x")
    assert json.loads(read(ws, ".ajbot/mcp.json")) == custom
    init_project(ws, figma="desktop", force=True)
    assert json.loads(read(ws, ".ajbot/mcp.json"))["mcpServers"]["figma"] == FIGMA_DESKTOP_SERVER


def test_mcp_json_rusak_tidak_diubah(ws):
    os.makedirs(os.path.join(ws, ".ajbot"))
    with open(os.path.join(ws, ".ajbot", "mcp.json"), "w") as f:
        f.write("{rusak")
    r = init_project(ws, figma="token")
    assert read(ws, ".ajbot/mcp.json") == "{rusak"
    assert any("tidak valid" in n for n in r.notes)


def test_desktop_tanpa_token(ws):
    r = init_project(ws, figma="desktop")
    (server,) = load_config(ws)
    assert server.transport == "http" and server.url.startswith("http://127.0.0.1:3845")
    assert not os.path.exists(os.path.join(ws, ".env"))
    assert any("Dev Mode" in n for n in r.notes)


def test_opsi_tidak_dikenal(ws):
    with pytest.raises(ValueError):
        init_project(ws, figma="oauth")


def test_project_md_yang_ada_tidak_disentuh(ws):
    os.makedirs(os.path.join(ws, ".ajbot"))
    with open(os.path.join(ws, ".ajbot", "PROJECT.md"), "w") as f:
        f.write("# catatan saya\n")
    init_project(ws)
    assert read(ws, ".ajbot/PROJECT.md") == "# catatan saya\n"


# --------------------------------------------------------- verifikasi token

class _Resp:
    def __init__(self, code, body=None):
        self.status_code = code
        self._body = body or {}

    def json(self):
        return self._body


def test_verifikasi_token(monkeypatch):
    import httpx
    seen = {}

    def fake_get(url, headers, timeout):
        seen.update(url=url, headers=headers)
        return _Resp(200, {"handle": "desainer"}) if headers["X-Figma-Token"] == "baik" else _Resp(403)
    monkeypatch.setattr(httpx, "get", fake_get)
    assert verify_figma_token("baik") == (True, "token valid (akun: desainer)")
    assert seen["url"] == "https://api.figma.com/v1/me"
    ok, msg = verify_figma_token("buruk")
    assert not ok and "403" in msg
    assert verify_figma_token("") == (False, f"{FIGMA_ENV} kosong")


# ------------------------------------------------------------------- CLI

def test_perintah_init_non_interaktif(ws, monkeypatch):
    import cli
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    assert cli.init_command(["-w", ws, "--figma", "--no-check"]) == 0
    assert os.path.exists(os.path.join(ws, ".ajbot", "mcp.json"))
    assert read_dotenv(os.path.join(ws, ".env"))[FIGMA_ENV] == ""
    assert cli.init_command(["-w", ws, "--no-figma"]) == 0
    assert cli.init_command(["-w", os.path.join(ws, "tidak-ada")]) == 1
