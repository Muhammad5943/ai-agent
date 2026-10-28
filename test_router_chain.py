"""
Uji penyusunan rantai router tanpa menyentuh jaringan.

Yang diuji di sini hanya hal-hal yang bisa salah TANPA memanggil API: tingkat mana
yang ikut rantai untuk kombinasi key tertentu, urutannya, dan context window yang
dipakai tiap model. Kesehatan model itu sendiri (masih hidup? tool calling-nya benar?
berapa detik?) TIDAK bisa diuji di sini — itu berubah kapan saja di sisi provider, dan
mengunci hasilnya di test hanya akan membuat test gagal karena hal di luar kendali kita.
Catatan pengukurannya ada di komentar core/model_router.py, bertanggal.
"""

import os
import sys

os.environ.setdefault("AJBOT_QUOTA_FILE", "/tmp/ajbot-test-quota.json")

from core.model_router import build_chain          # noqa: E402  (.env termuat di sini)
from core.openai_provider import window_for_model  # noqa: E402

# Key dikosongkan, bukan dihapus: core/config.py memanggil load_dotenv() saat import
# dan selalu menemukan .env di direktori aplikasi, apa pun cwd-nya — jadi menghapus
# variabelnya tidak cukup. String kosong bersifat falsy, dan itu yang dibaca build_chain.
_KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY",
         "NVIDIA_API_KEY",
         "GITHUB_MODELS_TOKEN", "GITHUB_TOKEN", "DEEPSEEK_API_KEY",
         "AJBOT_DEEPSEEK_NIM_MODEL", "AJBOT_CHAIN")
_ASLI = {k: os.getenv(k) for k in _KEYS}


def chain_with(**aktif) -> list[str]:
    for k in _KEYS:
        # AJBOT_CHAIN harus DIHAPUS, bukan dikosongkan: os.getenv mengembalikan ""
        # untuk variabel yang ada tapi kosong, dan urutan rantai kosong akan membuat
        # test lulus karena alasan yang salah (rantai kosong, bukan key yang hilang).
        if k == "AJBOT_CHAIN":
            os.environ.pop(k, None)
        else:
            os.environ[k] = ""
    for k, v in aktif.items():
        os.environ[k] = v
    return [c.name for c in build_chain()]


def restore():
    for k, v in _ASLI.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def test_ollama_selalu_jadi_jaring_terakhir():
    """Satu-satunya tingkat yang tidak bisa kehabisan kuota harus selalu ada, di akhir."""
    assert chain_with() == ["ollama"], "tanpa key apa pun, hanya Ollama yang boleh tersisa"
    for kombinasi in ({"OPENROUTER_API_KEY": "x"}, {"NVIDIA_API_KEY": "x"},
                      {"GEMINI_API_KEY": "x"}, {"OPENROUTER_API_KEY": "x",
                                                "NVIDIA_API_KEY": "x"}):
        rantai = chain_with(**kombinasi)
        assert rantai[-1] == "ollama", f"{kombinasi}: Ollama bukan yang terakhir"
    # AJBOT_CHAIN yang lupa menyebut ollama pun tetap dapat jaring pengaman.
    assert chain_with(OPENROUTER_API_KEY="x", AJBOT_CHAIN="openrouter")[-1] == "ollama"
    print("  ✓ Ollama selalu tingkat terakhir, termasuk saat AJBOT_CHAIN melupakannya")


