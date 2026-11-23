"""
Tool MCP sebagai BaseTool AJ-Bot (revisi #5 F1).

Setiap tool server muncul ke model sebagai `mcp__<server>__<tool>`. Yang dimuat hanya:
  - tool di `allowedTools` bila daftar itu ada, atau
  - bila tidak ada: hanya tool yang server tandai `readOnlyHint` atau yang tercantum di
    `readOnlyTools`. Default aman — tool tulis tidak pernah muncul tanpa diminta.
Alasan membatasi: setiap skema tool ikut terkirim di SETIAP request (lihat memori
anggaran context), dan server MCP sering membawa belasan tool.

`mutates` = bukan read-only. Tool yang mengubah sesuatu mengikuti aturan edit di
core/permissions.py: ditanya di mode normal, ditolak di plan mode.
"""

from __future__ import annotations

import atexit
import base64
import json
import os
import re
import time

from core.mcp_client import MCPClient, MCPError, ServerConfig, load_config
from core.secret_files import scrubbed_env
from tools.base import BaseTool, truncate_output

MAX_DESCRIPTION_CHARS = 1200
IMAGE_DIR = os.path.join(".ajbot", "mcp-images")
_IMAGE_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg",
              "image/webp": "webp", "image/gif": "gif", "image/svg+xml": "svg"}


def tool_name(server: str, tool: str) -> str:
    """Nama yang diterima semua provider: [A-Za-z0-9_-], maksimal 64 karakter."""
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", tool)
    return f"mcp__{server}__{clean}"[:64]


