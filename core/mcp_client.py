"""
MCP client minimal & sinkron untuk AJ-Bot (revisi #5 F1, xplan/revision-aj-bot-5-figma-mcp.md).

Kenapa ditulis sendiri, bukan SDK `mcp` resmi: SDK-nya async (anyio) dan membawa
pydantic/starlette/sse-starlette, sementara loop agent AJ-Bot sinkron dan yang
dibutuhkan hanya tiga metode — `initialize`, `tools/list`, `tools/call`. Membungkus SDK
async dengan event loop di thread terpisah akan lebih rumit daripada protokolnya sendiri.
httpx (transport HTTP) sudah terpasang sebagai dependency openai.

Dua transport:
  - stdio: proses anak, JSON-RPC satu objek per baris di stdin/stdout. stderr dikuras di
    thread terpisah — pipa yang penuh membuat server menggantung.
  - streamable HTTP: POST JSON-RPC; balasan berupa JSON atau aliran SSE. Header
    `Mcp-Session-Id` dari initialize dikirim ulang di setiap request.

Konfigurasi `.ajbot/mcp.json` memakai format `mcpServers` (sama dengan Claude/Cursor).
Nilai `${VAR}` di-resolve dari `.env` PROYEK lalu environment, oleh kode ini — nilainya
tidak pernah masuk konteks model, dan `.env` sendiri tidak bisa dibaca agent (F0).
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
from dataclasses import dataclass, field

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "aj-bot", "version": "1.0"}
DEFAULT_STARTUP_TIMEOUT_S = 60.0   # bunx bisa mengunduh paket saat pertama kali
DEFAULT_CALL_TIMEOUT_S = 120.0

CONFIG_FILE = os.path.join(".ajbot", "mcp.json")
# Opsional, di-.gitignore: nilai yang tidak boleh ikut ter-commit. Menimpa mcp.json
# per server. Termasuk daftar file kredensial di core/secret_files.py.
LOCAL_CONFIG_FILE = os.path.join(".ajbot", "mcp.local.json")


class MCPError(Exception):
    """Kegagalan protokol/transport MCP, dengan pesan yang layak ditampilkan ke user."""


# ------------------------------------------------------------------ konfigurasi

@dataclass
class ServerConfig:
    name: str
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    cwd: str = ""
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    # None = hanya tool yang server tandai readOnlyHint (default aman).
    allowed_tools: list[str] | None = None
    # Tool yang dianggap hanya membaca walau server tidak memberi annotation
    # (Framelink tidak memberi). "*" = semua.
    read_only_tools: list[str] = field(default_factory=list)
    disabled: bool = False
    startup_timeout: float = DEFAULT_STARTUP_TIMEOUT_S
    call_timeout: float = DEFAULT_CALL_TIMEOUT_S
    missing_vars: list[str] = field(default_factory=list)

    @property
    def transport(self) -> str:
        return "http" if self.url else "stdio"


_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def read_dotenv(path: str) -> dict[str, str]:
    """Parser .env sederhana (KEY=VALUE, `export`, kutip). Tidak menjalankan apa pun."""
    values: dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.removeprefix("export ").strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
                    val = val[1:-1]
                elif " #" in val:
                    val = val.split(" #", 1)[0].rstrip()
                values[key] = val
    except OSError:
        pass
    return values


def _expand(value, lookup: dict[str, str], missing: list[str]):
    if isinstance(value, str):
        def sub(m: re.Match) -> str:
            name, default = m.group(1), m.group(2)
            got = lookup.get(name) or os.environ.get(name) or default
            if got is None or got == "":
                if name not in missing:
                    missing.append(name)
                return ""
            return got
        return _VAR.sub(sub, value)
    if isinstance(value, list):
        return [_expand(v, lookup, missing) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, lookup, missing) for k, v in value.items()}
    return value


def _read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as e:
        raise MCPError(f"{os.path.basename(path)} tidak valid: {e}") from e
    return data if isinstance(data, dict) else {}


def load_config(workspace: str) -> list[ServerConfig]:
    """Server MCP proyek ini. Tanpa `.ajbot/mcp.json` → daftar kosong (fitur mati)."""
    base = _read_json(os.path.join(workspace, CONFIG_FILE)).get("mcpServers") or {}
    local = _read_json(os.path.join(workspace, LOCAL_CONFIG_FILE)).get("mcpServers") or {}
    if not isinstance(base, dict) or not isinstance(local, dict):
        raise MCPError("'mcpServers' harus berupa objek {nama: konfigurasi}")
    dotenv = read_dotenv(os.path.join(workspace, ".env"))

    servers: list[ServerConfig] = []
    for name in list(base) + [n for n in local if n not in base]:
        raw = dict(base.get(name) or {})
        raw.update(local.get(name) or {})
        missing: list[str] = []
        cfg = ServerConfig(
            name=_safe_name(name),
            command=_expand(str(raw.get("command") or ""), dotenv, missing),
            args=[str(a) for a in _expand(list(raw.get("args") or []), dotenv, missing)],
            env={str(k): str(v) for k, v in _expand(dict(raw.get("env") or {}), dotenv, missing).items()},
            cwd=_expand(str(raw.get("cwd") or ""), dotenv, missing),
            url=_expand(str(raw.get("url") or ""), dotenv, missing),
            headers={str(k): str(v) for k, v in _expand(dict(raw.get("headers") or {}), dotenv, missing).items()},
            allowed_tools=(list(raw["allowedTools"]) if isinstance(raw.get("allowedTools"), list) else None),
            read_only_tools=list(raw.get("readOnlyTools") or []),
            disabled=bool(raw.get("disabled", False)),
            startup_timeout=float(raw.get("startupTimeout") or DEFAULT_STARTUP_TIMEOUT_S),
            call_timeout=float(raw.get("callTimeout") or DEFAULT_CALL_TIMEOUT_S),
            missing_vars=missing,
        )
        if not cfg.command and not cfg.url:
            raise MCPError(f"server '{name}': isi 'command' (stdio) atau 'url' (HTTP)")
        servers.append(cfg)
    return servers


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(name))[:20] or "server"


# ------------------------------------------------------------------- transport

class _StdioTransport:
    def __init__(self, cfg: ServerConfig, workspace: str, base_env: dict[str, str]):
        env = dict(base_env)
        env.update(cfg.env)
        cwd = cfg.cwd or workspace
        if cwd and not os.path.isabs(cwd):
            cwd = os.path.join(workspace, cwd)
        try:
            self.proc = subprocess.Popen(
                [cfg.command, *cfg.args], cwd=cwd, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
        except FileNotFoundError as e:
            raise MCPError(f"perintah '{cfg.command}' tidak ditemukan di PATH") from e
        except OSError as e:
            raise MCPError(f"gagal menjalankan '{cfg.command}': {e}") from e
        self.inbox: queue.Queue = queue.Queue()
        self.stderr_tail: list[str] = []
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        for line in self.proc.stdout:  # type: ignore[union-attr]
            line = line.strip()
            if not line:
                continue
            try:
                self.inbox.put(json.loads(line))
            except json.JSONDecodeError:
                # Server yang mencetak log ke stdout: jangan merusak protokol, simpan saja.
                self._remember_stderr(f"[stdout bukan JSON] {line[:200]}")
        self.inbox.put(None)  # EOF

    def _read_stderr(self) -> None:
        for line in self.proc.stderr:  # type: ignore[union-attr]
            self._remember_stderr(line.rstrip())

    def _remember_stderr(self, line: str) -> None:
        self.stderr_tail.append(line)
        del self.stderr_tail[:-20]

    def send(self, message: dict) -> None:
        if self.proc.poll() is not None:
            raise MCPError(f"server berhenti (exit {self.proc.returncode}){self._tail()}")
        try:
            self.proc.stdin.write(json.dumps(message) + "\n")  # type: ignore[union-attr]
            self.proc.stdin.flush()  # type: ignore[union-attr]
        except (BrokenPipeError, OSError) as e:
            raise MCPError(f"koneksi ke server putus: {e}{self._tail()}") from e

    def receive(self, timeout: float) -> dict:
        try:
            msg = self.inbox.get(timeout=timeout)
        except queue.Empty:
            raise MCPError(f"server tidak menjawab dalam {timeout:.0f} detik{self._tail()}")
        if msg is None:
            self.inbox.put(None)
            raise MCPError(f"server menutup koneksi{self._tail()}")
        return msg

    def exchange(self, message: dict, timeout: float, handle) -> dict | None:
        self.send(message)
        if "id" not in message:
            return None
        while True:
            msg = self.receive(timeout)
            if msg.get("id") == message["id"] and ("result" in msg or "error" in msg):
                return msg
            handle(msg)

    def _tail(self) -> str:
        lines = [ln for ln in self.stderr_tail if ln.strip()][-3:]
        return (" — stderr: " + " | ".join(lines)[:400]) if lines else ""

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.stdin.close()  # type: ignore[union-attr]
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()


class _HttpTransport:
    def __init__(self, cfg: ServerConfig):
        import httpx

        self.url = cfg.url
        self.headers = dict(cfg.headers)
        self.client = httpx.Client(timeout=httpx.Timeout(cfg.call_timeout, connect=10.0))
        self.session_id = ""
        self.protocol = ""

    def exchange(self, message: dict, timeout: float, handle) -> dict | None:
        import httpx

        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", **self.headers}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        try:
            with self.client.stream("POST", self.url, json=message, headers=headers,
                                    timeout=timeout) as resp:
                if resp.headers.get("mcp-session-id"):
                    self.session_id = resp.headers["mcp-session-id"]
                if resp.status_code in (401, 403):
                    raise MCPError(f"HTTP {resp.status_code}: token/izin ditolak server")
                if resp.status_code == 202 or "id" not in message:
                    return None
                if resp.status_code >= 400:
                    body = resp.read().decode("utf-8", "replace")[:300]
                    raise MCPError(f"HTTP {resp.status_code}: {body}")
                ctype = resp.headers.get("content-type", "")
                if "text/event-stream" in ctype:
                    for msg in _iter_sse(resp.iter_lines()):
                        if msg.get("id") == message["id"] and ("result" in msg or "error" in msg):
                            return msg
                        handle(msg)
                    raise MCPError("aliran SSE berakhir tanpa jawaban")
                return json.loads(resp.read() or b"{}")
        except httpx.HTTPError as e:
            raise MCPError(f"tidak bisa menghubungi {self.url}: {e}") from e

    def close(self) -> None:
        self.client.close()


def _iter_sse(lines):
    data: list[str] = []
    for line in lines:
        if line == "":
            if data:
                try:
                    yield json.loads("\n".join(data))
                except json.JSONDecodeError:
                    pass
                data = []
            continue
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        try:
            yield json.loads("\n".join(data))
        except json.JSONDecodeError:
            pass


# ---------------------------------------------------------------------- client

class MCPClient:
    """Satu koneksi ke satu server MCP."""

    def __init__(self, cfg: ServerConfig, workspace: str, base_env: dict[str, str] | None = None):
        self.cfg = cfg
        self.workspace = workspace
        self.base_env = dict(os.environ if base_env is None else base_env)
        self._transport = None
        self._next_id = 0
        self._lock = threading.Lock()
        self.server_info: dict = {}

    def start(self) -> None:
        if self.cfg.missing_vars:
            names = ", ".join(self.cfg.missing_vars)
            raise MCPError(f"variabel {names} kosong — isi di .env proyek (bukan di mcp.json)")
        self._transport = (_HttpTransport(self.cfg) if self.cfg.transport == "http"
                           else _StdioTransport(self.cfg, self.workspace, self.base_env))
        result = self._request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        }, timeout=self.cfg.startup_timeout)
        self.server_info = result.get("serverInfo") or {}
        if isinstance(self._transport, _HttpTransport):
            self._transport.protocol = str(result.get("protocolVersion") or PROTOCOL_VERSION)
        self._notify("notifications/initialized")

    def list_tools(self) -> list[dict]:
        tools: list[dict] = []
        cursor = None
        for _ in range(20):  # batas halaman: server yang salah tidak boleh membuat loop abadi
            params = {"cursor": cursor} if cursor else {}
            result = self._request("tools/list", params, timeout=self.cfg.startup_timeout)
            tools.extend(t for t in result.get("tools") or [] if isinstance(t, dict))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools

    def call_tool(self, name: str, arguments: dict) -> dict:
        return self._request("tools/call", {"name": name, "arguments": arguments or {}},
                             timeout=self.cfg.call_timeout)

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    # --------------------------------------------------------------- internal

    def _request(self, method: str, params: dict, timeout: float) -> dict:
        if self._transport is None:
            raise MCPError("server belum dijalankan")
        with self._lock:
            self._next_id += 1
            msg = {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params}
            reply = self._transport.exchange(msg, timeout, self._handle_incoming)
        if reply is None:
            raise MCPError(f"tidak ada jawaban untuk {method}")
        if "error" in reply:
            err = reply["error"] or {}
            raise MCPError(f"{method} ditolak server: {err.get('message') or err}")
        return reply.get("result") or {}

    def _notify(self, method: str, params: dict | None = None) -> None:
        msg = {"jsonrpc": "2.0", "method": method}
        if params:
            msg["params"] = params
        with self._lock:
            self._transport.exchange(msg, 10.0, self._handle_incoming)  # type: ignore[union-attr]

    def _handle_incoming(self, msg: dict) -> None:
        """Request dari server ke client. Hanya ping yang dilayani; sisanya ditolak sopan."""
        if "method" not in msg or "id" not in msg:
            return  # notifikasi (log, progress) — diabaikan
        if msg["method"] == "ping":
            reply = {"jsonrpc": "2.0", "id": msg["id"], "result": {}}
        else:
            # sampling/roots/elicitation tidak didukung: server tidak boleh memakai model
            # atau membaca folder lewat AJ-Bot tanpa melewati lapisan izin.
            reply = {"jsonrpc": "2.0", "id": msg["id"],
                     "error": {"code": -32601, "message": f"{msg['method']} tidak didukung"}}
        try:
            if isinstance(self._transport, _StdioTransport):
                self._transport.send(reply)
            else:
                self._transport.exchange(reply, 10.0, lambda _m: None)  # type: ignore[union-attr]
        except MCPError:
            pass
