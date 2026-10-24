"""
Regresi dari uji fitur bidding di proyek Bun (24 Okt 2026).

1. run_tests menganggap folder tests/ sebagai tanda proyek pytest, padahal di proyek
   Bun isinya *.test.ts — `pytest tests/auction.test.ts` → "no tests ran".
2. Petunjuk "jangan melemahkan test" hanya ikut di kegagalan pytest; di proyek Bun
   model melonggarkan aturan bid dan mengganti angka test sampai lulus.
3. code_check melewati semua file .ts lalu melaporkan "0 file diperiksa, semua bersih".
"""

import json
import os
import shutil
import tempfile

import pytest

from tools.debug_tools import CodeCheckTool
from tools.syntax_check import check_file
from tools.test_runner import FAILURE_GUIDANCE, RunTestsTool


def _project(files: dict) -> str:
    path = tempfile.mkdtemp(prefix="ajbot_js_")
    for name, body in files.items():
        full = os.path.join(path, name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(body)
    return path


@pytest.fixture
def bun_project():
    path = _project({
        "package.json": json.dumps({"scripts": {"test": "bun test"}}),
        "bun.lock": "",
        "tests/auction.test.ts": "",
    })
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_proyek_bun_dengan_folder_tests_memakai_bun_test(bun_project):
    tool = RunTestsTool()
    assert tool._build_command(bun_project, "", "") == ["bash", "-lc", "bun test"]
    assert tool._build_command(bun_project, "tests/auction.test.ts", "") == \
        ["bash", "-lc", "bun test tests/auction.test.ts"]
    assert tool.preview(bun_project, scope="tests/auction.test.ts") == "bun test tests/auction.test.ts"


def test_lockfile_bun_cukup_walau_script_test_tidak_ada():
    path = _project({"package.json": "{}", "bun.lockb": "", "tests/a.test.ts": ""})
    try:
        assert RunTestsTool()._build_command(path, "", "") == ["bash", "-lc", "bun test"]
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_proyek_npm_meneruskan_scope_ke_script_test():
    path = _project({"package.json": json.dumps({"scripts": {"test": "jest"}}), "tests/a.test.js": ""})
    try:
        assert RunTestsTool()._build_command(path, "tests/a.test.js", "") == \
            ["bash", "-lc", "npm test --silent -- tests/a.test.js"]
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_folder_tests_berisi_py_tetap_pytest():
    path = _project({"tests/test_x.py": "def test_x():\n    assert True\n"})
    try:
        cmd = RunTestsTool()._build_command(path, "", "")
        assert cmd[1:3] == ["-m", "pytest"]
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_scope_py_di_proyek_campuran_tetap_pytest(bun_project):
    cmd = RunTestsTool()._build_command(bun_project, "scripts/test_tool.py", "")
    assert cmd[1:3] == ["-m", "pytest"]


def test_kegagalan_runner_non_pytest_membawa_petunjuk_anti_melemahkan_test():
    path = _project({"package.json": "{}"})
    try:
        out = RunTestsTool().execute(path, command="echo 'expected 1 got 2'; exit 1")
        assert "GAGAL (exit 1)" in out
        assert FAILURE_GUIDANCE in out
        assert out.index(FAILURE_GUIDANCE) < out.rindex("expected 1 got 2")
        lulus = RunTestsTool().execute(path, command="echo ok")
        assert FAILURE_GUIDANCE not in lulus
    finally:
        shutil.rmtree(path, ignore_errors=True)


needs_bun = pytest.mark.skipif(shutil.which("bun") is None, reason="bun tidak terpasang")


@needs_bun
def test_sintaks_typescript_diperiksa():
    path = _project({"ok.ts": "const x: number = 1;\nexport default x;\n",
                     "rusak.ts": "const x = (;\n", "ui.tsx": "export const A = () => <div>;\n"})
    try:
        assert check_file(os.path.join(path, "ok.ts")) is None
        assert "Unexpected" in check_file(os.path.join(path, "rusak.ts"))
        assert check_file(os.path.join(path, "ui.tsx"))
        out = CodeCheckTool().execute(path, paths="ok.ts,rusak.ts")
        assert "✓ ok.ts" in out and "✗ rusak.ts — SINTAKS RUSAK" in out
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_code_check_tanpa_file_terperiksa_tidak_mengaku_bersih():
    path = _project({"README.md": "# x\n"})
    try:
        out = CodeCheckTool().execute(path, paths="README.md")
        assert "semua bersih" not in out
        assert "TIDAK ADA file yang diperiksa" in out
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_exit_code_pipe_mengikuti_perintah_yang_gagal():
    """`bun test | head -50` dulu dilaporkan Exit Code 0 walau test-nya gagal."""
    from tools.terminal_tools import RunTerminalCommandTool

    tool = RunTerminalCommandTool()
    assert tool.execute(".", command="false | head -1").startswith("Exit Code: 1")
    assert tool.execute(".", command="echo ok | head -1").startswith("Exit Code: 0")
    sigpipe = tool.execute(".", command="yes | head -1")
    assert sigpipe.startswith("Exit Code: 141") and "BUKAN tanda" in sigpipe
    assert "[Perintah gagal" not in sigpipe
