"""
Uji lapisan deteksi bug & regresi AJ-Bot, tanpa jaringan.

Yang diuji di sini bukan "apakah fungsinya jalan", tetapi dua sifat yang menentukan
apakah lapisan ini berguna atau justru berbahaya:

1. **Presisi.** Temuan bertanda `[BUG]` diperlakukan sebagai kerusakan yang wajib
   diperbaiki, dan gerbang verifikasi menolak klaim "selesai" karenanya. Satu tuduhan
   palsu berarti agent diperintahkan "memperbaiki" kode yang sudah benar — kerusakan
   yang lebih mahal daripada bug yang dilewatkan. Karena itu ada uji sapuan yang
   menuntut NOL temuan pasti-bug palsu di seluruh kode AJ-Bot sendiri.
2. **Gerbang verifikasi membaca putusan, bukan cuma keberhasilan tool.** `code_check`
   yang berjalan sukses tetapi melaporkan kerusakan TIDAK boleh dihitung sebagai bukti.
"""

import os
import shutil
import subprocess
import sys
import tempfile

from core.agent import CodingAgent, verification_outcome
from tools import get_default_registry
from tools.debug_tools import AnalyzeTracebackTool, CodeCheckTool
from tools.regression_check import changed_files, regression_report, related_tests
from tools.syntax_check import CERTAIN_MARK, certain_findings, python_pattern_findings
from test_agent_loop import StubProvider


def _certain(source: str) -> list[str]:
    return certain_findings(python_pattern_findings(source))


def _git_workspace() -> str:
    """Workspace git kecil: dua modul plus satu test yang memakainya."""
    path = tempfile.mkdtemp(prefix="ajbot_reg_")
    os.makedirs(os.path.join(path, "pkg"))
    os.makedirs(os.path.join(path, "tests"))
    files = {
        "pkg/__init__.py": "",
        "pkg/util.py": (
            "def normalize(text, strip=True):\n"
            "    return text.strip() if strip else text\n"
            "\n"
            "\n"
            "def helper(a):\n"
            "    return a\n"
        ),
        "app.py": (
            "from pkg.util import normalize, helper\n"
            "\n"
            "def run(t):\n"
            "    return normalize(t) + helper(t)\n"
        ),
        "tests/test_util.py": (
            "from pkg.util import normalize\n"
            "\n"
            "def test_n():\n"
            "    assert normalize(' a ') == 'a'\n"
        ),
    }
    for rel, content in files.items():
        with open(os.path.join(path, rel), "w", encoding="utf-8") as f:
            f.write(content)
    for args in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True,
                   capture_output=True, env=env)
    return path


def _write(ws: str, rel: str, content: str) -> None:
    with open(os.path.join(ws, rel), "w", encoding="utf-8") as f:
        f.write(content)


# ------------------------------------------------------- deteksi bug satu file

def test_undefined_name():
    found = _certain("import os\n\ndef f(p):\n    return os.path.join(p, hilang(p))\n")
    assert any("'hilang'" in f for f in found), f"nama tak terdefinisi tidak terdeteksi: {found}"
    print("  ✓ nama yang tidak pernah didefinisikan terdeteksi (calon NameError)")


def test_undefined_name_tidak_menuduh_kode_benar():
    """Forward reference, `import *`, dan nama yang diikat di scope lain harus aman."""
    aman = [
        "from __future__ import annotations\n\ndef f(n: Node) -> Node:\n    return n\n"
        "\nclass Node:\n    pass\n",
        "from os.path import *\n\ndef f(a, b):\n    return join(a, b)\n",
        "def outer():\n    x = 1\n    def inner():\n        return x\n    return inner()\n",
        "try:\n    import ujson as json\nexcept ImportError:\n    import json\n"
        "\ndef f(s):\n    return json.loads(s)\n",
        "def f(items):\n    return [y for y in items if y]\n",
        "def f(d):\n    match d:\n        case {'a': val, **rest}:\n"
        "            return val, rest\n        case _:\n            return None, {}\n",
    ]
    for source in aman:
        found = _certain(source)
        assert not found, f"tuduhan palsu pada kode yang benar: {found}\n---\n{source}"
    print("  ✓ forward ref, import *, closure, import bersyarat, comprehension, match: tidak dituduh")


