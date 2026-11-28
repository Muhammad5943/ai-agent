"""
Menjalankan test dan mengubah keluarannya jadi laporan terstruktur.

`run_terminal_command` mengembalikan output pytest apa adanya — pada suite yang sedikit
saja gagal, itu ribuan baris, dan bagian yang benar-benar menentukan langkah berikutnya
(nama test, baris assert, frame kode PROYEK di dalam traceback) terkubur di antaranya.
Model kecil tenggelam di situ dan sering menyimpulkan hal yang salah.

Tool ini memisahkan tiga hal yang selalu dibutuhkan dan membuang sisanya: apa yang gagal,
di baris mana, dan frame kode proyek TERDEKAT di traceback — logika terakhir itu sama
dengan yang dipakai `analyze_traceback`, dan menyatukannya di sini berarti debugging
tidak perlu langkah manual sama sekali.
"""

import functools
import json
import os
import re
import shlex
import shutil
import subprocess

from core.secret_files import scrubbed_env
import sys
import time
from typing import List, Optional

from tools.base import BaseTool, truncate_output


@functools.lru_cache(maxsize=8)
def _has_pytest(interpreter: str) -> bool:
    try:
        return subprocess.run([interpreter, "-c", "import pytest"], capture_output=True,
                              timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def python_bin(workspace: str) -> str:
    """
    Interpreter untuk menjalankan pytest di workspace.

    Virtualenv proyek didahulukan karena python sistem sering gagal mengimpor dependensi
    proyek. Tanpa venv, `python3` di PATH belum tentu punya pytest: venv lain yang masih
    aktif di shell user (mis. venv/ lama milik AJ-Bot) ikut menentukan `python3`. Dalam
    kasus itu interpreter AJ-Bot sendiri dipakai — pytest pasti terpasang di sana.
    """
    for candidate in (".venv/bin/python", "venv/bin/python",
                      ".venv/Scripts/python.exe", "venv/Scripts/python.exe"):
        full = os.path.join(workspace, candidate)
        if os.path.isfile(full):
            return full
    system = shutil.which("python3")
    if system and _has_pytest(system):
        return "python3"
    return sys.executable or "python3"


def _has_root_test_files(workspace: str) -> bool:
    """
    Proyek pytest datar: test_*.py / *_test.py langsung di root, tanpa file konfigurasi.

    Tanpa ini run_tests menolak dengan "tidak bisa menebak", model lalu mengisi
    command="pytest" — yang memakai pytest sistem dan mengembalikan output mentah,
    bukan ringkasan terstruktur yang menjadi alasan tool ini ada.
    """
    try:
        names = os.listdir(workspace)
    except OSError:
        return False
    return any(
        name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))
        for name in names
    )


def _dir_has_py_tests(path: str) -> bool:
    """Direktori tests/ hanya tanda proyek pytest kalau memang berisi file .py."""
    for _root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in ("node_modules", "__pycache__", ".git")]
        if any(name.endswith(".py") for name in files):
            return True
    return False


_JS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")


def _js_test_command(workspace: str, scope: str) -> Optional[List[str]]:
    """
    Perintah test untuk proyek JS/TS, atau None bila bukan proyek JS.

    Bun dikenali dari lockfile-nya atau dari script "test" yang memanggil bun. Tanpa ini
    proyek Bun dengan folder tests/ dijalankan dengan pytest — "no tests ran" — dan
    model yang bingung mulai menebak-nebak perintah sendiri.
    """
    pkg_path = os.path.join(workspace, "package.json")
    if not os.path.exists(pkg_path):
        return None
    try:
        with open(pkg_path, encoding="utf-8") as fh:
            scripts = (json.load(fh) or {}).get("scripts") or {}
    except (OSError, ValueError, AttributeError):
        scripts = {}
    test_script = str(scripts.get("test") or "").strip()
    arg = f" {shlex.quote(scope)}" if scope else ""
    uses_bun = test_script.startswith("bun ") or any(
        os.path.exists(os.path.join(workspace, lock)) for lock in ("bun.lock", "bun.lockb"))
    if uses_bun:
        # `bun test <scope>` langsung, bukan `bun run test`: script bisa saja berisi
        # opsi yang bentrok dengan argumen path.
        return ["bash", "-lc", f"bun test{arg}"]
    if test_script:
        return ["bash", "-lc", f"npm test --silent{' --' + arg if arg else ''}"]
    return None


