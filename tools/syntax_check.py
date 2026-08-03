"""
Pemeriksaan sintaks cepat tanpa dependency eksternal.

Dipakai di dua tempat:
1. `edit_file`/`write_file` memanggilnya tepat setelah menulis, supaya kode yang rusak
   terdeteksi di langkah yang sama — bukan beberapa langkah kemudian lewat traceback
   yang membingungkan.
2. Tool `code_check` untuk memeriksa banyak file sekaligus.

Modul ini sengaja tidak mengimpor modul tools lain agar bisa dipakai dari mana saja
tanpa risiko circular import.
"""

import ast
import json
import os
import shutil
import subprocess

PYTHON_EXT = {".py", ".pyi"}
JSON_EXT = {".json"}
YAML_EXT = {".yml", ".yaml"}
NODE_EXT = {".js", ".mjs", ".cjs"}

CHECKABLE_EXT = PYTHON_EXT | JSON_EXT | YAML_EXT | NODE_EXT


def _context_lines(source: str, lineno: int, col: int | None, radius: int = 2) -> str:
    """Cuplikan sumber di sekitar baris bermasalah, dengan penanda kolom."""
    lines = source.splitlines()
    if not lines or lineno < 1:
        return ""
    lo = max(0, lineno - 1 - radius)
    hi = min(len(lines), lineno + radius)
    out = []
    for i in range(lo, hi):
        text = lines[i]
        if len(text) > 200:
            text = text[:200] + "…"
        out.append(f"{i + 1:6d}→{text}")
        if i + 1 == lineno and col:
            out.append(" " * (7 + max(0, col - 1)) + "^")
    return "\n".join(out)


def python_syntax_error(source: str, filename: str = "<file>") -> str | None:
    """Mengembalikan laporan SyntaxError siap-baca, atau None bila sintaks valid."""
    try:
        compile(source, filename, "exec")
        return None
    except SyntaxError as e:
        lineno = e.lineno or 0
        detail = f"{type(e).__name__} di baris {lineno}"
        if e.offset:
            detail += f" kolom {e.offset}"
        detail += f": {e.msg}"
        snippet = _context_lines(source, lineno, e.offset)
        return f"{detail}\n{snippet}" if snippet else detail
    except ValueError as e:
        # Byte NUL dan sejenisnya: compile() melempar ValueError, bukan SyntaxError.
        return f"ValueError saat mengompilasi: {e}"


def json_syntax_error(source: str) -> str | None:
    try:
        json.loads(source)
        return None
    except json.JSONDecodeError as e:
        snippet = _context_lines(source, e.lineno, e.colno)
        detail = f"JSONDecodeError di baris {e.lineno} kolom {e.colno}: {e.msg}"
        return f"{detail}\n{snippet}" if snippet else detail
    except ValueError as e:
        return f"JSON tidak valid: {e}"


def yaml_syntax_error(source: str) -> str | None:
    try:
        import yaml  # PyYAML opsional; tanpa itu YAML dilewati saja.
    except ImportError:
        return None
    try:
        yaml.safe_load(source)
        return None
    except Exception as e:  # yaml.YAMLError dan turunannya
        mark = getattr(e, "problem_mark", None)
        if mark is not None:
            snippet = _context_lines(source, mark.line + 1, mark.column + 1)
            return f"YAML error di baris {mark.line + 1}: {getattr(e, 'problem', e)}\n{snippet}"
        return f"YAML error: {e}"


