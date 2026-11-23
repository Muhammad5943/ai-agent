"""
Revisi #5 F1 (xplan/revision-aj-bot-5-figma-mcp.md): MCP client generik.

Server palsu ditulis di sini (stdio: script Python; HTTP: http.server lokal), jadi test
tidak butuh jaringan, Node, maupun token Figma. Yang diuji: konfigurasi + ${VAR} dari
.env proyek, pemilihan tool (default hanya read-only), hasil teks/gambar, request balik
dari server (ping), env server tanpa key AJ-Bot, kegagalan yang terbaca, dan izin.
"""

import base64
import json
import os
import shutil
import sys
import tempfile
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core.mcp_client import load_config, read_dotenv
from tools.mcp_tools import MCPManager, render_result, tool_name

PNG_1PX = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")).decode()

FAKE_SERVER = textwrap.dedent(r'''
    import json, os, sys
    PNG = %r
    TOOLS = [
        {"name": "get_figma_data", "description": "Ambil data file Figma",
         "inputSchema": {"$schema": "x", "type": "object",
                         "properties": {"fileKey": {"type": "string"}}, "required": ["fileKey"]}},
        {"name": "screenshot", "description": "Screenshot node",
         "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object"}},
        {"name": "delete_node", "description": "Hapus node", "inputSchema": {"type": "object"}},
        {"name": "show_env", "description": "Env server", "inputSchema": {}},
    ]
    def send(m):
        sys.stdout.write(json.dumps(m) + "\n"); sys.stdout.flush()
    print("log server ke stderr", file=sys.stderr, flush=True)
    for line in sys.stdin:
        msg = json.loads(line)
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:
            continue
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake-figma", "version": "0.1"}}})
        elif method == "tools/list":
            if msg.get("params", {}).get("cursor"):
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS[2:]}})
            else:
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS[:2], "nextCursor": "p2"}})
        elif method == "tools/call":
            name = msg["params"]["name"]; args = msg["params"].get("arguments", {})
            # Server boleh mengirim request balik sebelum menjawab; client wajib melayaninya.
            send({"jsonrpc": "2.0", "id": "srv-1", "method": "ping"})
            reply = json.loads(sys.stdin.readline())
            assert reply.get("id") == "srv-1" and "result" in reply
            if name == "get_figma_data":
                if args.get("fileKey") == "salah":
                    send({"jsonrpc": "2.0", "id": mid, "result": {
                        "isError": True, "content": [{"type": "text", "text": "file tidak ada"}]}})
                else:
                    send({"jsonrpc": "2.0", "id": mid, "result": {"content": [
                        {"type": "text", "text": "frame Login: #1E88E5, 16px"}]}})
            elif name == "screenshot":
                send({"jsonrpc": "2.0", "id": mid, "result": {"content": [
                    {"type": "text", "text": "ini screenshot"},
                    {"type": "image", "data": PNG, "mimeType": "image/png"}]}})
            elif name == "show_env":
                send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text":
                    "FIGMA=" + os.environ.get("FIGMA_API_KEY", "-") +
                    " NV=" + os.environ.get("NVIDIA_API_KEY", "KOSONG")}]}})
            else:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -1, "message": "tidak boleh"}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown"}})
''') % PNG_1PX


@pytest.fixture
def ws():
    root = tempfile.mkdtemp(prefix="ajbot-mcp-", dir="/var/tmp")
    os.makedirs(os.path.join(root, ".ajbot"))
    with open(os.path.join(root, "fake_server.py"), "w") as f:
        f.write(FAKE_SERVER)
    with open(os.path.join(root, ".env"), "w") as f:
        f.write('FIGMA_API_KEY="figd_dari_env_proyek"\n')
    yield root
    shutil.rmtree(root, ignore_errors=True)


def write_config(ws, servers, local=None):
    with open(os.path.join(ws, ".ajbot", "mcp.json"), "w") as f:
        json.dump({"mcpServers": servers}, f)
    if local is not None:
        with open(os.path.join(ws, ".ajbot", "mcp.local.json"), "w") as f:
            json.dump({"mcpServers": local}, f)


def stdio_server(**extra):
    cfg = {"command": sys.executable, "args": ["fake_server.py"],
           "env": {"FIGMA_API_KEY": "${FIGMA_API_KEY}"}}
    cfg.update(extra)
    return cfg


@pytest.fixture
def manager(ws):
    managers = []

    def make(servers, local=None):
        write_config(ws, servers, local)
        m = MCPManager(ws)
        m.start()
        managers.append(m)
        return m
    yield make
    for m in managers:
        m.close()


# --------------------------------------------------------------- konfigurasi

