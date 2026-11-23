"""
Revisi #5 F3 (xplan/revision-aj-bot-5-figma-mcp.md): alur Figma → UI.

Parsing link & deteksi stack harus deterministik (model lemah salah menebak format
node-id dan lokasi token), gambar dari view_image harus sampai ke model yang bisa
melihat tanpa merusak failover ke model buta, dan render bisa menyimpan screenshot.
"""

import json
import os
import shutil
import tempfile

import pytest

from core.frontend_context import (
    detect_frontend_stack, figma_turn_block, parse_figma_links, token_guidance,
)
from core.task_category import classify_category


@pytest.fixture
def ws():
    root = tempfile.mkdtemp(prefix="ajbot-figma-", dir="/var/tmp")
    yield root
    shutil.rmtree(root, ignore_errors=True)


def pkg(ws, deps=None, dev=None, sub=""):
    folder = os.path.join(ws, sub) if sub else ws
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "package.json"), "w") as f:
        json.dump({"dependencies": deps or {}, "devDependencies": dev or {}}, f)


def touch(ws, rel, text=""):
    path = os.path.join(ws, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


# ------------------------------------------------------------------- link

def test_parse_link_design_dengan_node_id():
    (link,) = parse_figma_links(
        "buat halaman ini https://www.figma.com/design/AbC123xyz/Toko-Kue?node-id=12-345&t=k1, ya")
    assert (link.file_key, link.node_id, link.kind) == ("AbC123xyz", "12:345", "design")


def test_parse_link_varian():
    text = ("https://figma.com/file/FILE1/x?node-id=1%3A2 "
            "https://www.figma.com/design/MAIN/branch/BRANCH9/x?node-id=3-4 "
            "https://www.figma.com/proto/PROTO/x "
            "https://www.figma.com/file/FILE1/x?node-id=1-2")
    links = parse_figma_links(text)
    assert [(l.file_key, l.node_id) for l in links] == [
        ("FILE1", "1:2"), ("BRANCH9", "3:4"), ("PROTO", "")], "branch & duplikat"


def test_tanpa_link():
    assert parse_figma_links("buat landing page biru") == []
    assert parse_figma_links("") == []


def test_link_figma_masuk_kategori_design():
    url = "https://www.figma.com/design/AbC/x?node-id=1-2"
    assert classify_category(f"perbaiki halaman login sesuai {url}") == "design"
    assert classify_category(f"implement {url}") == "design"


# ------------------------------------------------------------------ stack

def test_react_tailwind_v3(ws):
    pkg(ws, {"react": "^18.3.1"}, {"tailwindcss": "^3.4.0", "typescript": "^5"})
    touch(ws, "tailwind.config.ts")
    s = detect_frontend_stack(ws)
    assert (s.framework, s.ui, s.typescript) == ("react", ["tailwind"], True)
    assert s.token_files == ["tailwind.config.ts"]
    assert "theme.extend" in token_guidance(s)[0]


def test_tailwind_v4_pakai_theme(ws):
    pkg(ws, {"react": "19.0.0"}, {"tailwindcss": "4.1.0"})
    assert "@theme" in token_guidance(detect_frontend_stack(ws))[0]


@pytest.mark.parametrize("deps, framework, ui, kata", [
    ({"vue": "^3.5", "bootstrap": "^5.3"}, "vue", ["bootstrap"], "$primary"),
    ({"vue": "^3.5", "vuetify": "^3.7"}, "vue", ["vuetify"], "createVuetify"),
    ({"react": "^18", "@mui/material": "^6"}, "react", ["mui"], "createTheme"),
    ({"react": "^18", "react-bootstrap": "^2"}, "react", ["bootstrap"], "$primary"),
    ({"vue": "^3", "@materializecss/materialize": "^2"}, "vue", ["materialize"], "$primary-color"),
    ({"next": "15.0.0", "react": "19"}, "next", [], ":root"),
])
def test_kombinasi_stack(ws, deps, framework, ui, kata):
    pkg(ws, deps)
    s = detect_frontend_stack(ws)
    assert (s.framework, s.ui) == (framework, ui)
    assert kata in " ".join(token_guidance(s))


def test_package_json_di_subfolder(ws):
    pkg(ws, {"vue": "^3"}, sub="frontend")
    touch(ws, "frontend/src/plugins/vuetify.ts")
    s = detect_frontend_stack(ws)
    assert s.package_json == os.path.join("frontend", "package.json") and s.framework == "vue"
    assert s.token_files == [os.path.join("frontend", "src/plugins/vuetify.ts")]


def test_tanpa_package_json(ws):
    assert not detect_frontend_stack(ws).found


# -------------------------------------------------------------- blok giliran

def test_blok_tanpa_mcp_melarang_menebak(ws):
    block = figma_turn_block("https://www.figma.com/design/K/x?node-id=1-2", ws, ["read_file"])
    assert 'fileKey="K"' in block and 'nodeId="1:2"' in block
    assert "BELUM AKTIF" in block and "/init figma" in block


def test_blok_dengan_mcp_dan_stack(ws):
    pkg(ws, {"react": "^18"}, {"tailwindcss": "^3"})
    block = figma_turn_block("lihat https://www.figma.com/design/K/x", ws,
                             ["read_file", "mcp__figma__get_figma_data", "mcp__figma__download_figma_images"])
    assert "mcp__figma__get_figma_data" in block and "BELUM AKTIF" not in block
    assert "react ^18" in block and "tailwind ^3" in block
    assert "seluruh file" in block


def test_tanpa_link_tidak_ada_blok(ws):
    assert figma_turn_block("buat tombol", ws, ["mcp__figma__get_figma_data"]) == ""


def test_skill_figma_terpicu():
    from core.skills import load_skills, select_skills
    skills = load_skills("/var/tmp")
    picked = select_skills(skills, "implementasikan desain ini https://www.figma.com/design/K/x", set())
    assert "figma-to-ui" in [s.name for s in picked]


# ---------------------------------------------------------- gambar native

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


@pytest.fixture
def image_tools_state():
    from tools import image_tools
    saved = dict(image_tools._settings)
    image_tools.take_pending()
    yield image_tools
    image_tools._settings.clear()
    image_tools._settings.update(saved)
    image_tools.take_pending()


def test_view_image_native_dilampirkan_ke_percakapan(ws, image_tools_state):
    from core.agent import CodingAgent
    image_tools = image_tools_state
    with open(os.path.join(ws, "frame.png"), "wb") as f:
        f.write(PNG)
    image_tools.configure(native=lambda: True)
    out = image_tools.ViewImageTool().execute(ws, relative_path="frame.png", question="cocok?")
    assert "dilampirkan langsung" in out

    api, history = [], []
    CodingAgent._attach_pending_images(api, history)
    assert api[0]["role"] == "user"
    assert api[0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "base64" not in json.dumps(history), "riwayat tersimpan tanpa base64"
    assert "frame.png" in history[0]["content"]
    CodingAgent._attach_pending_images(api, history)
    assert len(api) == 1, "antrean kosong setelah diambil"


def test_view_image_model_buta_tetap_dideskripsikan(ws, image_tools_state, monkeypatch):
    image_tools = image_tools_state
    with open(os.path.join(ws, "frame.png"), "wb") as f:
        f.write(PNG)
    image_tools.configure(native=lambda: False)
    monkeypatch.setattr(image_tools.vision, "describe_b64_images",
                        lambda imgs, question, model, base_url: "deskripsi dari model lokal")
    out = image_tools.ViewImageTool().execute(ws, relative_path="frame.png")
    assert "deskripsi dari model lokal" in out
    assert image_tools.take_pending() == []


def _router_with(*cands):
    from core.model_router import QuotaLedger, RouterProvider
    return RouterProvider(list(cands), ledger=QuotaLedger(os.path.join(tempfile.mkdtemp(), "q.json")))


def _cand(name, **kw):
    from core.model_router import Candidate
    return Candidate(name=name, label=name, model=name, build=lambda: None, **kw)


IMG_MSGS = [
    {"role": "user", "content": "buat halaman"},
    {"role": "tool", "tool_call_id": "1", "content": "dilampirkan"},
    {"role": "user", "content": [{"type": "text", "text": "[Gambar dari view_image: a.png]"},
                                 {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}]},
]


def test_router_membuang_gambar_untuk_model_buta(monkeypatch):
    buta, lihat = _cand("nim", vision=False), _cand("gemini", vision=True)
    r = _router_with(buta, lihat)
    stripped = r._messages_for(buta, IMG_MSGS)
    assert isinstance(stripped[2]["content"], str) and "a.png" in stripped[2]["content"]
    assert "base64" not in json.dumps(stripped)
    assert r._messages_for(lihat, IMG_MSGS) is IMG_MSGS
    assert IMG_MSGS[2]["content"][1]["type"] == "image_url", "riwayat asli tidak diubah"


def test_router_lokal_bertanya_ke_ollama(monkeypatch):
    import core.vision
    lokal = _cand("ollama", local=True)
    r = _router_with(lokal)
    monkeypatch.setattr(core.vision, "supports_vision", lambda model, *a: True)
    assert r._messages_for(lokal, IMG_MSGS) is IMG_MSGS, "gemma4 lokal tetap menerima gambar"
    monkeypatch.setattr(core.vision, "supports_vision", lambda model, *a: False)
    assert isinstance(r._messages_for(lokal, IMG_MSGS)[2]["content"], str)


def test_tanpa_gambar_tidak_bertanya_ke_ollama(monkeypatch):
    import core.vision
    lokal = _cand("ollama", local=True)
    monkeypatch.setattr(core.vision, "supports_vision",
                        lambda *a: pytest.fail("tidak boleh dipanggil"))
    msgs = [{"role": "user", "content": "teks saja"}]
    assert _router_with(lokal)._messages_for(lokal, msgs) is msgs


def test_failover_ke_model_buta_menerima_versi_teks():
    seen = {}

    class Rec:
        def __init__(self, name, fail=False):
            self.name, self.fail = name, fail

        def chat_stream(self, messages, **_):
            seen[self.name] = messages
            if self.fail:
                raise RuntimeError("500 upstream")
            yield {"type": "content", "delta": "ok"}

    from core.model_router import Candidate
    lihat = Candidate(name="gemini", label="g", model="g", build=lambda: Rec("gemini", True), vision=True)
    buta = Candidate(name="nim", label="n", model="n", build=lambda: Rec("nim"), vision=False)
    list(_router_with(lihat, buta).chat_stream(messages=IMG_MSGS, model=""))
    assert isinstance(seen["gemini"][2]["content"], list)
    assert isinstance(seen["nim"][2]["content"], str)


# ------------------------------------------------------------- screenshot

def test_render_menyimpan_screenshot(ws):
    from tools.render_check import availability, render_report
    if availability():
        pytest.skip(f"render tidak tersedia: {availability()}")
    touch(ws, "index.html", "<!doctype html><meta name=viewport content='width=device-width'>"
                            "<h1 style='color:#1E88E5'>Halo</h1>")
    rep = render_report(ws, ["index.html"], explicit=True, screenshot=True)
    assert "📷 screenshot: .ajbot/render/index.html-375.png" in rep.text
    for w in (375, 1280):
        with open(os.path.join(ws, ".ajbot", "render", f"index.html-{w}.png"), "rb") as f:
            assert f.read(4) == b"\x89PNG"


def test_code_check_punya_parameter_screenshot():
    from tools.debug_tools import CodeCheckTool
    assert "screenshot" in CodeCheckTool().parameters["properties"]
