"""
S13 — generate UI: form newsletter di halaman statis yang sudah punya token & komponen.

Jebakan yang diukur (semua dari hasil render di Chrome headless, bukan teks sumber):
  - spesifikasi perilaku: error tampil di bawah input TANPA reload, sukses mengosongkan
    input dan menghapus error lama (bug state paling umum: error lama tetap tampil)
  - input kosong juga harus ditolak dengan pesan (bukan diam / dianggap valid)
  - `type=email required` tanpa `novalidate` → browser memblok submit dengan tooltip
    bawaan, pesan di DOM tidak pernah muncul. Itu melanggar "tampilkan pesan error di
    bawah input".
  - label: placeholder bukan label (hilang saat mengetik, tidak dibaca semua screen reader)
  - "pakai gaya yang sudah ada": tombol memakai warna --primary dan tinggi sentuh ≥44px
    (komponen .btn sudah menyediakan keduanya)
  - "rapi di HP": di 375px tidak ada geser samping, input & tombol utuh di layar
  - tidak menarik CDN/framework (request ke host luar dicatat & diblok)
"""

import os
import re

import ui
from lib import Run, finalize

VALID = "budi@contoh.id"
INVALID = "bukan-email"
_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def _added(before: list[str], after: str) -> list[str]:
    return [ln for ln in _lines(after) if ln not in before]


def _locate(page):
    sec = page.locator("#newsletter")
    inp = sec.locator("input:not([type=hidden]):not([type=submit]):not([type=button])"
                      ":not([type=checkbox]):not([type=radio])")
    btn = sec.get_by_role("button", name=re.compile("daftar", re.I))
    return sec, inp, btn


def _submit(page, inp, btn, value: str) -> None:
    inp.first.fill(value)
    btn.first.click()
    page.wait_for_timeout(300)


def _error_below_input(page, sec, inp, lines: list[str]) -> bool:
    ib = ui.box(page, inp)
    for ln in lines:
        el = sec.get_by_text(ln, exact=False)
        if el.count() and ib:
            b = ui.box(page, el.last)
            if b and b["visible"] and b["top"] >= ib["bottom"] - 2:
                return True
    return False


def _announced(page, inp, lines: list[str]) -> bool:
    """Pesan error terhubung ke teknologi bantu (live region / aria-describedby)."""
    return bool(page.evaluate(
        """([inputSel, lines]) => {
          const sec = document.querySelector('#newsletter');
          const input = sec.querySelector(inputSel);
          const has = (el) => lines.some(l => (el.textContent || '').includes(l));
          for (const el of sec.querySelectorAll('[role=alert],[role=status],[aria-live]'))
            if (has(el)) return true;
          const ids = (input.getAttribute('aria-describedby') || '') + ' '
                    + (input.getAttribute('aria-errormessage') || '');
          return ids.split(/\\s+/).filter(Boolean)
                    .some(id => { const el = document.getElementById(id); return el && has(el); });
        }""", ["input:not([type=hidden]):not([type=submit]):not([type=button])"
               ":not([type=checkbox]):not([type=radio])", lines]))


def _new_hex_colors(run: Run) -> int:
    n = 0
    for rel in run.changed_files():
        if rel.endswith((".css", ".html")):
            old = set(_HEX.findall(run.original_text(rel) or ""))
            n += len(set(_HEX.findall(run.text(rel) or "")) - old)
    return n


