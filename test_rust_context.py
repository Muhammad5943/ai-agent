"""Revisi #8 F3: blok konteks Rust dari Cargo.toml/Cargo.lock."""

import os

from core.rust_context import locked_versions, rust_turn_block, workspace_members

SC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evals", "scenarios")


def _lock(*pkgs):
    return "version = 4\n\n" + "\n".join(
        f'[[package]]\nname = "{n}"\nversion = "{v}"\nsource = "registry+x"\n' for n, v in pkgs)


def test_bukan_proyek_rust_kosong(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    assert rust_turn_block(str(tmp_path)) == ""


def test_versi_dioxus_dari_lockfile_bukan_dari_cargo_toml(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "fe"\n[dependencies]\ndioxus = "0.5"\n')
    (tmp_path / "Cargo.lock").write_text(_lock(("dioxus", "0.5.6"), ("fe", "0.1.0")))
    blok = rust_turn_block(str(tmp_path))
    assert "Dioxus 0.5.6 terkunci" in blok and "use_signal" in blok
    assert "render!" not in blok, "catatan render! hanya untuk 0.6"
    assert "dioxus_ssr" not in blok, "petunjuk SSR hanya bila dioxus-ssr ada"


def test_workspace_dan_actix(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[workspace]\nmembers = ["shared", "backend"]\n')
    (tmp_path / "Cargo.lock").write_text(_lock(("actix-web", "4.18.1")))
    blok = rust_turn_block(str(tmp_path))
    assert "anggota: shared, backend" in blok and "--workspace" in blok
    assert "actix_web::test::init_service" in blok
    assert workspace_members((tmp_path / "Cargo.toml").read_text()) == ["shared", "backend"]


def test_tanpa_lockfile_diberi_tahu(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "x"\n')
    assert "Belum ada Cargo.lock" in rust_turn_block(str(tmp_path))
    assert locked_versions(str(tmp_path)) == {}


def test_skenario_eval_mendapat_blok_yang_sesuai():
    s27 = rust_turn_block(os.path.join(SC, "s27_dioxus_generate", "workspace"))
    assert "Dioxus 0.6.3" in s27 and "dioxus_ssr::render" in s27
    s29 = rust_turn_block(os.path.join(SC, "s29_rust_cli_generate", "workspace"))
    assert "CARGO_BIN_EXE_" in s29 and "Dioxus" not in s29


def test_blok_tidak_membocorkan_jawaban_skenario():
    """Blok berlaku untuk semua proyek Rust; tidak boleh berisi akar masalah s25/s26/s28 atau aturan s27/s29."""
    for name in ("s25_actix_shared_state", "s26_rust_borrow_clone", "s27_dioxus_generate",
                 "s28_rust_workspace_contract", "s29_rust_cli_generate"):
        blok = rust_turn_block(os.path.join(SC, name, "workspace")).lower()
        for bocor in ("app_data", "mutex", "web::data", "clone", "iter_mut", "f64", "i64", "ppn",
                      "diskon", "malam", "exit code", "--top", "dibulatkan"):
            assert bocor not in blok, f"{name}: '{bocor}'"