def test_tingkat_tanpa_key_dilewati():
    """Menaruh satu key baru di .env harus cukup untuk menyalakan tingkatnya."""
    assert chain_with(OPENROUTER_API_KEY="x") == [
        "openrouter_code", "openrouter", "openrouter_fast", "ollama"]
    assert chain_with(NVIDIA_API_KEY="x") == [
        "nvidia_deepseek_v41", "nvidia_gptoss", "nvidia", "nvidia_ultra",
        "nvidia_lightning", "ollama"]
    assert chain_with(GEMINI_API_KEY="x") == ["gemini", "gemini_alt", "gemini_alt2", "gemini_alt3", "ollama"]
    assert chain_with(GOOGLE_API_KEY="x") == ["gemini", "gemini_alt", "gemini_alt2", "gemini_alt3", "ollama"], "alias GOOGLE_API_KEY"
    # GitHub Models dan nvidia_glm sama-sama membalas 410 dan sudah dikeluarkan dari
    # urutan bawaan, tetapi spec-nya harus tetap bisa dipanggil lewat AJBOT_CHAIN —
    # itu jalur pemulihannya kalau salah satu hidup lagi.
    assert chain_with(GITHUB_TOKEN="x") == ["ollama"], "tingkat 410 tidak ikut bawaan"
    assert chain_with(GITHUB_TOKEN="x", AJBOT_CHAIN="github") == ["github", "ollama"]
    assert chain_with(NVIDIA_API_KEY="x", AJBOT_CHAIN="nvidia_glm") == [
        "nvidia_glm", "ollama"]
    print("  ✓ 7 kombinasi key menghasilkan tingkat yang tepat")


def test_tingkat_lokal_tidak_pernah_mendahului_cloud():
    """
    Model lokal adalah yang paling lemah di rantai; tempatnya di akhir, untuk SEMUA
    peran. Revisi sebelumnya melanggar ini dua kali sekaligus: satu spec duplikat
    menaruh Ollama di posisi kedua rantai utama, dan `for_role` mengurutkan peran
    non-penalaran menurut `reasoning` MENAIK sehingga Ollama (reasoning 0) selalu
    menang. Akibatnya model 9B lokal mengerjakan hampir semua giliran coder dan
    researcher, padahal tingkat cloud masih penuh kuota.
    """
    from core.model_router import build_router

    for k in _KEYS:
        os.environ[k] = ""
    os.environ["OPENROUTER_API_KEY"] = "x"
    os.environ["NVIDIA_API_KEY"] = "x"
    os.environ.pop("AJBOT_CHAIN", None)

    router = build_router()
    nama = [c.name for c in router.candidates]
    assert nama.count("ollama") == 1, f"kandidat 'ollama' duplikat: {nama}"
    assert nama[-1] == "ollama", f"Ollama bukan yang terakhir: {nama}"

    for peran in ("planner", "reviewer", "coder", "researcher"):
        urutan = [c.name for c in router.for_role(peran).candidates]
        assert urutan[-1] == "ollama", f"peran {peran} menaruh lokal di {urutan[:3]}"

    # Peran yang menilai atau menulis kode harus dapat penalaran tertinggi yang ada.
    for peran in ("planner", "reviewer", "coder"):
        depan = router.for_role(peran).candidates[0]
        assert depan.reasoning == max(c.reasoning for c in router.candidates), (
            f"peran {peran} dipimpin {depan.name} (reasoning {depan.reasoning})"
        )
    # Researcher memanggil API belasan kali untuk membaca file: yang menentukan
    # kecepatan, bukan penalaran.
    depan = router.for_role("researcher").candidates[0]
    tercepat = min(c.latency_s for c in router.candidates if not c.local and c.latency_s)
    assert depan.latency_s == tercepat, f"researcher dipimpin {depan.name}"
    print("  ✓ lokal selalu di akhir; coder/planner/reviewer dapat model terkuat")


