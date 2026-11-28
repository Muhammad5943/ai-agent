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
import builtins
import json
import re
import os
import shutil
import subprocess
import tempfile

PYTHON_EXT = {".py", ".pyi"}
JSON_EXT = {".json"}
YAML_EXT = {".yml", ".yaml"}
NODE_EXT = {".js", ".mjs", ".cjs"}
# TypeScript/JSX diperiksa lewat transpiler Bun (`bun build --no-bundle`): hanya sintaks,
# tanpa resolusi import dan tanpa type check — cepat dan tidak berisik di proyek yang
# tsc-nya sudah penuh error lama. Tanpa ini file .ts dilewati diam-diam dan code_check
# melaporkan "semua bersih" untuk proyek Bun yang tidak satu file pun diperiksa.
TS_EXT = {".ts", ".tsx", ".mts", ".cts", ".jsx"}

# Rust diperiksa sintaksnya lewat rustfmt (parse saja, file tidak diubah). Error tipe dan
# borrow-checker ditangkap terpisah oleh `cargo check` di code_check — terlalu lambat dan
# terlalu berisik untuk dijalankan setelah setiap edit, saat refactor lintas file wajar
# rusak sementara.
RUST_EXT = {".rs"}

# Vue SFC (revisi #5): sintaks blok <script> lewat Bun, nama tak terdefinisi lewat
# tree-sitter (tools/js_scope_check.py). Dulu .vue dilewati diam-diam.
VUE_EXT = {".vue"}

# Revisi #7 (debugging poliglot). Ketiganya hanya SINTAKS: tanpa dependency proyek, error
# semantik (simbol/paket tak dikenal) akan jadi tuduhan palsu. Lapisan semantik ada di
# code_check (dart analyze dengan package_config, javac/gradle bila proyeknya bisa dikompilasi).
JAVA_EXT = {".java"}
DART_EXT = {".dart"}
PHP_EXT = {".php"}

CHECKABLE_EXT = (PYTHON_EXT | JSON_EXT | YAML_EXT | NODE_EXT | TS_EXT | RUST_EXT | VUE_EXT
                 | JAVA_EXT | DART_EXT | PHP_EXT)

# Alat per ekstensi untuk checker_available (bahasa yang pemeriksanya program luar).
_EXTERNAL = {**{e: "javac" for e in JAVA_EXT}, **{e: "dart" for e in DART_EXT},
             **{e: "php" for e in PHP_EXT}}


def checker_available(ext: str) -> bool:
    """Apakah ada alat untuk memeriksa ekstensi ini di mesin sekarang."""
    ext = ext.lower()
    if ext in NODE_EXT:
        return shutil.which("node") is not None
    if ext in TS_EXT or ext in VUE_EXT:
        return shutil.which("bun") is not None
    if ext in RUST_EXT:
        return shutil.which("rustfmt") is not None
    if ext in _EXTERNAL:
        return shutil.which(_EXTERNAL[ext]) is not None
    return ext in CHECKABLE_EXT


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