def node_syntax_error(abs_path: str) -> str | None:
    """Cek sintaks JavaScript lewat `node --check` bila node tersedia."""
    if not shutil.which("node"):
        return None
    try:
        proc = subprocess.run(
            ["node", "--check", abs_path],
            capture_output=True, text=True, timeout=20,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode == 0:
        return None
    err = (proc.stderr or proc.stdout).strip()
    return err[:1500] or "node --check gagal tanpa pesan."


def check_file(abs_path: str, source: str | None = None) -> str | None:
    """
    Memeriksa sintaks satu file berdasarkan ekstensinya.

    Mengembalikan None bila valid atau tipe file tidak didukung.
    """
    ext = os.path.splitext(abs_path)[1].lower()
    if ext not in CHECKABLE_EXT:
        return None

    if ext in NODE_EXT:
        return node_syntax_error(abs_path)

    if source is None:
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                source = f.read()
        except OSError as e:
            return f"tidak bisa dibaca: {e}"

    if ext in PYTHON_EXT:
        return python_syntax_error(source, abs_path)
    if ext in JSON_EXT:
        return json_syntax_error(source)
    if ext in YAML_EXT:
        return yaml_syntax_error(source)
    return None


# ------------------------------------------------------- pemeriksaan pola AST
#
# Bukan pengganti linter sungguhan, tetapi menangkap bug yang benar-benar sering
# muncul di kode hasil generate model dan tetap jalan tanpa ruff/flake8 terpasang.

class _PatternVisitor(ast.NodeVisitor):
    def __init__(self):
        self.findings: list[tuple[int, str]] = []
        self.used_names: set[str] = set()
        self.imports: list[tuple[int, str, str]] = []  # (lineno, nama_terikat, statement)
        self._depth = 0

    # --- pengumpulan pemakaian nama ---

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.used_names.add(node.id)
        self.generic_visit(node)

    def visit_Attribute(self, node):
        base = node
        while isinstance(base, ast.Attribute):
            base = base.value
        if isinstance(base, ast.Name):
            self.used_names.add(base.id)
        self.generic_visit(node)

    # --- import ---

    def _record_import(self, node, names):
        stmt = f"baris {node.lineno}"
        for alias in names:
            bound = alias.asname or alias.name.split(".")[0]
            self.imports.append((node.lineno, bound, stmt))

    def visit_Import(self, node):
        if self._depth == 0:
            self._record_import(node, node.names)
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        if self._depth == 0 and not any(a.name == "*" for a in node.names):
            self._record_import(node, node.names)
        self.generic_visit(node)

    # --- pola bermasalah ---

    def _check_function(self, node):
        args = node.args
        defaults = list(args.defaults) + [d for d in args.kw_defaults if d is not None]
        for d in defaults:
            if isinstance(d, (ast.List, ast.Dict, ast.Set)) or (
                isinstance(d, ast.Call) and isinstance(d.func, ast.Name)
                and d.func.id in {"list", "dict", "set"}
            ):
                self.findings.append((
                    node.lineno,
                    f"default argument mutable di '{node.name}()' — nilainya dibagi antar "
                    f"pemanggilan. Pakai None lalu buat objeknya di dalam fungsi.",
                ))
                break
        self._depth += 1
        self.generic_visit(node)
        self._depth -= 1

    visit_FunctionDef = _check_function
    visit_AsyncFunctionDef = _check_function

    def visit_ClassDef(self, node):
        self._depth += 1
        self.generic_visit(node)
        self._depth -= 1

    def _check_loop(self, node):
        """
        Loop yang badannya berakhir dengan `return` tanpa syarat hanya bisa berjalan satu
        iterasi. Ini kesalahan indentasi yang sangat sering terjadi saat menambahkan nilai
        kembalian default: `return None` masuk ke DALAM loop, bukan sesudahnya — dan
        sintaksnya tetap sah sehingga tidak tertangkap sebagai error.

        Hanya diperiksa bila badan loop punya lebih dari satu statement, supaya idiom
        "ambil elemen pertama" (`for x in xs: return x`) tidak ikut dilaporkan.
        """
        body = node.body
        if len(body) >= 2 and isinstance(body[-1], ast.Return):
            self.findings.append((
                body[-1].lineno,
                f"`return` ini berada DI DALAM loop baris {node.lineno} tanpa syarat, jadi loop "
                f"hanya bisa berjalan satu iterasi. Kalau maksudnya nilai default setelah loop "
                f"selesai, kurangi indentasinya agar sejajar dengan `for`/`while`.",
            ))
        self.generic_visit(node)

    visit_For = _check_loop
    visit_AsyncFor = _check_loop
    visit_While = _check_loop

    def visit_ExceptHandler(self, node):
        body_is_pass = len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
        if node.type is None:
            self.findings.append((
                node.lineno,
                "bare `except:` juga menangkap KeyboardInterrupt/SystemExit. "
                "Sebutkan exception yang memang diharapkan.",
            ))
        elif body_is_pass:
            self.findings.append((
                node.lineno,
                "`except ...: pass` menelan error tanpa jejak. Tangani, catat (log), "
                "atau biarkan naik.",
            ))
        self.generic_visit(node)

    def visit_Compare(self, node):
        for op, comp in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(comp, ast.Constant) \
                    and comp.value is None:
                self.findings.append((
                    node.lineno,
                    "perbandingan dengan None sebaiknya memakai `is None` / `is not None`.",
                ))
        self.generic_visit(node)

    def visit_Assert(self, node):
        if isinstance(node.test, ast.Tuple) and node.test.elts:
            self.findings.append((
                node.lineno,
                "`assert (a, b)` selalu bernilai True karena tuple tidak kosong. "
                "Hapus tanda kurungnya.",
            ))
        self.generic_visit(node)


def _exported_names(tree: ast.Module) -> set[str]:
    """Nama yang diekspor lewat `__all__` — dipakai, meski tidak dirujuk di file ini."""
    exported: set[str] = set()
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AugAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
            continue
        value = node.value
        if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
            for elt in value.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    exported.add(elt.value)
    return exported


def python_pattern_findings(source: str) -> list[str]:
    """Temuan pola bermasalah pada kode Python. Kosong bila tidak ada."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []

    visitor = _PatternVisitor()
    visitor.visit(tree)

    findings = list(visitor.findings)
    # Modul re-export (mis. paket `__init__.py`) mengimpor nama justru untuk diteruskan;
    # tanpa pengecualian ini setiap re-export dilaporkan sebagai import tak terpakai.
    used = visitor.used_names | _exported_names(tree)
    seen: set[str] = set()
    for lineno, bound, _ in visitor.imports:
        if bound in used or bound in seen:
            continue
        seen.add(bound)
        findings.append((lineno, f"import '{bound}' tidak dipakai di file ini."))

    # Baris yang sudah ditandai penulisnya (`# noqa`) tidak dilaporkan ulang.
    lines = source.splitlines()
    def suppressed(lineno: int) -> bool:
        return 1 <= lineno <= len(lines) and "noqa" in lines[lineno - 1].lower()

    findings = [f for f in findings if not suppressed(f[0])]
    findings.sort(key=lambda item: item[0])
    return [f"baris {lineno}: {msg}" for lineno, msg in findings]


def external_linter(abs_path: str) -> tuple[str, str] | None:
    """
    Menjalankan linter proyek bila terpasang (ruff, lalu pyflakes).

    Returns:
        (nama_linter, output) atau None bila tidak ada linter / tidak ada temuan.
    """
    if os.path.splitext(abs_path)[1].lower() not in PYTHON_EXT:
        return None

    candidates = [
        ("ruff", ["ruff", "check", "--output-format", "concise", abs_path]),
        ("pyflakes", ["pyflakes", abs_path]),
    ]
    for name, cmd in candidates:
        if not shutil.which(cmd[0]):
            continue
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        except (subprocess.TimeoutExpired, OSError):
            continue
        out = (proc.stdout or "").strip() or (proc.stderr or "").strip()
        if proc.returncode == 0:
            return None
        if out:
            return name, out[:4000]
    return None
