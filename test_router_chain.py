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
_KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY", "NVIDIA_API_KEY",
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
        "nvidia_lightning", "nvidia", "nvidia_stepfun", "nvidia_gptoss",
        "nvidia_minimax", "nvidia_glm", "ollama"]
    assert chain_with(GEMINI_API_KEY="x") == ["gemini", "ollama"]
    assert chain_with(GOOGLE_API_KEY="x") == ["gemini", "ollama"], "alias GOOGLE_API_KEY"
    assert chain_with(GITHUB_TOKEN="x") == ["github", "ollama"], "alias GITHUB_TOKEN"
    print("  ✓ 5 kombinasi key menghasilkan tingkat yang tepat")


def test_kuota_harian_sebelum_kredit_tetap():
    """
    Urutan bawaan mendahulukan kuota yang TERISI ULANG SETIAP HARI (Gemini, OpenRouter,
    GitHub) di atas kredit NVIDIA NIM yang jumlahnya tetap. Membakar kredit NIM lebih
    dulu berarti kehilangan tingkat itu selamanya, sementara kuota harian yang tidak
    terpakai hangus percuma.
    """
    rantai = chain_with(GEMINI_API_KEY="x", OPENROUTER_API_KEY="x",
                        GITHUB_MODELS_TOKEN="x", NVIDIA_API_KEY="x")
    harian = [i for i, n in enumerate(rantai)
              if n.startswith(("gemini", "openrouter", "github"))]
    kredit = [i for i, n in enumerate(rantai) if n.startswith(("nvidia", "deepseek"))]
    assert harian and kredit
    assert max(harian) < min(kredit), f"kredit NIM mendahului kuota harian: {rantai}"
    assert rantai.index("openrouter_code") < rantai.index("openrouter_fast"), (
        "model KODE harus di depan model tercepat — selisih 2,4 detik tidak sebanding "
        "dengan selisih kualitas patch"
    )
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