DEFAULT_TIMEOUT = 300

# Berlaku untuk SEMUA runner. Dulu hanya kegagalan pytest yang membawanya, sehingga di
# proyek Bun model bebas "memperbaiki" kegagalan dengan melonggarkan aturan bisnis
# (`<` jadi `<=`) dan mengganti angka di test sampai lulus.
FAILURE_GUIDANCE = (
    "Perbaiki PENYEBABNYA di kode yang diuji. JANGAN melemahkan atau menghapus test "
    "supaya lulus — kalau memang test-nya yang salah, katakan itu ke user lebih dulu. "
    "Bila kode sudah memakai rumus yang benar tetapi angkanya tetap beda dari harapan "
    "test, JANGAN menambahkan konstanta koreksi/offset agar cocok: biarkan test itu "
    "gagal dan laporkan nilai harapan vs nilai yang benar beserta perhitungannya."
)

_LIB_MARKERS = ("site-packages", "dist-packages", "/usr/lib/python", "\\lib\\",
                "/pytest/", "_pytest")

_PLAIN_PYTEST_RE = re.compile(r"^\s*(?:python3?\s+-m\s+)?pytest(\s+[\w./\\:-]+)?\s*$")
_FRAME_RE = re.compile(r'File "([^"]+)", line (\d+)')
_PYTEST_LOC_RE = re.compile(r"^([\w./\\-]+\.py):(\d+):", re.M)
_SUMMARY_RE = re.compile(
    r"(\d+)\s+(passed|failed|error|errors|skipped|xfailed|xpassed)", re.I)


_CARGO_RESULT_RE = re.compile(r"test result: \w+\. (\d+) passed; (\d+) failed")


_ZERO_TESTS_RE = re.compile(
    r"No tests executed|No tests found|No tests ran|0 tests completed|Test filter matched no tests|"
    r"No tests were found|Tests:\s+0\b", re.I)


def _ran_zero_tests(output: str) -> bool:
    """True bila keluaran test menunjukkan tidak ada satu test pun yang jalan."""
    results = _CARGO_RESULT_RE.findall(output)
    if results:
        return all(p == "0" and f == "0" for p, f in results)
    return bool(_ZERO_TESTS_RE.search(output))


def _exists(workspace: str, *names: str) -> bool:
    return any(os.path.exists(os.path.join(workspace, n)) for n in names)


def _polyglot_test_command(workspace: str, scope: str) -> Optional[List[str]]:
    """
    Revisi #7: Java (Gradle/Maven), Flutter/Dart, PHP (Pest/PHPUnit/Artisan).
    Hanya wrapper/alat yang benar-benar ada yang dipakai; Gradle & Maven dijalankan offline
    supaya test tidak berubah jadi unduhan dependency berbulan-bulan lamanya.
    """
    q = shlex.quote(scope) if scope else ""
    # Java / Kotlin
    if _exists(workspace, "gradlew") or (_exists(workspace, "build.gradle", "build.gradle.kts")
                                         and shutil.which("gradle")):
        runner = "./gradlew" if _exists(workspace, "gradlew") else "gradle"
        return ["bash", "-lc", f"{runner} test --offline -q" + (f" --tests {q}" if scope else "")]
    if _exists(workspace, "mvnw") or (_exists(workspace, "pom.xml") and shutil.which("mvn")):
        runner = "./mvnw" if _exists(workspace, "mvnw") else "mvn"
        return ["bash", "-lc", f"{runner} -o -q test" + (f" -Dtest={q}" if scope else "")]
    # Flutter / Dart
    pubspec = os.path.join(workspace, "pubspec.yaml")
    if os.path.exists(pubspec):
        try:
            flutter = re.search(r"^\s+sdk:\s*flutter\b", open(pubspec, encoding="utf-8").read(), re.M)
        except OSError:
            flutter = None
        if flutter and shutil.which("flutter"):
            return ["bash", "-lc", f"flutter test {q}".strip()]
        if shutil.which("dart"):
            return ["bash", "-lc", f"dart test {q}".strip()]
    # PHP
    if _exists(workspace, "vendor/bin/pest"):
        return ["bash", "-lc", f"vendor/bin/pest {q}".strip()]
    if _exists(workspace, "artisan") and _exists(workspace, "vendor/bin/phpunit"):
        return ["bash", "-lc", f"php artisan test {q}".strip()]
    if _exists(workspace, "vendor/bin/phpunit"):
        return ["bash", "-lc", f"vendor/bin/phpunit {q}".strip()]
    return None


