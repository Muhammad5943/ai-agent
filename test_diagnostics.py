"""Uji ringkasan error compiler/test untuk output run_terminal_command yang gagal."""

import os

import pytest

from core.activity_log import TurnRecorder
from tools.diagnostics import parse, summarize
from tools.terminal_tools import RunTerminalCommandTool

WS = "/home/u/todo_rust"

# Dipotong dari output nyata di screenshot (18 Okt 2026): dua crate, tiga error.
CARGO = """\
   Compiling backend v0.1.0 (/home/u/todo_rust/backend)
warning: unused import: `params`
 --> backend/src/db.rs:3:5
  |
3 | use rusqlite::params;
  |     ^^^^^^^^^^^^^^^^

error: Expected Ident or Expression
   --> frontend/src/lib.rs:199:5
    |
199 | /     rsx! {
286 | |     }
    | |_____^

error: Lifetimes are not supported in components
   --> frontend/src/lib.rs:290:12
    |
290 | fn TodoItem<
    |            ^

error[E0599]: the method `map` exists for struct `Vec<_>`, but its trait bounds were not satisfied
  --> backend/src/repository.rs:71:28
   |
71 |         let todo = results.map(|row| Self::map_row(row.expect("Failed to get row"))).next();
   |                            ^^^
  ::: /home/u/.rustup/toolchains/stable/lib/rustlib/src/rust/library/alloc/src/vec/mod.rs:438:1
   |
438 | pub struct Vec<T, A: Allocator = Global> {

error: could not compile `frontend` (lib) due to 2 previous errors
error: aborting due to 1 previous error
"""


def test_cargo_dikelompokkan_per_file_tanpa_noise():
    diags = parse(CARGO, WS)
    errors = [d for d in diags if d.severity == "error"]
    assert [(d.file, d.line) for d in errors] == [
        ("frontend/src/lib.rs", 199),
        ("frontend/src/lib.rs", 290),
        ("backend/src/repository.rs", 71),
    ]
    assert errors[2].code == "E0599"
    assert not any("rustlib" in d.file or "could not compile" in d.message for d in diags)

    teks = summarize(CARGO, WS)
    assert "3 error di 2 file (+1 warning" in teks
    assert "2 bagian proyek: backend, frontend" in teks
    assert "baris 71:28 [E0599]" in teks
    assert "perbaiki 'frontend/src/lib.rs' saja dulu" in teks


def test_tsc_dua_format():
    out = (
        "src/app.ts(12,5): error TS2322: Type 'string' is not assignable to type 'number'.\n"
        "src/util.ts:3:1 - error TS2304: Cannot find name 'foo'.\n"
    )
    diags = parse(out, WS)
    assert [(d.file, d.line, d.code) for d in diags] == [
        ("src/app.ts", 12, "TS2322"), ("src/util.ts", 3, "TS2304")]


def test_gcc_dan_go():
    out = (
        "main.c:10:3: error: 'x' undeclared (first use in this function)\n"
        "./cmd/main.go:5:2: undefined: Foo\n"
        "README.md:3: ini bukan error, cuma output grep\n"
    )
    files = [(d.file, d.line) for d in parse(out, WS)]
    assert files == [("main.c", 10), ("cmd/main.go", 5)]


def test_pytest_dan_traceback_python():
    out = (
        'Traceback (most recent call last):\n'
        f'  File "{WS}/app/main.py", line 8, in <module>\n'
        '    run()\n'
        '  File "/usr/lib/python3.12/site-packages/x/core.py", line 99, in run\n'
        '    raise ValueError("bad")\n'
        'ValueError: bad\n'
        "FAILED tests/test_api.py::test_create - AssertionError: 404 != 201\n"
    )
    diags = parse(out, WS)
    assert ("app/main.py", 8) == (diags[0].file, diags[0].line)
    assert diags[0].message == "ValueError: bad"
    assert diags[1].file == "tests/test_api.py" and "test_create" in diags[1].message


def test_tanpa_error_dikenali_tidak_ada_ringkasan():
    assert summarize("make: *** [all] Error 2\n", WS) == ""
    assert summarize("warning: unused\n --> a.rs:1:1\n", WS) == ""


@pytest.fixture
def ws(tmp_path):
    return str(tmp_path)


def test_run_terminal_command_menaruh_ringkasan_di_depan(ws):
    path = os.path.join(ws, "out.txt")
    with open(path, "w") as f:
        # Error terakhir diletakkan setelah ~40 KB sampah supaya jatuh di bagian
        # yang dibuang truncate_output — ringkasan tetap harus menyebutnya.
        f.write(CARGO + ("x" * 120 + "\n") * 350
                + "error: hilang di tengah\n --> backend/src/main.rs:9:1\n" + ("y" * 120 + "\n") * 100)
    hasil = RunTerminalCommandTool().execute(ws, command=f"cat {path} >&2; exit 101")
    assert hasil.startswith("Exit Code: 101\n")
    assert hasil.index("RINGKASAN ERROR") < hasil.index("--- stderr ---")
    assert "backend/src/main.rs (1 error)" in hasil
    assert "[Perintah gagal." not in hasil


def test_perintah_sukses_tanpa_ringkasan(ws):
    hasil = RunTerminalCommandTool().execute(ws, command="echo 'error: x' ; echo ' --> a.rs:1:1'")
    assert hasil.startswith("Exit Code: 0") and "RINGKASAN" not in hasil


def test_log_aktivitas_memakai_ringkasan():
    rec = TurnRecorder()
    rec.reset("build")
    rec.tool_start("run_terminal_command", {"command": "cargo build"})
    rec.tool_end("run_terminal_command",
                 "Exit Code: 101\n\n" + summarize(CARGO, WS) + "\n--- stderr ---\n" + CARGO)
    assert "RINGKASAN ERROR: 3 error di 2 file" in rec.errors[0]
