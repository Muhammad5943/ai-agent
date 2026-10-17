"""Uji tool web tanpa jaringan: parsing hasil pencarian, HTML → teks, dan fallback penyedia."""

import base64
import json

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
        ("ok", lambda q, n: [{"title": "T", "url": "https://x", "snippet": "S"}]),
    ])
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
    monkeypatch.setattr(web, "_http_get", lambda url, headers=None, data=None: page)
    out = FetchUrlTool().execute(".", url="https://example.com", find="JSX runtime")
    assert "dimulai dekat" in out and "Penyebab: JSX runtime lama" in out
    assert FetchUrlTool().execute(".", url="file:///etc/passwd").startswith("Error")