def test_tanpa_file_konfigurasi_tidak_ada_server(ws):
    assert load_config(ws) == []
    m = MCPManager(ws)
    assert m.start() == [] and m.summary() == ""
    assert "belum memakai MCP" in m.report()


def test_variabel_dari_env_proyek_dan_local_menimpa(ws):
    write_config(ws, {"figma": stdio_server(), "lain": {"url": "http://127.0.0.1:1/mcp",
                                                         "headers": {"X": "${TIDAK_ADA:-bawaan}"}}},
                 local={"figma": {"disabled": True}})
    figma, lain = load_config(ws)
    assert figma.env["FIGMA_API_KEY"] == "figd_dari_env_proyek"
    assert figma.disabled is True, "mcp.local.json menimpa mcp.json"
    assert lain.transport == "http" and lain.headers["X"] == "bawaan"


def test_variabel_kosong_dilaporkan_tanpa_menjalankan_server(ws, manager):
    os.remove(os.path.join(ws, ".env"))
    m = manager({"figma": stdio_server()})
    assert m.tools == []
    assert "FIGMA_API_KEY kosong" in m.report() and ".env proyek" in m.report()
    assert "/mcp reload" in m.report()


def test_konfigurasi_rusak_terbaca(ws):
    with open(os.path.join(ws, ".ajbot", "mcp.json"), "w") as f:
        f.write("{bukan json")
    m = MCPManager(ws)
    assert m.start() == []
    assert "rusak" in m.summary()


def test_dotenv_parser():
    with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
        f.write("# komentar\nexport A=1\nB='dua kata'\nC=tiga # catatan\nTANPA_SAMA_DENGAN\n")
    try:
        assert read_dotenv(f.name) == {"A": "1", "B": "dua kata", "C": "tiga"}
    finally:
        os.remove(f.name)


# ----------------------------------------------------------------- stdio

def test_default_hanya_tool_read_only(manager):
    m = manager({"figma": stdio_server()})
    names = {t.name for t in m.tools}
    assert names == {"mcp__figma__screenshot"}, "tanpa allowedTools: hanya readOnlyHint"
    assert "delete_node" in m.report() and "tidak dimuat" in m.report()


def test_allowed_dan_read_only_tools(manager):
    m = manager({"figma": stdio_server(
        allowedTools=["get_figma_data", "screenshot", "delete_node", "show_env"],
        readOnlyTools=["get_figma_data", "show_env"])})
    tools = {t.name: t for t in m.tools}
    assert set(tools) == {tool_name("figma", n) for n in
                          ("get_figma_data", "screenshot", "delete_node", "show_env")}, "paginasi"
    assert not tools["mcp__figma__get_figma_data"].mutates
    assert tools["mcp__figma__delete_node"].mutates, "tanpa annotation & bukan readOnlyTools"
    assert "$schema" not in tools["mcp__figma__get_figma_data"].parameters
    assert tools["mcp__figma__show_env"].parameters["type"] == "object"
    assert "fake-figma" in m.report()


def test_panggil_tool_teks_error_dan_gambar(ws, manager):
    m = manager({"figma": stdio_server(allowedTools=["get_figma_data", "screenshot", "delete_node"],
                                       readOnlyTools=["get_figma_data"])})
    tools = {t.name: t for t in m.tools}
    out = tools["mcp__figma__get_figma_data"].execute(ws, fileKey="abc")
    assert out == "frame Login: #1E88E5, 16px"
    assert tools["mcp__figma__get_figma_data"].execute(ws, fileKey="salah").startswith("Error: file tidak ada")
    assert "tidak boleh" in tools["mcp__figma__delete_node"].execute(ws)
    out = tools["mcp__figma__screenshot"].execute(ws)
    assert "ini screenshot" in out and "view_image" in out
    rel = out.split("gambar disimpan: ")[1].split(" ")[0]
    with open(os.path.join(ws, rel), "rb") as f:
        assert f.read(4) == b"\x89PNG"


def test_env_server_berisi_token_proyek_tanpa_key_ajbot(ws, manager, monkeypatch):
    from core import secret_files
    monkeypatch.setenv("NVIDIA_API_KEY", "nv-milik-ajbot")
    monkeypatch.setattr(secret_files, "_app_secret_keys", lambda *_: {"NVIDIA_API_KEY"})
    m = manager({"figma": stdio_server(allowedTools=["show_env"])})
    out = m.tools[0].execute(ws)
    assert "FIGMA=figd_dari_env_proyek" in out and "NV=KOSONG" in out


def test_perintah_tidak_ada(manager):
    m = manager({"figma": {"command": "perintah-yang-tidak-ada-xyz"}})
    assert m.tools == [] and "tidak ditemukan" in m.report()


