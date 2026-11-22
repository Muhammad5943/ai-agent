"""
Uji mode render `code_check` (tools/render_check.py).

Asal-usul: eval UI s13/s14 (22 Nov 2026). Agent menulis CSS yang benar lalu membuang 11–21
tool mencoba MELIHAT hasilnya (http.server+curl, pip install playwright), karena tidak
punya alat render. Test di sini menjaga dua kontrak: masalah tata letak nyata tertangkap
beserta sumbernya, dan pola yang DISENGAJA (carousel, tabel bergulir, menu off-canvas,
skip-link) tidak pernah dituduh. Kontrak kedua sama dengan lapisan deteksi bug: tuduhan
palsu membuat agent merusak halaman yang benar.

Test yang butuh browser dilewati bila Playwright/Chrome tidak ada.
"""

import os
import shutil
import subprocess

import pytest

from core.agent import CodingAgent, verification_outcome
from test_agent_loop import StubProvider
from tools import get_default_registry, render_check
from tools.debug_tools import CodeCheckTool
from tools.render_check import RENDER_FAIL_MARK, RENDER_PASS_MARK, candidate_pages, render_report

REPO = os.path.dirname(os.path.abspath(__file__))
S14 = os.path.join(REPO, "evals", "scenarios", "s14_ui_layout_bug")

needs_browser = pytest.mark.skipif(bool(render_check.availability()),
                                   reason=f"render tidak tersedia: {render_check.availability()}")

HEAD = ('<!doctype html><html lang="id"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">{extra}</head>'
        '<body style="margin:0">{body}</body></html>')


def page(ws, body, extra="", name="index.html"):
    p = ws / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(HEAD.format(extra=extra, body=body), encoding="utf-8")
    return name


def s14(tmp_path, fixed=False):
    ws = tmp_path / "ws"
    shutil.copytree(os.path.join(S14, "workspace"), ws)
    if fixed:
        shutil.copy(os.path.join(S14, "solution", "css", "layout.css"), ws / "css" / "layout.css")
    return ws


# ------------------------------------------------------------ pemilihan halaman

def test_css_berubah_memetakan_ke_halaman_yang_memuatnya(tmp_path):
    ws = tmp_path
    (ws / "css").mkdir()
    (ws / "css" / "a.css").write_text("", encoding="utf-8")
    page(ws, "", '<link rel="stylesheet" href="css/a.css">', "index.html")
    page(ws, "", '<link rel="stylesheet" href="/css/a.css?v=2">', "akun/profil.html")
    page(ws, "", '<link rel="stylesheet" href="css/lain.css">', "lain.html")
    page(ws, "", "", "node_modules/pkg/demo.html")
    pages, notes = candidate_pages(str(ws), ["css/a.css"])
    assert sorted(pages) == ["akun/profil.html", "index.html"] and not notes


def test_css_yang_tidak_dimuat_halaman_mana_pun_dicatat(tmp_path):
    (tmp_path / "x.css").write_text("", encoding="utf-8")
    pages, notes = candidate_pages(str(tmp_path), ["x.css"])
    assert pages == [] and "tidak ada halaman HTML" in notes[0]


def test_js_backend_tanpa_halaman_tidak_memicu_render(tmp_path):
    (tmp_path / "server.js").write_text("console.log(1)\n", encoding="utf-8")
    rep = render_report(str(tmp_path), ["server.js"])
    assert rep.text == "" and rep.rendered == 0


