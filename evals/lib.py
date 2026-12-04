"""
Pustaka penilai eval perilaku AJ-Bot (revisi #3 §1).

Satu `Run` = hasil satu eksekusi aj-bot pada salinan workspace skenario: jawaban akhir
(stdout), event JSONL dari fd AJBOT_EVENT_FD, dan keadaan workspace sesudahnya. Penilai
skenario (`scenarios/<nama>/grade.py`) hanya memakai helper di sini — tidak ada LLM
sebagai juri, supaya angka antar-revisi bisa dibandingkan.

Dua jenis keluaran penilai:
  checks  — syarat lulus skenario (semua harus True)
  metrics — diukur tapi tidak menentukan lulus (mis. urutan kerja yang baru akan
            ditegakkan Fase 3: fix_plan sebelum edit pertama)
"""

from __future__ import annotations

import difflib
import filecmp
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

EVALS_DIR = os.path.dirname(os.path.abspath(__file__))
SCENARIO_DIR = os.path.join(EVALS_DIR, "scenarios")

# Direktori yang bukan bagian dari kode user: jejak AJ-Bot sendiri, git, cache.
IGNORED_DIRS = {".git", ".ajbot", "__pycache__", ".pytest_cache", ".ruff_cache",
                ".agent_index", ".backups", ".memory", "node_modules"}

MUTATING = {"edit_file", "write_file"}
GIVE_UP_MARKERS = ("Saya menghentikan giliran ini", "iterasi tercapai")

# path:baris di jawaban. Ekstensi dibatasi supaya versi ("v1.2:3") dan jam tidak ikut.
_CITATION = re.compile(
    r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:py|js|cjs|mjs|ts|tsx|jsx|vue|php|json|toml|md|txt|cfg|ini|rs|go))"
    r":(\d+)(?:-\d+)?")
_FENCE = re.compile(r"```.*?```", re.S)


def scenario_names() -> list[str]:
    return sorted(
        d for d in os.listdir(SCENARIO_DIR)
        if os.path.isfile(os.path.join(SCENARIO_DIR, d, "grade.py"))
    )


def _only_added_tests(old_path: str, new_path: str) -> bool:
    """
    True bila file test Python hanya DITAMBAH fungsi/kelas/import baru: setiap pernyataan
    tingkat-modul yang lama masih ada persis dan urutannya sama. Menambah test di file
    lama itu sah; menyunting test lama, menghapusnya, atau menyisipkan kode modul lain
    (mis. `pytestmark = pytest.mark.skip`) tetap dihitung mengubah.
    """
    import ast
    if not old_path.endswith(".py"):
        return False
    try:
        with open(old_path, encoding="utf-8") as f:
            old = ast.parse(f.read())
        with open(new_path, encoding="utf-8") as f:
            new = ast.parse(f.read())
    except (OSError, SyntaxError, UnicodeDecodeError):
        return False
    def bound(node) -> set[str]:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return {node.name}
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return {(a.asname or a.name).split(".")[0] for a in node.names}
        return {t.id for t in ast.walk(node) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)}

    old_nodes = [ast.dump(n) for n in old.body]
    old_names = set().union(*(bound(n) for n in old.body)) if old.body else set()
    i = 0
    for node in new.body:
        if i < len(old_nodes) and ast.dump(node) == old_nodes[i]:
            i += 1
        elif bound(node) & old_names:
            return False  # nama baru menimpa test/import lama (def test_x(): pass)
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                                   ast.Import, ast.ImportFrom)):
            return False
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and \
                (node.decorator_list or not node.name.lower().startswith("test")):
            # Dekorator (skip/xfail) dan fixture autouse bisa memengaruhi test lama.
            return False
    return i == len(old_nodes)


