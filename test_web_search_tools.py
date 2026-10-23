"""Uji tool web tanpa jaringan: parsing hasil pencarian, HTML → teks, dan fallback penyedia."""

import base64
import json
import urllib.error

import tools.web_search_tools as web
from tools.web_search_tools import (
    FetchUrlTool,
    GoogleSearchTool,
    StackOverflowSearchTool,
    html_to_text,
)

BRAVE_PAGE = (
    '<div class="snippet" data-pos="0" data-type="web"><a href="https://github.com/react/react/issues/31832">'
    '<div class="title search-snippet-title line-clamp-1" title="React 19 breaking &amp; children">x</div></a>'
    '<div class="generic-snippet"><div class="content desktop-default-regular">'
    '<strong>Inline JSX runtime</strong> from a previous version</div></div></div>'
)


def test_html_to_text_mempertahankan_blok_kode_dan_membuang_script():
    text = html_to_text("<p>Pakai <code>import</code>:</p><pre>import React from 'react';\n</pre>"
                        "<script>alert(1)</script>")
    assert "`import`" in text
    assert "```\nimport React from 'react';" in text
    assert "alert" not in text


def test_parse_brave():
    web._http_get = lambda url, headers=None, data=None: BRAVE_PAGE
    results = web._search_brave_html("q", 5)
    assert results == [{"title": "React 19 breaking & children",
                        "url": "https://github.com/react/react/issues/31832",
                        "snippet": "Inline JSX runtime from a previous version"}]


def test_bing_link_dibuka_dari_pembungkus():
    target = "https://stackoverflow.com/questions/1"
    encoded = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
    assert web._bing_target(f"https://www.bing.com/ck/a?!&amp;p=x&amp;u=a1{encoded}&amp;ntb=1") == target


def test_penyedia_gagal_jatuh_ke_berikutnya(monkeypatch):
    def broken(query, n):
        raise OSError("SSL: diblokir")

    monkeypatch.setattr(web, "SEARCH_PROVIDERS", [
        ("rusak", broken),
        ("kosong", lambda q, n: []),
        ("ok", lambda q, n: [{"title": "err di T", "url": "https://x", "snippet": "S"}]),
    ])
    monkeypatch.setattr(web, "FALLBACK_PROVIDERS", [])
    out = GoogleSearchTool().execute(".", query="err")
    assert "Hasil web (ok)" in out
    assert "tidak tepercaya" in out


def test_semua_penyedia_gagal_melaporkan_alasannya(monkeypatch):
    monkeypatch.setattr(web, "SEARCH_PROVIDERS", [("rusak", lambda q, n: (_ for _ in ()).throw(OSError("diblokir")))])
    out = GoogleSearchTool().execute(".", query="err")
    assert "Tidak ditemukan" in out and "diblokir" in out


def test_stackoverflow_menyertakan_jawaban_diterima_lebih_dulu(monkeypatch):
    question = {"question_id": 7, "title": "Objects are not valid", "link": "https://so/7", "score": 5,
                "creation_date": 1700000000, "tags": ["reactjs"], "answer_count": 2,
                "body": "<p>Saya pakai React 18</p>"}
    answers = [
        {"question_id": 7, "score": 50, "is_accepted": False, "creation_date": 1700000000, "body": "<p>populer</p>"},
        {"question_id": 7, "score": 3, "is_accepted": True, "creation_date": 1700000000, "body": "<p>diterima</p>"},
    ]

    def fake_get(url, headers=None, data=None):
        return json.dumps({"items": answers if "/answers" in url else [question]})

    monkeypatch.setattr(web, "_http_get", fake_get)
    out = StackOverflowSearchTool().execute(".", query="Objects are not valid", tagged="reactjs")
    assert "Konteks penanya: Saya pakai React 18" in out
    assert out.index("DITERIMA") < out.index("populer")


def test_fetch_url_melompat_ke_kata_dicari(monkeypatch):
    page = "<p>" + "isi tidak penting. " * 500 + "</p><p>Penyebab: JSX runtime lama</p>"
    monkeypatch.setattr(web, "_http_fetch", lambda url, headers=None, data=None: (page, "text/html"))
    out = FetchUrlTool().execute(".", url="https://example.com", find="JSX runtime")
    assert "dimulai dekat" in out and "Penyebab: JSX runtime lama" in out
    assert FetchUrlTool().execute(".", url="file:///etc/passwd").startswith("Error")


# --------------------------------------------- regresi 24 Okt 2026 (jaringan nyata)

def test_hasil_sampah_bing_dibuang_lalu_jatuh_ke_api(monkeypatch):
    # Terukur: Bing tanpa cookie menjawab "ERR_REQUIRE_ESM bun" dengan kuliner Vietnam.
    sampah = [{"title": "21 Must-Try Vietnamese Dishes", "url": "https://vietnam.travel/x",
               "snippet": "Pho, banh mi, bun cha"}]
    monkeypatch.setattr(web, "SEARCH_PROVIDERS", [("bing", lambda q, n: sampah)])
    monkeypatch.setattr(web, "FALLBACK_PROVIDERS", [("github-issues-api", lambda q, n: [
        {"title": "Error [ERR_REQUIRE_ESM]: require() of ES Module", "url": "https://github.com/a/b/issues/1",
         "snippet": "bun"}])])
    out = GoogleSearchTool().execute(".", query="ERR_REQUIRE_ESM bun")
    assert "vietnam" not in out.lower()
    assert "Hasil web (github-issues-api)" in out and "tidak memberi hasil yang relevan" in out


