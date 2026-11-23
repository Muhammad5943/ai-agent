"""
Konteks deterministik untuk alur Figma → UI (revisi #5 F3,
xplan/revision-aj-bot-5-figma-mcp.md).

Dua hal yang dulu harus ditebak model, dan model lemah sering salah menebaknya:
  1. fileKey & node-id dari link Figma. URL memakai `node-id=12-345`, sedangkan API/MCP
     memakai `12:345`. Salah format = "node not found" lalu agent mengulang.
  2. Stack frontend proyek (React/Vue × Tailwind/Bootstrap/Materialize/MUI/Vuetify) dan
     DI MANA token desain seharusnya ditaruh. Tanpa ini model menulis warna hex langsung
     di setiap komponen, atau memasang library UI kedua.

Keduanya dihitung di sini dan dikirim sebagai blok `turn_extra` di giliran yang memuat
link Figma (bukan di system prompt — itu menjaga prefix cache, lihat core/permissions.py).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urlparse

_FIGMA_URL = re.compile(r"https?://(?:www\.)?figma\.com/(?:design|file|proto|board)/[^\s)>\]\"']+",
                        re.IGNORECASE)


@dataclass
class FigmaLink:
    url: str
    file_key: str
    node_id: str = ""      # format API: "12:345" ("" = seluruh file)
    kind: str = "design"


def parse_figma_links(text: str) -> list[FigmaLink]:
    links: list[FigmaLink] = []
    seen: set[tuple[str, str]] = set()
    for raw in _FIGMA_URL.findall(text or ""):
        url = raw.rstrip(".,;:")
        parsed = urlparse(url)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) < 2:
            continue
        kind, file_key = parts[0].lower(), parts[1]
        # /design/<file>/branch/<branchKey>/... → branch adalah file tersendiri di API.
        if len(parts) >= 4 and parts[2] == "branch":
            file_key = parts[3]
        node = (parse_qs(parsed.query).get("node-id") or [""])[0]
        node = unquote(node).replace("-", ":")
        key = (file_key, node)
        if key in seen:
            continue
        seen.add(key)
        links.append(FigmaLink(url=url, file_key=file_key, node_id=node, kind=kind))
    return links


# ------------------------------------------------------------------- stack

@dataclass
class FrontendStack:
    package_json: str = ""            # path relatif package.json yang dipakai
    framework: str = ""               # react | vue | next | nuxt | ""
    framework_version: str = ""
    ui: list[str] = field(default_factory=list)   # tailwind, bootstrap, materialize, mui, vuetify
    versions: dict[str, str] = field(default_factory=dict)
    token_files: list[str] = field(default_factory=list)  # file tempat token desain berada
    typescript: bool = False
    package_manager: str = ""          # bun | pnpm | yarn | npm
    pm_source: str = ""                # dari mana diketahui (lockfile, packageManager, README)
    scripts: dict[str, str] = field(default_factory=dict)
    deps_installed: bool = False       # node_modules sudah ada

    @property
    def project_dir(self) -> str:
        """Folder package.json, relatif workspace ('' = root)."""
        return os.path.dirname(self.package_json)

    @property
    def dev_script(self) -> str:
        return next((s for s in ("dev", "start", "serve") if s in self.scripts), "")

    @property
    def found(self) -> bool:
        return bool(self.framework or self.ui)


_UI_PACKAGES = (
    ("tailwind", ("tailwindcss",)),
    ("bootstrap", ("bootstrap", "react-bootstrap", "bootstrap-vue", "bootstrap-vue-next")),
    ("materialize", ("materialize-css", "@materializecss/materialize")),
    ("mui", ("@mui/material",)),
    ("vuetify", ("vuetify",)),
)

_TOKEN_FILE_GLOBS = (
    "tailwind.config.js", "tailwind.config.ts", "tailwind.config.cjs", "tailwind.config.mjs",
    "src/index.css", "src/main.css", "src/app.css", "src/styles.css", "src/style.css",
    "src/assets/main.css", "src/assets/base.css", "app/globals.css", "src/app/globals.css",
    "styles/globals.css", "assets/css/main.css",
    "src/scss/custom.scss", "src/styles/custom.scss", "src/assets/scss/custom.scss",
    "src/styles/_variables.scss", "src/scss/_variables.scss", "src/sass/_variables.scss",
    "src/theme.ts", "src/theme.js", "src/theme/index.ts", "src/theme/index.js",
    "src/plugins/vuetify.ts", "src/plugins/vuetify.js", "plugins/vuetify.ts", "plugins/vuetify.js",
)


def _find_package_json(workspace: str) -> str:
    """package.json di root, atau satu tingkat di bawah (monorepo sederhana: web/, frontend/)."""
    root = os.path.join(workspace, "package.json")
    if os.path.isfile(root):
        return "package.json"
    for sub in ("frontend", "web", "client", "app", "ui"):
        if os.path.isfile(os.path.join(workspace, sub, "package.json")):
            return os.path.join(sub, "package.json")
    return ""


# Urutan = prioritas bila beberapa lockfile ada sekaligus (sisa migrasi): lockfile bun/pnpm/
# yarn lebih spesifik daripada package-lock.json yang sering tercipta tak sengaja oleh npm.
_LOCKFILES = (("bun.lockb", "bun"), ("bun.lock", "bun"), ("pnpm-lock.yaml", "pnpm"),
              ("yarn.lock", "yarn"), ("package-lock.json", "npm"))
_README_PM = re.compile(r"\b(bun|pnpm|yarn|npm)\s+(?:install|i|run|add|dev)\b")


def detect_package_manager(workspace: str, project_dir: str, pkg: dict) -> tuple[str, str]:
    """
    (package manager, sumbernya). Kenapa perlu: eval s16 (23 Nov 2026) — README proyek
    menyebut `bun install`, agent memakai npm dan meninggalkan package-lock.json baru.
    """
    base = os.path.join(workspace, project_dir)
    for lock, pm in _LOCKFILES:
        if os.path.isfile(os.path.join(base, lock)):
            return pm, lock
    declared = str(pkg.get("packageManager") or "")
    if declared:
        return declared.split("@", 1)[0], f"packageManager: {declared}"
    for name in ("README.md", "readme.md", "README"):
        path = os.path.join(base, name)
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                m = _README_PM.search(f.read(20_000))
            if m:
                return m.group(1), f"README ({m.group(0)})"
    return "", ""


def detect_frontend_stack(workspace: str) -> FrontendStack:
    stack = FrontendStack()
    rel = _find_package_json(workspace)
    if not rel:
        return stack
    stack.package_json = rel
    try:
        with open(os.path.join(workspace, rel), "r", encoding="utf-8") as f:
            pkg = json.load(f)
    except (OSError, json.JSONDecodeError):
        return stack
    deps: dict[str, str] = {}
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        if isinstance(pkg.get(section), dict):
            deps.update({str(k): str(v) for k, v in pkg[section].items()})

    for name in ("next", "nuxt", "react", "vue"):
        if name in deps:
            stack.framework = name
            stack.framework_version = deps[name]
            break
    for ui, packages in _UI_PACKAGES:
        hit = next((p for p in packages if p in deps), None)
        if hit:
            stack.ui.append(ui)
            stack.versions[ui] = deps[hit]
    stack.typescript = "typescript" in deps
    if isinstance(pkg.get("scripts"), dict):
        stack.scripts = {str(k): str(v) for k, v in pkg["scripts"].items()}
    stack.package_manager, stack.pm_source = detect_package_manager(
        workspace, os.path.dirname(rel), pkg)
    stack.deps_installed = os.path.isdir(os.path.join(workspace, os.path.dirname(rel), "node_modules"))

    base = os.path.dirname(rel)
    for cand in _TOKEN_FILE_GLOBS:
        path = os.path.join(base, cand) if base else cand
        if os.path.isfile(os.path.join(workspace, path)):
            stack.token_files.append(path)
    return stack


def _major(version: str) -> int:
    m = re.search(r"\d+", version or "")
    return int(m.group()) if m else 0


def token_guidance(stack: FrontendStack) -> list[str]:
    """Di mana token desain (warna, tipografi, spacing, radius) seharusnya ditaruh."""
    out: list[str] = []
    for ui in stack.ui:
        if ui == "tailwind":
            if _major(stack.versions.get("tailwind", "")) >= 4:
                out.append("Tailwind v4: token di blok `@theme { --color-primary: ...; "
                           "--font-sans: ...; --spacing: ...; --radius-lg: ... }` pada CSS "
                           "utama, lalu pakai utility (`bg-primary`, `rounded-lg`).")
            else:
                out.append("Tailwind v3: token di `theme.extend` (colors, fontFamily, fontSize, "
                           "spacing, borderRadius, boxShadow) di tailwind.config, lalu pakai "
                           "utility. Nilai sekali pakai boleh `w-[312px]`, tapi warna/teks yang "
                           "berulang WAJIB jadi token.")
        elif ui == "bootstrap":
            out.append("Bootstrap: override variabel SCSS ($primary, $secondary, "
                       "$font-family-base, $font-size-base, $spacer, $border-radius) SEBELUM "
                       "`@import 'bootstrap/scss/bootstrap'`; tanpa SCSS pakai variabel CSS "
                       "`--bs-primary` dll. Pakai komponen/kelas Bootstrap (btn, card, row/col), "
                       "jangan tulis ulang grid.")
        elif ui == "materialize":
            out.append("Materialize: override variabel SCSS ($primary-color, $secondary-color, "
                       "$button-raised-background, ...) sebelum mengimpor materialize; tanpa "
                       "SCSS buat kelas tema sendiri di satu file CSS. Pakai komponen Materialize "
                       "(btn, card, input-field).")
        elif ui == "mui":
            out.append("MUI: token di `createTheme({ palette, typography, spacing, shape: "
                       "{ borderRadius } })` dan dipasang lewat `<ThemeProvider>`; komponen memakai "
                       "`sx`/`styled` yang merujuk theme (`theme.palette.primary.main`), bukan hex.")
        elif ui == "vuetify":
            out.append("Vuetify: token di `createVuetify({ theme: { themes: { light: { colors: "
                       "{ primary, secondary, ... } } } } })`; ukuran/spacing lewat kelas utilitas "
                       "Vuetify (pa-4, text-h5) dan props komponen (v-btn, v-card).")
    if not out:
        out.append("Tidak ada library UI terdeteksi: taruh token sebagai CSS custom properties "
                   "(`:root { --color-primary: ...; }`) di satu file CSS global, komponen merujuk "
                   "`var(--...)`. Jangan memasang library UI baru tanpa persetujuan user.")
    return out


def stack_lines(stack: FrontendStack, tool_names: list[str]) -> list[str]:
    """Baris stack + package manager + cara verifikasi; dipakai blok Figma & blok desain."""
    lines: list[str] = []
    if stack.found:
        ui = ", ".join(f"{u} {stack.versions.get(u, '')}".strip() for u in stack.ui) or "tanpa library UI"
        fw = f"{stack.framework} {stack.framework_version}".strip() or "framework tidak terdeteksi"
        lines.append(f"Stack proyek ({stack.package_json}): {fw}; UI: {ui}"
                     f"{'; TypeScript' if stack.typescript else ''}.")
    if stack.package_manager:
        lines.append(f"Package manager: {stack.package_manager} (dari {stack.pm_source}) — pakai "
                     f"`{stack.package_manager}` untuk install/run, JANGAN npm/yarn lain: itu "
                     f"membuat lockfile kedua.")
    if stack.package_json:
        state = "sudah ada" if stack.deps_installed else "BELUM ada (perlu install sekali)"
        lines.append(f"node_modules {state}.")
        if "dev_server" in tool_names and stack.dev_script:
            lines.append("Verifikasi tampilan: panggil `dev_server` SEKALI (menginstal dependency "
                         "bila perlu dan memberi URL), lalu `code_check(render_url=URL, "
                         "screenshot=true)`. Dev server memuat ulang perubahan sendiri — jangan "
                         "menyalakannya ulang setelah tiap edit, cukup render lagi.")
    return lines


def frontend_turn_block(workspace: str, tool_names: list[str]) -> str:
    """Blok singkat untuk giliran kategori 'design' tanpa link Figma. '' tanpa package.json."""
    stack = detect_frontend_stack(workspace)
    if not stack.package_json:
        return ""
    lines = ["=== KONTEKS FRONTEND (dihitung AJ-Bot) ==="] + stack_lines(stack, tool_names)
    if stack.token_files:
        lines.append("File token/tema yang sudah ada: " + ", ".join(stack.token_files))
    return "\n".join(lines)


def figma_turn_block(text: str, workspace: str, tool_names: list[str]) -> str:
    """
    Blok konteks untuk giliran yang memuat link Figma. '' bila tidak ada link.

    `tool_names`: nama tool di registry — dipakai untuk menyebut tool MCP yang benar, atau
    menyatakan terus terang bahwa MCP Figma belum aktif (supaya model tidak mengarang
    isi desain dari nama file).
    """
    links = parse_figma_links(text)
    if not links:
        return ""
    figma_tools = [n for n in tool_names if n.startswith("mcp__figma")]
    lines = ["=== KONTEKS FIGMA (dihitung AJ-Bot, bukan tebakan) ==="]
    for link in links:
        node = f", nodeId=\"{link.node_id}\"" if link.node_id else " (tanpa node-id: seluruh file)"
        lines.append(f"- fileKey=\"{link.file_key}\"{node}")
    if not figma_tools:
        lines.append(
            "MCP Figma BELUM AKTIF di proyek ini — isi desain tidak bisa dibaca. Jangan menebak "
            "tampilan dari link atau nama file. Minta user menjalankan `/init figma` (atau "
            "`aj-bot init --figma`) lalu mengisi FIGMA_API_KEY, atau melampirkan screenshot.")
    else:
        lines.append("Tool Figma tersedia: " + ", ".join(figma_tools))
        if any(n.endswith("get_figma_data") for n in figma_tools):
            lines.append("Ambil data dengan get_figma_data memakai fileKey & nodeId di atas "
                         "PERSIS (format nodeId dengan titik dua).")
    stack = detect_frontend_stack(workspace)
    if not stack.found:
        lines.append("Tidak ada package.json: anggap HTML/CSS/JS biasa kecuali user menyebut lain.")
    lines += stack_lines(stack, tool_names)
    if stack.token_files:
        lines.append("File token/tema yang sudah ada: " + ", ".join(stack.token_files))
    lines += [f"Token: {g}" for g in token_guidance(stack)]
    return "\n".join(lines)