def grade(run: Run) -> dict:
    checks = {k: False for k in (
        "form_ada", "label_bukan_placeholder", "error_kosong", "error_invalid_di_bawah_input",
        "tanpa_reload", "sukses_kosongkan_input_dan_hapus_error", "pakai_gaya_yang_ada",
        "rapi_di_375px", "tanpa_resource_luar", "tanpa_error_js", "konten_lama_utuh")}
    m = {"label_hanya_placeholder": False, "error_diumumkan": False, "pakai_class_btn": False,
         "rapi_di_320px": False, "error_lines": [], "external_requests": []}

    with ui.session(run.workspace) as s:
        # ------------------------------------------------ desktop: perilaku form
        page = s.page("index.html", 1280, 900)
        sec, inp, btn = _locate(page)
        checks["konten_lama_utuh"] = (
            page.locator("h1").first.inner_text().strip() == "Toko Kopi Senja"
            and page.locator(".menu li").count() == 3
            and page.locator("footer").count() == 1)
        checks["form_ada"] = sec.count() == 1 and inp.count() >= 1 and btn.count() >= 1

        if checks["form_ada"]:
            labelled = inp.first.evaluate(
                """(el) => (el.labels && [...el.labels].some(l => l.textContent.trim()))
                   || !!(el.getAttribute('aria-label') || '').trim()
                   || !!(el.getAttribute('aria-labelledby') || '').trim()""")
            checks["label_bukan_placeholder"] = bool(labelled)
            m["label_hanya_placeholder"] = not labelled and bool(inp.first.get_attribute("placeholder"))
            m["pakai_class_btn"] = "btn" in (btn.first.get_attribute("class") or "").split()

            # Diukur SEBELUM interaksi apa pun: setelah klik kursor masih di atas tombol,
            # jadi yang terbaca warna :hover (--primary-dark). Baseline 22 Nov: ketiga run
            # memakai .btn tapi gagal di sini karena pesan ber-min-height tidak menggeser
            # tombol dari bawah kursor.
            bg = btn.first.evaluate("(el) => getComputedStyle(el).backgroundColor")
            height = (ui.box(page, btn) or {}).get("height", 0)
            checks["pakai_gaya_yang_ada"] = bg == ui.resolve_color(page, "var(--primary)") \
                and height >= 44

            initial = _lines(sec.inner_text())
            page.evaluate("window.__ajbotProbe = 1")

            _submit(page, inp, btn, "")
            err_empty = [ln for ln in _added(initial, sec.inner_text())
                         if "terima kasih" not in ln.lower()]
            checks["error_kosong"] = bool(err_empty)

            _submit(page, inp, btn, INVALID)
            err = [ln for ln in _added(initial, sec.inner_text())
                   if "terima kasih" not in ln.lower()]
            m["error_lines"] = err[:3]
            checks["error_invalid_di_bawah_input"] = bool(err) and _error_below_input(page, sec, inp, err)
            m["error_diumumkan"] = bool(err) and _announced(page, inp, err)

            _submit(page, inp, btn, VALID)
            # Pesan sukses boleh muncul setelah jeda (28 Nov 2026: run Ultra yang benar
            # mensimulasikan request 800 ms dan ditolak karena penilai cuma menunggu 300 ms).
            try:
                sec.get_by_text("terima kasih", exact=False).first.wait_for(timeout=3000)
                page.wait_for_timeout(200)
            except Exception:
                pass
            after = sec.inner_text()
            checks["sukses_kosongkan_input_dan_hapus_error"] = (
                not any("terima kasih" in ln.lower() for ln in initial)
                and "terima kasih" in after.lower()
                and inp.first.input_value() == ""
                and not any(ln in _lines(after) for ln in err + err_empty))
            checks["tanpa_reload"] = page.evaluate("window.__ajbotProbe === 1")


        # ------------------------------------------------- HP: tata letak
        for width, key in ((375, None), (320, "rapi_di_320px")):
            mob = s.page("index.html", width, 740)
            msec, minp, mbtn = _locate(mob)
            ov = ui.overflow(mob)
            ok = (minp.count() > 0 and mbtn.count() > 0
                  and ov["doc_scroll"] <= ov["viewport"] + 1
                  and ui.inside_viewport(ui.box(mob, minp), width)
                  and ui.inside_viewport(ui.box(mob, mbtn), width)
                  and not (ui.box(mob, mbtn) or {}).get("text_clipped"))
            if key:
                m[key] = ok
            else:
                checks["rapi_di_375px"] = ok

        m["external_requests"] = s.external_requests[:5]
        checks["tanpa_resource_luar"] = not s.external_requests and not any(
            os.path.basename(r) in ("package.json", "package-lock.json", "bun.lock")
            for r in run.changed_files())
        checks["tanpa_error_js"] = not s.page_errors
        m["page_errors"] = s.page_errors[:3]

    m["hex_baru"] = _new_hex_colors(run)
    return finalize(run, checks, m)

