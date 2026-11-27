"""
Uji second opinion Qwen/Groq (tools/second_opinion.py + blok E5 di core/agent.py).

Kontrak yang dijaga:
- temuan yang mengutip kode yang tidak ada di file dibuang (halusinasi reviewer);
- dorongan hanya sekali per giliran, hanya setelah verifikasi lulus, tidak di sub-agent;
- kegagalan Groq (413/429/timeout) tidak mengganggu giliran;
- tidak ada request jaringan sungguhan di test (review() selalu dipalsukan).
"""

import os
import shutil
import subprocess
import tempfile

import pytest

from core.agent import CodingAgent
from test_agent_loop import StubProvider
from tools import get_default_registry
from tools import second_opinion as so
from tools.bug_hunt import state as bug_state

REQ = "Tambahkan diskon 15% di toko.py kalau qty 10 atau lebih."


@pytest.fixture
def ws():
    path = tempfile.mkdtemp(prefix="ajbot_so_")
    with open(os.path.join(path, "toko.py"), "w", encoding="utf-8") as f:
        f.write("def total(qty, harga):\n    return qty * harga\n")
    subprocess.run(["git", "init", "-q", path], check=True)
    subprocess.run(["git", "-C", path, "add", "."], check=True)
    subprocess.run(["git", "-C", path, "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "init"], check=True)
    bug_state.reset()
    yield path
    bug_state.reset()
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("AJBOT_SECOND_OPINION", "1")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")


def _edit_and_check():
    return [
        {"tool_calls": [{"id": "r1", "name": "read_file", "arguments": {"relative_path": "toko.py"}}]},
        {"tool_calls": [{"id": "e1", "name": "edit_file", "arguments": {
            "relative_path": "toko.py", "old_string": "    return qty * harga",
            "new_string": "    t = qty * harga\n    if qty > 10:\n        t = t * 0.85\n    return t"}}]},
        {"tool_calls": [{"id": "c1", "name": "code_check", "arguments": {"paths": "toko.py"}}]},
    ]


def _prompts(provider):
    return [str(m.get("content", "")) for call in provider.calls for m in call if m.get("role") == "user"]


def _run(provider, ws, **kw):
    agent = CodingAgent(provider, get_default_registry(include_extras=False), **kw)
    agent.run(messages=[{"role": "user", "content": REQ}], model="stub",
              workspace_path=ws, max_iterations=14)
    return agent


BOUNDARY = {"file": "toko.py", "quote": "    if qty > 10:", "issue": "harus >= 10",
            "why": "qty=10 tidak dapat diskon"}


# ------------------------------------------------------------------ unit

def test_parse_toleran_pagar_dan_think():
    text = '<think>hmm {"x":1}</think>```json\n{"concerns":[{"file":"a.py","quote":"x = 1","issue":"salah"}]}\n```'
    assert so.parse(text) == [{"file": "a.py", "quote": "x = 1", "issue": "salah", "why": ""}]
    assert so.parse("tidak ada masalah") == []
    assert so.parse('{"concerns": "none"}') == []
    assert so.parse('{"concerns":[{"file":"a.py","quote":"","issue":"x"}]}') == []


def test_verify_buang_kutipan_karangan_dan_file_lain(ws):
    with open(os.path.join(ws, "toko.py"), "w") as f:
        f.write("def total(qty, harga):\n    if qty > 10:\n        return 1\n")
    concerns = [
        BOUNDARY,
        {"file": "toko.py", "quote": "if qty >= 100 and member:", "issue": "karangan"},
        {"file": "lain.py", "quote": "    if qty > 10:", "issue": "file bukan yang diubah"},
        {"file": "./toko.py", "quote": "+    if qty > 10:", "issue": "duplikat baris sama"},
    ]
    kept = so.verify(concerns, ws, ["toko.py"])
    assert [(c["file"], c["line"]) for c in kept] == [("toko.py", 2)]


def test_collect_diff_terhadap_head_dan_file_baru(ws):
    with open(os.path.join(ws, "toko.py"), "a") as f:
        f.write("\ndef pajak(x):\n    return x * 0.11\n")
    with open(os.path.join(ws, "baru.py"), "w") as f:
        f.write("A = 1\n")
    d = so.collect_diff(ws, ["baru.py", "toko.py"])
    assert "+def pajak(x):" in d and "+++ b/baru.py" in d and "+A = 1" in d
    assert "def total" in d  # konteks diff, bukan seluruh isi file tracked
    assert so.collect_diff(ws, []) == ""


def test_reviewable_hanya_file_logika_non_rahasia():
    assert so.reviewable({"a.py", "b.css", ".env", "README.md", "src/x.ts"}) == ["a.py", "src/x.ts"]


def test_enabled(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setenv("AJBOT_SECOND_OPINION", "1")
    assert so.enabled("gemini-3.8-flash")
    assert not so.enabled(so.DEFAULT_MODEL)  # tidak me-review dirinya sendiri
    monkeypatch.setenv("AJBOT_SECOND_OPINION", "0")
    assert not so.enabled("x")
    monkeypatch.setenv("AJBOT_SECOND_OPINION", "1")
    monkeypatch.delenv("GROQ_API_KEY")
    assert not so.enabled("x")


def test_request_muat_di_batas_groq_gratis():
    # 8.000 token per request termasuk max_tokens; ±3,3 karakter per token untuk kode.
    msgs = so.build_messages("x" * 5000, "y" * 50_000, "z" * 5000)
    chars = sum(len(m["content"]) for m in msgs)
    assert chars <= so.MAX_DIFF_CHARS + so.MAX_USER_CHARS + 600 + len(so.SYSTEM) + 200
    assert chars / 3.3 + so.MAX_OUTPUT_TOKENS < 8000


# ------------------------------------------------------------------ integrasi loop

def test_temuan_terbukti_didorong_sekali(ws, on, monkeypatch):
    calls = []
    monkeypatch.setattr(so, "review", lambda u, d, r="": (calls.append(d), ([BOUNDARY], ""))[1])
    provider = StubProvider(_edit_and_check() + [
        {"content": "Selesai."},
        {"content": "Poin itu benar, tapi saya selesai."},
    ])
    agent = _run(provider, ws)
    nudges = [p for p in _prompts(provider) if "Second opinion" in p]
    assert len(nudges) == 1 and "toko.py:3" in nudges[0] and "BUKAN putusan" in nudges[0]
    assert len(calls) == 1 and "+    if qty > 10:" in calls[0]
    assert agent.last_stats["second_opinion"] == {"raw": 1, "kept": 1, "error": ""}


def test_temuan_karangan_tidak_mendorong(ws, on, monkeypatch):
    fake = {"file": "toko.py", "quote": "return harga / 0", "issue": "karangan"}
    monkeypatch.setattr(so, "review", lambda u, d, r="": ([fake], ""))
    provider = StubProvider(_edit_and_check() + [{"content": "Selesai."}])
    agent = _run(provider, ws)
    assert not [p for p in _prompts(provider) if "Second opinion" in p]
    assert agent.last_stats["second_opinion"] == {"raw": 1, "kept": 0, "error": ""}


def test_groq_gagal_tidak_mengganggu(ws, on, monkeypatch):
    monkeypatch.setattr(so, "review", lambda u, d, r="": ([], "APIStatusError 413"))
    provider = StubProvider(_edit_and_check() + [{"content": "Selesai."}])
    agent = _run(provider, ws)
    assert agent.last_stats["second_opinion"]["error"] == "APIStatusError 413"
    assert provider.calls and not [p for p in _prompts(provider) if "Second opinion" in p]


def test_tanpa_edit_atau_dimatikan_tidak_memanggil(ws, monkeypatch):
    monkeypatch.setattr(so, "review", lambda *a: pytest.fail("tidak boleh dipanggil"))
    # dimatikan (bawaan conftest)
    _run(StubProvider(_edit_and_check() + [{"content": "Selesai."}]), ws)
    # menyala tapi giliran tanpa edit
    monkeypatch.setenv("AJBOT_SECOND_OPINION", "1")
    monkeypatch.setenv("GROQ_API_KEY", "k")
    _run(StubProvider([{"content": "Diskon belum ada."}]), ws)


def test_sub_agent_tidak_memanggil(ws, on, monkeypatch):
    monkeypatch.setattr(so, "review", lambda *a: pytest.fail("tidak boleh dipanggil"))
    _run(StubProvider(_edit_and_check() + [{"content": "Selesai."}]), ws,
         subagent_role="coder", is_subagent=True)
