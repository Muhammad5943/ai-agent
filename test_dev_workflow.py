"""
Temuan perilaku eval s16 (23 Nov 2026; xplan/revision-aj-bot-5-figma-mcp.md):
  1. agent memakai npm di proyek yang README-nya menyebut bun → deteksi package manager
  2. iterasi habis untuk menyalakan dev server berulang kali → tool dev_server + `&` tidak
     lagi menahan terminal sampai timeout
"""

import json
import os
import shutil
import tempfile
import time

import pytest

from core.frontend_context import (
    detect_frontend_stack, figma_turn_block, frontend_turn_block, stack_lines,
)
from tools.terminal_tools import RunTerminalCommandTool, detach_background


@pytest.fixture
def ws():
    root = tempfile.mkdtemp(prefix="ajbot-dev-", dir="/var/tmp")
    yield root
    shutil.rmtree(root, ignore_errors=True)


def write(ws, rel, text=""):
    path = os.path.join(ws, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def pkg(ws, **extra):
    data = {"dependencies": {"vue": "^3.5"}, "scripts": {"dev": "vite"}, **extra}
    write(ws, "package.json", json.dumps(data))


# -------------------------------------------------------- package manager

@pytest.mark.parametrize("files, harap", [
    ({"bun.lockb": ""}, ("bun", "bun.lockb")),
    ({"bun.lock": ""}, ("bun", "bun.lock")),
    ({"pnpm-lock.yaml": ""}, ("pnpm", "pnpm-lock.yaml")),
    ({"yarn.lock": ""}, ("yarn", "yarn.lock")),
    ({"package-lock.json": ""}, ("npm", "package-lock.json")),
    ({"bun.lockb": "", "package-lock.json": ""}, ("bun", "bun.lockb")),
    ({"README.md": "# App\n\n```\nbun install\nbun run dev\n```\n"}, ("bun", "README (bun install)")),
    ({}, ("", "")),
])
def test_deteksi_package_manager(ws, files, harap):
    pkg(ws)
    for rel, text in files.items():
        write(ws, rel, text)
    s = detect_frontend_stack(ws)
    assert (s.package_manager, s.pm_source) == harap


def test_field_package_manager(ws):
    pkg(ws, packageManager="pnpm@9.12.0")
    s = detect_frontend_stack(ws)
    assert s.package_manager == "pnpm" and "pnpm@9.12.0" in s.pm_source


def test_baris_stack_menyebut_pm_dan_dev_server(ws):
    pkg(ws)
    write(ws, "README.md", "jalankan `bun install`")
    lines = "\n".join(stack_lines(detect_frontend_stack(ws), ["dev_server"]))
    assert "Package manager: bun" in lines and "JANGAN npm" in lines
    assert "node_modules BELUM ada" in lines
    assert "dev_server" in lines and "jangan menyalakannya ulang" in lines


def test_tanpa_tool_dev_server_tidak_disarankan(ws):
    pkg(ws)
    assert "dev_server" not in "\n".join(stack_lines(detect_frontend_stack(ws), []))


def test_blok_frontend_dan_figma(ws):
    assert frontend_turn_block(ws, []) == "", "tanpa package.json tidak ada blok"
    pkg(ws)
    write(ws, "bun.lock")
    assert "Package manager: bun" in frontend_turn_block(ws, ["dev_server"])
    block = figma_turn_block("https://www.figma.com/design/K/x?node-id=1-2", ws, ["dev_server"])
    assert "Package manager: bun" in block


# ------------------------------------------------------------- background

@pytest.mark.parametrize("cmd, diubah", [
    ("npm run dev &", True),
    ("npm run dev -- --port 5173 &   ", True),
    ("sleep 1 &\ncat x", True),
    ("npm run dev > v.log 2>&1 &", False),
    ("npm test && npm run build", False),
    ("ls | head", False),
    # revisi #8: list/pipe di-background harus dibungkus utuh, redirect di dalam pun tak cukup
    ("cd backend && cargo run &", True),
    ("cd ws && cargo run -p backend > backend.log 2>&1 &", True),
    ("cargo run | tee run.log &", True),
    ("make build; ./server &", True),
])
def test_detach_background(cmd, diubah):
    out, logs = detach_background(cmd)
    assert bool(logs) is diubah
    if diubah:
        assert "> .ajbot/bg-" in out and "2>&1 &" in out
    if diubah and any(op in cmd for op in ("&&", "|", ";")):
        assert "{ " in out and "; } < /dev/null > .ajbot/bg-" in out


@pytest.mark.parametrize("cmd", [
    "cd {ws} && sleep 20 &",
    "cd {ws} && sleep 20 > s.log 2>&1 &",
    "sleep 20 | cat &",
])
def test_list_background_tidak_menahan_terminal(ws, cmd):
    start = time.monotonic()
    out = RunTerminalCommandTool().execute(ws, command=cmd.format(ws=ws), timeout=15)
    assert time.monotonic() - start < 5, f"tertahan: {out[:200]}"
    assert "Exit Code: 0" in out


def test_perintah_background_tidak_menahan_terminal(ws):
    start = time.monotonic()
    out = RunTerminalCommandTool().execute(ws, command="sleep 20 &", timeout=10)
    assert time.monotonic() - start < 5, "dulu tertahan sampai timeout"
    assert "Exit Code: 0" in out and ".ajbot/bg-" in out


def test_dev_server_disarankan_saat_vite_dijalankan_manual(ws):
    out = RunTerminalCommandTool().execute(ws, command="sleep 3 # vite\nnpm run dev &", timeout=10)
    assert "dev_server" in out


# -------------------------------------------------------------- dev_server

needs_bun = pytest.mark.skipif(not shutil.which("bun"), reason="bun tidak terpasang")

FAKE_DEV = ("import sys, time\n"
            "print('  VITE v5.4.10  ready in 120 ms')\n"
            "print('  \\x1b[32m➜\\x1b[0m  Local:   http://localhost:5199/')\n"
            "sys.stdout.flush()\n"
            "time.sleep(60)\n")


@pytest.fixture
def dev_project(ws):
    write(ws, "fake_dev.py", FAKE_DEV)
    write(ws, "package.json", json.dumps({
        "packageManager": "bun@1.1.0",
        "scripts": {"dev": "python3 fake_dev.py", "crash": "python3 -c 'import sys; sys.exit(3)'"},
    }))
    os.makedirs(os.path.join(ws, "node_modules"))
    yield ws
    from tools import dev_server
    dev_server._stop(os.path.abspath(ws))


@needs_bun
def test_dev_server_sekali_lalu_dipakai_ulang(dev_project):
    from tools.dev_server import DevServerTool
    tool = DevServerTool()
    out = tool.execute(dev_project)
    assert "http://localhost:5199/" in out and "`bun run dev`" in out
    again = tool.execute(dev_project)
    assert "SUDAH berjalan" in again and "5199" in again
    assert "berjalan" in tool.execute(dev_project, action="status")
    assert "Local:" in tool.execute(dev_project, action="logs")
    assert "dihentikan" in tool.execute(dev_project, action="stop")
    assert "tidak berjalan" in tool.execute(dev_project, action="status")


@needs_bun
def test_dev_server_proses_mati_dilaporkan_dengan_log(dev_project):
    from tools.dev_server import DevServerTool
    out = DevServerTool().execute(dev_project, script="crash")
    assert out.startswith("Error:") and "berhenti" in out


def test_dev_server_tanpa_package_json(ws):
    from tools.dev_server import DevServerTool
    assert "tidak ada package.json" in DevServerTool().execute(ws)


def test_dev_server_script_tidak_ada(ws):
    from tools.dev_server import DevServerTool
    write(ws, "package.json", json.dumps({"scripts": {"build": "vite build"}}))
    out = DevServerTool().execute(ws)
    assert "tidak ada" in out and "build" in out


def test_dev_server_terdaftar_dan_perlu_izin():
    from tools import get_default_registry
    tool = get_default_registry().get("dev_server")
    assert tool is not None and tool.mutates