_POLYGLOT_SCOPE = (".java", ".kt", ".dart", ".php")


def _is_project_frame(path: str, workspace: str) -> bool:
    if any(marker in path for marker in _LIB_MARKERS):
        return False
    try:
        return os.path.commonpath([os.path.abspath(path), workspace]) == workspace
    except ValueError:
        return False


class Failure:
    __slots__ = ("name", "location", "assertion", "project_frame", "detail")

    def __init__(self):
        self.name = ""
        self.location = ""
        self.assertion = ""
        self.project_frame = ""
        self.detail = ""

    def render(self, index: int) -> str:
        out = [f"GAGAL {index} — {self.name}"]
        if self.assertion:
            out.append(f"  Assert : {self.assertion}")
        if self.location:
            out.append(f"  Lokasi : {self.location}")
        if self.project_frame and self.project_frame != self.location:
            out.append(f"  Kode proyek terdekat di traceback: {self.project_frame}")
        if self.detail:
            out.append(f"  Detail : {self.detail}")
        return "\n".join(out)


class PytestParser:
    """Memecah keluaran pytest jadi daftar kegagalan yang bisa ditindaklanjuti."""

    def __init__(self, output: str, workspace: str):
        self.output = output
        self.workspace = workspace

    def summary(self) -> str:
        for line in reversed(self.output.splitlines()):
            if "passed" in line or "failed" in line or "error" in line:
                if set(line.strip()) & {"="} or "warning" in line or "passed" in line:
                    counts = _SUMMARY_RE.findall(line)
                    if counts:
                        return ", ".join(f"{n} {k.lower()}" for n, k in counts)
        counts = _SUMMARY_RE.findall(self.output)
        return ", ".join(f"{n} {k.lower()}" for n, k in counts[-4:]) if counts else ""

    def failures(self) -> List[Failure]:
        blocks = re.split(r"^_{5,}\s+(.+?)\s+_{5,}$", self.output, flags=re.M)
        results: List[Failure] = []
        # split menghasilkan [pembuka, judul1, isi1, judul2, isi2, ...]
        for i in range(1, len(blocks) - 1, 2):
            failure = Failure()
            failure.name = blocks[i].strip()
            body = blocks[i + 1]
            results.append(self._fill(failure, body))
        if not results:
            results = self._from_short_summary()
        return results

    def _fill(self, failure: Failure, body: str) -> Failure:
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith("E "):
                failure.assertion = stripped[2:].strip()[:200]
                break

        loc = _PYTEST_LOC_RE.search(body)
        if loc:
            failure.location = f"{loc.group(1)}:{loc.group(2)}"

        frames = _FRAME_RE.findall(body)
        for path, line_no in reversed(frames):
            if _is_project_frame(path, self.workspace):
                try:
                    rel = os.path.relpath(path, self.workspace)
                except ValueError:
                    rel = path
                failure.project_frame = f"{rel}:{line_no}"
                break

        err = re.search(r"^E\s+(\w*Error|\w*Exception):?\s*(.*)$", body, re.M)
        if err and not failure.assertion:
            failure.detail = f"{err.group(1)}: {err.group(2)}"[:200]
        return failure

    def _from_short_summary(self) -> List[Failure]:
        """Cadangan: baca blok 'short test summary info' bila format panjangnya tidak ada."""
        out = []
        section = self.output.split("short test summary info")
        if len(section) < 2:
            return out
        for line in section[-1].splitlines():
            m = re.match(r"\s*(FAILED|ERROR)\s+(\S+)\s*-?\s*(.*)", line)
            if not m:
                continue
            failure = Failure()
            failure.name = m.group(2)
            failure.detail = m.group(3)[:200]
            out.append(failure)
        return out


