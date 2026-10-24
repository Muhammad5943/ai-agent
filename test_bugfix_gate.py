"""
Uji gerbang bug-fix dan dukungan Rust di code_check/run_tests.

Regresi nyata (24 Okt 2026, crate Rust): `code_check` melewati file .rs ("tipe file tidak
diperiksa") tetapi tetap dihitung LULUS, dan tidak ada yang memaksa agent menjalankan test
sebelum menutup giliran untuk permintaan "project ini ngebug".
"""

import os
import shutil
import subprocess
import tempfile

import pytest

from core.agent import CodingAgent, verification_outcome
from test_agent_loop import StubProvider
from tools import get_default_registry
from tools.debug_tools import CodeCheckTool
from tools.test_runner import RunTestsTool


@pytest.fixture
def py_ws():
    path = tempfile.mkdtemp(prefix="ajbot_bugfix_")
    with open(os.path.join(path, "modul.py"), "w", encoding="utf-8") as f:
        f.write("def tambah(a, b):\n    return a - b\n")
    with open(os.path.join(path, "test_modul.py"), "w", encoding="utf-8") as f:
        f.write("from modul import tambah\n\ndef test_tambah():\n    assert tambah(2, 3) == 5\n")
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _edit():
    return {"tool_calls": [
        {"id": "r1", "name": "read_file", "arguments": {"relative_path": "modul.py"}},
        {"id": "e1", "name": "edit_file", "arguments": {
        "relative_path": "modul.py", "old_string": "return a - b", "new_string": "return a + b"}}]}


def _nudges(provider) -> list[str]:
    return [
        m["content"] for call in provider.calls for m in call
        if m.get("role") == "user" and "User melaporkan bug" in str(m.get("content"))
    ]


# ------------------------------------------------------------- deteksi niat

@pytest.mark.parametrize("text,expected", [
    ("project ini ngebug", True),
    ("tolong perbaiki error di login", True),
    ("cargo test gagal terus", True),
    ("sebutkan bug di file ini", False),
    ("kenapa error?", False),
    ("buat aplikasi toko online", False),
])
def test_deteksi_permintaan_bugfix(text, expected):
    assert CodingAgent._is_bugfix_request([{"role": "user", "content": text}]) is expected


# ------------------------------------------------------------- gerbang

