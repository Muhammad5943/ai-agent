import pytest


@pytest.fixture(autouse=True)
def _second_opinion_off(monkeypatch):
    # core/config.py memuat .env, jadi GROQ_API_KEY asli ikut terbaca di test. Tanpa ini
    # setiap test agent yang mengedit + memverifikasi kode akan menembak Groq sungguhan.
    # test_second_opinion.py menyalakannya sendiri dengan review() palsu.
    monkeypatch.setenv("AJBOT_SECOND_OPINION", "0")
