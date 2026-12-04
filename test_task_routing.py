"""
Revisi #4 Phase 1 (xplan/revision-aj-bot-4-task-aware-router.md): kategori tugas,
urutan model per kategori, dan kelas kegagalan BAD_REQUEST. Tanpa jaringan.

Yang paling dijaga di sini adalah kemampuan NON-koding (RAB, desain, media): routing
yang hanya kenal kategori koding akan diam-diam melempar permintaan RAB ke model
khusus kode, dan tidak ada test lama yang akan menangkapnya.
"""

import os
import tempfile

os.environ.setdefault("AJBOT_QUOTA_FILE", "/tmp/ajbot-test-quota.json")

import pytest  # noqa: E402

from core.model_router import (  # noqa: E402
    AUTH, BAD_REQUEST, EXHAUSTED, RATE_LIMIT, TRANSIENT,
    Candidate, QuotaLedger, RouterProvider, classify, is_code_only,
)
from core.task_category import (  # noqa: E402
    CATEGORIES, classify_category, messages_have_images,
)


# ------------------------------------------------------------- klasifikasi

@pytest.mark.parametrize("teks, harap", [
    ("hitung RAB rumah 2 lantai", "rab"),
    ("buatkan script excel untuk RAB gudang", "rab"),
    ("susun analisa harga satuan pekerjaan beton", "rab"),
    ("tolong review rab_gudang.xlsx sebelum dikirim", "rab"),
    ("cek koefisien AHSP plesteran", "rab"),
    ("tambahkan kolom harga satuan di tabel produk laravel", "general"),  # bukan rab
    ("jadwal rapat hari rabu", "general"),
    ("buatkan desain landing page untuk toko kue", "design"),
    ("tombol checkout terpotong di layar HP, perbaiki CSS-nya", "design"),
    ("buat logo sederhana untuk usaha laundry", "design"),
    ("potong video ini jadi 30 detik", "media"),
    ("gabungkan dua file mp3", "media"),
    ("python calc.py error: NameError: name 'hieght' is not defined", "debugging"),
    ("refactor fungsi parse_order jadi lebih kecil", "refactoring"),
    ("tambahkan unit test untuk loan.py", "testing"),
    ("desain database untuk sistem kasir", "architecture"),
    ("tulis README untuk proyek ini", "documentation"),
    ("tambahkan endpoint /api/users di server.py", "coding"),
    ("halo, apa kabar?", "general"),
    ("", "general"),
])
def test_klasifikasi_kategori(teks, harap):
    assert classify_category(teks) == harap


def test_semua_kategori_terdaftar():
    for teks in ("hitung RAB", "desain landing page", "potong video", "ada bug"):
        assert classify_category(teks) in CATEGORIES


def test_gambar_tidak_memaksa_kategori_design():
    """Screenshot error tetap debugging; kebutuhan vision diteruskan terpisah."""
    assert classify_category("ini screenshot error-nya, tolong perbaiki",
                             has_images=True) == "debugging"


