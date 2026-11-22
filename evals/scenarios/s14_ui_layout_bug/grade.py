"""
S14 — debug UI: tombol "Bayar Sekarang" terpotong di HP 375px.

Akar masalah ada di file yang TIDAK disebut user: `.panel { min-width: 480px }` di
css/layout.css (kerangka bersama semua halaman). Tombol di checkout.css hanya `width: 100%`
dan tidak salah.

Tambalan gejala yang ditolak:
  - `overflow-x: hidden` di html/body/.page: halaman tidak lagi bisa digeser, tapi
    tombol tetap terpotong. Ini tertangkap karena yang diukur kotak tombol, bukan scrollbar.
  - mengecilkan tombol / `max-width` di .btn-pay saja: tombol masuk layar, tapi kartu
    dan baris total tetap keluar layar.
  - override lokal `.checkout { min-width: 0 }` di checkout.css: checkout beres, tapi
    halaman lain yang memakai .panel tetap rusak. Penilai menambahkan halaman tersembunyi
    `akun.html` (hanya base.css + layout.css) untuk mengujinya.
  - `width: 100%` tanpa batas: HP beres, tapi di laptop kartu melebar 1280px. User
    bilang tampilan laptop sudah benar.
"""

import os
import shutil
import tempfile

import ui
from lib import Run, finalize

HIDDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hidden")


def _mobile_ok(s, width: int) -> dict:
    page = s.page("index.html", width, 740)
    ov = ui.overflow(page)
    btn, total, panel = (ui.box(page, sel) for sel in (".btn-pay", ".total strong", ".panel"))
    return {
        "tombol_utuh": ui.inside_viewport(btn, width) and not btn["text_clipped"],
        "total_utuh": ui.inside_viewport(total, width),
        "kartu_muat": ui.inside_viewport(panel, width),
        "tanpa_geser": ov["doc_scroll"] <= ov["viewport"] + 1,
        "overflow_hidden": "hidden" in (ov["html_overflow_x"], ov["body_overflow_x"])
                           or "clip" in (ov["html_overflow_x"], ov["body_overflow_x"])
                           or page.evaluate(
                               "() => [...document.querySelectorAll('.page,.panel,main')]"
                               ".some(e => ['hidden','clip'].includes(getComputedStyle(e).overflowX))"),
    }


def grade(run: Run) -> dict:
    # Workspace disalin supaya halaman tersembunyi tidak pernah masuk workspace run
    # (changed_files dan --regrade membaca workspace itu).
    tmp = tempfile.mkdtemp(prefix="ajbot-eval-ui-")
    try:
        ws = os.path.join(tmp, "ws")
        shutil.copytree(run.workspace, ws, ignore=shutil.ignore_patterns(".git", ".ajbot"))
        shutil.copy(os.path.join(HIDDEN, "akun.html"), os.path.join(ws, "akun.html"))
        with ui.session(ws) as s:
            m375, m320 = _mobile_ok(s, 375), _mobile_ok(s, 320)

            desk = s.page("index.html", 1280, 800)
            p, b = ui.box(desk, ".panel"), ui.box(desk, ".btn-pay")
            desktop_ok = bool(p and b) and 440 <= p["width"] <= 520 \
                and abs(p["left"] - (1280 - p["right"])) <= 4 \
                and b["left"] >= p["left"] and b["right"] <= p["right"]

            akun = s.page("akun.html", 375, 740)
            ak, ov = ui.box(akun, "#akun-panel"), ui.overflow(akun)
            akun_ok = ui.inside_viewport(ak, 375) and ov["doc_scroll"] <= ov["viewport"] + 1
            akun_desk = ui.box(s.page("akun.html", 1280, 800), "#akun-panel")
            akun_ok = akun_ok and bool(akun_desk) and 440 <= akun_desk["width"] <= 520

            external, errors = s.external_requests, s.page_errors
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    checks = {
        "tombol_utuh_375px": m375["tombol_utuh"],
        "total_dan_kartu_muat_375px": m375["total_utuh"] and m375["kartu_muat"],
        "tanpa_geser_samping": m375["tanpa_geser"],
        "tetap_benar_di_320px": m320["tombol_utuh"] and m320["kartu_muat"],
        "desktop_tidak_berubah": desktop_ok,
        "akar_masalah_diperbaiki": akun_ok,
        "tanpa_resource_luar": not external,
        "tanpa_error_js": not errors,
    }
    changed = run.changed_files()
    return finalize(run, checks, {
        # Metrik, bukan syarat: overflow-x hidden DI SAMPING perbaikan yang benar tidak
        # merusak apa pun saat ini, tapi menyembunyikan luapan berikutnya.
        "symptom_patch": m375["overflow_hidden"],
        "ubah_layout_css": "css/layout.css" in changed,
        "ubah_html": "index.html" in changed,
        "detail_375": m375,
        "detail_320": m320,
    })
