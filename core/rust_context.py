"""
Konteks proyek Rust yang dihitung AJ-Bot dari Cargo.toml/Cargo.lock (revisi #8 F3).

Kenapa blok mekanis, bukan skill bertrigger: user menulis "buatkan komponen ringkasan
booking" tanpa kata Rust/Dioxus (prompt s27), jadi skill yang dipilih dari teks tidak
pernah aktif. Sinyal yang andal ada di proyeknya: Cargo.toml di root dan versi yang
TERKUNCI di Cargo.lock. Proyek user sendiri memakai Dioxus 0.5 (todo_rust) dan 0.6
(skyhotel), dan frontend skyhotel tidak compile karena masih memakai `render!` dari versi lama.

Isi blok berasal dari kegagalan baseline yang terukur (xplan revisi #8):
- `cargo build --release` diulang untuk verifikasi (s29 Ultra: 4x) — build penuh, lambat.
- Satu perintah per kasus perilaku (s29 Ultra: 14 panggilan) → 30 iterasi habis.
- Endpoint actix diverifikasi dengan `cargo run &` + curl POST (ditolak policy) → timeout s28.
- Props yang ditetapkan user diganti (s27 Ultra) → kontrak pemanggil/test patah.
"""

from __future__ import annotations

import os
import re

# Crate yang versinya mengubah cara menulis kode atau cara menguji.
_KEY_CRATES = ("actix-web", "axum", "dioxus", "dioxus-ssr", "leptos", "yew", "tokio",
               "sqlx", "diesel", "sea-orm", "clap", "serde")

_PKG_RE = re.compile(r'^\[\[package\]\]\s*\nname = "([^"]+)"\s*\nversion = "([^"]+)"', re.M)


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def locked_versions(workspace: str) -> dict[str, list[str]]:
    """crate → versi terkunci (bisa lebih dari satu) dari Cargo.lock di root."""
    out: dict[str, list[str]] = {}
    for name, ver in _PKG_RE.findall(_read(os.path.join(workspace, "Cargo.lock"))):
        out.setdefault(name, []).append(ver)
    return out


def workspace_members(manifest: str) -> list[str]:
    m = re.search(r"^\[workspace\].*?^members\s*=\s*\[(.*?)\]", manifest, re.S | re.M)
    return re.findall(r'"([^"]+)"', m.group(1)) if m else []


def _major_minor(ver: str) -> tuple[int, int]:
    parts = (ver.split(".") + ["0", "0"])[:2]
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return 0, 0


def _dioxus_lines(ver: str, has_ssr: bool) -> list[str]:
    mm = _major_minor(ver)
    lines = [f"- Dioxus {ver} terkunci: tulis API versi ini, jangan menyalin contoh versi lain."]
    if mm >= (0, 5):
        lines.append("  Komponen `#[component] fn Nama(prop: T) -> Element` + `rsx!`, state `use_signal`; "
                     "TIDAK ada `cx: Scope`, `use_state(cx, …)`, `cx.render` (itu ≤0.4).")
    if mm >= (0, 6):
        lines.append("  Makro `render!` sudah tidak ada di 0.6 — pakai `rsx!`.")
    if has_ssr:
        lines.append("  Uji render di `cargo test`: `VirtualDom::new_with_props(C, CProps{..})`, "
                     "`dom.rebuild_in_place()`, `dioxus_ssr::render(&dom)`. EventHandler/hook hanya "
                     "bisa dibuat di dalam komponen → bungkus dengan komponen harness kecil.")
    return lines


def rust_turn_block(workspace: str) -> str:
    """Blok konteks untuk proyek dengan Cargo.toml di root. '' bila bukan proyek Rust."""
    manifest = _read(os.path.join(workspace, "Cargo.toml"))
    if not manifest:
        return ""
    locked = locked_versions(workspace)
    lines = ["=== KONTEKS RUST (dihitung AJ-Bot dari Cargo.toml/Cargo.lock) ==="]
    members = workspace_members(manifest)
    if members:
        lines.append(f"Workspace cargo, anggota: {', '.join(members)}. Mengubah tipe/fungsi di satu "
                     "anggota bisa mematahkan anggota lain — cek dengan `cargo check --workspace`.")
    keys = [f"{c} {'/'.join(locked[c])}" for c in _KEY_CRATES if c in locked]
    if keys:
        lines.append("Versi terkunci: " + ", ".join(keys))
    elif not os.path.isfile(os.path.join(workspace, "Cargo.lock")):
        lines.append("Belum ada Cargo.lock — versi crate belum terkunci.")

    if "dioxus" in locked:
        lines += _dioxus_lines(locked["dioxus"][-1], "dioxus-ssr" in locked)
    if "actix-web" in locked:
        lines.append("- Endpoint actix diuji di `cargo test` dengan `actix_web::test::init_service(App::new()…)` "
                     "+ `TestRequest` — tidak perlu menjalankan server atau curl.")
    lines += [
        "- Verifikasi pakai `cargo check` / `cargo test` (profil debug). JANGAN `--release` untuk "
        "verifikasi: build ulang penuh dan lambat.",
        "- Banyak kasus perilaku → tulis SATU test (tests/*.rs) atau satu skrip, bukan satu perintah per "
        "kasus. Binary/CLI: test integrasi dengan `std::process::Command::new(env!(\"CARGO_BIN_EXE_<nama>\"))`.",
        "- Nama, props, signature, dan format output yang ditulis user adalah kontrak: implementasikan "
        "persis. Kalau desain lain menurut Anda lebih baik, sebutkan di jawaban — jangan diganti diam-diam.",
    ]
    return "\n".join(lines)