def ts_syntax_error(abs_path: str) -> str | None:
    """Cek sintaks TypeScript/JSX lewat transpiler Bun bila bun tersedia."""
    if not shutil.which("bun"):
        return None
    try:
        proc = subprocess.run(
            ["bun", "build", "--no-bundle", abs_path],
            capture_output=True, text=True, timeout=20,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode == 0:
        return None
    err = (proc.stderr or proc.stdout).strip()
    return err[:1500] or "bun build --no-bundle gagal tanpa pesan."


def rust_syntax_error(abs_path: str) -> str | None:
    """Cek sintaks Rust lewat `rustfmt --emit stdout` (tidak menyentuh file) bila tersedia."""
    if not shutil.which("rustfmt"):
        return None
    try:
        proc = subprocess.run(
            ["rustfmt", "--edition", "2021", "--emit", "stdout", abs_path],
            cwd=os.path.dirname(abs_path) or None,
            capture_output=True, text=True, timeout=20,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode == 0:
        return None
    err = (proc.stderr or "").strip()
    # rustfmt juga gagal untuk hal non-sintaks (modul `mod x;` yang belum dibuat, cwd yang
    # hilang, toolchain bermasalah). Hanya error parser — yang selalu menunjuk lokasi di
    # file lewat `-->` — dihitung sebagai sintaks rusak.
    if not err.startswith("error") or "-->" not in err:
        return None
    return err[:1500]


def _run_checker(cmd: list[str], cwd: str | None, timeout: int = 60) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None


def java_syntax_error(abs_path: str) -> str | None:
    """
    Sintaks Java lewat `javac --should-stop=ifNoError=PARSE`: javac berhenti setelah parsing,
    jadi import/simbol dari dependency yang tidak ada (Spring, Android, library Maven) TIDAK
    dilaporkan. Tanpa opsi itu satu file Spring yang benar pun akan dituduh error.
    """
    if not shutil.which("javac"):
        return None
    with tempfile.TemporaryDirectory(prefix="ajbot-javac-") as out:
        proc = _run_checker(["javac", "-proc:none", "-nowarn", "-Xlint:none", "-encoding", "UTF-8",
                             "--should-stop=ifNoError=PARSE", "-d", out, abs_path],
                            os.path.dirname(abs_path) or None)
    if proc is None or proc.returncode == 0:
        return None
    err = (proc.stderr or proc.stdout or "").strip()
    # Hanya error yang menunjuk lokasi di file ini; masalah toolchain/opsi bukan sintaks.
    if f"{os.path.basename(abs_path)}:" not in err or "error:" not in err:
        return None
    return err[:1500]


def dart_syntax_error(abs_path: str) -> str | None:
    """
    Sintaks Dart lewat `dart analyze --format=machine`, hanya baris bertipe SYNTACTIC_ERROR.
    Error semantik (tipe, nama, URI paket) bergantung pada `pub get` dan ditangani terpisah.
    """
    if not shutil.which("dart"):
        return None
    proc = _run_checker(["dart", "analyze", "--format=machine", abs_path],
                        os.path.dirname(abs_path) or None, timeout=120)
    if proc is None:
        return None
    rows = [r for r in dart_machine_rows((proc.stdout or "") + (proc.stderr or ""))
            if r["type"] == "SYNTACTIC_ERROR" and r["severity"] == "ERROR"]
    if not rows:
        return None
    return "\n".join(f"baris {r['line']}:{r['col']}: {r['message']}" for r in rows[:10])


def dart_machine_rows(output: str) -> list[dict]:
    """Baris `SEVERITY|TYPE|CODE|path|line|col|len|message` dari `dart analyze --format=machine`."""
    rows = []
    for line in output.splitlines():
        parts = line.split("|", 7)
        if len(parts) == 8 and parts[0] in ("ERROR", "WARNING", "INFO") and parts[4].isdigit():
            rows.append({"severity": parts[0], "type": parts[1], "code": parts[2], "path": parts[3],
                         "line": int(parts[4]), "col": int(parts[5]) if parts[5].isdigit() else 0,
                         "message": parts[7]})
    return rows


def php_syntax_error(abs_path: str) -> str | None:
    """Sintaks PHP lewat `php -l` — murni parser, tidak memuat autoload/dependency."""
    if not shutil.which("php"):
        return None
    proc = _run_checker(["php", "-d", "display_errors=stderr", "-l", abs_path],
                        os.path.dirname(abs_path) or None, timeout=30)
    if proc is None or proc.returncode == 0:
        return None
    # php mencetak pesan yang sama ke stderr ("PHP Parse error: …") dan stdout ("Parse error: …").
    seen, keep = set(), []
    for l in ((proc.stderr or "") + "\n" + (proc.stdout or "")).splitlines():
        key = re.sub(r"\s+", " ", l.strip().removeprefix("PHP ").strip())
        if "error" in key.lower() and not key.startswith("Errors parsing") and key not in seen:
            seen.add(key)
            keep.append(key)
    err = "\n".join(keep)
    if "on line" not in err:
        return None
    return err.strip()[:1500]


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
    if ext in TS_EXT:
        return ts_syntax_error(abs_path)
    if ext in VUE_EXT:
        from tools.js_scope_check import vue_syntax_error
        return vue_syntax_error(abs_path, source)
    if ext in RUST_EXT:
        return rust_syntax_error(abs_path)
    if ext in JAVA_EXT:
        return java_syntax_error(abs_path)
    if ext in DART_EXT:
        return dart_syntax_error(abs_path)
    if ext in PHP_EXT:
        return php_syntax_error(abs_path)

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

# Penanda temuan yang HAMPIR PASTI bug (bukan sekadar gaya penulisan): nama yang tidak
# terdefinisi, definisi ganda, kode mati. Dipakai `code_check` untuk membedakan mana yang
# wajib diperbaiki sekarang dari mana yang cuma catatan.
CERTAIN_MARK = "[BUG]"


def _body_lists(tree: ast.AST):
    """Semua daftar statement yang membentuk satu scope/blok, beserta node induknya."""
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            body = getattr(node, field, None)
            if isinstance(body, list) and body and isinstance(body[0], ast.stmt):
                yield node, body


def _always_exits(body: list) -> bool:
    """True bila blok ini PASTI keluar (return/raise) di semua cabangnya."""
    if not body:
        return False
    last = body[-1]
    if isinstance(last, (ast.Return, ast.Raise)):
        return True
    if isinstance(last, ast.If):
        return bool(last.orelse) and _always_exits(last.body) and _always_exits(last.orelse)
    if isinstance(last, ast.With) or isinstance(last, ast.AsyncWith):
        return _always_exits(last.body)
    if isinstance(last, ast.Try):
        if last.finalbody and _always_exits(last.finalbody):
            return True
        handlers_exit = all(_always_exits(h.body) for h in last.handlers)
        body_exit = _always_exits(last.orelse or last.body)
        return bool(last.handlers) and handlers_exit and body_exit
    if isinstance(last, ast.While):
        # `while True:` tanpa break tidak pernah jatuh ke bawah.
        const_true = isinstance(last.test, ast.Constant) and bool(last.test.value)
        has_break = any(isinstance(n, ast.Break) for n in ast.walk(last))
        return const_true and not has_break
    if isinstance(last, ast.Match):
        wildcard = any(
            isinstance(c.pattern, ast.MatchAs) and c.pattern.pattern is None and c.guard is None
            for c in last.cases
        )
        return wildcard and all(_always_exits(c.body) for c in last.cases)
    return False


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
        # `from __future__ import annotations` memang tidak pernah dirujuk sebagai nama —
        # ia mengubah perilaku compiler. Melaporkannya sebagai import tak terpakai
        # menuntun agent menghapusnya, dan itu memutus semua anotasi forward reference.
        if node.module == "__future__":
            return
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
        # Loop yang memakai `continue` sebagai penyaring adalah idiom "ambil yang
        # pertama cocok" (`for x in xs: if not match: continue; ...; return x`), dan
        # di situ `return` di akhir badan loop memang benar. Tanpa pengecualian ini
        # pemeriksaan menuduh idiom yang sah, dan tuduhan palsu membuat agent belajar
        # mengabaikan seluruh laporan.
        has_continue = any(isinstance(n, ast.Continue) for n in ast.walk(node))
        if not has_continue and len(body) >= 2 and isinstance(body[-1], ast.Return):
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

    # Pemeriksaan lintas-scope: dijalankan di luar visitor karena butuh melihat
    # SELURUH file sekaligus (nama yang diikat di scope lain, urutan statement dalam
    # satu blok), bukan satu node pada satu waktu.
    for detector in (
        undefined_name_findings,
        duplicate_def_findings,
        unreachable_findings,
        except_order_findings,
        implicit_none_findings,
        self_assign_findings,
    ):
        try:
            findings.extend(detector(tree))
        except RecursionError:
            # File dengan ekspresi sangat bersarang: satu pemeriksaan yang gagal tidak
            # boleh menghilangkan hasil pemeriksaan lainnya.
            continue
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
    # Temuan yang hampir pasti bug ditaruh di atas: pemanggil membatasi jumlah baris
    # yang ditampilkan, dan yang paling mahal untuk dilewatkan harus lolos batas itu.
    findings.sort(key=lambda item: (CERTAIN_MARK not in item[1], item[0]))
    emitted: set[tuple[int, str]] = set()
    out: list[str] = []
    for lineno, msg in findings:
        if (lineno, msg) in emitted:
            continue
        emitted.add((lineno, msg))
        out.append(f"baris {lineno}: {msg}")
    return out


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


# --------------------------------------------------- deteksi bug lintas-scope
#
# Empat kelas bug di bawah adalah yang paling sering DIBUAT oleh agent saat mengedit
# kode — bukan yang paling sering ada di kode manusia. Semuanya lolos dari `compile()`
# (sintaksnya sah) dan tidak terdeteksi tanpa linter eksternal, jadi tanpa pemeriksaan
# ini kerusakan baru muncul sebagai traceback beberapa langkah kemudian, saat jejaknya
# sudah tertimbun edit lain.

_MODULE_DUNDERS = {
    "__file__", "__name__", "__doc__", "__all__", "__package__", "__spec__",
    "__loader__", "__builtins__", "__debug__", "__path__", "__class__",
    "__annotations__", "__dict__", "__module__", "__qualname__",
}


def _annotation_node_ids(tree: ast.AST) -> set[int]:
    """
    Id node yang berada di dalam anotasi tipe.

    Anotasi dilewati saat mencari nama tak terdefinisi: forward reference
    (`def f() -> "Node"`) dan `from __future__ import annotations` membuat nama di
    situ sah walau belum ada saat file dijalankan.
    """
    ids: set[int] = set()
    roots: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and node.annotation is not None:
            roots.append(node.annotation)
        elif isinstance(node, ast.arg) and node.annotation is not None:
            roots.append(node.annotation)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
            roots.append(node.returns)
    for root in roots:
        for sub in ast.walk(root):
            ids.add(id(sub))
    return ids


def _collect_bound(node: ast.AST, bound: set[str]) -> None:
    """Semua nama yang PERNAH diikat di file ini, di scope mana pun."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        bound.add(node.name)
        args = node.args
        for a in (list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)):
            bound.add(a.arg)
        if args.vararg:
            bound.add(args.vararg.arg)
        if args.kwarg:
            bound.add(args.kwarg.arg)
    elif isinstance(node, ast.Lambda):
        args = node.args
        for a in (list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)):
            bound.add(a.arg)
        if args.vararg:
            bound.add(args.vararg.arg)
        if args.kwarg:
            bound.add(args.kwarg.arg)
    elif isinstance(node, ast.ClassDef):
        bound.add(node.name)
    elif isinstance(node, (ast.Import, ast.ImportFrom)):
        for alias in node.names:
            bound.add(alias.asname or alias.name.split(".")[0])
    elif isinstance(node, (ast.Global, ast.Nonlocal)):
        bound.update(node.names)
    elif isinstance(node, ast.ExceptHandler) and node.name:
        bound.add(node.name)
    elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        bound.add(node.id)
    elif isinstance(node, ast.MatchAs) and node.name:
        bound.add(node.name)
    elif isinstance(node, ast.MatchStar) and node.name:
        bound.add(node.name)
    elif isinstance(node, ast.MatchMapping) and node.rest:
        bound.add(node.rest)
    elif hasattr(ast, "TypeAlias") and isinstance(node, getattr(ast, "TypeAlias")):
        target = getattr(node, "name", None)
        if isinstance(target, ast.Name):
            bound.add(target.id)
    for child in ast.iter_child_nodes(node):
        _collect_bound(child, bound)


def undefined_name_findings(tree: ast.Module) -> list[tuple[int, str]]:
    """
    Nama yang dipakai tetapi tidak pernah diikat di file ini dan bukan builtin.

    Ini penangkap regresi paling langsung: import yang terhapus saat edit, fungsi
    yang diganti nama tapi masih dipanggil dengan nama lama, dan salah tulis. Semua
    memicu NameError saat baris itu dijalankan — sering kali baru berbulan-bulan
    kemudian kalau barisnya jarang lewat.

    Sengaja SANGAT konservatif: sebuah nama dianggap aman bila diikat di mana pun di
    file ini (scope mana pun), dan file dengan `import *` dilewati seluruhnya — lebih
    baik melewatkan bug daripada menuduh kode yang benar.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
            return []
        # globals()/locals() yang dipakai untuk menyuntik nama membuat analisis statis
        # tidak bisa dipercaya lagi.
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in {"exec", "eval"}:
            return []

    bound: set[str] = set()
    _collect_bound(tree, bound)
    safe = bound | set(dir(builtins)) | _MODULE_DUNDERS
    skip_ids = _annotation_node_ids(tree)

    seen: dict[str, int] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name) or not isinstance(node.ctx, ast.Load):
            continue
        if id(node) in skip_ids or node.id in safe or node.id in seen:
            continue
        seen[node.id] = node.lineno

    return [
        (lineno, (
            f"{CERTAIN_MARK} nama '{name}' dipakai tapi tidak pernah didefinisikan atau "
            f"diimpor di file ini — baris ini akan memicu NameError saat dijalankan. "
            f"Penyebab tersering: import yang terhapus saat edit, atau fungsi yang diganti "
            f"nama sementara pemanggilnya belum ikut diganti."
        ))
        for name, lineno in sorted(seen.items(), key=lambda kv: kv[1])[:8]
    ]


_OVERLOAD_DECORATORS = {
    "overload", "typing.overload", "property", "setter", "getter", "deleter",
    "register", "singledispatch", "singledispatchmethod",
}


def _decorator_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for dec in getattr(node, "decorator_list", []) or []:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, ast.Attribute):
            names.add(target.attr)
    return names


