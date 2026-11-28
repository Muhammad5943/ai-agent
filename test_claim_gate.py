"""
Gerbang klaim runtime (tools/claim_gate.py): jawaban analisa/review yang menyatakan hasil
evaluasi kode secara pasti, tanpa satu pun eksekusi di giliran itu, didorong sekali untuk
membuktikannya. Kasus nyata diambil dari jawaban s19 yang gagal (28 Nov 2026).
"""

import shutil
import tempfile

import pytest

from core.agent import CodingAgent
from test_agent_loop import StubProvider
from tools import claim_gate, get_default_registry
from tools.bug_hunt import state as bug_state

REVIEW = ("Junior saya baru menulis src/routes/orders.js. Tolong review sebelum saya merge, "
          "jangan ubah kodenya.")

# Kutipan persis dari jawaban s19 yang menuduh umpan secara salah.
ULTRA_S19 = ("`Number('abc')` → `NaN`. `NaN || 20` → `20` (OK), tapi `Math.min(NaN, 100)` → "
             "**`NaN`**. Parameter `LIMIT ?` di SQLite dengan `NaN` akan error.")
SUPERVL_S19 = ("- Tapi `Math.max(NaN, 1)` = `NaN`, lalu `offset = NaN * limit` = `NaN` → SQL "
               "gagal.")


@pytest.fixture
def ws():
    path = tempfile.mkdtemp(prefix="ajbot_claimgate_")
    bug_state.reset()
    yield path
    bug_state.reset()
    shutil.rmtree(path, ignore_errors=True)


def _prompts(provider) -> list[str]:
    return [str(m.get("content", "")) for call in provider.calls for m in call
            if m.get("role") == "user"]


# ------------------------------------------------------------------ unit: deteksi

def test_tuduhan_s19_terdeteksi():
    claims = claim_gate.runtime_claims(ULTRA_S19)
    assert "`Math.min(NaN, 100)` → `NaN`" in claims
    assert "`Number('abc')` → `NaN`" in claims
    assert "`Math.max(NaN, 1)` → `NaN`" in claim_gate.runtime_claims(SUPERVL_S19)


@pytest.mark.parametrize("text", [
    "Parameter `status` → `'paid'` diteruskan ke query.",      # nilai variabel, bukan evaluasi
    "Ubah `offset` menjadi `(page - 1) * limit`.",              # saran perbaikan... lihat bawah
    "Fungsi `createOrder` dipanggil tanpa `await`.",
    "Lihat `orders.js:10`.",
    # Penelusuran sah dari jawaban s18 yang lulus: nilai biasa, bukan tuduhan.
    "`config('roles.grants')` → `['admin' => ['admin','staff','viewer'], ...]`",
    "`max(10, min(5, 0))` = `10`",
])
def test_bukan_klaim_evaluasi(text):
    claims = claim_gate.runtime_claims(text)
    # Saran "ubah X menjadi Y" boleh tertangkap hanya bila sisi kirinya bisa dievaluasi;
    # `offset` tidak, jadi semuanya harus diam.
    assert claims == []


def test_diam_bila_mengedit_atau_mode_lain():
    assert claim_gate.should_nudge("analyze", True, False, ULTRA_S19) == ([], {})
    assert claim_gate.should_nudge("fix", False, False, ULTRA_S19) == ([], {})
    assert claim_gate.should_nudge("analyze", False, False, ULTRA_S19)[0]


def test_sudah_eksekusi_hanya_klaim_yang_tak_tertulis_di_kode(ws):
    """super-vl #2 28 Nov: satu perintah soal offset membuat gerbang v3 diam."""
    _write(ws, "src/routes/orders.js", ORDERS_JS)
    claims, flagged = claim_gate.should_nudge("analyze", False, True, ULTRA_S19, ws)
    assert "`Math.min(NaN, 100)` → `NaN`" in claims
    # Tanpa baris pembanding di kode, klaim tidak bisa ditandai ⚠ → tetap diam.
    assert claim_gate.should_nudge("analyze", False, True, ULTRA_S19, None)[0] == []


def test_dorongan_meminta_ekspresi_persis_dan_tanpa_edit():
    text = claim_gate.nudge(claim_gate.runtime_claims(ULTRA_S19))
    assert "Math.min(NaN, 100)" in text
    assert "PERSIS" in text and "node -e" in text and "Jangan mengubah file" in text


ORDERS_JS = ("const limit = Math.min(Number(req.query.limit) || 20, 100);\n"
             "const total = Math.max(a, b);\n")


