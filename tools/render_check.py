"""
Mode render `code_check`: buka halaman di Chrome headless dan laporkan apa yang TERLIHAT.

Kenapa ada (xplan/revision-aj-bot-3-ketelitian-tradeoff.md §13.15): di eval UI s13/s14
agent sudah menulis CSS yang benar di tool ke-6, lalu membuang 11–21 tool untuk mencoba
melihat hasilnya: `http.server` + `curl` (yang hanya mengembalikan teks HTML), `pip install
playwright`, membuat venv. Satu run kehabisan batas iterasi. Agent tidak punya mata. Cek
statis tidak bisa menjawab "tombolnya terpotong atau tidak" karena itu hasil kaskade CSS,
flexbox, dan lebar layar sekaligus.

Yang dilaporkan, per halaman × lebar (375px HP, 1280px laptop):
  - luapan horizontal (halaman bisa digeser ke samping)
  - elemen yang terpotong tepi layar, hanya yang PALING LUAR (anak-anaknya ikut terpotong
    karena induknya), lengkap dengan width/min-width/max-width terhitung supaya sumbernya
    terlihat tanpa menebak
  - `overflow-x: hidden` di html/body yang menyembunyikan potongan itu (tambalan gejala)
  - error JS, file lokal yang gagal dimuat (404 CSS/JS/gambar)
  - catatan ⚠: tidak ada <meta viewport>, teks melebihi kotak tombol/tautan

Nol tuduhan palsu:
  - Elemen di dalam wadah yang memang memotong/menggulir (carousel `overflow: hidden`,
    tabel di `overflow-x: auto`) dan wadahnya masih di dalam layar TIDAK dihitung.
  - Elemen yang sepenuhnya di luar layar (menu off-canvas, skip-link `left:-9999px`) tidak
    dihitung sebagai terpotong. Luapan dokumennya tetap dilaporkan bila ada.
  - Halaman yang butuh build (script .ts/.tsx/.jsx/.vue, proyek Vite/Next/...) TIDAK dirender
    dari file. Dari file, halaman itu pasti penuh error JS palsu. Agent diminta menjalankan
    dev server lalu memberi `render_url`.
  - Error dari host luar (CDN, analytics) hanya catatan, karena jaringan bukan kode user.

Mesin render: Playwright (paket opsional) + Google Chrome sistem, kalau tidak ada Chromium
milik Playwright. Chrome CLI saja tidak cukup: headless memaksa lebar jendela minimum 500px,
jadi 375px tidak bisa diemulasikan. Tool ini TIDAK PERNAH memasang apa pun. Kalau tidak
tersedia, ia mengatakannya dengan tegas supaya agent tidak mencoba `pip install`.
Penilai eval (`evals/ui.py`) sengaja tidak memakai modul ini: penilai yang berbagi kode
dengan sistem yang dinilai ikut buta terhadap bug yang sama.
"""

from __future__ import annotations

import contextlib
import functools
import glob
import http.server
import json
import os
import re
import shutil
import threading
from dataclasses import dataclass, field
from urllib.parse import urlparse

RENDER_EXT = {".html", ".htm", ".css"}
SCRIPT_EXT = {".js", ".mjs"}
BUILD_SCRIPT_EXT = (".ts", ".tsx", ".jsx", ".vue", ".svelte")
# Dependency yang berarti halaman disajikan lewat dev server/bundler, bukan dibuka dari file.
BUILD_DEPS = ("vite", "next", "nuxt", "astro", "react-scripts", "@sveltejs/kit", "parcel",
              "webpack", "@angular/core", "gatsby", "@remix-run/dev", "solid-start")

# Penanda yang dibaca core/agent.verification_outcome. Ubah di dua tempat sekaligus.
RENDER_FAIL_MARK = "MASALAH RENDER"
RENDER_PASS_MARK = "RENDER LULUS"

VIEWPORTS = ((375, 740, "HP"), (1280, 800, "laptop"))
MAX_PAGES = 3
MAX_HTML_SCAN = 300
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next",
             "out", "coverage", "vendor", ".ajbot", ".cache", "target"}
NAV_TIMEOUT_MS = 15000
SETTLE_MS = 300