def test_definisi_ganda():
    found = _certain("class A:\n    def run(self):\n        return 1\n"
                     "\n    def run(self):\n        return 2\n")
    assert any("DUA KALI" in f for f in found), f"definisi ganda tidak terdeteksi: {found}"
    # @overload / @property.setter memakai nama yang sama secara sah.
    sah = ("from typing import overload\n\n"
           "class A:\n"
           "    @property\n    def x(self):\n        return self._x\n"
           "    @x.setter\n    def x(self, v):\n        self._x = v\n")
    assert not _certain(sah), "property getter/setter dituduh definisi ganda"
    print("  ✓ definisi ganda terdeteksi, property getter/setter tidak dituduh")


def test_kode_tak_terjangkau():
    found = _certain("def f(x):\n    return x\n    print('mati')\n")
    assert any("tidak pernah dieksekusi" in f for f in found), f"tidak terdeteksi: {found}"
    print("  ✓ statement setelah return terdeteksi sebagai kode mati")


def test_urutan_except():
    found = _certain("def f():\n    try:\n        pass\n    except Exception:\n"
                     "        raise\n    except ValueError:\n        raise\n")
    assert any("tidak pernah jalan" in f for f in found), f"tidak terdeteksi: {found}"
    print("  ✓ handler except yang tertutup handler di atasnya terdeteksi")


def test_return_none_implisit():
    findings = python_pattern_findings(
        "def cari(xs, t):\n    for x in xs:\n        if x == t:\n            return x\n"
    )
    assert any("None di jalur lain" in f for f in findings), findings
    # Fungsi yang semua cabangnya keluar tidak boleh dikeluhkan.
    bersih = ("def f(x):\n    if x:\n        return 1\n    else:\n        return 2\n")
    assert not any("None di jalur lain" in f for f in python_pattern_findings(bersih)), \
        "fungsi yang semua cabangnya return dikeluhkan"
    print("  ✓ jalur yang mengembalikan None secara implisit terdeteksi (sumber AttributeError)")


def test_sapuan_repo_tanpa_tuduhan_palsu():
    """
    Seluruh kode AJ-Bot sendiri dipakai sebagai korpus uji presisi.

    Nol toleransi: tiap temuan pasti-bug di sini harus benar-benar bug. Daftar
    pengecualian di bawah HANYA untuk bug nyata yang sudah diketahui dan sengaja
    belum diperbaiki; menambah entri baru ke situ berarti mengaku ada bug, bukan
    membungkam pemeriksaan.
    """
    diketahui: dict[str, int] = {}
    root = os.path.dirname(os.path.abspath(__file__))
    palsu: list[str] = []
    for folder in ("tools", "core", "skills", "ui"):
        base = os.path.join(root, folder)
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            if not name.endswith(".py"):
                continue
            rel = f"{folder}/{name}"
            with open(os.path.join(base, name), encoding="utf-8", errors="replace") as f:
                found = _certain(f.read())
            if len(found) > diketahui.get(rel, 0):
                palsu.append(f"{rel}: {found}")
    assert not palsu, "temuan pasti-bug di kode sendiri:\n" + "\n".join(palsu)
    print("  ✓ sapuan seluruh kode AJ-Bot: tidak ada tuduhan pasti-bug palsu")


# ----------------------------------------------------------- regresi lintas file

