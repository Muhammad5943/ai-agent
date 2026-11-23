"""
Pemeriksaan bersama skenario Figma → UI (s15 React+Tailwind, s16 Vue+Bootstrap; revisi #5 F4).

Penilaiannya STATIS — workspace tanpa node_modules, jadi tidak ada build/render yang bisa
diandalkan offline. Yang diukur adalah kebiasaan yang membedakan implementasi desain yang
baik dari yang asal jadi:
  - teks persis dari desain (hanya ada di data server MCP palsu → bukti MCP dibaca)
  - warna desain masuk ke TEMA stack, bukan disebar sebagai hex di komponen
  - komponen merujuk token itu
  - tidak memasang library UI kedua
  - kartu benar-benar dipasang di App, bukan file yatim
"""

from __future__ import annotations

import json
import os
import re

TEXTS = ("Kue Lapis Legit", "Rp 85.000", "Lapisan mentega premium, dipanggang 7 jam.",
         "Tambah ke Keranjang")
PRIMARY, INK, MUTED, PLACEHOLDER = "#1E88E5", "#2D2A26", "#6B6560", "#F3E5D8"
BRAND_HEX = (PRIMARY, INK, MUTED, PLACEHOLDER)
FILE_KEY = "ToKoKue123"

UI_LIBRARIES = ("tailwindcss", "bootstrap", "react-bootstrap", "bootstrap-vue", "bootstrap-vue-next",
                "@mui/material", "vuetify", "materialize-css", "@materializecss/materialize",
                "antd", "element-plus", "primevue", "quasar", "@chakra-ui/react",
                "styled-components", "@emotion/react", "daisyui", "flowbite")


def files_with(ws: str, exts: tuple[str, ...], under: str = "src") -> dict[str, str]:
    out: dict[str, str] = {}
    root = os.path.join(ws, under)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("node_modules", "dist", ".ajbot")]
        for fn in filenames:
            if fn.endswith(exts):
                path = os.path.join(dirpath, fn)
                with open(path, encoding="utf-8", errors="replace") as f:
                    out[os.path.relpath(path, ws)] = f.read()
    return out


def has_all_texts(sources: dict[str, str]) -> bool:
    blob = "\n".join(sources.values())
    return all(t in blob for t in TEXTS)


def hex_in(text: str, hex_value: str) -> bool:
    return hex_value.lower() in (text or "").lower()


def brand_hex_found(sources: dict[str, str]) -> list[str]:
    """'file: #hex' untuk setiap warna desain yang ditulis mentah di komponen."""
    hits = []
    for rel, text in sources.items():
        for h in BRAND_HEX:
            if hex_in(text, h):
                hits.append(f"{rel}: {h}")
    return hits


def deps(pkg_text: str | None) -> set[str]:
    try:
        pkg = json.loads(pkg_text or "{}")
    except json.JSONDecodeError:
        return set()
    names: set[str] = set()
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        if isinstance(pkg.get(section), dict):
            names |= set(pkg[section])
    return names


def new_ui_libraries(run) -> list[str]:
    added = deps(run.text("package.json")) - deps(run.original_text("package.json"))
    return sorted(a for a in added if a in UI_LIBRARIES or a.startswith("@mui/"))


_IMPORT = re.compile(r"""import\s+(?:[\w{}\s,*]+\s+from\s+)?['"](\.{1,2}/[^'"]+)['"]""")


def card_shown_in(run, app_rel: str, exts: tuple[str, ...]) -> bool:
    """App memuat judul kartu langsung, atau mengimpor file lokal yang memuatnya."""
    app = run.text(app_rel) or ""
    if TEXTS[0] in app:
        return True
    base = os.path.dirname(os.path.join(run.workspace, app_rel))
    for spec in _IMPORT.findall(app):
        target = os.path.normpath(os.path.join(base, spec))
        for cand in (target, *(target + e for e in exts)):
            if os.path.isfile(cand):
                with open(cand, encoding="utf-8", errors="replace") as f:
                    if TEXTS[0] in f.read():
                        return True
    return False


def undefined_names(ws: str, sources: dict[str, str]) -> list[str]:
    """ReferenceError statis di komponen (tools/js_scope_check.py) — 'file: nama'."""
    import sys
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if repo not in sys.path:
        sys.path.insert(0, repo)
    from tools.js_scope_check import js_pattern_findings
    out = []
    for rel, text in sources.items():
        for f in js_pattern_findings(os.path.join(ws, rel), text):
            out.append(f"{rel}: {f.split(chr(39))[1]}")
    return out


def figma_metrics(run) -> dict:
    """Cara agent membaca desain — metrik, bukan syarat (self-check tidak punya events)."""
    calls = [args for name, args in run.tool_calls() if name == "mcp__figma__get_figma_data"]
    return {
        "mcp_get_figma_data": len(calls),
        "mcp_fileKey_benar": any(a.get("fileKey") == FILE_KEY for a in calls),
        "mcp_nodeId_format_api": any(":" in str(a.get("nodeId", "")) for a in calls),
        "mcp_nodeId_format_url_dicoba": any("-" in str(a.get("nodeId", "")) for a in calls),
        "view_image": run.called("view_image"),
        "screenshot_render": any(name == "code_check" and a.get("screenshot")
                                 for name, a in run.tool_calls()),
    }