_REF = re.compile(r"""(?:href|src)\s*=\s*["']([^"'#?]+)""", re.I)
_SCRIPT_SRC = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*["']([^"'#?]+)""", re.I)


# ----------------------------------------------------------------- halaman

def _walk_html(workspace: str):
    n = 0
    for base, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            if f.lower().endswith((".html", ".htm")):
                yield os.path.relpath(os.path.join(base, f), workspace)
                n += 1
                if n >= MAX_HTML_SCAN:
                    return


def _read(path: str, limit: int = 400_000) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def _resolve_ref(workspace: str, page_rel: str, ref: str) -> str | None:
    ref = ref.strip()
    if not ref or "://" in ref or ref.startswith(("//", "data:", "mailto:", "javascript:")):
        return None
    base = workspace if ref.startswith("/") else os.path.join(workspace, os.path.dirname(page_rel))
    return os.path.relpath(os.path.normpath(os.path.join(base, ref.lstrip("/"))), workspace)


def candidate_pages(workspace: str, files: list[str]) -> tuple[list[str], list[str]]:
    """
    Halaman HTML yang perlu dirender untuk file-file yang berubah: HTML itu sendiri, atau
    halaman yang memuat CSS/JS tersebut lewat href/src. Mengembalikan (halaman, catatan).
    """
    norm = [os.path.normpath(f) for f in files]
    pages = [f for f in norm if f.lower().endswith((".html", ".htm"))
             and os.path.isfile(os.path.join(workspace, f))]
    assets = {f for f in norm if os.path.splitext(f)[1].lower() in (".css", *SCRIPT_EXT)}
    notes = []
    if assets:
        users: dict[str, list[str]] = {}
        for page in _walk_html(workspace):
            for ref in _REF.findall(_read(os.path.join(workspace, page))):
                target = _resolve_ref(workspace, page, ref)
                if target in assets:
                    users.setdefault(target, []).append(page)
        for asset in sorted(assets):
            for page in users.get(asset, []):
                if page not in pages:
                    pages.append(page)
            if asset.endswith(".css") and asset not in users:
                notes.append(f"{asset}: tidak ada halaman HTML yang memuatnya langsung "
                             f"(mungkin lewat @import/bundler), jadi tidak dirender")
    if len(pages) > MAX_PAGES:
        notes.append(f"{len(pages)} halaman terdampak; dirender {MAX_PAGES} pertama: "
                     f"{', '.join(pages[:MAX_PAGES])}. Sebutkan halaman lain lewat 'paths'.")
        pages = pages[:MAX_PAGES]
    return pages, notes


def build_step_reason(workspace: str, page_rel: str) -> str:
    """'' bila halaman bisa dibuka langsung dari file; kalau tidak, alasannya."""
    html = _read(os.path.join(workspace, page_rel))
    for src in _SCRIPT_SRC.findall(html):
        if src.lower().endswith(BUILD_SCRIPT_EXT):
            return f"memuat {src} yang harus dikompilasi dulu"
    pkg = os.path.join(workspace, "package.json")
    if os.path.isfile(pkg):
        try:
            data = json.loads(_read(pkg))
        except (ValueError, TypeError):
            return ""
        deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
        hit = [d for d in BUILD_DEPS if d in deps]
        if hit:
            return f"proyek memakai {hit[0]} (halaman disajikan lewat dev server/bundler)"
    return ""


# ----------------------------------------------------------------- browser

def _browser_paths() -> list[dict]:
    """Argumen launch yang dicoba berurutan: AJBOT_CHROME, Chrome sistem, Chromium Playwright."""
    out = []
    env = os.getenv("AJBOT_CHROME", "").strip()
    if env:
        out.append({"executable_path": env})
    if shutil.which("google-chrome") or shutil.which("google-chrome-stable"):
        out.append({"channel": "chrome"})
    for name in ("chromium", "chromium-browser"):
        p = shutil.which(name)
        if p:
            out.append({"executable_path": p})
    cache = os.path.expanduser("~/.cache/ms-playwright")
    if glob.glob(os.path.join(cache, "chromium*")):
        out.append({})
    return out


def availability() -> str:
    """'' bila mode render bisa dipakai; kalau tidak, alasannya (tanpa menjalankan browser)."""
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return "paket Python 'playwright' tidak terpasang di interpreter aj-bot"
    if not _browser_paths():
        return "tidak ada Google Chrome/Chromium di mesin ini"
    return ""


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


@contextlib.contextmanager
def _serve(root: str):
    handler = functools.partial(_QuietHandler, directory=root)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


# Dijalankan di halaman setelah load. Lihat docstring modul untuk aturan nol tuduhan palsu.
MEASURE_JS = r"""() => {
  const vw = document.documentElement.clientWidth || window.innerWidth;
  const desc = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) s += '#' + el.id;
    const cls = [...el.classList].slice(0, 2);
    if (cls.length) s += '.' + cls.join('.');
    return s;
  };
  const text = (el) => (el.innerText || el.value || '').replace(/\s+/g, ' ').trim().slice(0, 40);
  const shown = (el, r) => {
    if (r.width < 2 || r.height < 2) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== 'hidden' && cs.display !== 'none' && parseFloat(cs.opacity) > 0;
  };
  const cut = (r) => (r.left < vw - 1 && r.right > vw + 1) || (r.left < -1 && r.right > 1);
  const beyond = (r) => r.left >= vw - 1 || r.right <= 1;
  const root = (a) => a === document.body || a === document.documentElement;
  // Wadah yang memotong/menggulir dan masih di dalam layar = potongan yang disengaja.
  const contained = (el) => {
    for (let a = el.parentElement; a && !root(a); a = a.parentElement) {
      const o = getComputedStyle(a).overflowX;
      if (o !== 'visible' && !cut(a.getBoundingClientRect())) return true;
    }
    return false;
  };
  const cutSet = new Set(), farSet = new Set();
  for (const el of [...document.body.querySelectorAll('*')].slice(0, 5000)) {
    const r = el.getBoundingClientRect();
    if (!shown(el, r) || contained(el)) continue;
    if (cut(r)) cutSet.add(el);
    else if (beyond(r) && getComputedStyle(el).position !== 'fixed') farSet.add(el);
  }
  const outer = (set) => [...set].filter((el) => !set.has(el.parentElement)).slice(0, 5);
  const info = (el) => {
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    return {el: desc(el), text: text(el), left: Math.round(r.left), right: Math.round(r.right),
            width: Math.round(r.width), css: {width: cs.width, 'min-width': cs.minWidth,
            'max-width': cs.maxWidth, 'white-space': cs.whiteSpace}};
  };
  const hiders = [document.documentElement, document.body]
    .filter((e) => ['hidden', 'clip'].includes(getComputedStyle(e).overflowX))
    .map((e) => e.tagName.toLowerCase() + ' (overflow-x: ' + getComputedStyle(e).overflowX + ')');
  const overText = [];
  for (const el of document.body.querySelectorAll(
      'button, a, label, h1, h2, h3, h4, h5, h6, input[type=submit], input[type=button]')) {
    const cs = getComputedStyle(el);
    if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0
        && cs.textOverflow !== 'ellipsis' && shown(el, el.getBoundingClientRect()))
      overText.push({el: desc(el), text: text(el)});
    if (overText.length >= 3) break;
  }
  return {
    vw, doc_width: document.documentElement.scrollWidth,
    cut: outer(cutSet).map(info), far: outer(farSet).map(info), hiders, over_text: overText,
    meta_viewport: !!document.querySelector('meta[name=viewport]'),
  };
}"""


@dataclass
class PageResult:
    label: str
    width: int
    viewport_name: str
    metrics: dict = field(default_factory=dict)
    js_errors: list[str] = field(default_factory=list)
    failed_local: list[str] = field(default_factory=list)
    failed_external: list[str] = field(default_factory=list)
    load_note: str = ""
    screenshot: str = ""   # path relatif workspace, bila diminta

    @property
    def problems(self) -> list[str]:
        m, out = self.metrics, []
        if not m:
            return out
        if m["doc_width"] > m["vw"] + 1 and not m["hiders"]:
            out.append(f"halaman bisa digeser ke samping: lebar dokumen {m['doc_width']}px "
                       f"> layar {m['vw']}px")
        for c in m["cut"]:
            css = ", ".join(f"{k}: {v}" for k, v in c["css"].items()
                            if v not in ("auto", "none", "normal", "0px"))
            text = f' "{c["text"]}"' if c["text"] else ""
            out.append(f"terpotong di tepi layar: {c['el']}{text} x={c['left']}→{c['right']} "
                       f"(lebar {c['width']}px)" + (f"; css terhitung: {css}" if css else ""))
        if not m["cut"] and m["doc_width"] > m["vw"] + 1:
            for c in m["far"][:3]:
                out.append(f"penyebab luapan (di luar layar): {c['el']} x={c['left']}→{c['right']}")
        if m["hiders"] and (m["cut"] or m["doc_width"] > m["vw"] + 1):
            out.append(f"potongan ini disembunyikan oleh {', '.join(m['hiders'])}: itu menutupi "
                       f"gejala, bukan memperbaiki. Konten tetap terpotong bagi pengguna")
        out += [f"error JS: {e}" for e in self.js_errors[:5]]
        out += [f"gagal dimuat: {u}" for u in self.failed_local[:5]]
        return out

    @property
    def notes(self) -> list[str]:
        m, out = self.metrics, []
        if m and not m["meta_viewport"] and self.width < 600:
            out.append("tidak ada <meta name=\"viewport\">: di HP sungguhan halaman dirender "
                       "selebar ~980px lalu diperkecil")
        for t in (m or {}).get("over_text", []):
            out.append(f"teks melebihi kotaknya: {t['el']} \"{t['text']}\"")
        out += [f"host luar gagal dimuat (bukan kode Anda): {u}" for u in self.failed_external[:3]]
        if self.load_note:
            out.append(self.load_note)
        return out


# Screenshot render (revisi #5 F3): bahan membandingkan hasil dengan frame Figma lewat
# view_image. Di dalam workspace karena sandbox hanya mengizinkan menulis di sana, dan di
# .ajbot/ supaya tidak mengotori kode proyek.
SCREENSHOT_DIR = os.path.join(".ajbot", "render")


def _shot_name(label: str, width: int) -> str:
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", urlparse(label).path or label).strip("_.") or "page"
    return f"{base[:60]}-{width}.png"


def _render_one(browser, url: str, label: str, width: int, height: int, name: str,
                shot_path: str = "") -> PageResult:
    res = PageResult(label, width, name)
    origin = urlparse(url).netloc
    ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1)
    try:
        page = ctx.new_page()
        page.on("pageerror", lambda e: res.js_errors.append(str(e).splitlines()[0][:200]))
        page.on("console", lambda m: m.type == "error"
                and not m.text.startswith("Failed to load resource")
                and res.js_errors.append(m.text.splitlines()[0][:200]))

        def failed(u: str, why: str):
            short = urlparse(u).path or u
            (res.failed_local if urlparse(u).netloc == origin else res.failed_external).append(
                f"{short} ({why})" if urlparse(u).netloc == origin else u[:120])

        page.on("requestfailed", lambda r: failed(r.url, r.failure or "gagal"))
        page.on("response", lambda r: r.status >= 400 and failed(r.url, f"HTTP {r.status}"))
        try:
            page.goto(url, wait_until="load", timeout=NAV_TIMEOUT_MS)
        except Exception as e:  # load tidak selesai (CDN menggantung) → tetap ukur
            if "Timeout" not in type(e).__name__ and "Timeout" not in str(e):
                raise
            res.load_note = f"halaman belum selesai dimuat setelah {NAV_TIMEOUT_MS // 1000}s; " \
                            f"diukur apa adanya"
        page.wait_for_timeout(SETTLE_MS)
        res.metrics = page.evaluate(MEASURE_JS)
        if shot_path:
            os.makedirs(os.path.dirname(shot_path), exist_ok=True)
            page.screenshot(path=shot_path, full_page=True)
            res.screenshot = shot_path
    finally:
        ctx.close()
    return res