def test_kuota_harian_sebelum_kredit_tetap():
    """
    Urutan bawaan mendahulukan kuota yang TERISI ULANG SETIAP HARI (Gemini, OpenRouter,
    GitHub) di atas tingkat kredit NVIDIA NIM biasa. DeepSeek V4.1 Flash dan gpt-oss-120b
    menjadi pengecualian atas preferensi pengguna.
    """
    rantai = chain_with(GEMINI_API_KEY="x", OPENROUTER_API_KEY="x",
                        NVIDIA_API_KEY="x")
    harian = [i for i, n in enumerate(rantai)
              if n.startswith(("gemini", "openrouter", "github"))]
    kredit = [i for i, n in enumerate(rantai)
              if n.startswith(("nvidia", "deepseek"))
              and n not in ("nvidia_deepseek_v41", "nvidia_gptoss")]
    assert harian and kredit
    assert max(harian) < min(kredit), f"kredit NIM mendahului kuota harian: {rantai}"
    assert rantai.index("nvidia_deepseek_v41") == rantai.index("gemini_alt3") + 1
    assert rantai.index("nvidia_gptoss") == rantai.index("nvidia_deepseek_v41") + 1
    assert rantai.index("openrouter_code") < rantai.index("openrouter_fast"), (
        "model KODE harus di depan model tercepat — selisih 2,4 detik tidak sebanding "
        "dengan selisih kualitas patch"
    )
    # Aturan yang sama, satu tingkat lebih tegas: yang MENYELESAIKAN analisis kode di
    # depan yang lambat. Diukur 13 Oktober 2026: nemotron-3-super menjawab lengkap
    # dalam 20-37 detik, nemotron-3-ultra dan lightning butuh sampai 134 detik.
    assert rantai.index("nvidia") < rantai.index("nvidia_ultra")
    assert rantai.index("nvidia") < rantai.index("nvidia_lightning")
    print(f"  ✓ {len(harian)} tingkat kuota harian mendahului {len(kredit)} tingkat kredit")


def test_deepseek_tanpa_default_yang_mati():
    """
    'deepseek-ai/deepseek-v4-flash-0731' membalas 404 per 26 Agustus 2026. Default yang
    mati bukan netral: tingkatnya tetap ikut rantai, membakar satu request tiap giliran,
    lalu gagal. Jadi jalur NIM sekarang harus diminta eksplisit.
    """
    assert "deepseek" not in chain_with(NVIDIA_API_KEY="x")
    assert "deepseek" in chain_with(
        NVIDIA_API_KEY="x", AJBOT_DEEPSEEK_NIM_MODEL="deepseek-ai/deepseek-coder-6.7b-instruct")
    assert "deepseek" in chain_with(DEEPSEEK_API_KEY="x"), "key DeepSeek resmi harus dipakai"
    print("  ✓ tingkat deepseek hanya muncul bila diminta, bukan lewat default mati")


def test_ajbot_chain_kosong_tidak_memangkas_rantai():
    """
    Satu baris 'AJBOT_CHAIN=' di .env dulu memangkas seluruh rantai menjadi Ollama saja:
    os.getenv mengembalikan "" untuk variabel yang ada tapi kosong, bukan nilai default.
    Ditemukan justru karena test helper di berkas ini melakukannya.
    """
    for k in _KEYS:
        os.environ[k] = ""
    os.environ["OPENROUTER_API_KEY"] = "x"
    os.environ["AJBOT_CHAIN"] = ""
    rantai = [c.name for c in build_chain()]
    assert "openrouter_code" in rantai, f"rantai terpangkas jadi {rantai}"
    os.environ["AJBOT_CHAIN"] = "   ,  ,"      # hanya pemisah, tanpa nama
    assert "openrouter_code" in [c.name for c in build_chain()]
    print("  ✓ AJBOT_CHAIN kosong jatuh ke urutan bawaan, bukan ke rantai kosong")


def test_context_window_model_baru():
    """
    Window menentukan anggaran riwayat agent. Menebak terlalu kecil berarti membuang
    window yang sudah dibayar; terlalu besar berarti prompt melewati batas dan model
    memotong token tertua diam-diam — akar masalah 'halu' di revisi #1.
    """
    assert window_for_model("poolside/laguna-s-2.1:free") == 262_144
    assert window_for_model("poolside/laguna-xs-2.1") == 262_144
    assert window_for_model("cohere/north-mini-code:free") == 256_000
    # Tiap kandidat cloud harus punya window yang dikenali, bukan jatuh ke default.
    rantai = build_chain()
    for cand in rantai:
        if cand.local:
            continue
        assert cand.context_window >= 64_000, (
            f"{cand.name} ({cand.model}) hanya {cand.context_window} token — "
            f"kemungkinan tidak dikenali MODEL_CONTEXT_WINDOWS"
        )
    print(f"  ✓ window laguna/north-mini-code benar; {len(rantai) - 1} kandidat cloud "
          f"semuanya dikenali")


