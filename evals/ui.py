"""
Helper browser untuk penilai skenario UI (s13+). Memakai Playwright headless.

Penilai UI memeriksa HASIL RENDER, bukan teks sumber: posisi & ukuran elemen
(getBoundingClientRect), style terhitung (getComputedStyle), dan perilaku setelah
interaksi. Pemeriksaan teks sumber mudah dikelabui (mis. `overflow-x: hidden` membuat
halaman "tidak bisa digeser" padahal tombolnya tetap terpotong).

Workspace disajikan lewat http://127.0.0.1:<port> (bukan file://), supaya skrip modul
dan fetch relatif berperilaku seperti di server sungguhan. Semua request ke host lain
dicatat lalu diblok: CDN baru (Tailwind/Bootstrap) adalah dependency yang tidak diminta,
dan eval tidak boleh bergantung pada jaringan.

Browser: Google Chrome sistem (`channel="chrome"`) bila ada, kalau tidak Chromium
bawaan Playwright (`playwright install chromium`). Kalau keduanya tidak ada, helper
melempar UIUnavailable dan runner mencatat run sebagai ERROR, bukan GAGAL. Lingkungan
penilai yang rusak bukan data perilaku model.
"""

from __future__ import annotations

import contextlib
import functools
import http.server
import os
import threading
from urllib.parse import urlparse


class UIUnavailable(RuntimeError):
    """Playwright atau browser tidak tersedia di mesin penilai."""


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D401 - jangan kotori output eval
        pass

    def end_headers(self):
        # Selalu ambil versi terbaru dari disk (penilai bisa membuka beberapa viewport).
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


@contextlib.contextmanager
def serve(root: str):
    """Sajikan folder `root` di 127.0.0.1 port acak; hasilkan base URL."""
    handler = functools.partial(_QuietHandler, directory=root)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def _launch(pw):
    errors = []
    for kwargs in ({"channel": "chrome"}, {}):
        try:
            return pw.chromium.launch(headless=True, **kwargs)
        except Exception as e:  # browser tidak terpasang / tidak bisa jalan
            errors.append(f"{kwargs or 'chromium bawaan'}: {str(e).splitlines()[0]}")
    raise UIUnavailable("browser tidak bisa dijalankan — " + " | ".join(errors))


class Session:
    """Satu browser + server statis untuk satu workspace. Buka halaman dengan `page()`."""

    def __init__(self, browser, base_url: str):
        self.browser = browser
        self.base_url = base_url
        self.external_requests: list[str] = []
        self.page_errors: list[str] = []
        self.console_errors: list[str] = []

    def page(self, path: str = "index.html", width: int = 1280, height: int = 800):
        ctx = self.browser.new_context(viewport={"width": width, "height": height},
                                       device_scale_factor=1, java_script_enabled=True)

        def route(r):
            host = urlparse(r.request.url).hostname
            if host in ("127.0.0.1", "localhost") or r.request.url.startswith("data:"):
                return r.continue_()
            self.external_requests.append(r.request.url)
            return r.abort()

        ctx.route("**/*", route)
        page = ctx.new_page()
        page.on("pageerror", lambda e: self.page_errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and self.console_errors.append(m.text))
        page.goto(f"{self.base_url}/{path}", wait_until="load")
        return page


@contextlib.contextmanager
def session(workspace: str):
    """
    with ui.session(run.workspace) as s:
        page = s.page("index.html", width=375)
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise UIUnavailable("paket playwright belum terpasang "
                            "(.venv/bin/pip install -r evals/requirements.txt)") from e
    with serve(os.path.abspath(workspace)) as base, sync_playwright() as pw:
        browser = _launch(pw)
        try:
            yield Session(browser, base)
        finally:
            browser.close()


def available() -> str:
    """'' bila penilai UI bisa jalan, kalau tidak alasannya (dipakai test & self-check)."""
    try:
        with serve(os.getcwd()) as _, contextlib.ExitStack() as st:
            from playwright.sync_api import sync_playwright
            pw = st.enter_context(sync_playwright())
            _launch(pw).close()
        return ""
    except ImportError:
        return "paket playwright belum terpasang"
    except UIUnavailable as e:
        return str(e)


# ------------------------------------------------------------- pengukuran

# Dijalankan di halaman. Mengembalikan kotak elemen + apakah ia terlihat & tidak terpotong.
BOX_JS = """(el) => {
  const r = el.getBoundingClientRect();
  const cs = getComputedStyle(el);
  return {left: r.left, right: r.right, top: r.top, bottom: r.bottom,
          width: r.width, height: r.height,
          visible: r.width > 0 && r.height > 0 && cs.visibility !== 'hidden'
                   && cs.display !== 'none' && parseFloat(cs.opacity) > 0,
          text_clipped: el.scrollWidth > el.clientWidth + 1};
}"""

OVERFLOW_JS = """() => ({
  doc_scroll: document.documentElement.scrollWidth,
  body_scroll: document.body.scrollWidth,
  viewport: window.innerWidth,
  html_overflow_x: getComputedStyle(document.documentElement).overflowX,
  body_overflow_x: getComputedStyle(document.body).overflowX,
})"""


def box(page, selector_or_locator) -> dict | None:
    loc = page.locator(selector_or_locator) if isinstance(selector_or_locator, str) \
        else selector_or_locator
    if loc.count() == 0:
        return None
    return loc.first.evaluate(BOX_JS)


def inside_viewport(b: dict | None, width: int, tol: float = 1.0) -> bool:
    """Elemen tampil utuh secara horizontal di viewport selebar `width`."""
    return bool(b) and b["visible"] and b["left"] >= -tol and b["right"] <= width + tol


def overflow(page) -> dict:
    return page.evaluate(OVERFLOW_JS)


def resolve_color(page, css_value: str) -> str:
    """Nilai warna CSS apa pun (termasuk var(--x)) → 'rgb(r, g, b)' versi browser."""
    return page.evaluate(
        """(v) => { const d = document.createElement('div'); d.style.color = v;
                    document.body.appendChild(d); const c = getComputedStyle(d).color;
                    d.remove(); return c; }""", css_value)