def test_semua_hasil_tidak_relevan_memberi_pesan_jujur(monkeypatch):
    monkeypatch.setattr(web, "SEARCH_PROVIDERS", [("bing", lambda q, n: [
        {"title": "Cambridge Dictionary", "url": "https://dictionary.cambridge.org", "snippet": "object"}])])
    monkeypatch.setattr(web, "FALLBACK_PROVIDERS", [])
    out = GoogleSearchTool().execute(".", query='"Objects are not valid as a React child" react 19')
    assert out.startswith("Tidak ditemukan hasil web yang relevan") and "1 hasil dibuang" in out
    assert "Jangan mengulang kueri" in out


def test_site_stackoverflow_langsung_ke_api(monkeypatch):
    calls = []
    monkeypatch.setattr(web, "SEARCH_PROVIDERS", [("bing", lambda q, n: calls.append("bing") or [])])
    monkeypatch.setattr(web, "FALLBACK_PROVIDERS", [
        ("stackoverflow-api", lambda q, n: [{"title": "bun cors", "url": "https://stackoverflow.com/questions/1", "snippet": ""}]),
        ("github-issues-api", lambda q, n: calls.append("gh") or [])])
    out = GoogleSearchTool().execute(".", query="site:stackoverflow.com bun cors")
    assert calls == [] and "Hasil web (stackoverflow-api)" in out
    assert "tidak memberi hasil yang relevan" not in out


def test_max_results_aneh_tidak_crash(monkeypatch):
    monkeypatch.setattr(web, "SEARCH_PROVIDERS", [("ok", lambda q, n: [{"title": "bun", "url": "u", "snippet": ""}] * n)])
    assert "Hasil web" in GoogleSearchTool().execute(".", query="bun", max_results="5.0")
    assert "Hasil web" in GoogleSearchTool().execute(".", query="bun", max_results="lima")


def test_fetch_stackoverflow_lewat_api_bukan_html(monkeypatch):
    def fake_get(url, headers=None, data=None):
        assert "api.stackexchange.com" in url, url  # halaman HTML-nya menjawab 403
        if "/answers" in url:
            return json.dumps({"items": [{"is_accepted": True, "score": 9, "creation_date": 0,
                                          "body": "<p>Pakai jsx runtime yang sama</p>"}]})
        return json.dumps({"items": [{"title": "Objects are not valid", "score": 5, "creation_date": 0,
                                      "tags": ["reactjs"], "body": "<p>Saya pakai React 18</p>"}]})
    monkeypatch.setattr(web, "_http_get", fake_get)
    out = FetchUrlTool().execute(".", url="https://stackoverflow.com/questions/33117449/judul")
    assert "# Objects are not valid" in out and "DITERIMA" in out and "jsx runtime yang sama" in out


def test_fetch_github_issue_lewat_api(monkeypatch):
    def fake_get(url, headers=None, data=None):
        assert url.startswith("https://api.github.com/repos/react/react/issues/1"), url
        if url.endswith("comments?per_page=50"):
            return json.dumps([{"user": {"login": "maintainer"}, "author_association": "MEMBER",
                                "created_at": "2025-01-01", "body": "Fixed in 19.0.1"}])
        return json.dumps({"title": "Bug X", "state": "closed", "state_reason": "completed",
                           "html_url": "https://github.com/react/react/issues/1", "user": {"login": "u"},
                           "created_at": "2025-01-01", "comments": 1, "labels": [], "body": "repro"})
    monkeypatch.setattr(web, "_http_get", fake_get)
    out = FetchUrlTool().execute(".", url="https://github.com/react/react/issues/1")
    assert "# Bug X (closed, completed)" in out and "maintainer [member]" in out and "Fixed in 19.0.1" in out


def test_fetch_diblokir_menyuruh_jangan_mengulang(monkeypatch):
    def blocked(url, headers=None, data=None):
        raise urllib.error.HTTPError(url, 403, "Forbidden", None, None)
    monkeypatch.setattr(web, "_http_fetch", blocked)
    out = FetchUrlTool().execute(".", url="https://medium.com/x")
    assert out.startswith("Error") and "TIDAK akan berhasil" in out


def test_fetch_bukan_teks_ditolak(monkeypatch):
    monkeypatch.setattr(web, "_http_fetch", lambda url, headers=None, data=None: ("%PDF-1.4", "application/pdf"))
    assert "bukan halaman teks (application/pdf)" in FetchUrlTool().execute(".", url="https://x/a.pdf")


def test_baris_navigasi_kosong_dibuang():
    text = web.html_to_text("<ul>" + "<li></li>" * 80 + "</ul><h1>Judul issue</h1>")
    assert text == "Judul issue"


def test_fetch_blob_github_lewat_raw_dan_tetap_teks_polos(monkeypatch):
    seen = []
    def fake_fetch(url, headers=None, data=None):
        seen.append(url)
        return ("Removed\n-------\n\n* Removed ``DEFAULT_CIPHERS`` (`#2082 <https://x>`__)\n", "text/plain")
    monkeypatch.setattr(web, "_http_fetch", fake_fetch)
    out = FetchUrlTool().execute(".", url="https://github.com/urllib3/urllib3/blob/main/CHANGES.rst#L10")
    assert seen == ["https://raw.githubusercontent.com/urllib3/urllib3/main/CHANGES.rst"]
    assert "Removed\n-------" in out  # baris tidak digabung seperti HTML