def test_override_env_dihormati():
    """Tiap tingkat baru harus bisa diarahkan ulang tanpa menyentuh kode."""
    for k in _KEYS:
        os.environ[k] = ""
    os.environ["OPENROUTER_API_KEY"] = "x"
    os.environ["AJBOT_OPENROUTER_CODE_MODEL"] = "vendor/model-kode:free"
    os.environ["AJBOT_OPENROUTER_FAST_MODEL"] = "vendor/model-cepat:free"
    try:
        model = {c.name: c.model for c in build_chain()}
        assert model["openrouter_code"] == "vendor/model-kode:free"
        assert model["openrouter_fast"] == "vendor/model-cepat:free"
    finally:
        os.environ.pop("AJBOT_OPENROUTER_CODE_MODEL", None)
        os.environ.pop("AJBOT_OPENROUTER_FAST_MODEL", None)
    print("  ✓ AJBOT_OPENROUTER_CODE_MODEL & _FAST_MODEL dihormati")


TESTS = [
    test_ollama_selalu_jadi_jaring_terakhir,
    test_tingkat_tanpa_key_dilewati,
    test_tingkat_lokal_tidak_pernah_mendahului_cloud,
    test_kuota_harian_sebelum_kredit_tetap,
    test_deepseek_tanpa_default_yang_mati,
    test_ajbot_chain_kosong_tidak_memangkas_rantai,
    test_context_window_model_baru,
    test_override_env_dihormati,
]


def main() -> int:
    print("=== Pengujian rantai router AJ-Bot (tanpa jaringan) ===")
    gagal = 0
    for test in TESTS:
        print(f"\n[{test.__name__}]")
        try:
            test()
        except AssertionError as e:
            gagal += 1
            print(f"  ✗ GAGAL: {e}")
        except Exception as e:
            gagal += 1
            import traceback
            traceback.print_exc()
            print(f"  ✗ ERROR: {type(e).__name__}: {e}")
        finally:
            restore()
    print(f"\n=== {len(TESTS) - gagal}/{len(TESTS)} lulus ===")
    return 1 if gagal else 0


if __name__ == "__main__":
    sys.exit(main())


def test_ganti_model_gemini_membuka_kuota_tapi_openrouter_tidak():
    """
    Kuota free tier Gemini dihitung per model (terukur 17 Okt 2026: 3.6-flash 429,
    3.8/3.7-flash tetap melayani dengan key yang sama), sedangkan OpenRouter per akun.
    Mengganti model Gemini di .env harus langsung membuka tingkatnya lagi.
    """
    import tempfile
    from core.model_router import QuotaLedger

    with tempfile.TemporaryDirectory() as tmp:
        ledger = QuotaLedger(os.path.join(tmp, "q.json"))
        for name, per_model, harus_buka in (("gemini", True, True), ("openrouter", False, False)):
            e = ledger.entry(name, "UTC", "model-lama|abc123", per_model)
            e["exhausted_until"] = 9e18
            e["requests"] = 50
            e = ledger.entry(name, "UTC", "model-baru|abc123", per_model)
            assert (e["exhausted_until"] == 0.0) is harus_buka, name