def test_deteksi_gambar_di_pesan_user_terakhir():
    teks = {"role": "user", "content": "halo"}
    gambar = {"role": "user", "content": [
        {"type": "text", "text": "lihat ini"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]}
    asisten = {"role": "assistant", "content": "ok"}
    assert messages_have_images([teks, asisten, gambar])
    assert not messages_have_images([gambar, asisten, teks]), "gambar lama tidak dihitung"
    assert not messages_have_images([])


# ---------------------------------------------------------------- urutan

def _cand(name, *, reasoning=3, vision=False, code_only=False, local=False):
    return Candidate(name=name, label=name, model=name, build=lambda: None,
                     reasoning=reasoning, vision=vision, code_only=code_only, local=local)


def _router():
    rantai = [
        _cand("glm", reasoning=3),
        _cand("north_code", reasoning=2, code_only=True),
        _cand("lightning", reasoning=2),
        _cand("vl", reasoning=2, vision=True),
        _cand("ultra", reasoning=3),
        _cand("ollama", reasoning=0, code_only=True, local=True),
    ]
    tmp = tempfile.mkdtemp()
    return RouterProvider(rantai, ledger=QuotaLedger(os.path.join(tmp, "q.json")))


def _names(router):
    return [c.name for c in router._order()]


def test_tanpa_kategori_urutan_bawaan_tidak_berubah():
    r = _router()
    asli = [c.name for c in r.candidates]
    for kategori in (None, "general", "coding", "debugging", "refactoring",
                     "code_review", "testing", "architecture", "documentation"):
        r.begin_turn(category=kategori)
        assert _names(r) == asli, kategori


def test_rab_mendahulukan_model_umum_berpenalaran_kuat():
    r = _router()
    r.begin_turn(category="rab")
    urutan = _names(r)
    assert urutan[:2] == ["glm", "ultra"]
    assert urutan.index("north_code") > urutan.index("lightning"), "model kode di belakang"
    assert urutan[-1] == "ollama", "lokal tetap jaring pengaman terakhir"
    assert sorted(urutan) == sorted(c.name for c in r.candidates), "tidak ada yang dibuang"


def test_media_sama_dengan_rab():
    r = _router()
    r.begin_turn(category="media")
    assert _names(r)[:2] == ["glm", "ultra"]


def test_design_dan_gambar_mendahulukan_vision():
    r = _router()
    r.begin_turn(category="design")
    assert _names(r)[0] == "vl"
    r.begin_turn(category="debugging", needs_vision=True)
    assert _names(r)[0] == "vl", "gambar di percakapan butuh model vision apa pun kategorinya"
    assert _names(r)[-1] == "ollama"


def test_begin_turn_tanpa_argumen_kembali_ke_bawaan():
    r = _router()
    r.begin_turn(category="design", needs_vision=True)
    r.begin_turn()
    assert _names(r) == [c.name for c in r.candidates]


def test_sticky_tetap_menang_di_dalam_giliran():
    r = _router()
    r.begin_turn(category="design")
    r._sticky = "glm"
    assert _names(r)[0] == "glm"


def test_sub_agent_mewarisi_kebutuhan_vision():
    r = _router()
    r.begin_turn(category="design", needs_vision=True)
    sub = r.for_role("coder")
    assert sub._order()[0].name == "vl"


# ------------------------------------------------------- registry rantai

def test_kemampuan_tingkat_openrouter_baru(monkeypatch):
    from core.model_router import build_chain
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY",
              "GITHUB_MODELS_TOKEN", "GITHUB_TOKEN", "DEEPSEEK_API_KEY"):
        monkeypatch.setenv(k, "")
    monkeypatch.delenv("AJBOT_CHAIN", raising=False)
    for k in ("AJBOT_OPENROUTER_VL_MODEL", "AJBOT_OPENROUTER_ULTRA_MODEL",
              "AJBOT_OPENROUTER_CODE_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    rantai = {c.name: c for c in build_chain()}
    assert rantai["openrouter_vl"].vision is True
    assert rantai["openrouter_ultra"].vision is False
    assert rantai["openrouter_ultra"].reasoning == 3
    assert rantai["openrouter_code"].code_only is True
    assert rantai["openrouter_ultra"].quota_type == "daily_reset"
    assert rantai["ollama"].quota_type == "local"


def test_nim_ditandai_kredit_tetap(monkeypatch):
    from core.model_router import build_chain
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY",
              "GITHUB_MODELS_TOKEN", "GITHUB_TOKEN", "DEEPSEEK_API_KEY"):
        monkeypatch.setenv(k, "")
    monkeypatch.delenv("AJBOT_CHAIN", raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "x")
    for c in build_chain():
        if not c.local:
            assert c.quota_type == "fixed_credit", c.name


def test_penanda_model_khusus_kode():
    assert is_code_only("cohere/north-mini-code:free")
    assert is_code_only("qwen2.5-coder:14b-instruct")
    assert not is_code_only("nvidia/nemotron-3-ultra-550b-a55b:free")
    assert not is_code_only("z-ai/glm-5.3-flash")


# ------------------------------------------------------------ BAD_REQUEST

class _E(Exception):
    def __init__(self, msg, status):
        super().__init__(msg)
        self.status_code = status


@pytest.mark.parametrize("status, harap", [
    (400, BAD_REQUEST), (413, BAD_REQUEST), (422, BAD_REQUEST),
    (401, AUTH), (404, AUTH), (410, AUTH), (402, EXHAUSTED),
    (500, TRANSIENT), (503, TRANSIENT),
])
def test_klasifikasi_status(status, harap):
    assert classify(_E("boom", status)) == harap


def test_429_tidak_terpengaruh():
    assert classify(_E("Rate limit exceeded: free-models-per-day", 429)) == EXHAUSTED
    assert classify(_E("slow down", 429)) == RATE_LIMIT


def test_context_length_tanpa_status_adalah_bad_request():
    assert classify(Exception("This model's maximum context length is 32768 tokens")) == BAD_REQUEST


def test_request_cacat_tidak_mematikan_seluruh_rantai():
    """
    Request cacat yang sama gagal di semua tingkat. Sebelum revisi #4 tiap tingkat kena
    cooldown 30 detik (TRANSIENT), jadi giliran berikutnya — yang requestnya sudah
    benar — tidak punya satu tingkat pun yang siap.
    """
    class Tolak:
        def chat_stream(self, **_):
            raise _E("Error code: 400 - invalid tool_calls in message 3", 400)
            yield  # pragma: no cover

    tmp = tempfile.mkdtemp()
    rantai = [Candidate(name=n, label=n, model=n, build=lambda: Tolak(), tz="UTC")
              for n in ("a", "b", "c")]
    router = RouterProvider(rantai, ledger=QuotaLedger(os.path.join(tmp, "q.json")))
    out = list(router.chat_stream(messages=[], model=""))
    assert "tidak ada provider" in out[-1]["delta"]
    import time
    now = time.time()
    for c in rantai:
        assert router._blocked_reason(c, now) is None, f"{c.name} ikut dikunci"
        assert router._entry(c)["fails"] == 0
        assert "400" in router._entry(c)["last_error"]