def _clean_schema(schema) -> dict:
    """inputSchema → bentuk yang diterima provider OpenAI-compatible."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    out = {k: v for k, v in schema.items() if k not in ("$schema", "$id")}
    out.setdefault("type", "object")
    if out.get("type") == "object":
        out.setdefault("properties", {})
    return out


def is_read_only(cfg: ServerConfig, spec: dict) -> bool:
    if "*" in cfg.read_only_tools or spec.get("name") in cfg.read_only_tools:
        return True
    ann = spec.get("annotations") or {}
    return bool(ann.get("readOnlyHint")) and not ann.get("destructiveHint")


def select_tools(cfg: ServerConfig, specs: list[dict]) -> tuple[list[dict], list[str]]:
    """(tool yang dimuat, nama yang dilewati)."""
    chosen, skipped = [], []
    for spec in specs:
        name = spec.get("name") or ""
        if cfg.allowed_tools is not None:
            keep = name in cfg.allowed_tools
        else:
            keep = is_read_only(cfg, spec)
        (chosen if keep else skipped).append(spec if keep else name)
    return chosen, skipped


class MCPTool(BaseTool):
    def __init__(self, client: MCPClient, spec: dict, read_only: bool):
        self.client = client
        self.spec = spec
        self.remote_name = spec.get("name") or ""
        self._name = tool_name(client.cfg.name, self.remote_name)
        self._read_only = read_only

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        desc = str(self.spec.get("description") or self.remote_name).strip()
        if len(desc) > MAX_DESCRIPTION_CHARS:
            desc = desc[:MAX_DESCRIPTION_CHARS] + "…"
        return f"[MCP {self.client.cfg.name}] {desc}"

    @property
    def parameters(self) -> dict:
        return _clean_schema(self.spec.get("inputSchema"))

    @property
    def mutates(self) -> bool:
        return not self._read_only

    def preview(self, workspace_path: str, **kwargs) -> str:
        args = json.dumps(kwargs, ensure_ascii=False)
        return f"{self.client.cfg.name}.{self.remote_name} {args[:160]}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        try:
            result = self.client.call_tool(self.remote_name, kwargs)
        except MCPError as e:
            return f"Error: MCP {self.client.cfg.name}.{self.remote_name}: {e}"
        text = render_result(result, workspace_path, self.client.cfg.name)
        return truncate_output(text)


def render_result(result: dict, workspace: str, server: str) -> str:
    """Isi hasil tools/call → teks untuk model. Gambar disimpan ke file di workspace."""
    parts: list[str] = []
    for i, item in enumerate(result.get("content") or []):
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text":
            parts.append(str(item.get("text") or ""))
        elif kind == "image":
            parts.append(_save_image(item, workspace, server, i))
        elif kind == "resource":
            res = item.get("resource") or {}
            if "text" in res:
                parts.append(str(res["text"]))
            else:
                parts.append(f"[resource {res.get('uri', '')} ({res.get('mimeType', 'biner')})]")
        elif kind == "resource_link":
            parts.append(f"[resource {item.get('uri', '')}] {item.get('name', '')}".strip())
    if not parts and result.get("structuredContent") is not None:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False, indent=2))
    text = "\n".join(p for p in parts if p) or "(server tidak mengembalikan isi)"
    return f"Error: {text}" if result.get("isError") else text


def _save_image(item: dict, workspace: str, server: str, index: int) -> str:
    mime = str(item.get("mimeType") or "image/png").lower()
    ext = _IMAGE_EXT.get(mime, "png")
    try:
        data = base64.b64decode(item.get("data") or "", validate=False)
    except (ValueError, TypeError):
        return "[gambar dari server tidak bisa didekode]"
    folder = os.path.join(workspace, IMAGE_DIR)
    os.makedirs(folder, exist_ok=True)
    rel = os.path.join(IMAGE_DIR, f"{server}-{int(time.time() * 1000)}-{index}.{ext}")
    with open(os.path.join(workspace, rel), "wb") as f:
        f.write(data)
    return f"[gambar disimpan: {rel} ({len(data) // 1024} KB) — pakai view_image untuk melihatnya]"


# --------------------------------------------------------------------- manager

class ServerStatus:
    def __init__(self, cfg: ServerConfig):
        self.cfg = cfg
        self.state = "mati" if cfg.disabled else "belum dijalankan"
        self.error = ""
        self.tools: list[str] = []
        self.skipped: list[str] = []
        self.server_info: dict = {}


class MCPManager:
    """Menjalankan semua server MCP proyek dan menyediakan tool-nya."""

    def __init__(self, workspace: str):
        self.workspace = os.path.abspath(os.path.expanduser(workspace))
        self.clients: list[MCPClient] = []
        self.status: list[ServerStatus] = []
        self.tools: list[MCPTool] = []
        self.config_error = ""
        atexit.register(self.close)

    def start(self) -> list[MCPTool]:
        try:
            configs = load_config(self.workspace)
        except MCPError as e:
            self.config_error = str(e)
            return []
        for cfg in configs:
            st = ServerStatus(cfg)
            self.status.append(st)
            if cfg.disabled:
                continue
            # Env server = env bersih (tanpa key provider LLM milik AJ-Bot) + env-nya sendiri.
            client = MCPClient(cfg, self.workspace, base_env=scrubbed_env())
            try:
                client.start()
                specs = client.list_tools()
            except MCPError as e:
                st.state, st.error = "gagal", str(e)
                client.close()
                continue
            chosen, st.skipped = select_tools(cfg, specs)
            for spec in chosen:
                tool = MCPTool(client, spec, read_only=is_read_only(cfg, spec))
                self.tools.append(tool)
                st.tools.append(tool.name)
            st.state = "aktif"
            st.server_info = client.server_info
            self.clients.append(client)
        return list(self.tools)

    def summary(self) -> str:
        """Satu baris untuk banner startup; '' bila proyek tidak memakai MCP."""
        if self.config_error:
            return f"MCP: konfigurasi rusak — {self.config_error}"
        if not self.status:
            return ""
        bits = []
        for st in self.status:
            if st.state == "aktif":
                bits.append(f"{st.cfg.name} ({len(st.tools)} tool)")
            else:
                bits.append(f"{st.cfg.name} [{st.state}]")
        return "MCP: " + ", ".join(bits)

    def report(self) -> str:
        """Isi perintah /mcp."""
        if self.config_error:
            return f"Konfigurasi MCP rusak: {self.config_error}"
        if not self.status:
            return ("Proyek ini belum memakai MCP. Buat .ajbot/mcp.json (format mcpServers); "
                    "kredensial diisi di .env proyek dan dirujuk sebagai ${NAMA_VAR}.")
        lines = []
        for st in self.status:
            where = st.cfg.url or " ".join([st.cfg.command, *st.cfg.args])
            lines.append(f"● {st.cfg.name} — {st.state} ({st.cfg.transport}: {where})")
            if st.server_info:
                lines.append(f"    server: {st.server_info.get('name', '?')} "
                             f"{st.server_info.get('version', '')}".rstrip())
            if st.error:
                lines.append(f"    error : {st.error}")
                if st.cfg.missing_vars:
                    lines.append("    → isi nilainya di .env proyek, lalu ketik /mcp reload "
                                 "(tidak perlu keluar dari sesi)")
            for name in st.tools:
                tool = next((t for t in self.tools if t.name == name), None)
                flag = "baca" if tool and not tool.mutates else "TULIS (perlu izin)"
                lines.append(f"    ✓ {name}  [{flag}]")
            if st.skipped:
                lines.append(f"    – tidak dimuat: {', '.join(st.skipped)} "
                             f"(tambahkan ke allowedTools bila perlu)")
        return "\n".join(lines)

    def close(self) -> None:
        for client in self.clients:
            try:
                client.close()
            except Exception:
                pass
        self.clients = []