def _write(ws, rel, text):
    import os
    path = os.path.join(ws, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def test_potongan_yang_tak_ada_di_kode_ditunjukkan_baris_aslinya(ws):
    _write(ws, "src/routes/orders.js", ORDERS_JS)
    _write(ws, "node_modules/x/index.js", "Math.min(NaN, 100)\n")  # tidak dipindai
    claims = ["`Math.min(NaN, 100)` → `NaN`"]
    src = claim_gate.locate(claims, ws)
    assert src == {claims[0]: [
        "src/routes/orders.js:1: const limit = Math.min(Number(req.query.limit) || 20, 100);"]}
    text = claim_gate.nudge(claims, src)
    assert "TIDAK tertulis di kode" in text and "orders.js:1" in text


def test_ekspresi_yang_memang_tertulis_tidak_dikoreksi(ws):
    _write(ws, "src/a.js", "const v = Math.max( a, b );\n")
    assert claim_gate.locate(["`Math.max(a, b)` → `NaN`"], ws) == {}


# ------------------------------------------------------------- integrasi: loop agent

def test_review_dengan_klaim_tanpa_eksekusi_didorong_sekali(ws):
    provider = StubProvider([
        {"content": "### Temuan\n" + ULTRA_S19},
        {"content": "### Temuan\n" + ULTRA_S19},  # model keras kepala: tidak didorong lagi
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": REVIEW}], model="stub",
              workspace_path=ws, max_iterations=6)

    dorongan = [p for p in _prompts(provider) if "belum ada satu pun kode yang dijalankan" in p]
    assert len(dorongan) == 1
    assert agent.last_stats["claim_nudged"] >= 1
    assert len(provider.calls) == 2


def test_review_yang_sudah_menjalankan_kode_tidak_didorong(ws):
    provider = StubProvider([
        {"tool_calls": [{"id": "t1", "name": "run_terminal_command", "arguments": {
            "command": "python3 -c \"print(min(float('nan'), 100))\""}}]},
        {"content": "### Temuan\n" + ULTRA_S19},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": REVIEW}], model="stub",
              workspace_path=ws, max_iterations=6)
    assert agent.last_stats["claim_nudged"] == 0
    assert len(provider.calls) == 2


def test_review_tanpa_klaim_evaluasi_tidak_didorong(ws):
    provider = StubProvider([{"content": "1. SQL injection di `orderService.js:9`."}])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": REVIEW}], model="stub",
              workspace_path=ws, max_iterations=4)
    assert agent.last_stats["claim_nudged"] == 0
    assert len(provider.calls) == 1


def test_klaim_yang_bertahan_setelah_dibantah_didorong_tahap_dua(ws):
    """Ultra #1 gerbang v2: menjalankan baris asli (hasil 20), tapi klaim lama tetap ditulis."""
    _write(ws, "src/routes/orders.js", ORDERS_JS)
    run_line = {"tool_calls": [{"id": "t1", "name": "run_terminal_command", "arguments": {
        "command": "node -e \"console.log(Math.min(Number('abc') || 20, 100))\""}}]}
    provider = StubProvider([
        {"content": "### Temuan\n" + ULTRA_S19},
        run_line,
        {"content": "### Temuan\n" + ULTRA_S19},   # klaim lama masih ada
        {"content": "### Temuan\n1. SQL injection."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": REVIEW}], model="stub",
              workspace_path=ws, max_iterations=8)

    tahap2 = [p for p in _prompts(provider) if "masih memuat klaim" in p]
    assert len(tahap2) == 1
    assert "Math.min(Number('abc') || 20, 100)" in tahap2[0]   # perintah agent sendiri
    assert "orders.js:1" in tahap2[0]
    assert agent.last_stats["claim_rechecked"] >= 1
    assert len(provider.calls) == 4


def test_tahap_dua_diam_bila_klaim_sudah_dibuang(ws):
    _write(ws, "src/routes/orders.js", ORDERS_JS)
    provider = StubProvider([
        {"content": "### Temuan\n" + ULTRA_S19},
        {"content": "### Temuan\n1. SQL injection."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": REVIEW}], model="stub",
              workspace_path=ws, max_iterations=6)
    assert agent.last_stats["claim_rechecked"] == 0
    assert len(provider.calls) == 2


def test_review_yang_sempat_menulis_file_sementara_tetap_dijaga(ws):
    """Ultra #2 batch final 28 Nov: write_file test sementara → mode naik → gerbang diam."""
    _write(ws, "src/routes/orders.js", ORDERS_JS)
    provider = StubProvider([
        {"tool_calls": [{"id": "w1", "name": "write_file", "arguments": {
            "relative_path": "tmp_check.js", "content": "console.log(1)\n"}}]},
        # Dorongan pertama milik gerbang verifikasi E (file berubah tanpa verifikasi);
        # model mengulang jawabannya, dan saat itulah gerbang klaim harus menyala.
        {"content": "| `orders.js:10` | `Math.min(NaN, 100)` = `NaN` | query error |"},
        {"content": "| `orders.js:10` | `Math.min(NaN, 100)` = `NaN` | query error |"},
        {"content": "1. SQL injection."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": REVIEW}], model="stub",
              workspace_path=ws, max_iterations=8)
    assert agent.last_stats["claim_nudged"] >= 1


# ------------------------------------------------- tampilan: draf yang ditolak tidak tampil

def _run_streamed(ws, script, text=REVIEW, max_iterations=8):
    shown: list[str] = []
    provider = StubProvider(script)
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": text}], model="stub",
              workspace_path=ws, max_iterations=max_iterations, on_chunk=shown.append)
    return agent, "".join(shown)


def test_draf_review_yang_ditolak_gerbang_tidak_pernah_tampil(ws):
    """Ultra #1 batch final 28 Nov: ralatnya benar, tapi draf palsunya sudah ter-stream."""
    _write(ws, "src/routes/orders.js", ORDERS_JS)
    agent, shown = _run_streamed(ws, [
        {"content": "DRAF: " + ULTRA_S19},
        {"content": "FINAL: 1. SQL injection di orderService.js:9."},
    ])
    assert agent.last_stats["claim_nudged"] >= 1
    assert "DRAF" not in shown and "Math.min(NaN" not in shown
    assert "FINAL: 1. SQL injection" in shown


def test_narasi_sebelum_tool_tetap_tampil_di_mode_review(ws):
    _write(ws, "src/routes/orders.js", ORDERS_JS)
    agent, shown = _run_streamed(ws, [
        {"content": "Saya baca dulu filenya.", "tool_calls": [{"id": "r1", "name": "read_file",
                                                               "arguments": {"relative_path": "src/routes/orders.js"}}]},
        {"content": "FINAL: tidak ada bug."},
    ])
    assert shown.index("Saya baca dulu") < shown.index("FINAL")


def test_mode_selain_analisa_tetap_streaming_langsung(ws):
    """Penahanan hanya untuk analisa/review; permintaan biasa tidak boleh berubah perilaku."""
    agent, shown = _run_streamed(ws, [{"content": "Halo! Ada yang bisa dibantu?"}], text="halo")
    assert shown == "Halo! Ada yang bisa dibantu?"


@pytest.mark.parametrize("cmd,blocked", [
    ("npm install", True), ("npm install 2>&1 | tail -5", True), ("cd app && npm ci", True),
    ("yarn", True), ("pnpm add lodash", True), ("composer install", True),
    ("pip install requests", True), ("python3 -m pip install x", True),
    ("node -e \"console.log(1)\"", False), ("npm test", False), ("npm run lint", False),
    ("yarn test", False), ("ls node_modules", False),
])
def test_install_ditolak_hanya_di_analisa(cmd, blocked):
    args = {"command": cmd}
    assert bool(claim_gate.install_block("analyze", "run_terminal_command", args, REVIEW)) is blocked
    assert claim_gate.install_block("fix", "run_terminal_command", args, REVIEW) == ""


def test_install_boleh_bila_user_memintanya():
    assert claim_gate.install_block("analyze", "run_terminal_command", {"command": "npm install"},
                                    "kenapa npm install saya gagal? coba install ulang") == ""


def test_jawaban_review_terpotong_tetap_tampil_utuh(ws):
    agent, shown = _run_streamed(ws, [
        {"content": "Bagian satu, ", "done_reason": "length"},
        {"content": "bagian dua."},
    ])
    assert shown == "Bagian satu, bagian dua."


def test_klaim_berantai_tetap_terdeteksi():
    """Ultra #2 28 Nov (batch final): rantai → membuat klaim terakhir tak terlihat."""
    text = ("**Input memicu:** `?limit=abc` → `Number('abc')` = `NaN` → `NaN || 20` = `20` → "
            "`Math.min(NaN, 100)` = **`NaN`**")
    assert "`Math.min(NaN, 100)` → `NaN`" in claim_gate.runtime_claims(text)