def test_server_mati_saat_start_menyertakan_stderr(ws, manager):
    with open(os.path.join(ws, "mati.py"), "w") as f:
        f.write("import sys; print('token figma salah', file=sys.stderr); sys.exit(3)\n")
    m = manager({"figma": {"command": sys.executable, "args": ["mati.py"]}})
    assert m.tools == []
    assert "token figma salah" in m.report()


def test_server_diam_kena_timeout(ws, manager):
    with open(os.path.join(ws, "diam.py"), "w") as f:
        f.write("import time; time.sleep(30)\n")
    m = manager({"figma": {"command": sys.executable, "args": ["diam.py"], "startupTimeout": 1}})
    assert "tidak menjawab dalam 1 detik" in m.report()


# ------------------------------------------------------------------ HTTP

class _Handler(BaseHTTPRequestHandler):
    sessions: list[str] = []

    def log_message(self, *_):
        pass

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "id" not in msg:
            self.send_response(202)
            self.end_headers()
            return
        _Handler.sessions.append(self.headers.get("Mcp-Session-Id", ""))
        method = msg["method"]
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {},
                      "serverInfo": {"name": "fake-http"}}
        elif method == "tools/list":
            result = {"tools": [{"name": "get_design_context", "annotations": {"readOnlyHint": True},
                                 "inputSchema": {"type": "object"}}]}
        else:
            result = {"content": [{"type": "text", "text": "konteks desain via SSE"}]}
        body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        self.send_response(200)
        if method == "tools/call":
            self.send_header("Content-Type", "text/event-stream")
            payload = f"event: message\ndata: {body}\n\n".encode()
        else:
            self.send_header("Content-Type", "application/json")
            payload = body.encode()
        if method == "initialize":
            self.send_header("Mcp-Session-Id", "sesi-123")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def test_transport_http_json_sse_dan_session(ws, manager):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        _Handler.sessions = []
        url = f"http://127.0.0.1:{server.server_port}/mcp"
        m = manager({"figma_desktop": {"url": url}})
        assert [t.name for t in m.tools] == ["mcp__figma_desktop__get_design_context"]
        assert m.tools[0].execute(ws) == "konteks desain via SSE"
        assert _Handler.sessions[0] == "" and set(_Handler.sessions[1:]) == {"sesi-123"}
    finally:
        server.shutdown()


def test_http_tidak_terjangkau(manager):
    m = manager({"x": {"url": "http://127.0.0.1:9/mcp", "startupTimeout": 2}})
    assert m.tools == [] and "gagal" in m.report()


# ------------------------------------------------------------ hasil & izin

def test_render_hasil_structured_dan_resource(tmp_path):
    assert render_result({"structuredContent": {"a": 1}}, str(tmp_path), "s").startswith("{")
    out = render_result({"content": [{"type": "resource", "resource": {"uri": "u", "text": "isi"}},
                                     {"type": "resource_link", "uri": "figma://x", "name": "n"}]},
                        str(tmp_path), "s")
    assert "isi" in out and "figma://x" in out
    assert render_result({}, str(tmp_path), "s") == "(server tidak mengembalikan isi)"


def test_nama_tool_aman_untuk_provider():
    assert tool_name("figma", "get.data/v2") == "mcp__figma__get_data_v2"
    assert len(tool_name("s" * 20, "t" * 80)) == 64


def test_tool_tulis_ditanya_di_normal_dan_ditolak_di_plan(manager):
    from core.permissions import MODES, Decision, evaluate
    m = manager({"figma": stdio_server(allowedTools=["delete_node", "screenshot"])})
    tools = {t.name: t for t in m.tools}

    def ro(name):
        return not tools[name].mutates
    v = evaluate(MODES["normal"], "mcp__figma__delete_node", {}, is_read_only=ro, always_allow=set())
    assert v.decision is Decision.ASK
    v = evaluate(MODES["plan"], "mcp__figma__delete_node", {}, is_read_only=ro, always_allow=set())
    assert v.decision is Decision.DENY
    v = evaluate(MODES["plan"], "mcp__figma__screenshot", {}, is_read_only=ro, always_allow=set())
    assert v.decision is Decision.ALLOW


def test_server_tidak_bisa_membaca_file_kredensial_lewat_path_argumen(manager):
    """Lapisan izin F0 juga berlaku untuk argumen path tool MCP."""
    from core.permissions import MODES, Decision, evaluate
    v = evaluate(MODES["bypass"], "mcp__figma__screenshot", {"path": ".env"},
                 is_read_only=lambda n: True, always_allow=set())
    assert v.decision is Decision.DENY