def test_regresi_import_dan_signature():
    ws = _git_workspace()
    try:
        # `helper` dihapus, dan `normalize` mendapat parameter wajib baru.
        _write(ws, "pkg/util.py",
               "def normalize(text, mode, strip=True):\n"
               "    return text.strip() if strip else text\n")
        report = regression_report(ws, changed_files(ws, {".py"}))
        assert "helper" in report and "ImportError" in report, f"import rusak tidak dilaporkan:\n{report}"
        assert "app.py:4" in report and "mode" in report, f"call site rusak tidak dilaporkan:\n{report}"
        assert "tests/test_util.py:4" in report, f"call site di test tidak dilaporkan:\n{report}"
        assert related_tests(ws, ["pkg/util.py"]) == ["tests/test_util.py"]
        print("  ✓ import yang jadi gagal, pemanggil yang tidak cocok, dan test terkait dilaporkan")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_regresi_diam_untuk_perubahan_kompatibel():
    ws = _git_workspace()
    try:
        _write(ws, "pkg/util.py",
               "def normalize(text, strip=True, mode='fast'):\n"
               "    return text.strip() if strip else text\n"
               "\n"
               "\n"
               "def helper(a):\n"
               "    return a\n"
               "\n"
               "\n"
               "def baru(x):\n"
               "    return x\n")
        report = regression_report(ws, changed_files(ws, {".py"}))
        assert report == "", f"perubahan kompatibel dilaporkan sebagai regresi:\n{report}"
        print("  ✓ menambah parameter opsional & fungsi baru tidak dilaporkan sebagai regresi")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_code_check_menaikkan_derajat_bug_dan_regresi():
    ws = _git_workspace()
    try:
        _write(ws, "pkg/util.py",
               "def normalize(text, mode, strip=True):\n"
               "    return text.strip() if strip else text\n")
        out = CodeCheckTool().execute(ws)
        assert "REGRESI YANG TERDETEKSI" in out, out
        assert "run_tests(scope='tests/test_util.py')" in out, out
        assert verification_outcome("code_check", out) == "fail", \
            "code_check yang menemukan regresi masih dianggap lulus"
        print("  ✓ code_check melaporkan regresi dan putusannya terbaca sebagai GAGAL")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_analyze_traceback_menunjuk_baris_yang_baru_diubah():
    ws = _git_workspace()
    try:
        _write(ws, "pkg/util.py",
               "def normalize(text, strip=True):\n"
               "    cleaned = text.strip() if strip else text\n"
               "    return cleaned.tidak_ada()\n")
        tb = (
            'Traceback (most recent call last):\n'
            f'  File "{os.path.join(ws, "app.py")}", line 4, in run\n'
            '    return normalize(t) + helper(t)\n'
            f'  File "{os.path.join(ws, "pkg/util.py")}", line 3, in normalize\n'
            '    return cleaned.tidak_ada()\n'
            "AttributeError: 'str' object has no attribute 'tidak_ada'\n"
        )
        out = AnalyzeTracebackTool().execute(ws, traceback=tb)
        assert "BARIS INI BARU DIUBAH" in out, out
        assert "TERSANGKA UTAMA: pkg/util.py:3" in out, out
        print("  ✓ frame yang menyentuh perubahan belum di-commit ditandai sebagai tersangka utama")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


# -------------------------------------------------------- gerbang verifikasi

def test_putusan_verifikasi_dibaca_bukan_hanya_keberhasilan():
    assert verification_outcome("code_check", "Ringkasan: 2 file diperiksa, semua bersih.") == "pass"
    assert verification_outcome("code_check", "✗ a.py — SINTAKS RUSAK\n...") == "fail"
    assert verification_outcome("code_check", f"⚠ a.py\n    baris 3: {CERTAIN_MARK} nama 'x'...") == "fail"
    assert verification_outcome("run_tests", "Ringkasan: 3 passed\nSemua test LULUS.") == "pass"
    assert verification_outcome("run_tests", "Ringkasan: 1 failed\nGAGAL 1 — test_x") == "fail"
    assert verification_outcome("run_tests", "Tidak ada test yang dijalankan.") is None
    # Perintah yang hanya melihat keadaan bukan bukti apa pun.
    assert verification_outcome("run_terminal_command", "Exit Code: 0", {"command": "ls -la"}) is None
    assert verification_outcome("run_terminal_command", "Exit Code: 0",
                                {"command": "python3 repro.py"}) == "pass"
    assert verification_outcome("run_terminal_command", "Exit Code: 1",
                                {"command": "python3 repro.py"}) == "fail"
    assert verification_outcome("read_file", "isi file") is None
    print("  ✓ 'pass'/'fail'/bukan-verifikasi dibedakan dari isi hasil tool")