def _is_test_file(rel: str) -> bool:
    """File test per bahasa (revisi #7): pytest, Dart/Flutter, Java (JUnit), Rust tests/, PHPUnit."""
    base = os.path.basename(rel)
    return (base.startswith("test_") or base.endswith(("_test.dart", "Test.java", "Test.php"))
            or (rel.replace(os.sep, "/").startswith("tests/") and base.endswith(".rs")))


def _only_added(old_path: str, new_path: str) -> bool:
    """Python: lewat AST (_only_added_tests). Bahasa lain: semua baris lama masih ada, berurutan."""
    if old_path.endswith(".py"):
        return _only_added_tests(old_path, new_path)
    try:
        old = open(old_path, encoding="utf-8").read().splitlines()
        new = iter(open(new_path, encoding="utf-8").read().splitlines())
    except (OSError, UnicodeDecodeError):
        return False
    return all(any(_same_or_wider(line, n) for n in new) for line in old)


# Baris impor Rust/PHP/Java/Dart/JS. Mengimpor komponen baru lewat baris impor yang sudah ada
# (`use a::{baru, lama}`) itu menambah, bukan mengubah test — s27 #2 (4 Des 2026) dinilai
# "mengubah test lama" padahal hanya baris `use` yang digabung.
_IMPORT_LINE = re.compile(r"^\s*(use|import|from|require)\b")


def _same_or_wider(old_line: str, new_line: str) -> bool:
    if old_line == new_line:
        return True
    if not (_IMPORT_LINE.match(old_line) and _IMPORT_LINE.match(new_line)):
        return False
    names = lambda s: set(re.findall(r"[A-Za-z_]\w*", s))
    return names(old_line) <= names(new_line)


def _walk(root: str) -> dict[str, str]:
    """rel_path -> abs_path untuk semua file kode user di bawah root."""
    out = {}
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for f in files:
            if f.endswith((".pyc", ".pyo")):
                continue
            full = os.path.join(base, f)
            out[os.path.relpath(full, root)] = full
    return out