class RunTestsTool(BaseTool):
    @property
    def name(self) -> str:
        return "run_tests"

    @property
    def description(self) -> str:
        return (
            "Menjalankan test proyek dan mengembalikan RINGKASAN TERSTRUKTUR: berapa yang lulus/gagal, "
            "dan untuk tiap kegagalan — nama test, baris assert yang gagal, serta frame kode PROYEK "
            "terdekat di traceback (bukan frame library). Pakai ini alih-alih menjalankan pytest lewat "
            "run_terminal_command: outputnya jauh lebih pendek dan langsung menunjuk kode yang harus "
            "diperiksa. Wajib dijalankan setelah mengubah kode, sebelum menyatakan pekerjaan selesai."
        )

    @property
    def mutates(self) -> bool:
        # Menjalankan test = menjalankan kode proyek, yang bisa menyentuh disk/database.
        # Ditandai agar lapisan izin memperlakukannya seperti perintah terminal.
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "scope": {
                    "type": "string",
                    "description": (
                        "Batasi jalannya test: path file/direktori test, atau 'file.py::nama_test'. "
                        "Kosongkan untuk menjalankan seluruh suite. Membatasi scope jauh lebih cepat "
                        "saat sedang memperbaiki satu kegagalan."
                    ),
                },
                "command": {
                    "type": "string",
                    "description": "Perintah test khusus bila proyek tidak memakai pytest (mis. 'npm test', 'go test ./...').",
                },
            },
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        custom = str(kwargs.get("command") or "").strip()
        scope = str(kwargs.get("scope") or "").strip()
        cmd = self._build_command(workspace_path, scope, custom)
        if not cmd:
            return custom or f"pytest {scope}".strip()
        return cmd[2] if cmd[:2] == ["bash", "-lc"] else " ".join(["pytest", *cmd[6:]])

    # ------------------------------------------------------------ runner

    def _build_command(self, workspace: str, scope: str, custom: str) -> Optional[List[str]]:
        # `command="pytest [path]"` tanpa opsi lain diperlakukan sebagai scope: dijalankan
        # dengan interpreter proyek dan diringkas, bukan pytest sistem dengan output mentah.
        plain = _PLAIN_PYTEST_RE.match(custom)
        if plain and not scope:
            scope, custom = (plain.group(1) or "").strip(), ""
            if not scope:
                py = python_bin(workspace)
                return [py, "-m", "pytest", "-q", "--no-header", "--tb=short"]
        if custom:
            return ["bash", "-lc", custom]
        python_scope = scope.endswith(".py") or "::" in scope
        if scope.endswith(_POLYGLOT_SCOPE):
            poly = _polyglot_test_command(workspace, scope)
            if poly:
                return poly
        js = _js_test_command(workspace, scope)
        if js and not python_scope:
            return js
        strong_pytest = any(
            os.path.exists(os.path.join(workspace, name))
            for name in ("pytest.ini", "setup.cfg", "pyproject.toml", "tox.ini")
        ) or any(
            _dir_has_py_tests(os.path.join(workspace, name)) for name in ("tests", "test")
        )
        if not strong_pytest and not python_scope:
            # File `*_test.py` di root hanya tanda lemah: proyek Flutter nyata (pos_flutter,
            # 28 Nov 2026) punya skrip bantu `fix_e2e_test.py` di root dan dikira proyek pytest.
            # Penanda proyek yang kuat (pubspec/gradlew/pom/artisan) didahulukan.
            poly = _polyglot_test_command(workspace, scope)
            if poly:
                return poly
        has_pytest = strong_pytest or _has_root_test_files(workspace)
        if has_pytest or python_scope:
            cmd = [python_bin(workspace), "-m", "pytest", "-q", "--no-header", "--tb=short"]
            if scope:
                cmd.append(scope)
            return cmd
        if scope.endswith(_JS_EXTS):
            return ["bash", "-lc", f"bun test {shlex.quote(scope)}"]
        if os.path.exists(os.path.join(workspace, "go.mod")):
            return ["bash", "-lc", "go test ./..."]
        if os.path.exists(os.path.join(workspace, "Cargo.toml")):
            # Scope di cargo adalah filter nama test (mis. 'tests::total'), bukan path.
            arg = f" {shlex.quote(scope)}" if scope else ""
            return ["bash", "-lc", f"cargo test --quiet{arg}"]
        return _polyglot_test_command(workspace, scope)

    def execute(self, workspace_path: str, **kwargs) -> str:
        scope = str(kwargs.get("scope") or "").strip()
        custom = str(kwargs.get("command") or "").strip()

        cmd = self._build_command(workspace_path, scope, custom)
        if cmd is None:
            return (
                "Error: tidak bisa menebak cara menjalankan test di proyek ini (tidak ada "
                "pytest.ini/pyproject.toml/tests/, package.json, go.mod, Cargo.toml, gradlew/mvnw, "
                "pubspec.yaml, atau vendor/bin/phpunit — proyek PHP butuh `composer install` dulu). "
                "Sebutkan perintahnya lewat parameter 'command'."
            )

        started = time.time()
        try:
            proc = subprocess.run(cmd, cwd=workspace_path, capture_output=True,
                                  text=True, timeout=DEFAULT_TIMEOUT, env=scrubbed_env())
        except subprocess.TimeoutExpired:
            return (f"Error: test melewati batas {DEFAULT_TIMEOUT} detik dan dihentikan. "
                    f"Persempit dengan parameter 'scope'.")
        except FileNotFoundError as e:
            return f"Error: perintah test tidak bisa dijalankan ({e})."

        elapsed = time.time() - started
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")

        if cmd[1:3] != ["-m", "pytest"]:
            status = "LULUS" if proc.returncode == 0 else f"GAGAL (exit {proc.returncode})"
            if proc.returncode == 0 and _ran_zero_tests(output):
                # Exit 0 tanpa satu test pun bukan bukti apa-apa — mis. crate Rust tanpa
                # #[test] atau filter scope yang tidak cocok dengan nama test mana pun.
                return (f"=== Hasil test ===\nTidak ada test yang dijalankan.\n"
                        f"Perintah: {' '.join(cmd)}\n{output.strip()[:1500]}")
            # Petunjuk ditaruh SEBELUM output mentah: truncate_output memotong ekor, dan
            # output bun/jest yang panjang akan ikut membuang petunjuk di belakangnya.
            guidance = "" if proc.returncode == 0 else FAILURE_GUIDANCE + "\n\n"
            return truncate_output(
                f"=== Hasil test: {status} ({elapsed:.1f} detik) ===\n"
                f"Perintah: {' '.join(cmd)}\n\n{guidance}{output.strip()}",
                limit=8000,
            )

        parser = PytestParser(output, os.path.abspath(workspace_path))
        summary = parser.summary() or ("selesai tanpa ringkasan" if proc.returncode == 0 else "gagal")

        if proc.returncode == 0:
            return f"=== Hasil test ===\nRingkasan: {summary} ({elapsed:.1f} detik)\nSemua test LULUS."

        if "no tests ran" in output.lower() or "ERROR: file or directory not found" in output:
            return (f"=== Hasil test ===\nTidak ada test yang dijalankan.\n"
                    f"Perintah: {' '.join(cmd)}\n{output.strip()[:1500]}")

        failures = parser.failures()
        lines = [
            "=== Hasil test ===",
            f"Ringkasan: {summary} ({elapsed:.1f} detik)",
            "",
        ]
        if failures:
            for i, failure in enumerate(failures, 1):
                lines.append(failure.render(i))
                lines.append("")
        else:
            lines.append("Kegagalan tidak bisa diurai dari keluaran pytest. Potongan mentah:")
            lines.append(output.strip()[-2000:])

        lines.append(FAILURE_GUIDANCE)
        return truncate_output("\n".join(lines), limit=10000)