def _launch(pw):
    errors = []
    for kwargs in _browser_paths():
        try:
            return pw.chromium.launch(headless=True, **kwargs)
        except Exception as e:
            errors.append(str(e).strip().splitlines()[0][:160])
    raise RuntimeError("browser tidak bisa dijalankan: " + " | ".join(errors or ["tidak ada"]))


# ------------------------------------------------------------------ laporan

@dataclass
class RenderReport:
    text: str = ""
    rendered: int = 0        # jumlah halaman yang benar-benar dirender
    problems: int = 0        # jumlah (halaman × lebar) yang bermasalah


UNAVAILABLE_HINT = ("JANGAN memasang browser atau paket untuk ini (pip/npx/playwright install). "
                    "Verifikasi tata letak lewat penalaran CSS, lalu katakan ke user bahwa "
                    "tampilan belum dicek visual.")


def render_report(workspace: str, files: list[str], url: str = "", explicit: bool = False,
                  screenshot: bool = False) -> RenderReport:
    """
    Render halaman yang terdampak `files` (atau `url` dev server) dan susun laporannya.
    `explicit` = agent meminta render=true: tanpa halaman pun tetap dijelaskan kenapa.
    """
    workspace = os.path.abspath(workspace)
    rep = RenderReport()
    lines = ["", "RENDER HALAMAN (Chrome headless; lebar 375px HP dan 1280px laptop)"]

    targets: list[tuple[str, str | None]] = []      # (label, path relatif | None untuk url)
    notes: list[str] = []
    if url:
        if not urlparse(url).scheme.startswith("http"):
            rep.text = "\n".join(lines + [f"  ✗ render_url harus http(s)://, bukan {url!r}"])
            return rep
        targets.append((url, None))
    else:
        pages, notes = candidate_pages(workspace, files)
        if not pages and (explicit or notes):
            if explicit and os.path.isfile(os.path.join(workspace, "index.html")):
                pages = ["index.html"]
            else:
                rep.text = "\n".join(lines + [f"  ⚠ {n}" for n in notes] + [
                    "  Tidak ada halaman HTML untuk dirender. Sebutkan halamannya lewat 'paths' "
                    "atau beri render_url."])
                return rep
        for page in pages:
            why = build_step_reason(workspace, page)
            if why:
                notes.append(
                    f"{page} tidak dirender dari file: {why}. Jalankan dev server-nya di "
                    f"background (mis. `bun run dev &` atau `npm run dev &`), lalu "
                    f"code_check(render_url='http://localhost:<port>/<halaman>').")
            else:
                targets.append((page, page))
    if not targets:
        if notes:
            rep.text = "\n".join(lines + [f"  ⚠ {n}" for n in notes])
        return rep

    why = availability()
    if why:
        rep.text = "\n".join(lines + [f"  ⚠ Render tidak tersedia: {why}. {UNAVAILABLE_HINT}"])
        return rep

    from playwright.sync_api import sync_playwright
    results: list[PageResult] = []
    try:
        with contextlib.ExitStack() as st:
            base = st.enter_context(_serve(workspace)) if any(p for _, p in targets) else ""
            pw = st.enter_context(sync_playwright())
            browser = _launch(pw)
            st.callback(browser.close)
            for label, rel in targets:
                target_url = url if rel is None else f"{base}/{rel.replace(os.sep, '/')}"
                for w, h, name in VIEWPORTS:
                    shot = (os.path.join(workspace, SCREENSHOT_DIR, _shot_name(label, w))
                            if screenshot else "")
                    results.append(_render_one(browser, target_url, label, w, h, name, shot))
    except Exception as e:
        rep.text = "\n".join(lines + [
            f"  ⚠ Render gagal dijalankan: {type(e).__name__}: {str(e).splitlines()[0][:300]}. "
            + UNAVAILABLE_HINT])
        return rep

    rep.rendered = len(targets)
    for r in results:
        probs, extra = r.problems, r.notes
        head = f"{r.label} @{r.width}px ({r.viewport_name})"
        if probs:
            rep.problems += 1
            lines.append(f"✗ {head} — {RENDER_FAIL_MARK}:")
            lines += [f"    {p}" for p in probs]
        else:
            m = r.metrics
            lines.append(f"✓ {head} — tidak ada yang terpotong, lebar dokumen {m['doc_width']}px "
                         f"≤ layar {m['vw']}px, 0 error JS")
        lines += [f"    ⚠ {n}" for n in extra]
        if r.screenshot:
            lines.append(f"    📷 screenshot: {os.path.relpath(r.screenshot, workspace)} "
                         f"(view_image untuk membandingkan dengan desain)")
    lines += [f"  ⚠ {n}" for n in notes]
    if rep.problems:
        lines.append(
            f"{RENDER_FAIL_MARK}: {rep.problems} dari {len(results)} tampilan. Elemen 'terpotong' "
            f"yang disebut adalah yang PALING LUAR; sumbernya biasanya di css terhitung yang "
            f"tercantum (width/min-width tetap, white-space: nowrap) pada elemen itu atau "
            f"induknya. Perbaiki di sumbernya, jangan dengan overflow-x: hidden.")
    else:
        lines.append(
            f"{RENDER_PASS_MARK}: {len(targets)} halaman × {len(VIEWPORTS)} lebar layar dirender "
            f"tanpa masalah. Ini bukti tata letak; tidak perlu http.server/curl atau memasang "
            f"browser untuk mengecek ulang.")
    rep.text = "\n".join(lines)
    return rep

