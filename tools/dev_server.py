"""
Tool `dev_server`: menyalakan dev server proyek frontend SEKALI dan memberi URL-nya
(revisi #5, temuan eval s16 23 Nov 2026).

Kenapa ada: di s16 agent menghabiskan batas 30 iterasi padahal kodenya sudah benar.
Urutannya: `npm run dev &` sebelum dependency terpasang, lalu `npm install`, lalu
`npm run dev &` yang tertahan 30 detik (output background masih terhubung ke pipa), lalu
lima kali menyalakan Vite lagi setelah tiap edit — Vite lama tetap hidup, port bergeser
5174 → 5175 → 5176, dan setiap kali log dibaca dengan `cat`. Padahal Vite/Next/Nuxt
memuat ulang perubahan sendiri.

Tool ini membuat jalur yang benar jadi jalur termudah:
  - package manager proyek (lockfile/packageManager/README, core/frontend_context.py)
  - install sekali bila node_modules belum ada
  - satu proses per workspace; panggilan berikutnya mengembalikan URL yang sama
  - URL dibaca dari log (port bisa bergeser bila 5173 dipakai proses lain)
"""

from __future__ import annotations

import atexit
import os
import re
import shutil
import signal
import subprocess
import time

from core.frontend_context import detect_frontend_stack
from core.secret_files import scrubbed_env
from tools.base import BaseTool

LOG_FILE = os.path.join(".ajbot", "dev-server.log")
INSTALL_TIMEOUT_S = 300
START_TIMEOUT_S = 60

_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]):\d+[^\s]*")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# workspace (abs) -> {"proc", "url", "cmd", "project"}
_servers: dict[str, dict] = {}


def _stop_all() -> None:
    for ws in list(_servers):
        _stop(ws)


atexit.register(_stop_all)


def _stop(ws: str) -> bool:
    info = _servers.pop(ws, None)
    if not info:
        return False
    proc = info["proc"]
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=5)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
    return True


def _tail(path: str, lines: int = 30) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = _ANSI.sub("", f.read())
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def _pick_pm(declared: str) -> tuple[str, str]:
    if declared:
        return declared, ""
    for pm in ("bun", "pnpm", "npm"):
        if shutil.which(pm):
            return pm, (f"tidak ada lockfile/packageManager/README yang menyebut package "
                        f"manager — memakai {pm} yang terpasang")
    return "npm", "package manager tidak terdeteksi — mencoba npm"


class DevServerTool(BaseTool):
    @property
    def name(self) -> str:
        return "dev_server"

    @property
    def description(self) -> str:
        return (
            "Menyalakan dev server proyek frontend (script dev/start di package.json) SEKALI dan "
            "mengembalikan URL-nya untuk code_check(render_url=..., screenshot=true). Memakai "
            "package manager proyek dan menginstal dependency bila node_modules belum ada. "
            "Panggilan berikutnya memakai server yang sama — dev server memuat ulang perubahan "
            "sendiri, jadi JANGAN menyalakannya ulang setelah edit. action: start (default) | "
            "status | logs | stop."
        )

    @property
    def mutates(self) -> bool:
        # Menjalankan proses & bisa menginstal dependency: ditanya seperti edit di mode normal.
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "status", "logs", "stop"],
                           "description": "Default start."},
                "script": {"type": "string",
                           "description": "Nama script package.json (default: dev, lalu start)."},
            },
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"dev_server {kwargs.get('action') or 'start'}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        ws = os.path.abspath(os.path.expanduser(workspace_path))
        action = str(kwargs.get("action") or "start").lower()
        log_path = os.path.join(ws, LOG_FILE)
        info = _servers.get(ws)
        alive = bool(info and info["proc"].poll() is None)

        if action == "stop":
            return "Dev server dihentikan." if _stop(ws) else "Tidak ada dev server yang berjalan."
        if action == "logs":
            return _tail(log_path, 60) or "Belum ada log dev server."
        if action == "status":
            if alive:
                return f"Dev server berjalan: {info['url']} ({info['cmd']})."
            return "Dev server tidak berjalan." + (
                f"\nLog terakhir:\n{_tail(log_path, 15)}" if info else "")
        if action != "start":
            return f"Error: action '{action}' tidak dikenal (start | status | logs | stop)."

        if alive:
            return (f"Dev server SUDAH berjalan: {info['url']} — dipakai ulang, tidak dinyalakan "
                    f"lagi. Perubahan file dimuat ulang otomatis; langsung "
                    f"code_check(render_url='{info['url']}', screenshot=true).")
        if info:  # proses lama mati
            _servers.pop(ws, None)

        stack = detect_frontend_stack(ws)
        if not stack.package_json:
            return ("Error: tidak ada package.json — ini bukan proyek ber-build. Untuk HTML/CSS "
                    "biasa, code_check(paths=[...], render=true) bisa membuka file langsung.")
        script = str(kwargs.get("script") or stack.dev_script)
        if not script or script not in stack.scripts:
            return (f"Error: script '{script or 'dev'}' tidak ada di {stack.package_json}. "
                    f"Script yang tersedia: {', '.join(stack.scripts) or '(kosong)'}.")
        pm, pm_note = _pick_pm(stack.package_manager)
        project = os.path.join(ws, stack.project_dir)
        env = scrubbed_env()
        env.setdefault("BROWSER", "none")  # jangan membuka browser
        notes = [pm_note] if pm_note else []

        if not stack.deps_installed:
            try:
                res = subprocess.run([pm, "install"], cwd=project, env=env, capture_output=True,
                                     text=True, errors="replace", timeout=INSTALL_TIMEOUT_S)
            except FileNotFoundError:
                return f"Error: '{pm}' tidak terpasang di PATH."
            except subprocess.TimeoutExpired:
                return f"Error: `{pm} install` melebihi {INSTALL_TIMEOUT_S} detik."
            if res.returncode != 0:
                out = _ANSI.sub("", (res.stdout or "") + "\n" + (res.stderr or ""))
                return (f"Error: `{pm} install` gagal (exit {res.returncode}):\n"
                        + "\n".join(out.strip().splitlines()[-25:]))
            notes.append(f"dependency diinstal dengan `{pm} install`")

        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        cmd = [pm, "run", script]
        log = open(log_path, "w", encoding="utf-8")
        try:
            proc = subprocess.Popen(cmd, cwd=project, env=env, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except FileNotFoundError:
            log.close()
            return f"Error: '{pm}' tidak terpasang di PATH."
        finally:
            log.close()

        deadline = time.monotonic() + START_TIMEOUT_S
        url = ""
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return (f"Error: `{' '.join(cmd)}` berhenti (exit {proc.returncode}) sebelum "
                        f"memberi URL. Log:\n{_tail(log_path)}")
            m = _URL.search(_tail(log_path, 80))
            if m:
                url = m.group(0).replace("0.0.0.0", "localhost").rstrip("/") + "/"
                break
            time.sleep(0.5)
        if not url:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                pass
            return (f"Error: `{' '.join(cmd)}` belum menampilkan URL setelah "
                    f"{START_TIMEOUT_S} detik. Log:\n{_tail(log_path)}")

        _servers[ws] = {"proc": proc, "url": url, "cmd": " ".join(cmd), "project": project}
        extra = f" ({'; '.join(notes)})" if notes else ""
        return (f"Dev server berjalan: {url} — `{' '.join(cmd)}`{extra}. Log: {LOG_FILE}.\n"
                f"Perubahan file dimuat ulang otomatis: setelah edit cukup "
                f"code_check(render_url='{url}', screenshot=true) lagi, JANGAN menyalakan "
                f"server baru.")