def test_bugfix_tidak_boleh_selesai_tanpa_test_lulus(py_ws):
    provider = StubProvider([
        _edit(),
        {"content": "Bug sudah diperbaiki."},
        {"tool_calls": [{"id": "c1", "name": "code_check", "arguments": {"paths": "modul.py"}}]},
        {"content": "code_check bersih, selesai."},   # statis saja — belum ada test
        {"tool_calls": [{"id": "t1", "name": "run_tests", "arguments": {}}]},
        {"content": "Test lulus, bug terperbaiki."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": "project ini ngebug"}], model="stub",
              workspace_path=py_ws, max_iterations=15)

    assert _nudges(provider), "gerbang bug-fix tidak pernah menuntut test"
    assert "run_tests" in agent.last_stats["tools_used"]
    assert agent.last_stats["tested"] is True


def test_bugfix_tidak_loop_bila_model_tidak_menjalankan_apa_pun(py_ws):
    """Model yang terus membalas teks tanpa tool harus dibiarkan berhenti, bukan didorong terus."""
    provider = StubProvider([_edit(), {"content": "Sudah saya perbaiki."}])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": "perbaiki bug di modul.py"}], model="stub",
              workspace_path=py_ws, max_iterations=30)

    assert len(_nudges(provider)) <= 1
    assert len(provider.calls) < 8, f"model dipanggil {len(provider.calls)}x — loop"


def test_test_gagal_terus_didorong_terbatas(py_ws):
    """Test yang terus gagal: didorong berkali-kali selama ada kemajuan, tetapi ada batasnya."""
    provider = StubProvider([
        {"tool_calls": [{"id": "t", "name": "run_tests", "arguments": {}}]},
        {"content": "Masih gagal."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": "fix test gagal"}], model="stub",
              workspace_path=py_ws, max_iterations=40)
    nudges = _nudges(provider)
    assert nudges and "MASIH GAGAL" in nudges[0]
    assert len(provider.calls) < 40


def test_permintaan_bukan_bugfix_tidak_ditahan(py_ws):
    provider = StubProvider([{"content": "Ada satu bug: tambah() mengurangi."}])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": "sebutkan bug di modul.py"}], model="stub",
              workspace_path=py_ws, max_iterations=5)
    assert len(provider.calls) == 1


# ------------------------------------------------------------- putusan code_check

def test_code_check_tanpa_file_diperiksa_bukan_bukti():
    result = ("HASIL CODE CHECK\n\nDilewati: a.xyz (tipe file tidak diperiksa)\n\n"
              "Ringkasan: TIDAK ADA file yang diperiksa — semua dilewati")
    assert verification_outcome("code_check", result) is None


# ------------------------------------------------------------- Rust

needs_cargo = pytest.mark.skipif(not shutil.which("cargo"), reason="cargo tidak terpasang")


@pytest.fixture
def crate():
    path = tempfile.mkdtemp(prefix="ajbot_crate_")
    subprocess.run(["cargo", "init", "--lib", "-q", "--vcs", "none", "--name", "uji"],
                   cwd=path, check=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _write(crate_dir, body):
    with open(os.path.join(crate_dir, "src", "lib.rs"), "w", encoding="utf-8") as f:
        f.write(body)


@needs_cargo
def test_code_check_menangkap_error_tipe_rust(crate):
    _write(crate, 'pub fn f() -> u32 { "x" }\n')
    result = CodeCheckTool().execute(crate, paths="src/lib.rs")
    assert "E0308" in result
    assert verification_outcome("code_check", result) == "fail"


@needs_cargo
def test_code_check_menangkap_sintaks_rust(crate):
    _write(crate, "pub fn f() -> u32 { let x = ; }\n")
    result = CodeCheckTool().execute(crate, paths="src/lib.rs")
    assert "SINTAKS RUSAK" in result


@needs_cargo
def test_run_tests_cargo(crate):
    _write(crate, "pub fn tambah(a: u32, b: u32) -> u32 { a - b }\n"
                  "#[cfg(test)] mod t { #[test] fn ok() { assert_eq!(super::tambah(3, 2), 5); } }\n")
    result = RunTestsTool().execute(crate)
    assert verification_outcome("run_tests", result) == "fail"

    _write(crate, "pub fn tambah(a: u32, b: u32) -> u32 { a + b }\n"
                  "#[cfg(test)] mod t { #[test] fn ok() { assert_eq!(super::tambah(3, 2), 5); } }\n")
    assert verification_outcome("run_tests", RunTestsTool().execute(crate)) == "pass"
    # Filter yang tidak cocok dengan test mana pun bukan bukti.
    assert verification_outcome("run_tests", RunTestsTool().execute(crate, scope="tidak_ada")) is None


# ------------------------------------------------------------- rem keras streak gagal

def test_edit_gagal_beruntun_dengan_argumen_beda_dihentikan(py_ws):
    """Variasi argumen tidak boleh membuat edit gagal berputar sampai iterasi habis."""
    script = [{"tool_calls": [
        {"id": "r", "name": "read_file", "arguments": {"relative_path": "modul.py"}}]}]
    for i in range(20):
        script.append({"tool_calls": [{"id": f"e{i}", "name": "edit_file", "arguments": {
            "relative_path": "modul.py", "old_string": f"x{i}", "new_string": f"x{i}"}}]})
    provider = StubProvider(script)
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    history = agent.run(messages=[{"role": "user", "content": "ubah modul"}], model="stub",
                        workspace_path=py_ws, max_iterations=50)
    assert len(provider.calls) <= 11, f"model dipanggil {len(provider.calls)}x"
    assert "menghentikan giliran" in history[-1]["content"]


# ------------------------------------------------------------- jangan hapus proyek

@pytest.mark.parametrize("command", [
    "rm -rf /home/u/toko && mkdir /home/u/toko",
    "rm -rf .",
    "rm -rf *",
    "cd src && rm -rf ..",
])
def test_menghapus_seluruh_proyek_ditolak(command):
    from core.shell_policy import classify_shell
    assert "SELURUH folder proyek" in (classify_shell(command, "/home/u/toko") or "")


@pytest.mark.parametrize("command", ["rm -rf target", "rm src/lib.rs", "rm -f toko.db"])
def test_menghapus_sebagian_proyek_tetap_boleh(command):
    from core.shell_policy import classify_shell
    assert classify_shell(command, "/home/u/toko") is None


def test_rustfmt_bukan_error_parser_bukan_sintaks_rusak(tmp_path):
    from tools.syntax_check import rust_syntax_error
    f = tmp_path / "lib.rs"
    f.write_text("mod belum_ada;\npub fn f() {}\n")
    assert rust_syntax_error(str(f)) is None
