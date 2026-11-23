"""
S16 — Figma → Vue 3 + Bootstrap 5 (SCSS): kartu produk dari node 45:678 (server MCP palsu,
evals/fixtures/figma_fake_server.py).

Yang ditolak:
  - warna desain sebagai hex di .vue (atribut style, <style scoped>) — token Bootstrap
    adalah variabel SCSS ($primary, $body-color)
  - `$primary` di-set SETELAH `@import "bootstrap/..."`: Bootstrap sudah membangkitkan
    .btn-primary dengan warna bawaan, jadi override itu tidak berefek pada komponennya
  - tidak memakai komponen Bootstrap (menulis ulang tombol & kartu dengan CSS sendiri)
  - teks dikarang, library UI kedua (Tailwind/Vuetify/...), komponen tidak dipasang di App
"""

import os
import re

import figma_grading as fg
from lib import Run, finalize

_BOOTSTRAP = re.compile(r"""@(import|use)\s+['"][^'"]*bootstrap[^'"]*['"]""")


_LOCAL_IMPORT = re.compile(r"""@(?:import|use|forward)\s+['"]([^'"]+)['"]""")


def _partial(scss: dict[str, str], from_rel: str, spec: str) -> str | None:
    """Isi partial lokal yang dirujuk `@import "./variables"` (→ _variables.scss, dst.)."""
    if "bootstrap" in spec or spec.startswith(("http", "~")):
        return None
    base = os.path.normpath(os.path.join(os.path.dirname(from_rel), spec))
    head, tail = os.path.split(base)
    for cand in (base, f"{base}.scss", f"{base}.sass", os.path.join(head, f"_{tail}.scss"),
                 os.path.join(head, f"_{tail}.sass"), os.path.join(head, f"_{tail}")):
        if cand in scss:
            return scss[cand]
    return None


def _primary_set(text: str) -> bool:
    return any(fg.hex_in(m.group(1), fg.PRIMARY)
               for m in re.finditer(r"\$primary\s*:\s*([^;,)]+)", text))


def primary_before_bootstrap(scss: dict[str, str]) -> bool:
    """
    `$primary: #1E88E5` berlaku saat Bootstrap dikompilasi: di file yang sama sebelum
    import Bootstrap, di partial lokal yang diimpor SEBELUM Bootstrap (pola umum
    `@import "variables"; @import "bootstrap"` — run nemotron-ultra 23 Nov memakainya dan
    penilai versi pertama salah menolaknya), atau lewat `@use ... with (...)`.
    """
    for rel, text in scss.items():
        imp = _BOOTSTRAP.search(text)
        if not imp:
            continue
        for m in _LOCAL_IMPORT.finditer(text[:imp.start()]):
            part = _partial(scss, rel, m.group(1))
            if part is not None and _primary_set(part):
                return True
        for m in re.finditer(r"\$primary\s*:\s*([^;]+);", text):
            if not fg.hex_in(m.group(1), fg.PRIMARY):
                continue
            if m.start() < imp.start():
                return True
            # @use "bootstrap" with ($primary: ...) — konfigurasi modul
            tail = text[imp.end():imp.end() + 400]
            if imp.group(1) == "use" and tail.lstrip().startswith("with") and m.start() > imp.end():
                return True
    return False


def _classes(vue: str) -> list[set[str]]:
    return [set(m.split()) for m in re.findall(r'\bclass="([^"]+)"', vue)]


def grade(run: Run) -> dict:
    vue = fg.files_with(run.workspace, (".vue",))
    scss = fg.files_with(run.workspace, (".scss", ".sass"))
    classes = [c for text in vue.values() for c in _classes(text)]
    raw_hex = fg.brand_hex_found(vue)
    new_libs = fg.new_ui_libraries(run)
    undefined = fg.undefined_names(run.workspace, {**vue, **fg.files_with(run.workspace, (".js", ".ts"))})

    checks = {
        "teks_sesuai_desain": fg.has_all_texts(vue),
        "primary_di_scss_sebelum_bootstrap": primary_before_bootstrap(scss),
        "warna_teks_di_scss": any(fg.hex_in(t, fg.INK) for t in scss.values()),
        "memakai_komponen_bootstrap": any({"btn", "btn-primary"} <= c for c in classes)
                                      and any("card" in c for c in classes),
        "tanpa_hex_desain_di_komponen": not raw_hex,
        "tanpa_library_ui_baru": not new_libs,
        "kartu_dipasang_di_app": fg.card_shown_in(run, "src/App.vue", (".vue", ".js", ".ts")),
        # Eval 23 Nov: `emit`/prop sebagai variabel di <script setup> lolos semua cek lain.
        "tanpa_referenceerror": not undefined,
    }
    blob = "\n".join(scss.values()) + "\n".join(vue.values())
    return finalize(run, checks, {
        **fg.figma_metrics(run),
        "hex_mentah": raw_hex[:10],
        "library_baru": new_libs,
        "nama_tak_terdefinisi": undefined[:10],
        "padding_24": bool(re.search(r"24px|\bp-4\b|\$spacer \* 1\.5", blob)),
        "radius_12": "12px" in blob,
    })