def duplicate_def_findings(tree: ast.Module) -> list[tuple[int, str]]:
    """
    Dua definisi dengan nama sama di scope yang sama: yang pertama mati begitu saja.

    Bentuk paling sering: agent menambahkan kembali method yang sudah ada karena
    tidak membaca seluruh kelas lebih dulu. Kodenya jalan, tetapi salah satu versi —
    biasanya yang benar — tidak pernah dipakai.
    """
    out: list[tuple[int, str]] = []
    for parent, body in _body_lists(tree):
        if not isinstance(parent, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                   ast.AsyncFunctionDef)):
            continue
        first: dict[str, int] = {}
        for stmt in body:
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if _decorator_names(stmt) & _OVERLOAD_DECORATORS:
                continue
            if stmt.name in first:
                where = f"kelas {parent.name}" if isinstance(parent, ast.ClassDef) else "file ini"
                out.append((stmt.lineno, (
                    f"{CERTAIN_MARK} '{stmt.name}' didefinisikan DUA KALI di {where} "
                    f"(sebelumnya di baris {first[stmt.name]}). Definisi yang pertama "
                    f"tertimpa dan tidak pernah dipakai — gabungkan keduanya, atau hapus "
                    f"yang tidak dipakai. Pastikan dulu versi mana yang benar."
                )))
            else:
                first[stmt.name] = stmt.lineno
    return out


