"""
Revisi #7 — debugging poliglot: Java, Flutter/Dart, Rust, PHP.

Bagian yang butuh toolchain (javac, dart, flutter, php, cargo) dilewati bila alatnya tidak
terpasang; logika penguraian (frame, error, hipotesis, deteksi runner) selalu diuji.
"""

import os
import shutil
import subprocess

import pytest

from tools import claim_gate
from tools.debug_tools import (
    CodeCheckTool,
    cargo_check_errors,
    _extract_error,
    _hypotheses,
    _parse_frames,
    _resolve_frame_path,
)
from tools.syntax_check import check_file, checker_available
from tools.test_runner import RunTestsTool

HERE = os.path.dirname(os.path.abspath(__file__))
SCEN = os.path.join(HERE, "evals", "scenarios")


def _prompt(name: str) -> str:
    return open(os.path.join(SCEN, name, "prompt.txt"), encoding="utf-8").read()


def _write(root, rel, text):
    path = os.path.join(str(root), rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


needs = lambda tool: pytest.mark.skipif(not shutil.which(tool), reason=f"{tool} tidak terpasang")  # noqa: E731


# ------------------------------------------------------------ error & hipotesis

@pytest.mark.parametrize("scenario,error_part,hyp_part", [
    ("s21_java_npe", "java.lang.NullPointerException", "Nilai null dipakai sebagai objek"),
    ("s22_flutter_null", "Null check operator used on a null value", "Operator `!`"),
    ("s23_rust_panic", "panic: attempt to divide by zero", "Aritmetika pada nilai"),
    ("s24_php_typeerror", "must be of type string, null given", "Tipe argumen salah"),
])
def test_error_dan_hipotesis_per_bahasa(scenario, error_part, hyp_part):
    err = _extract_error(_prompt(scenario))
    assert error_part in err
    assert any(hyp_part in h for h in _hypotheses(err))


def test_hipotesis_tidak_membocorkan_jawaban_skenario():
    """Hipotesis harus umum — bukan akar masalah yang ditanam di s22/s23/s24."""
    for scenario in ("s22_flutter_null", "s23_rust_panic", "s24_php_typeerror"):
        text = " ".join(_hypotheses(_extract_error(_prompt(scenario)))).lower()
        for leak in ("huruf besar", "uppercase", "pemisah ribuan", "bom", "excel"):
            assert leak not in text, (scenario, leak)


def test_java_caused_by_terakhir_jadi_error_dan_frame_terdalam():
    trace = ('Exception in thread "main" java.lang.RuntimeException: gagal memuat\n'
             "\tat shop.App.main(App.java:12)\n"
             'Caused by: java.lang.NumberFormatException: For input string: "x"\n'
             "\tat java.base/java.lang.Integer.parseInt(Integer.java:661)\n"
             "\tat shop.Parser.qty(Parser.java:20)\n")
    assert _extract_error(trace).startswith("java.lang.NumberFormatException")
    frames, style = _parse_frames(trace)
    assert style == "js" and frames[0].raw_path == "Parser.java"


def test_python_tetap_seperti_sebelumnya():
    trace = ('Traceback (most recent call last):\n  File "main.py", line 7, in <module>\n'
             '    x()\nTypeError: \'NoneType\' object is not subscriptable\n')
    frames, style = _parse_frames(trace)
    assert style == "python" and frames[0].raw_path == "main.py"
    assert "NoneType" in _extract_error(trace)


# ---------------------------------------------------------------------- frame

def test_frame_dart_package_dipetakan_ke_lib(tmp_path):
    _write(tmp_path, "lib/models/cart.dart", "class Cart {}\n")
    frames, style = _parse_frames(_prompt("s22_flutter_null"))
    assert style == "js"
    assert frames[0].raw_path == "package:kasir/models/cart.dart" and frames[0].line == 20
    _resolve_frame_path(str(tmp_path), frames[0], {})
    assert frames[0].abs_path == str(tmp_path / "lib/models/cart.dart")
    lib = [f for f in frames if f.raw_path.startswith(("dart:", "package:flutter/"))]
    for f in lib:
        _resolve_frame_path(str(tmp_path), f, {})
        assert not f.in_project


def test_frame_rust_panic_dan_backtrace():
    trace = _prompt("s23_rust_panic") + (
        "stack backtrace:\n   0: __rustc::rust_begin_unwind\n"
        "             at /rustc/abc/library/std/src/panicking.rs:697:5\n"
        "   3: kas::report::average\n             at ./src/report.rs:8:5\n"
        "   4: kas::main\n             at ./src/main.rs:8:31\n")
    frames, _ = _parse_frames(trace)
    got = [(f.raw_path, f.line) for f in frames]
    assert got[0] == ("src/report.rs", 8)
    assert ("./src/main.rs", 8) in got
    assert ("./src/report.rs", 8) not in got          # duplikat lokasi panic dibuang
    assert next(f for f in frames if f.raw_path == "./src/main.rs").func == "kas::main"


def test_frame_php_dari_server_dipetakan_lewat_akhiran_path(tmp_path):
    _write(tmp_path, "src/CustomerRepository.php", "<?php\n")
    _write(tmp_path, "src/InvoiceService.php", "<?php\n")
    frames, _ = _parse_frames(_prompt("s24_php_typeerror"))
    # 'defined in' (tempat dilempar) lebih dulu daripada 'called in'
    assert frames[0].raw_path.endswith("CustomerRepository.php") and frames[0].line == 16
    assert frames[1].raw_path.endswith("InvoiceService.php") and frames[1].line == 13
    _resolve_frame_path(str(tmp_path), frames[0], {})
    assert frames[0].abs_path == str(tmp_path / "src/CustomerRepository.php")


# ---------------------------------------------------------------- sintaks (nol tuduhan palsu)

@needs("javac")
def test_java_sintaks_tanpa_tuduhan_dependency(tmp_path):
    good = _write(tmp_path, "Good.java", "package app;\nimport org.springframework.web.bind.annotation.RestController;\n"
                  "@RestController\npublic class Good { int f() { return Missing.call(1); } }\n")
    bad = _write(tmp_path, "Bad.java", "package app;\npublic class Bad {\n  int f() {\n    int x = 1\n    return x;\n  }\n}\n")
    assert check_file(good) is None
    assert "';' expected" in (check_file(bad) or "")


@needs("dart")
def test_dart_hanya_error_sintaksis_tanpa_pub_get(tmp_path):
    ok = _write(tmp_path, "ok.dart", "import 'package:tidak_ada/x.dart';\nint f() => 1;\n")
    bad = _write(tmp_path, "bad.dart", "int f() {\n  var x = 1\n  return x;\n}\n")
    assert check_file(ok) is None
    assert "Expected to find ';'" in (check_file(bad) or "")


@needs("php")
def test_php_lint(tmp_path):
    ok = _write(tmp_path, "ok.php", "<?php\nuse Illuminate\\Support\\Facades\\DB;\nfunction g(){ return DB::table('x')->get(); }\n")
    bad = _write(tmp_path, "bad.php", "<?php\nfunction f() {\n  $x = 1\n  return $x;\n}\n")
    assert check_file(ok) is None
    err = check_file(bad) or ""
    assert "syntax error" in err and err.count("syntax error") == 1


def test_checker_available_sesuai_alat():
    for ext, tool in ((".java", "javac"), (".dart", "dart"), (".php", "php")):
        assert checker_available(ext) == bool(shutil.which(tool))


# --------------------------------------------------------- code_check semantik

@needs("javac")
def test_code_check_java_tanpa_build_tool_menangkap_salah_tipe(tmp_path):
    _write(tmp_path, "src/shop/A.java", "package shop;\npublic class A { public static long f() { return 1; } }\n")
    _write(tmp_path, "src/shop/B.java", "package shop;\npublic class B { String g() { return A.f(); } }\n")
    out = CodeCheckTool().execute(str(tmp_path), paths="src/shop/B.java")
    assert "[BUG] javac" in out and "B.java:2" in out


@needs("javac")
def test_code_check_java_dependency_hilang_hanya_info(tmp_path):
    _write(tmp_path, "src/app/C.java", "package app;\nimport org.example.lib.Thing;\n"
                                       "public class C { Thing t; }\n")
    out = CodeCheckTool().execute(str(tmp_path), paths="src/app/C.java")
    assert "[BUG]" not in out and "Info:" in out and "dependency" in out


@needs("dart")
def test_code_check_dart_tanpa_pub_get_tidak_dihitung_bermasalah(tmp_path):
    _write(tmp_path, "pubspec.yaml", "name: x\nenvironment:\n  sdk: '>=3.0.0 <4.0.0'\n")
    _write(tmp_path, "lib/a.dart", "import 'package:x/b.dart';\nint f() => g();\n")
    out = CodeCheckTool().execute(str(tmp_path), paths="lib/a.dart")
    assert "[BUG]" not in out and "semua bersih" in out and "pub get" in out


@needs("flutter")
def test_code_check_dart_dengan_pub_get_menangkap_salah_tipe(tmp_path):
    src = os.path.join(SCEN, "s22_flutter_null", "workspace")
    ws = tmp_path / "ws"
    shutil.copytree(src, ws)
    subprocess.run(["flutter", "pub", "get", "--offline"], cwd=ws, capture_output=True, timeout=300)
    p = ws / "lib/models/cart.dart"
    p.write_text(p.read_text().replace("var sum = 0;", "String sum = 0;"))
    out = CodeCheckTool().execute(str(ws), paths="lib/models/cart.dart")
    assert "[BUG] dart analyze" in out and "invalid_assignment" in out


# ---------------------------------------------------------------- run_tests

@pytest.mark.parametrize("files,expected", [
    ({"pubspec.yaml": "name: a\ndependencies:\n  flutter:\n    sdk: flutter\n"}, "flutter test"),
    ({"pubspec.yaml": "name: a\n"}, "dart test"),
    ({"gradlew": "#!/bin/sh\n", "build.gradle": ""}, "./gradlew test --offline -q"),
    ({"mvnw": "#!/bin/sh\n", "pom.xml": "<project/>"}, "./mvnw -o -q test"),
    ({"artisan": "", "vendor/bin/phpunit": ""}, "php artisan test"),
    ({"vendor/bin/pest": ""}, "vendor/bin/pest"),
    ({"vendor/bin/phpunit": ""}, "vendor/bin/phpunit"),
])
def test_runner_poliglot(tmp_path, files, expected):
    if expected.startswith(("flutter", "dart")) and not shutil.which(expected.split()[0]):
        pytest.skip("toolchain tidak terpasang")
    for rel, text in files.items():
        _write(tmp_path, rel, text)
    assert RunTestsTool()._build_command(str(tmp_path), "", "")[2] == expected


def test_runner_flutter_menang_atas_skrip_bantu_bernama_test(tmp_path):
    """pos_flutter nyata: skrip `fix_e2e_test.py` di root membuatnya dikira proyek pytest."""
    if not shutil.which("flutter"):
        pytest.skip("flutter tidak terpasang")
    _write(tmp_path, "pubspec.yaml", "name: a\ndependencies:\n  flutter:\n    sdk: flutter\n")
    _write(tmp_path, "fix_e2e_test.py", "print('bantu')\n")
    assert RunTestsTool()._build_command(str(tmp_path), "", "")[2] == "flutter test"


def test_runner_proyek_python_tetap_pytest(tmp_path):
    _write(tmp_path, "pyproject.toml", "[project]\nname='x'\n")
    _write(tmp_path, "pubspec.yaml", "name: a\n")           # campuran: konfigurasi pytest menang
    assert "pytest" in RunTestsTool()._build_command(str(tmp_path), "", "")


# ------------------------------------------------------------- gerbang klaim

def test_gerbang_klaim_mengenali_sumber_java_dart(tmp_path):
    _write(tmp_path, "src/A.java", "int limit = Math.min(Integer.parseInt(q) + 1, 100);\n")
    claims = ["`Math.min(NaN, 100)` → `NaN`"]
    assert "src/A.java:1" in claim_gate.locate(claims, str(tmp_path))[claims[0]][0]


@pytest.mark.parametrize("cmd,blocked", [
    ("flutter pub add http", True), ("dart pub upgrade", True), ("cargo add serde", True),
    ("flutter test", False), ("cargo test", False), ("flutter pub get", False),
])
def test_gerbang_install_poliglot(cmd, blocked):
    assert bool(claim_gate.install_block("analyze", "run_terminal_command", {"command": cmd},
                                         "tolong review")) is blocked


# ------------------------------------------- revisi #8: cargo check di workspace cargo

def _cargo_ws(root):
    _write(root, "Cargo.toml", '[workspace]\nmembers = ["core", "app", "tool"]\nresolver = "2"\n')
    for name, deps in (("core", ""), ("app", 'core = { path = "../core" }\n'),
                       ("tool", 'core = { path = "../core" }\n')):
        _write(root, f"{name}/Cargo.toml",
               f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n{deps}')
    _write(root, "core/src/lib.rs", "pub fn price() -> i64 { 10 }\n")
    _write(root, "app/src/lib.rs", "pub fn total() -> i64 { core::price() * 2 }\n")
    _write(root, "tool/src/lib.rs", "pub fn label() -> String { format!(\"{}\", core::price()) }\n")
    subprocess.run(["cargo", "generate-lockfile", "--offline"], cwd=root, capture_output=True)


@needs("cargo")
def test_code_check_rust_ubah_crate_shared_melaporkan_pemakai_yang_patah(tmp_path):
    """Kontrak berubah di `core`; `app` patah. Dulu cargo jalan di core/ saja → 'bersih'."""
    _cargo_ws(tmp_path)
    _write(tmp_path, "core/src/lib.rs", "pub fn price() -> f64 { 10.0 }\n")
    out = CodeCheckTool().execute(str(tmp_path), paths="core/src/lib.rs")
    assert "app/src/lib.rs" in out and "error[E0" in out, out
    assert "anggota workspace" in out and "1 temuan" in out, out


@needs("cargo")
def test_code_check_rust_keep_going_menampilkan_semua_crate_yang_gagal(tmp_path):
    """Dua anggota gagal sendiri-sendiri: tanpa --keep-going satu bisa tersembunyi."""
    _cargo_ws(tmp_path)
    _write(tmp_path, "app/src/lib.rs", "pub fn total() -> i64 { \"x\" }\n")
    _write(tmp_path, "tool/src/lib.rs", "pub fn label() -> String { 5 }\n")
    errors, note = cargo_check_errors(str(tmp_path))
    assert note == ""
    assert any(e.startswith("app/src/lib.rs") for e in errors), errors
    assert any(e.startswith("tool/src/lib.rs") for e in errors), errors


@needs("cargo")
def test_code_check_rust_workspace_bersih_tanpa_temuan(tmp_path):
    _cargo_ws(tmp_path)
    out = CodeCheckTool().execute(str(tmp_path), paths="core/src/lib.rs,app/src/lib.rs")
    assert "cargo check" not in out, out