@pytest.mark.parametrize("html,pkg,expect", [
    ('<script type="module" src="./frontend.tsx"></script>', None, "frontend.tsx"),
    ('<script src="app.js"></script>', {"devDependencies": {"vite": "^5"}}, "vite"),
    ('<script src="app.js"></script>', {"dependencies": {"express": "^4"}}, ""),
])
def test_halaman_ber_build_tidak_dirender_dari_file(tmp_path, html, pkg, expect):
    page(tmp_path, html)
    if pkg:
        import json
        (tmp_path / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
    why = render_check.build_step_reason(str(tmp_path), "index.html")
    assert (expect in why) if expect else why == ""


def test_halaman_ber_build_minta_render_url_tanpa_tuduhan(tmp_path):
    page(tmp_path, '<script type="module" src="./frontend.tsx"></script>')
    rep = render_report(str(tmp_path), ["index.html"])
    assert rep.rendered == 0 and rep.problems == 0
    assert "render_url" in rep.text and RENDER_FAIL_MARK not in rep.text


def test_tanpa_playwright_tegas_jangan_memasang(tmp_path, monkeypatch):
    page(tmp_path, "<p>x</p>")
    monkeypatch.setattr(render_check, "availability", lambda: "paket Python 'playwright' tidak terpasang")
    rep = render_report(str(tmp_path), ["index.html"])
    assert "JANGAN memasang" in rep.text and rep.problems == 0 and rep.rendered == 0
    assert RENDER_FAIL_MARK not in rep.text and RENDER_PASS_MARK not in rep.text


# ------------------------------------------------------------ deteksi nyata

@needs_browser
def test_s14_rusak_menunjuk_panel_dan_min_width(tmp_path):
    rep = render_report(str(s14(tmp_path)), ["css/layout.css"])
    assert rep.problems == 1, rep.text                       # hanya 375px, laptop benar
    assert "section.panel" in rep.text and "min-width: 480px" in rep.text
    assert "@1280px (laptop) — tidak ada yang terpotong" in rep.text


@needs_browser
def test_s14_diperbaiki_lulus(tmp_path):
    rep = render_report(str(s14(tmp_path, fixed=True)), ["css/layout.css"])
    assert rep.problems == 0 and rep.rendered == 1 and RENDER_PASS_MARK in rep.text, rep.text


@needs_browser
def test_overflow_hidden_di_body_tetap_ditangkap(tmp_path):
    ws = s14(tmp_path)
    with open(ws / "css" / "base.css", "a", encoding="utf-8") as f:
        f.write("\nbody { overflow-x: hidden; }\n")
    rep = render_report(str(ws), ["css/base.css"])
    assert rep.problems == 1 and "menutupi gejala" in rep.text, rep.text


@needs_browser
def test_error_js_dan_file_lokal_404(tmp_path):
    page(tmp_path, "<p>x</p><script>undefinedFn()</script>",
         '<link rel="stylesheet" href="hilang.css">')
    rep = render_report(str(tmp_path), ["index.html"])
    assert "undefinedFn" in rep.text and "hilang.css" in rep.text and "HTTP 404" in rep.text
    assert rep.problems == 2                                  # kedua lebar


@needs_browser
def test_elemen_luar_layar_menyebabkan_geser_samping(tmp_path):
    page(tmp_path, '<p>x</p><div style="position:absolute;left:400px;width:50px;height:20px"></div>')
    rep = render_report(str(tmp_path), ["index.html"])
    assert "bisa digeser ke samping" in rep.text and "penyebab luapan" in rep.text, rep.text


@needs_browser
@pytest.mark.parametrize("body", [
    # carousel: track 300% di wadah overflow:hidden yang muat di layar
    '<div style="overflow:hidden;width:100%"><div style="display:flex;width:300%">'
    '<div style="flex:1;height:80px">1</div><div style="flex:1">2</div><div style="flex:1">3</div>'
    '</div></div>',
    # tabel lebar di wadah bergulir
    '<div style="overflow-x:auto"><table style="width:900px"><tr><td>a</td><td>b</td></tr>'
    '</table></div>',
    # menu off-canvas yang tersembunyi di kanan
    '<nav style="position:fixed;top:0;right:0;width:280px;height:100vh;'
    'transform:translateX(100%)">menu</nav><p>isi</p>',
    # skip-link a11y klasik
    '<a href="#main" style="position:absolute;left:-9999px">Lewati ke konten</a>'
    '<main id="main">isi</main>',
    # teks panjang yang membungkus normal
    '<p style="padding:0 16px">' + "kata " * 200 + "</p>",
])
def test_pola_disengaja_tidak_dituduh(tmp_path, body):
    page(tmp_path, body)
    rep = render_report(str(tmp_path), ["index.html"])
    assert rep.problems == 0 and RENDER_PASS_MARK in rep.text, rep.text


@needs_browser
def test_host_luar_gagal_hanya_catatan(tmp_path):
    page(tmp_path, "<p>x</p>", '<link rel="stylesheet" href="https://cdn.ajbot.invalid/x.css">')
    rep = render_report(str(tmp_path), ["index.html"])
    assert rep.problems == 0 and "host luar gagal dimuat" in rep.text, rep.text


@needs_browser
def test_tanpa_meta_viewport_catatan_saja(tmp_path):
    (tmp_path / "index.html").write_text("<html><body><p>x</p></body></html>", encoding="utf-8")
    rep = render_report(str(tmp_path), ["index.html"])
    assert rep.problems == 0 and "meta name=\"viewport\"" in rep.text


# ------------------------------------------------------------ integrasi code_check

def _git(ws, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=ws,
                   check=True, capture_output=True)


@needs_browser
def test_code_check_tanpa_argumen_merender_css_yang_berubah(tmp_path):
    ws = s14(tmp_path)
    _git(ws, "init", "-q")
    _git(ws, "add", "-A")
    _git(ws, "commit", "-qm", "awal")
    with open(ws / "css" / "checkout.css", "a", encoding="utf-8") as f:
        f.write("\n.note { font-style: italic; }\n")
    out = CodeCheckTool().execute(str(ws))
    assert RENDER_FAIL_MARK in out and verification_outcome("code_check", out) == "fail", out

    shutil.copy(os.path.join(S14, "solution", "css", "layout.css"), ws / "css" / "layout.css")
    out = CodeCheckTool().execute(str(ws))
    assert RENDER_PASS_MARK in out and verification_outcome("code_check", out) == "pass", out
    assert "TIDAK ADA file yang diperiksa" not in out


def test_code_check_render_false_melewati_html(tmp_path):
    page(tmp_path, "<p>x</p>")
    out = CodeCheckTool().execute(str(tmp_path), paths="index.html", render=False)
    assert "RENDER HALAMAN" not in out and "index.html (tidak dirender)" in out
    assert verification_outcome("code_check", out) is None     # tidak ada yang terbukti


@needs_browser
def test_render_url_dev_server(tmp_path):
    from tools.render_check import _serve
    page(tmp_path, "<p>x</p><script>boom()</script>")
    with _serve(str(tmp_path)) as base:
        out = CodeCheckTool().execute(str(tmp_path), render_url=f"{base}/index.html")
    assert "boom" in out and verification_outcome("code_check", out) == "fail", out


@needs_browser
def test_render_lulus_memenuhi_gerbang_bugfix_tanpa_run_tests(tmp_path):
    # Proyek statis tanpa test: render yang lulus adalah eksekusi nyata, setara test.
    ws = s14(tmp_path)
    provider = StubProvider([
        {"tool_calls": [{"id": "r1", "name": "read_file", "arguments": {"relative_path": "css/layout.css"}},
                        {"id": "e1", "name": "edit_file", "arguments": {
                            "relative_path": "css/layout.css", "old_string": "  min-width: 480px;\n",
                            "new_string": "  width: 100%;\n"}}]},
        {"tool_calls": [{"id": "c1", "name": "code_check", "arguments": {"paths": "css/layout.css"}}]},
        {"content": "Sudah diperbaiki: render di 375px dan 1280px lulus."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": "tombol bayar terpotong di HP, perbaiki"}],
              model="stub", workspace_path=str(ws), max_iterations=10)
    assert agent.last_stats["tested"] is True and agent.last_stats["verified"] is True
    assert not any("User melaporkan bug" in str(m.get("content"))
                   for call in provider.calls for m in call if m.get("role") == "user")