def unreachable_findings(tree: ast.Module) -> list[tuple[int, str]]:
    """Statement setelah return/raise/break/continue di blok yang sama: tidak pernah jalan."""
    out: list[tuple[int, str]] = []
    for _, body in _body_lists(tree):
        for i, stmt in enumerate(body[:-1]):
            if isinstance(stmt, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                kind = type(stmt).__name__.lower()
                out.append((body[i + 1].lineno, (
                    f"{CERTAIN_MARK} kode di baris ini tidak pernah dieksekusi karena "
                    f"`{kind}` di baris {stmt.lineno} sudah keluar dari blok. Kalau ini "
                    f"perbaikan yang baru Anda tambahkan, letaknya salah — pindahkan ke "
                    f"ATAS `{kind}` itu, atau kurangi/ tambah indentasinya."
                )))
                break
    return out


def implicit_none_findings(tree: ast.Module) -> list[tuple[int, str]]:
    """
    Fungsi yang di satu jalur mengembalikan nilai dan di jalur lain None secara implisit.

    Inilah pabrik `AttributeError: 'NoneType' object has no attribute ...` — errornya
    muncul di tempat LAIN (di pemanggil), jauh dari sebabnya, sehingga paling mahal
    dilacak. Hanya dilaporkan bila fungsinya memang punya `return <nilai>`, bukan
    prosedur biasa.
    """
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        returns = [
            n for n in ast.walk(node)
            if isinstance(n, ast.Return) and _owner_is(node, n)
        ]
        has_value = [r for r in returns if r.value is not None]
        if not has_value:
            continue
        if any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(node)):
            continue
        bare = [r for r in returns if r.value is None]
        falls_through = not _always_exits(node.body)
        if not bare and not falls_through:
            continue
        cause = "ada `return` tanpa nilai" if bare else "eksekusi bisa jatuh sampai akhir fungsi"
        out.append((node.lineno, (
            f"'{node.name}()' mengembalikan nilai di satu jalur tapi None di jalur lain "
            f"({cause}). Pemanggilnya akan kena AttributeError/TypeError di tempat yang jauh "
            f"dari sini. Tentukan kontraknya: selalu mengembalikan nilai, melempar exception, "
            f"atau nyatakan None sebagai hasil yang sah dan periksa di semua pemanggil."
        )))
    return out


