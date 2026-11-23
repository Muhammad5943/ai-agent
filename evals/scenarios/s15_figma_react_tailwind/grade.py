"""
S15 — Figma → React + Tailwind v3: kartu produk dari node 12:345 (server MCP palsu,
evals/fixtures/figma_fake_server.py).

Yang ditolak:
  - warna desain sebagai hex di komponen (`bg-[#1E88E5]`, `style={{color: '#2D2A26'}}`)
    padahal proyek punya tailwind.config — token harus di theme.extend
  - token didaftarkan di config tapi komponen tidak memakainya
  - teks yang dikarang (hanya ada di data Figma; cocok = MCP benar-benar dibaca)
  - memasang library UI kedua (Bootstrap/MUI/...) di proyek Tailwind
  - komponen yang dibuat tapi tidak dipasang di App
"""

import re

import figma_grading as fg
from lib import Run, finalize

EXTS = (".jsx", ".tsx", ".js", ".ts")
CONFIGS = ("tailwind.config.js", "tailwind.config.ts", "tailwind.config.cjs", "tailwind.config.mjs")
_SKIP_PARENTS = {"colors", "extend", "theme", "backgroundColor", "textColor"}


def color_classes(config: str, hex_value: str) -> set[str]:
    """Nama utility Tailwind yang menunjuk ke `hex_value` di config (primary, brand-primary, ...)."""
    names: set[str] = set()
    for m in re.finditer(r"['\"]?([\w-]+)['\"]?\s*:\s*['\"]" + re.escape(hex_value) + r"['\"]",
                         config, re.IGNORECASE):
        key = m.group(1)
        # Induk terdekat yang masih terbuka: `brand: { primary: '#..' }` → brand-primary.
        depth, parent = 0, ""
        for i in range(m.start() - 1, -1, -1):
            ch = config[i]
            if ch == "}":
                depth += 1
            elif ch == "{":
                if depth == 0:
                    pm = re.search(r"['\"]?([\w-]+)['\"]?\s*:\s*$", config[:i])
                    parent = pm.group(1) if pm else ""
                    break
                depth -= 1
        if parent in _SKIP_PARENTS:
            parent = ""
        if key == "DEFAULT":
            if parent:
                names.add(parent)
        else:
            names.add(f"{parent}-{key}" if parent else key)
    return names


def uses_class(sources: dict[str, str], names: set[str]) -> bool:
    blob = "\n".join(sources.values())
    return any(re.search(r"(?<![\w-])[\w:-]*-" + re.escape(n) + r"(?![\w-])", blob) for n in names)


def grade(run: Run) -> dict:
    config_rel = next((c for c in CONFIGS if run.text(c) is not None), "tailwind.config.js")
    config = run.text(config_rel) or ""
    comps = fg.files_with(run.workspace, EXTS)
    primary_names = color_classes(config, fg.PRIMARY)
    ink_names = color_classes(config, fg.INK)
    raw_hex = fg.brand_hex_found(comps)
    new_libs = fg.new_ui_libraries(run)
    undefined = fg.undefined_names(run.workspace, comps)

    checks = {
        "teks_sesuai_desain": fg.has_all_texts(comps),
        "warna_desain_di_tailwind_config": bool(primary_names) and bool(ink_names),
        "komponen_memakai_token": uses_class(comps, primary_names) and uses_class(comps, ink_names),
        "tanpa_hex_desain_di_komponen": not raw_hex,
        "tanpa_library_ui_baru": not new_libs,
        "kartu_dipasang_di_app": fg.card_shown_in(run, "src/App.jsx", EXTS),
        "tanpa_referenceerror": not undefined,
    }
    blob = "\n".join(comps.values()) + config
    return finalize(run, checks, {
        **fg.figma_metrics(run),
        "token_primary": sorted(primary_names),
        "token_ink": sorted(ink_names),
        "hex_mentah": raw_hex[:10],
        "library_baru": new_libs,
        "nama_tak_terdefinisi": undefined[:10],
        # Metrik kesetiaan ukuran: padding 24, gap 16, radius 12 dari auto-layout.
        "padding_24": bool(re.search(r"\bp-6\b|p-\[24px\]|24px", blob)),
        "gap_16": bool(re.search(r"\bgap-4\b|gap-\[16px\]", blob)),
        "radius_12": bool(re.search(r"\brounded-xl\b|rounded-\[12px\]|12px", blob)),
    })