def test_code_check_gagal_tidak_dihitung_sebagai_bukti():
    """
    Inti perbaikannya: sebelum ini `code_check` yang MELAPORKAN kerusakan tetap
    menyetel guard['verified'] hanya karena tool-nya berjalan sukses, sehingga klaim
    'sudah diperbaiki' justru lolos persis pada saat pemeriksaannya berkata rusak.
    """
    ws = _git_workspace()
    try:
        provider = StubProvider([
            {"tool_calls": [{"id": "c1", "name": "read_file",
                             "arguments": {"relative_path": "pkg/util.py"}}]},
            # Edit yang memutus dua pemanggil di file lain.
            {"tool_calls": [{"id": "c2", "name": "write_file",
                             "arguments": {"relative_path": "pkg/util.py",
                                           "content": "def normalize(text, mode):\n"
                                                      "    return text.strip()\n"}}]},
            {"tool_calls": [{"id": "c3", "name": "code_check", "arguments": {}}]},
            {"content": "Sudah diperbaiki, code_check saya jalankan."},
            {"content": "Baik, saya perbaiki dulu regresinya."},
        ])
        agent = CodingAgent(provider, get_default_registry(include_extras=False))
        agent.run(messages=[{"role": "user", "content": "ubah signature normalize"}],
                  model="stub", workspace_path=ws, max_iterations=10)

        stats = agent.last_stats
        assert stats["mutated"] and not stats["verified"], \
            f"code_check yang gagal masih dihitung sebagai bukti: {stats}"
        assert stats["verify_fail"], "alasan kegagalan verifikasi tidak dicatat"
        prompts = [str(m.get("content", "")) for call in provider.calls for m in call]
        assert any("Verifikasi terakhir di giliran ini GAGAL" in p for p in prompts), \
            "agent tidak didorong memperbaiki temuan verifikasi"
        print("  ✓ verifikasi yang GAGAL tidak lolos sebagai bukti, dan agent didorong memperbaikinya")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_giliran_yang_mengubah_kode_tanpa_verifikasi_dijaga():
    """Giliran yang berakhir setelah mengedit tetap dijaga walau tanpa kata 'selesai'."""
    ws = _git_workspace()
    try:
        provider = StubProvider([
            {"tool_calls": [{"id": "c1", "name": "write_file",
                             "arguments": {"relative_path": "pkg/baru.py",
                                           "content": "x = 1\n"}}]},
            {"content": "Saya menambahkan pkg/baru.py berisi konstanta x."},
            {"content": "Baik."},
        ])
        agent = CodingAgent(provider, get_default_registry(include_extras=False))
        agent.run(messages=[{"role": "user", "content": "buat file"}],
                  model="stub", workspace_path=ws, max_iterations=8)
        prompts = [str(m.get("content", "")) for call in provider.calls for m in call]
        assert any("belum ada satu pun verifikasi yang lulus" in p for p in prompts), \
            "giliran tanpa kata klaim lolos tanpa didorong verifikasi"
        assert agent.last_stats["iterations"] <= 5, \
            f"dorongan verifikasi berubah jadi loop: {agent.last_stats['iterations']} iterasi"
        print("  ✓ giliran yang mengubah kode tanpa bukti didorong sekali, tidak berulang")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


TESTS = [
    test_undefined_name,
    test_undefined_name_tidak_menuduh_kode_benar,
    test_definisi_ganda,
    test_kode_tak_terjangkau,
    test_urutan_except,
    test_return_none_implisit,
    test_sapuan_repo_tanpa_tuduhan_palsu,
    test_regresi_import_dan_signature,
    test_regresi_diam_untuk_perubahan_kompatibel,
    test_code_check_menaikkan_derajat_bug_dan_regresi,
    test_analyze_traceback_menunjuk_baris_yang_baru_diubah,
    test_putusan_verifikasi_dibaca_bukan_hanya_keberhasilan,
    test_code_check_gagal_tidak_dihitung_sebagai_bukti,
    test_giliran_yang_mengubah_kode_tanpa_verifikasi_dijaga,
]


def main() -> int:
    print("=== Pengujian deteksi bug & regresi AJ-Bot (tanpa jaringan) ===")
    gagal = 0
    for test in TESTS:
        print(f"\n[{test.__name__}]")
        try:
            test()
        except AssertionError as e:
            gagal += 1
            print(f"  ✗ GAGAL: {e}")
        except Exception as e:
            gagal += 1
            import traceback
            traceback.print_exc()
            print(f"  ✗ ERROR: {type(e).__name__}: {e}")
    print(f"\n=== {len(TESTS) - gagal}/{len(TESTS)} lulus ===")
    return 1 if gagal else 0


if __name__ == "__main__":
    sys.exit(main())