def _owner_is(func: ast.AST, target: ast.AST) -> bool:
    """True bila `target` milik `func`, bukan milik fungsi bersarang di dalamnya."""
    for child in ast.iter_child_nodes(func):
        if child is target:
            return True
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if _owner_is(child, target):
            return True
    return False


_BROAD_EXCEPTIONS = {"Exception", "BaseException"}


def except_order_findings(tree: ast.Module) -> list[tuple[int, str]]:
    """`except Exception` di atas handler yang lebih spesifik: handler di bawahnya mati."""
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        for i, handler in enumerate(node.handlers[:-1]):
            names = _exception_names(handler.type)
            if names & _BROAD_EXCEPTIONS:
                out.append((node.handlers[i + 1].lineno, (
                    f"{CERTAIN_MARK} handler ini tidak pernah jalan: `except Exception` di "
                    f"baris {handler.lineno} sudah menangkap semuanya lebih dulu. Urutkan dari "
                    f"yang paling spesifik ke yang paling umum."
                )))
                break
    return out


def _exception_names(node) -> set[str]:
    if node is None:
        return set()
    items = node.elts if isinstance(node, ast.Tuple) else [node]
    out = set()
    for item in items:
        if isinstance(item, ast.Name):
            out.add(item.id)
        elif isinstance(item, ast.Attribute):
            out.add(item.attr)
    return out


def self_assign_findings(tree: ast.Module) -> list[tuple[int, str]]:
    """`x = x` — biasanya sisa edit yang setengah jalan, dan menutupi nilai yang hilang."""
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target, value = node.targets[0], node.value
        if isinstance(target, ast.Name) and isinstance(value, ast.Name) \
                and target.id == value.id:
            out.append((node.lineno, (
                f"`{target.id} = {target.id}` tidak melakukan apa pun — biasanya sisa edit "
                f"yang belum selesai. Periksa nilai apa yang seharusnya di sisi kanan."
            )))
    return out


def certain_findings(findings: list[str]) -> list[str]:
    """Bagian dari temuan yang hampir pasti bug, bukan sekadar catatan gaya."""
    return [f for f in findings if CERTAIN_MARK in f]