def test_429_per_menit_gemini_bukan_kuota_harian():
    """
    Gemini memakai teks RESOURCE_EXHAUSTED/'Quota exceeded' untuk limit per-menit juga;
    hanya quotaId yang membedakan. Per-menit harus cooldown, bukan tutup sampai besok.
    """
    from core.model_router import classify, RATE_LIMIT, EXHAUSTED

    class E(Exception):
        status_code = 429

    menit = E("Error code: 429 - RESOURCE_EXHAUSTED Quota exceeded for metric: "
              "generate_content_free_tier_requests, limit: 10 "
              "quotaId: GenerateRequestsPerMinutePerProjectPerModel-FreeTier")
    hari = E("Error code: 429 - RESOURCE_EXHAUSTED Quota exceeded for metric: "
             "generate_content_free_tier_requests, limit: 200 "
             "quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    assert classify(menit) == RATE_LIMIT
    assert classify(hari) == EXHAUSTED


def test_tingkat_gemini_berbagi_dua_jatah_20_per_hari():
    """
    Terukur 23 Okt 2026 dari pesan 429: 3.7-flash ditagih ke jatah 3.8-flash dan
    3.5-flash ke jatah 3.6-flash, masing-masing 'limit: 20'. Empat tingkat = dua jatah.
    """
    for k in _KEYS:
        os.environ.pop(k, None) if k == "AJBOT_CHAIN" else os.environ.__setitem__(k, "")
    for k in ("AJBOT_GEMINI_RPD", "AJBOT_GEMINI_ALT_RPD", "AJBOT_GEMINI_ALT2_RPD",
              "AJBOT_GEMINI_ALT3_RPD"):
        os.environ.pop(k, None)
    os.environ["GEMINI_API_KEY"] = "x" * 12
    try:
        gem = {c.name: c for c in build_chain() if c.name.startswith("gemini")}
    finally:
        restore()
    assert {c.rpd for c in gem.values()} == {20}
    assert gem["gemini"].quota_group == gem["gemini_alt"].quota_group == "gemini-3.8-flash"
    assert gem["gemini_alt2"].quota_group == gem["gemini_alt3"].quota_group == "gemini-3.6-flash"


def test_jatah_bersama_dihitung_dan_habis_bersama():
    import tempfile
    from core.model_router import Candidate, QuotaLedger, RouterProvider

    class Daily429(Exception):
        status_code = 429

    def cand(name, group):
        return Candidate(name=name, label=name, model=name, build=lambda: None,
                         rpd=20, tz="UTC", quota_per_model=True, quota_group=group)

    with tempfile.TemporaryDirectory() as tmp:
        a, b, lain = cand("g38", "gemini-3.8-flash"), cand("g37", "gemini-3.8-flash"), \
            cand("g36", "gemini-3.6-flash")
        router = RouterProvider([a, b, lain], ledger=QuotaLedger(os.path.join(tmp, "q.json")))

        router._record_attempt(a)
        assert router._entry(b)["requests"] == 1, "request ke 3.8 harus memakan jatah 3.7"
        assert router._entry(lain)["requests"] == 0

        router._record_failure(a, Daily429(
            "429 RESOURCE_EXHAUSTED quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
        assert router._blocked_reason(b, 0.0), "saudara jatah bersama harus ikut ditutup"
        assert router._blocked_reason(lain, 0.0) is None


def test_tingkat_terkunci_yang_dilepas_menyebut_alasannya():
    """
    Uji bidding 24 Okt 2026: north-mini-code mencapai batas lokal 50 request/hari di
    tengah giliran dan router pindah tanpa alasan apa pun di layar.
    """
    import tempfile
    from core.model_router import Candidate, QuotaLedger, RouterProvider

    class Stub:
        def chat_stream(self, **_):
            yield {"type": "content", "delta": "ok"}

    def cand(name, rpd):
        return Candidate(name=name, label=name, model=name, build=lambda: Stub(),
                         rpd=rpd, tz="UTC")

    events = []
    with tempfile.TemporaryDirectory() as tmp:
        terkunci, cadangan = cand("code", 1), cand("cadangan", 0)
        router = RouterProvider([terkunci, cadangan],
                                ledger=QuotaLedger(os.path.join(tmp, "q.json")),
                                on_event=lambda kind, msg: events.append((kind, msg)))
        list(router.chat_stream(messages=[], model=""))
        assert router.active is terkunci
        list(router.chat_stream(messages=[], model=""))
    assert router.active is cadangan
    assert ("warn", "code dilepas: batas 1 request/hari tercapai") in events