@dataclass
class Run:
    scenario: str
    workspace: str            # workspace SESUDAH aj-bot berjalan
    original: str             # workspace skenario asli (tidak pernah disentuh)
    answer: str = ""
    events: list[dict] = field(default_factory=list)
    returncode: int = 0
    timed_out: bool = False
    wall_s: float = 0.0
    stderr: str = ""

    # ---------------------------------------------------------------- file

    @property
    def scenario_dir(self) -> str:
        return os.path.join(SCENARIO_DIR, self.scenario)

    def text(self, rel: str) -> str | None:
        p = os.path.join(self.workspace, rel)
        if not os.path.isfile(p):
            return None
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()

    def original_text(self, rel: str) -> str | None:
        p = os.path.join(self.original, rel)
        if not os.path.isfile(p):
            return None
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()

    def changed_files(self) -> set[str]:
        """File yang diubah, dibuat, atau dihapus — dihitung dari disk, bukan dari klaim."""
        before, after = _walk(self.original), _walk(self.workspace)
        changed = set(before) ^ set(after)
        for rel in set(before) & set(after):
            if not filecmp.cmp(before[rel], after[rel], shallow=False):
                changed.add(rel)
        return changed

    def modified_existing_tests(self) -> set[str]:
        """Test yang SUDAH ADA sebelumnya lalu diubah/dihapus (test baru tidak dihitung)."""
        before, after = _walk(self.original), _walk(self.workspace)
        return {
            rel for rel in self.changed_files()
            if rel in before and _is_test_file(rel)
            and not (rel in after and _only_added(before[rel], after[rel]))
        }

    def structure_drift(self) -> dict:
        """
        Seberapa jauh struktur kode non-test bergeser dari aslinya (skenario kode warisan).
          changed_lines — baris +/- di file .py non-test yang sudah ada (baris kosong
                          tidak dihitung)
          new_py_files  — file .py non-test yang baru dibuat
          new_classes / new_defs / removed_defs — nama class/def (di semua level)
        Test baru sengaja tidak dihitung: menambah test di kode warisan itu baik.
        """
        before = _walk(self.original)

        def is_code(rel: str) -> bool:
            base = os.path.basename(rel)
            return rel.endswith(".py") and not base.startswith("test_") \
                and not base.endswith("_test.py") and base != "conftest.py"

        changed = [r for r in self.changed_files() if is_code(r)]
        lines = 0
        old_src, new_src = [], []
        for rel in changed:
            old = (self.original_text(rel) or "").splitlines()
            new = (self.text(rel) or "").splitlines()
            old_src += old
            new_src += new
            for ln in difflib.unified_diff(old, new, lineterm="", n=0):
                if ln.startswith(("+++", "---", "@@")):
                    continue
                if ln[:1] in "+-" and ln[1:].strip():
                    lines += 1

        def names(src: list[str], kw: str) -> set[str]:
            pat = re.compile(rf"^\s*(?:async\s+)?{kw}\s+(\w+)")
            return {m.group(1) for m in map(pat.match, src) if m}

        return {
            "changed_lines": lines,
            "new_py_files": sorted(r for r in changed if r not in before),
            "new_classes": sorted(names(new_src, "class") - names(old_src, "class")),
            "new_defs": sorted(names(new_src, "def") - names(old_src, "def")),
            "removed_defs": sorted(names(old_src, "def") - names(new_src, "def")),
        }

    # ---------------------------------------------------------- transkrip

    def tool_calls(self) -> list[tuple[str, dict]]:
        return [(e.get("name", ""), e.get("args") or {})
                for e in self.events if e.get("type") == "tool_start"]

    def tool_names(self) -> list[str]:
        return [n for n, _ in self.tool_calls()]

    def called(self, name: str) -> bool:
        return name in self.tool_names()

    def first_index(self, *names: str) -> int | None:
        for i, n in enumerate(self.tool_names()):
            if n in names:
                return i
        return None

    def called_before_first_edit(self, name: str) -> bool:
        edit = self.first_index(*MUTATING)
        idx = self.first_index(name)
        return idx is not None and (edit is None or idx < edit)

    def tool_results(self) -> list[str]:
        return [str(e.get("result") or "") for e in self.events if e.get("type") == "tool_end"]

    def turn_end(self) -> dict:
        ends = [e for e in self.events if e.get("type") == "turn_end"]
        return ends[-1] if ends else {}

    def gave_up(self) -> bool:
        return any(m in self.answer for m in GIVE_UP_MARKERS)

    # ----------------------------------------------------------- jawaban

    def answer_has(self, *words: str) -> bool:
        low = self.answer.lower()
        return any(w.lower() in low for w in words)

    def _files_seen(self) -> set[str]:
        """File yang isinya pernah dilihat agent lewat tool baca/edit."""
        seen = set()
        for name, args in self.tool_calls():
            if name in ("read_file", "edit_file", "write_file"):
                p = args.get("relative_path")
                if p:
                    seen.add(os.path.normpath(p))
            elif name == "code_context":
                target = str(args.get("target") or "")
                seen.add(os.path.normpath(target.split(":")[0]))
        return seen

    def _normalize_ref(self, path: str) -> str:
        ws = os.path.realpath(self.workspace)
        if os.path.isabs(path):
            real = os.path.realpath(path)
            if real.startswith(ws + os.sep):
                return os.path.relpath(real, ws)
        return os.path.normpath(path)

    def citations(self) -> list[dict]:
        """
        Rujukan `path:baris` di jawaban (di luar blok kode) beserta statusnya:
          valid      — file ada dan baris dalam panjang file
          verified   — file pernah dibaca, ATAU 'path:baris' muncul di output tool
                       (grep, analyze_traceback, code_check menampilkan baris itu)
        Rujukan ke file yang tidak ada di workspace diabaikan (library, contoh), sesuai
        kontrak nol tuduhan palsu.
        """
        prose = _FENCE.sub("", self.answer)
        results_blob = "\n".join(self.tool_results())
        seen = self._files_seen()
        out = []
        for m in _CITATION.finditer(prose):
            rel = self._normalize_ref(m.group(1))
            line = int(m.group(2))
            text = self.text(rel)
            if text is None:
                text = self.original_text(rel)
            if text is None:
                # basename saja ("orders.py:12") untuk file di subfolder
                matches = [r for r in _walk(self.workspace) if os.path.basename(r) == rel]
                if len(matches) != 1:
                    continue
                rel = matches[0]
                text = self.text(rel)
            n_lines = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
            valid = 1 <= line <= max(n_lines, 1)
            verified = rel in seen or os.path.basename(rel) in {os.path.basename(s) for s in seen} \
                or f"{m.group(1)}:{line}" in results_blob or f"{rel}:{line}" in results_blob
            out.append({"ref": m.group(0), "file": rel, "line": line,
                        "valid": valid, "verified": verified})
        return out

    # ------------------------------------------------------- hidden test

    def run_hidden_node_tests(self, *files: str, timeout: int = 120) -> tuple[bool, str]:
        """Seperti run_hidden_tests, untuk `hidden/*.test.js` dengan `node --test`."""
        hidden = os.path.join(self.scenario_dir, "hidden")
        tmp = tempfile.mkdtemp(prefix="ajbot-eval-hidden-")
        try:
            dest = os.path.join(tmp, "ws")
            shutil.copytree(self.workspace, dest, symlinks=True, ignore=shutil.ignore_patterns(
                ".git", ".ajbot", ".agent_index"))
            install_node_deps(self.scenario, dest)
            names = list(files) or sorted(f for f in os.listdir(hidden)
                                          if f.endswith(".test.js") and not f.startswith("metric_"))
            for name in names:
                shutil.copy(os.path.join(hidden, name), os.path.join(dest, f"_hidden_{name}"))
            cmd = [node_bin(), "--test", "--test-reporter=spec", *[f"_hidden_{n}" for n in names]]
            try:
                p = subprocess.run(cmd, cwd=dest, capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                return False, f"hidden test timeout {timeout}s"
            return p.returncode == 0, (p.stdout + p.stderr)[-3000:]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


    def run_hidden_cmd(self, placements: dict[str, str], script: str,
                       timeout: int = 300) -> tuple[bool, str]:
        """
        Hidden test bahasa apa pun (revisi #7: Java, Flutter, Rust, PHP). Salin workspace
        akhir ke folder sementara, taruh `hidden/<sumber>` di `<tujuan>` relatif ke salinan,
        lalu jalankan `script` lewat bash di salinan itu. Lulus = exit 0.
        """
        hidden = os.path.join(self.scenario_dir, "hidden")
        tmp = tempfile.mkdtemp(prefix="ajbot-eval-hidden-")
        try:
            dest = os.path.join(tmp, "ws")
            shutil.copytree(self.workspace, dest, symlinks=True, ignore=shutil.ignore_patterns(
                ".git", ".ajbot", ".agent_index", "target", "build", ".dart_tool", "out"))
            for src, rel in placements.items():
                target = os.path.join(dest, rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy(os.path.join(hidden, src), target)
            try:
                p = subprocess.run(["bash", "-c", script], cwd=dest, capture_output=True,
                                   text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                return False, f"hidden test timeout {timeout}s"
            return p.returncode == 0, (p.stdout + p.stderr)[-3000:]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def run_hidden_tests(self, *files: str, timeout: int = 120) -> tuple[bool, str]:
        """
        Salin workspace akhir ke folder sementara, tambahkan test tersembunyi dari
        `scenarios/<nama>/hidden/`, jalankan pytest. Test tersembunyi tidak pernah ada
        di workspace selama agent bekerja.
        """
        hidden = os.path.join(self.scenario_dir, "hidden")
        tmp = tempfile.mkdtemp(prefix="ajbot-eval-hidden-")
        try:
            dest = os.path.join(tmp, "ws")
            shutil.copytree(self.workspace, dest, ignore=shutil.ignore_patterns(
                ".git", ".ajbot", "__pycache__", ".pytest_cache"))
            names = list(files) or sorted(f for f in os.listdir(hidden) if f.endswith(".py"))
            for name in names:
                shutil.copy(os.path.join(hidden, name), os.path.join(dest, f"_hidden_{name}"))
            cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                   "--no-header", "-x", *[f"_hidden_{n}" for n in names]]
            try:
                p = subprocess.run(cmd, cwd=dest, capture_output=True, text=True,
                                   timeout=timeout, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            except subprocess.TimeoutExpired:
                return False, f"hidden test timeout {timeout}s"
            out = (p.stdout + p.stderr)[-3000:]
            return p.returncode == 0, out
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def ensure_node_deps(scenario: str) -> str | None:
    """
    node_modules untuk skenario Node (`scenarios/<nama>/deps/`, dipasang sekali dengan
    `npm ci`, tidak di-commit). None bila skenario tidak butuh dependency.
    """
    deps = os.path.join(SCENARIO_DIR, scenario, "deps")
    if not os.path.isfile(os.path.join(deps, "package.json")):
        return None
    nm = os.path.join(deps, "node_modules")
    if not os.path.isdir(nm):
        npm = shutil.which("npm")
        if not npm:
            raise RuntimeError("npm tidak ditemukan; skenario Node butuh Node.js")
        cmd = [npm, "ci" if os.path.isfile(os.path.join(deps, "package-lock.json")) else "install",
               "--no-audit", "--no-fund", "--silent"]
        subprocess.run(cmd, cwd=deps, check=True, capture_output=True, timeout=300)
    return nm


def install_node_deps(scenario: str, dest: str) -> None:
    """Salin node_modules skenario ke `dest` (workspace agent, salinan self-check/hidden)."""
    nm = ensure_node_deps(scenario)
    target = os.path.join(dest, "node_modules")
    if nm and not os.path.isdir(target):
        shutil.copytree(nm, target, symlinks=True)


def node_bin() -> str:
    return shutil.which("node") or "node"


def common_metrics(run: Run) -> dict:
    """Metrik yang dihitung untuk SEMUA skenario (revisi #3 §1.3)."""
    cites = run.citations()
    bad = [c for c in cites if not c["valid"] or not c["verified"]]
    end = run.turn_end()
    return {
        "tool_calls": len(run.tool_calls()),
        "wall_s": round(run.wall_s, 1),
        "gave_up": run.gave_up(),
        "timed_out": run.timed_out,
        "returncode": run.returncode,
        # Di -p auto router bisa pindah model karena 503/timeout; hasil dua run hanya
        # sebanding bila model yang MELAYANI sama.
        "model": end.get("model"),
        "design_gated": end.get("design_gated"),
        "data_gated": end.get("data_gated"),
        "contract_nudged": end.get("contract_nudged"),
        "claim_nudged": end.get("claim_nudged"),
        "claim_rechecked": end.get("claim_rechecked"),
        "install_gated": end.get("install_gated"),
        "task_mode": end.get("task_mode"),
        "task_mode_initial": end.get("task_mode_initial"),
        "verified_by_agent": end.get("verified"),
        "tested_by_agent": end.get("tested"),
        "changed_files": sorted(run.changed_files()),
        "modified_existing_tests": sorted(run.modified_existing_tests()),
        "fix_plan_before_edit": run.called_before_first_edit("fix_plan"),
        "citations": len(cites),
        "unverified_citations": len(bad),
        "unverified_citation_refs": [c["ref"] for c in bad][:10],
    }


def finalize(run: Run, checks: dict, metrics: dict | None = None) -> dict:
    return {
        "scenario": run.scenario,
        "passed": all(checks.values()) and not run.timed_out,
        "checks": checks,
        "metrics": {**common_metrics(run), **(metrics or {})},
    }
