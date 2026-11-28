"""
Tool `code_context`: memahami satu unit kode sebelum mengubahnya.

Masalah yang dipecahkan: `read_file` memberi potongan baris, tetapi agent masih harus
menebak batas fungsi, siapa pemanggilnya, dan simbol apa yang dipakai di dalamnya —
dan tebakan itulah sumber utama perbaikan yang salah sasaran. Tool ini mengembalikan
satu paket konteks yang lengkap untuk sebuah fungsi/method/kelas:

  - batas unit yang tepat (termasuk dekorator), signature, dan docstring
  - sumber lengkap unit tersebut, bernomor baris
  - import yang benar-benar dipakai di dalam unit
  - simbol yang dipanggil unit ini (callee) beserta lokasi definisinya bila ada di repo
  - siapa saja yang memanggil unit ini (caller) — untuk menilai dampak perubahan
  - titik keluar: return / raise / yield, dan exception yang ditangkap

Untuk Python analisisnya berbasis `ast` sehingga akurat. Untuk bahasa lain dipakai
heuristik brace/indentasi, dan hal itu dinyatakan eksplisit di outputnya.
"""

import ast
import builtins
import os
import re

from tools.base import BaseTool, truncate_output
from tools.file_state import tracker
from core.secret_files import is_secret_path, secret_refusal
from tools.file_tools import BINARY_EXT, IGNORED_DIRS, resolve_path

MAX_UNIT_LINES = 400
MAX_CALLERS = 20
MAX_SCAN_FILE_BYTES = 1_500_000

_BUILTIN_NAMES = set(dir(builtins))

CODE_EXT = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs",
    ".java", ".kt", ".dart", ".rb", ".php", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".swift",
}

# Baris yang tampak seperti awal sebuah fungsi/kelas di bahasa non-Python.
_GENERIC_SIG_RE = re.compile(
    r"""^\s*(?:export\s+(?:default\s+)?)?(?:public|private|protected|internal)?\s*
        (?:static\s+|final\s+|abstract\s+|async\s+|virtual\s+|override\s+)*
        (?:
            (?:function|func|fn|def|sub|class|struct|interface|impl|type)\s+(?P<kw>[A-Za-z_$][\w$]*)
          | (?:const|let|var)\s+(?P<var>[A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|\([^;]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)
          | (?P<ret>[\w<>\[\],:\s*&.]+?)\s+(?P<meth>[A-Za-z_$][\w$]*)\s*\([^;{]*\)\s*(?:const\s*)?(?:->\s*[\w<>\[\],:\s*&.]+)?\s*\{?\s*$
          # Method gaya TS/JS tanpa tipe kembalian di depan: 'open(x): void {' / 'run() {'
          | (?P<bare>[A-Za-z_$][\w$]*)\s*\([^;{]*\)\s*(?::\s*[\w<>\[\],|\s.]+?)?\s*\{\s*$
        )
    """,
    re.VERBOSE,
)

# Kata kunci yang bentuknya menyerupai pemanggilan fungsi tetapi bukan definisi.
_NOT_A_NAME = {
    "if", "for", "while", "switch", "catch", "return", "else", "do", "try",
    "finally", "with", "using", "elif", "except", "match", "case", "await",
}


# --------------------------------------------------------------------- model

class Unit:
    """Satu unit kode: fungsi, method, atau kelas."""

    def __init__(self, kind: str, name: str, qualname: str, start: int, end: int,
                 node: ast.AST | None = None, signature: str = ""):
        self.kind = kind
        self.name = name
        self.qualname = qualname
        self.start = start          # 1-based, termasuk dekorator
        self.end = end              # 1-based, inklusif
        self.node = node
        self.signature = signature

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    def label(self) -> str:
        return f"{self.kind} {self.qualname} (baris {self.start}-{self.end})"


# ------------------------------------------------------- pembacaan file dasar

def read_lines(abs_path: str) -> list[str] | None:
    try:
        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return None


def render_lines(lines: list[str], start: int, end: int, highlight: int | None = None) -> str:
    """Render baris [start, end] (1-based, inklusif) dengan nomor baris."""
    out = []
    for i in range(max(1, start), min(len(lines), end) + 1):
        text = lines[i - 1]
        if len(text) > 400:
            text = text[:400] + "…"
        marker = ">>>" if i == highlight else "   "
        out.append(f"{marker}{i:6d}→{text}")
    return "\n".join(out)


def is_python(abs_path: str) -> bool:
    return os.path.splitext(abs_path)[1].lower() in {".py", ".pyi"}


# -------------------------------------------------------------- analisis Python

def _decorator_start(node) -> int:
    lines = [node.lineno]
    for dec in getattr(node, "decorator_list", []) or []:
        lines.append(dec.lineno)
    return min(lines)


def _py_signature(node, source_lines: list[str]) -> str:
    """Signature satu baris, direkonstruksi dari sumber agar apa adanya."""
    if isinstance(node, ast.ClassDef):
        first = source_lines[node.lineno - 1].strip()
        return first.rstrip(":")
    end = node.body[0].lineno - 1 if node.body else node.lineno
    raw = " ".join(
        ln.strip() for ln in source_lines[node.lineno - 1:max(node.lineno, end)]
    )
    raw = re.sub(r"\s+", " ", raw).strip()
    cut = raw.rfind(":")
    return (raw[:cut] if cut > 0 else raw).strip()


def python_units(tree: ast.AST, source_lines: list[str]) -> list[Unit]:
    """Semua fungsi/method/kelas di file, termasuk yang bersarang di if/try."""
    units: list[Unit] = []

    def walk(node, stack: list):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                parent_names = [p.name for p in stack]
                if isinstance(child, ast.ClassDef):
                    kind = "class"
                elif stack and isinstance(stack[-1], ast.ClassDef):
                    kind = "method"
                else:
                    kind = "function"
                if isinstance(child, ast.AsyncFunctionDef) and kind != "class":
                    kind = f"async {kind}"
                units.append(Unit(
                    kind=kind,
                    name=child.name,
                    qualname=".".join([*parent_names, child.name]),
                    start=_decorator_start(child),
                    end=child.end_lineno or child.lineno,
                    node=child,
                    signature=_py_signature(child, source_lines),
                ))
                walk(child, [*stack, child])
            else:
                walk(child, stack)

    walk(tree, [])
    return units


def innermost_unit(units: list[Unit], line: int) -> Unit | None:
    """Unit terdalam yang memuat `line`."""
    covering = [u for u in units if u.start <= line <= u.end]
    if not covering:
        return None
    return max(covering, key=lambda u: (u.start, -u.end))


def _call_name(node: ast.AST) -> str | None:
    """Nama terpanggil dalam bentuk dotted, mis. 'self._run' atau 'json.dumps'."""
    parts = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    elif isinstance(cur, ast.Call):
        return None
    elif parts:
        parts.append("<expr>")
    else:
        return None
    return ".".join(reversed(parts))


def _module_imports(tree: ast.AST, source_lines: list[str]) -> dict[str, tuple[int, str]]:
    """nama_terikat -> (lineno, teks statement import)."""
    bound: dict[str, tuple[int, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            text = source_lines[node.lineno - 1].strip() if node.lineno <= len(source_lines) else ""
            for alias in node.names:
                if alias.name == "*":
                    continue
                name = alias.asname or alias.name.split(".")[0]
                bound.setdefault(name, (node.lineno, text))
    return bound


class _UnitFacts:
    """Fakta yang dikumpulkan dari isi satu unit Python."""

    def __init__(self):
        self.calls: list[str] = []
        self.names: set[str] = set()
        self.self_attrs: set[str] = set()
        self.returns = 0
        self.bare_returns = 0
        self.yields = 0
        self.raises: list[str] = []
        self.handled: list[str] = []
        self.awaits = 0


def _falls_through_to_none(node: ast.AST) -> bool:
    """
    True bila fungsi mengembalikan nilai di satu jalur tetapi bisa selesai tanpa `return`
    di jalur lain — artinya diam-diam mengembalikan None.

    Ini adalah sumber terbesar bug 'NoneType' yang muncul jauh dari penyebabnya, dan
    justru tidak kelihatan saat membaca fungsinya sepintas. Heuristik, bukan analisis
    alur penuh: cukup untuk menandai kasus yang perlu diperiksa.
    """
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.body:
        return False
    if any(isinstance(s, (ast.Yield, ast.YieldFrom)) for s in ast.walk(node)):
        return False  # generator: memang tidak memakai return bernilai
    has_value_return = any(
        isinstance(s, ast.Return) and s.value is not None for s in ast.walk(node)
    )
    if not has_value_return:
        return False
    return not _block_terminates(node.body)


def _block_terminates(body: list) -> bool:
    """True bila blok statement pasti berakhir dengan return/raise di semua jalurnya."""
    return bool(body) and _terminates(body[-1])


def _terminates(stmt: ast.AST) -> bool:
    if isinstance(stmt, (ast.Return, ast.Raise)):
        return True
    if isinstance(stmt, ast.If):
        return bool(stmt.orelse) and _block_terminates(stmt.body) and _block_terminates(stmt.orelse)
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        return _block_terminates(stmt.body)
    if isinstance(stmt, ast.Try):
        if stmt.finalbody and _block_terminates(stmt.finalbody):
            return True
        main_ok = _block_terminates(stmt.orelse) if stmt.orelse else _block_terminates(stmt.body)
        return main_ok and all(_block_terminates(h.body) for h in stmt.handlers)
    if isinstance(stmt, ast.While):
        # `while True:` tanpa else dianggap hanya bisa keluar lewat return/raise/break.
        return isinstance(stmt.test, ast.Constant) and stmt.test.value is True and not stmt.orelse
    if hasattr(ast, "Match") and isinstance(stmt, ast.Match):
        return bool(stmt.cases) and all(_block_terminates(c.body) for c in stmt.cases)
    return False


def _local_scope(node: ast.AST) -> set[str]:
    """Nama parameter dan variabel yang di-assign di dalam unit."""
    names: set[str] = set()
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        a = node.args
        for arg in [*getattr(a, "posonlyargs", []), *a.args, *a.kwonlyargs]:
            names.add(arg.arg)
        if a.vararg:
            names.add(a.vararg.arg)
        if a.kwarg:
            names.add(a.kwarg.arg)
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
            names.add(sub.id)
        elif isinstance(sub, (ast.For, ast.AsyncFor)) and isinstance(sub.target, ast.Name):
            names.add(sub.target.id)
        elif isinstance(sub, ast.ExceptHandler) and sub.name:
            names.add(sub.name)
        elif isinstance(sub, ast.withitem) and isinstance(sub.optional_vars, ast.Name):
            names.add(sub.optional_vars.id)
    return names


def compute_mccabe_complexity(node: ast.AST) -> int:
    complexity = 1
    for child in ast.walk(node):
        if isinstance(child, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.Assert)):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += max(0, len(child.values) - 1)
        elif hasattr(ast, "MatchCase") and isinstance(child, ast.MatchCase):
            complexity += 1
    return complexity


def compute_cognitive_complexity(node: ast.AST) -> int:
    score = 0
    def _walk(n: ast.AST, nesting: int):
        nonlocal score
        for child in ast.iter_child_nodes(n):
            if isinstance(child, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)):
                score += 1 + nesting
                _walk(child, nesting + 1)
            elif hasattr(ast, "MatchCase") and isinstance(child, ast.MatchCase):
                score += 1 + nesting
                _walk(child, nesting + 1)
            elif isinstance(child, ast.BoolOp):
                score += max(0, len(child.values) - 1)
                _walk(child, nesting)
            else:
                _walk(child, nesting)

    _walk(node, 0)
    return score


def compute_data_flow_summary(node: ast.AST) -> dict[str, str]:
    inputs = []
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        a = node.args
        for arg in [*getattr(a, "posonlyargs", []), *a.args, *a.kwonlyargs]:
            anno = (ast.unparse(arg.annotation) if hasattr(ast, "unparse") and arg.annotation else None)
            inputs.append(f"{arg.arg}: {anno}" if anno else arg.arg)
        if a.vararg:
            inputs.append(f"*{a.vararg.arg}")
        if a.kwarg:
            inputs.append(f"**{a.kwarg.arg}")

    returns = []
    mutated_attrs = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Return) and sub.value is not None:
            if hasattr(ast, "unparse"):
                expr = ast.unparse(sub.value)
                if len(expr) > 40:
                    expr = expr[:37] + "..."
                returns.append(expr)
            else:
                returns.append(type(sub.value).__name__)
        elif isinstance(sub, ast.Assign):
            for t in sub.targets:
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                    mutated_attrs.append(f"self.{t.attr}")

    returns_str = ", ".join(dict.fromkeys(returns)) if returns else "Tidak ada / return implicit None"
    inputs_str = ", ".join(inputs) if inputs else "Tanpa parameter"
    mutated_str = ", ".join(dict.fromkeys(mutated_attrs)) if mutated_attrs else "Tidak ada atribut self yang di-mutate"

    return {
        "inputs": inputs_str,
        "returns": returns_str,
        "mutated": mutated_str,
    }


def _collect_facts(node: ast.AST) -> _UnitFacts:
    facts = _UnitFacts()
    body_nodes = ast.walk(node)
    for sub in body_nodes:
        if isinstance(sub, ast.Call):
            name = _call_name(sub.func)
            if name and name not in facts.calls:
                facts.calls.append(name)
        elif isinstance(sub, ast.Name):
            if isinstance(sub.ctx, ast.Load):
                facts.names.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            if isinstance(sub.value, ast.Name) and sub.value.id == "self":
                facts.self_attrs.add(f"self.{sub.attr}")
        elif isinstance(sub, ast.Return):
            facts.returns += 1
            if sub.value is None:
                facts.bare_returns += 1
        elif isinstance(sub, (ast.Yield, ast.YieldFrom)):
            facts.yields += 1
        elif isinstance(sub, ast.Raise):
            exc = sub.exc
            label = "re-raise"
            if isinstance(exc, ast.Call):
                label = _call_name(exc.func) or "?"
            elif isinstance(exc, ast.Name):
                label = exc.id
            if label not in facts.raises:
                facts.raises.append(label)
        elif isinstance(sub, ast.ExceptHandler):
            if sub.type is None:
                label = "bare except"
            else:
                label = ast.unparse(sub.type) if hasattr(ast, "unparse") else "?"
            if label not in facts.handled:
                facts.handled.append(label)
        elif isinstance(sub, ast.Await):
            facts.awaits += 1
    return facts


# ------------------------------------------------ analisis heuristik non-Python

def generic_units(lines: list[str]) -> list[Unit]:
    """Daftar unit hasil heuristik untuk bahasa non-Python."""
    units: list[Unit] = []
    for idx, line in enumerate(lines, start=1):
        if not line.strip() or line.lstrip().startswith(("//", "#", "*", "/*")):
            continue
        m = _GENERIC_SIG_RE.match(line)
        if not m:
            continue
        name = m.group("kw") or m.group("var") or m.group("meth") or m.group("bare")
        if not name or name in _NOT_A_NAME:
            continue
        kind = "class" if re.match(r"\s*(?:export\s+)?(?:class|struct|interface)\b", line) else "function"
        start, end = idx, _generic_unit_end(lines, idx)
        units.append(Unit(kind=kind, name=name, qualname=name, start=start, end=end,
                          signature=line.strip().rstrip("{").strip()))
    return units


def _generic_unit_end(lines: list[str], start: int) -> int:
    """Akhir unit: pakai keseimbangan kurung kurawal, fallback ke indentasi."""
    depth = 0
    seen_brace = False
    for i in range(start, min(len(lines), start + MAX_UNIT_LINES) + 1):
        text = re.sub(r"//.*$", "", lines[i - 1])
        for ch in text:
            if ch == "{":
                depth += 1
                seen_brace = True
            elif ch == "}":
                depth -= 1
                if seen_brace and depth <= 0:
                    return i
        if not seen_brace and i > start + 2:
            break

    base_indent = len(lines[start - 1]) - len(lines[start - 1].lstrip())
    end = start
    for i in range(start + 1, min(len(lines), start + MAX_UNIT_LINES) + 1):
        text = lines[i - 1]
        if not text.strip():
            continue
        if len(text) - len(text.lstrip()) <= base_indent:
            break
        end = i
    return end


def enclosing_unit(abs_path: str, line: int, lines: list[str] | None = None) -> Unit | None:
    """Unit yang memuat baris tertentu, apa pun bahasanya. None bila tidak ketemu."""
    lines = lines if lines is not None else read_lines(abs_path)
    if not lines:
        return None
    return innermost_unit(units_of(abs_path, lines), line)


# ------------------------------------------------------- pencarian lintas file

def iter_code_files(root: str, exts: set[str] | None = None):
    exts = exts or CODE_EXT
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext in exts and ext not in BINARY_EXT:
                path = os.path.join(dirpath, fn)
                try:
                    if os.path.getsize(path) > MAX_SCAN_FILE_BYTES:
                        continue
                except OSError:
                    continue
                yield path


def find_definitions(workspace: str, names: list[str], limit_per_name: int = 2) -> dict[str, list[str]]:
    """Mencari definisi beberapa nama sekaligus dalam satu kali lintasan repo."""
    if not names:
        return {}
    alternation = "|".join(re.escape(n) for n in names)
    rx = re.compile(
        rf"^\s*(?:(?:async\s+)?def|class|function|type|interface|struct|impl|func|fn)\s+(?P<n>{alternation})\b"
        rf"|^\s*(?:export\s+)?(?:const|let|var)\s+(?P<v>{alternation})\s*="
        rf"|^\s*(?P<m>{alternation})\s*[:=]\s*(?:async\s*)?(?:function\b|\()"
    )
    found: dict[str, list[str]] = {}
    for path in iter_code_files(workspace):
        lines = read_lines(path)
        if not lines:
            continue
        for i, line in enumerate(lines, start=1):
            m = rx.match(line)
            if not m:
                continue
            name = m.group("n") or m.group("v") or m.group("m")
            hits = found.setdefault(name, [])
            if len(hits) < limit_per_name:
                rel = os.path.relpath(path, workspace)
                hits.append(f"{rel}:{i}  {line.strip()[:110]}")
    return found


JS_FAMILY = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}


def ext_family(path: str) -> set[str]:
    """Ekstensi yang masuk akal dicari saat melacak pemanggil sebuah simbol."""
    ext = os.path.splitext(path)[1].lower()
    if ext in {".py", ".pyi"}:
        return {".py", ".pyi"}
    if ext in JS_FAMILY:
        return set(JS_FAMILY)
    return {ext}


def units_of(path: str, lines: list[str]) -> list[Unit]:
    """Unit di sebuah file, memakai ast bila Python dan heuristik bila bukan."""
    if is_python(path):
        try:
            return python_units(ast.parse("\n".join(lines)), lines)
        except (SyntaxError, ValueError):
            return generic_units(lines)
    return generic_units(lines)


def find_callers(workspace: str, name: str, skip_path: str = "", skip_range: tuple[int, int] | None = None,
                 limit: int = MAX_CALLERS, exts: set[str] | None = None) -> list[str]:
    """
    Baris-baris yang memanggil `name(`, di luar definisi unit itu sendiri.

    Tiap hasil menyebut fungsi pembungkusnya, karena "dipanggil dari mana" jauh lebih
    berguna daripada sekadar nomor baris saat menilai dampak sebuah perubahan.
    """
    rx = re.compile(rf"(?<![\w.]){re.escape(name)}\s*\(|\.{re.escape(name)}\s*\(")
    def_rx = re.compile(rf"^\s*(?:(?:async\s+)?def|class|function|func|fn)\s+{re.escape(name)}\b")
    results: list[str] = []
    total = 0
    for path in iter_code_files(workspace, exts):
        lines = read_lines(path)
        if not lines:
            continue
        hits = []
        for i, line in enumerate(lines, start=1):
            if not rx.search(line) or def_rx.match(line):
                continue
            if path == skip_path and skip_range and skip_range[0] <= i <= skip_range[1]:
                continue
            hits.append(i)
        if not hits:
            continue

        total += len(hits)
        rel = os.path.relpath(path, workspace)
        units = units_of(path, lines) if len(results) < limit else []
        for i in hits:
            if len(results) >= limit:
                break
            enclosing = innermost_unit(units, i) if units else None
            where = f"  [di dalam {enclosing.qualname}]" if enclosing else ""
            results.append(f"{rel}:{i}{where}  {lines[i - 1].strip()[:110]}")
    if total > len(results):
        results.append(f"... [{total - len(results)} pemanggilan lain tidak ditampilkan]")
    return results


def resolve_symbol(workspace: str, symbol: str, hint_path: str = "") -> list[tuple[str, Unit]]:
    """
    Mencari unit berdasarkan nama simbol ('run', 'Kelas.method') di seluruh repo.

    Returns: daftar (abs_path, Unit), file hint diprioritaskan.
    """
    wanted = symbol.split(".")[-1]
    qual = symbol if "." in symbol else ""
    matches: list[tuple[str, Unit]] = []

    def scan(path: str):
        lines = read_lines(path)
        if not lines:
            return
        for u in units_of(path, lines):
            if u.name != wanted:
                continue
            if qual and not u.qualname.endswith(qual):
                continue
            matches.append((path, u))

    if hint_path and os.path.isfile(hint_path):
        scan(hint_path)
        if matches:
            return matches

    for path in iter_code_files(workspace):
        if path == hint_path:
            continue
        scan(path)
        if len(matches) >= 8:
            break
    return matches


# ------------------------------------------------------------------- laporan

def _outline(units: list[Unit], parent: str = "", limit: int = 60) -> str:
    rows = []
    for u in units:
        if parent:
            if not u.qualname.startswith(parent + ".") or u.qualname.count(".") != parent.count(".") + 1:
                continue
        rows.append(f"  {u.start:>5}-{u.end:<5} {u.kind:<14} {u.qualname}")
        if len(rows) >= limit:
            rows.append("  ...")
            break
    return "\n".join(rows)


def _render_python_report(workspace: str, abs_path: str, rel_path: str,
                          lines: list[str], tree: ast.AST, units: list[Unit],
                          unit: Unit, include_callers: bool) -> str:
    facts = _collect_facts(unit.node)
    imports = _module_imports(tree, lines)
    docstring = ast.get_docstring(unit.node) or ""

    parts: list[str] = []
    parts.append(f"KONTEKS KODE — {rel_path}:{unit.start} → {unit.qualname}")
    parts.append("")
    parts.append(f"Unit      : {unit.label()}, panjang {unit.length} baris")
    parts.append(f"Signature : {unit.signature}")

    mccabe = compute_mccabe_complexity(unit.node)
    cognitive = compute_cognitive_complexity(unit.node)
    status_kompleks = "Normal" if mccabe <= 10 else ("Tinggi (sangat disarankan refactor)" if mccabe > 15 else "Sedang")
    parts.append(f"Kompleksitas: McCabe={mccabe}, Cognitive={cognitive} ({status_kompleks})")

    df = compute_data_flow_summary(unit.node)
    parts.append(f"Aliran Data : Input=[{df['inputs']}] → Return=[{df['returns']}]")
    if df['mutated'] != "Tidak ada atribut self yang di-mutate":
        parts.append(f"Mutasi State: {df['mutated']}")

    if docstring:
        first = docstring.strip().splitlines()[0]
        parts.append(f"Docstring : {first[:200]}")
    decorators = [
        ast.unparse(d) if hasattr(ast, "unparse") else "?"
        for d in getattr(unit.node, "decorator_list", []) or []
    ]
    if decorators:
        parts.append(f"Dekorator : {', '.join('@' + d for d in decorators)}")

    # --- sumber ---
    parts.append("")
    if unit.kind == "class" and unit.length > 120:
        parts.append(f"--- KERANGKA class (isi {unit.length} baris, terlalu panjang untuk ditampilkan utuh) ---")
        parts.append(render_lines(lines, unit.start, min(unit.end, unit.start + 25)))
        parts.append("")
        parts.append("Anggota class:")
        parts.append(_outline(units, parent=unit.qualname))
        parts.append("")
        parts.append("Panggil ulang code_context dengan nama method yang dituju untuk melihat isinya.")
    else:
        parts.append(f"--- SUMBER LENGKAP (baris {unit.start}-{unit.end}) ---")
        parts.append(render_lines(lines, unit.start, min(unit.end, unit.start + MAX_UNIT_LINES)))
        if unit.length > MAX_UNIT_LINES:
            parts.append(f"... [unit dipotong pada {MAX_UNIT_LINES} baris]")

    # --- import yang dipakai ---
    used_imports = sorted(
        (name, info) for name, info in imports.items()
        if name in facts.names or any(c.split(".")[0] == name for c in facts.calls)
    )
    if used_imports:
        parts.append("")
        parts.append("--- IMPORT YANG DIPAKAI UNIT INI ---")
        for name, (lineno, text) in used_imports:
            parts.append(f"  {name:<20} {text}  (baris {lineno})")

    # --- callee ---
    local_by_name: dict[str, Unit] = {}
    for u in units:
        local_by_name.setdefault(u.name, u)
    scope_names = _local_scope(unit.node)

    unresolved: list[str] = []
    callee_rows: list[str] = []
    for call in facts.calls[:40]:
        if call.startswith("<expr>"):
            continue  # hasil pemanggilan lain, bukan simbol yang bisa dilacak
        head, _, last = call.rpartition(".")
        target = last or call
        root = head.split(".")[0] if head else target
        if head == "self" and target in local_by_name:
            u = local_by_name[target]
            callee_rows.append(f"  {call:<32} → {rel_path}:{u.start} ({u.kind} {u.qualname})")
        elif root in imports:
            callee_rows.append(f"  {call:<32} → dari import: {imports[root][1]}")
        # Parameter & variabel lokal harus diperiksa SEBELUM pencarian repo: tanpa ini
        # 'guard.get' atau 'on_tool_end' akan salah dicocokkan dengan fungsi senama
        # di file lain, dan salah tunjuk seperti itu lebih berbahaya daripada '?'.
        elif root != "self" and root in scope_names:
            what = "parameter/variabel lokal" if head else "callback/variabel lokal"
            callee_rows.append(f"  {call:<32} → {what} '{root}' — tipenya ditentukan pemanggil")
        elif not head and target in local_by_name:
            u = local_by_name[target]
            callee_rows.append(f"  {call:<32} → {rel_path}:{u.start} ({u.kind} {u.qualname})")
        elif head == "self":
            callee_rows.append(f"  {call:<32} → atribut/method instance (bukan didefinisikan di file ini)")
        elif not head and target in _BUILTIN_NAMES:
            callee_rows.append(f"  {call:<32} → builtin Python")
        else:
            callee_rows.append(f"  {call:<32} → ?")
            unresolved.append(target)

    if unresolved:
        definitions = find_definitions(workspace, sorted(set(unresolved))[:12])
        for idx, row in enumerate(callee_rows):
            if not row.endswith("→ ?"):
                continue
            name = row.strip().split()[0].rpartition(".")[2]
            hits = definitions.get(name)
            if hits:
                callee_rows[idx] = row[:-1] + hits[0]
            else:
                callee_rows[idx] = row[:-1] + "tidak ditemukan di repo (kemungkinan library/builtin)"

    if callee_rows:
        parts.append("")
        parts.append("--- YANG DIPANGGIL UNIT INI (callee) ---")
        parts.extend(callee_rows)

    # --- atribut instance ---
    # Method milik kelas yang sama sudah muncul di bagian callee; yang tersisa di sini
    # adalah data — itulah yang perlu diperhatikan saat menilai efek samping.
    owner = unit.qualname.rpartition(".")[0]
    sibling_names = {u.name for u in units if u.qualname.rpartition(".")[0] == owner}
    state_attrs = sorted(a for a in facts.self_attrs if a.split(".", 1)[1] not in sibling_names)
    if state_attrs:
        parts.append("")
        parts.append("--- STATE INSTANCE YANG DISENTUH ---")
        parts.append("  " + ", ".join(state_attrs[:30]))

    # --- titik keluar ---
    exits = []
    if facts.returns:
        exits.append(f"{facts.returns} return ({facts.bare_returns} tanpa nilai)")
    if facts.yields:
        exits.append(f"{facts.yields} yield (generator)")
    if facts.raises:
        exits.append("raise: " + ", ".join(facts.raises[:8]))
    if facts.handled:
        exits.append("menangkap: " + ", ".join(facts.handled[:8]))
    if facts.awaits:
        exits.append(f"{facts.awaits} await")
    if exits:
        parts.append("")
        parts.append("--- TITIK KELUAR & ERROR ---")
        parts.append("  " + " | ".join(exits))
    if _falls_through_to_none(unit.node):
        parts.append(
            "  ⚠ Unit ini mengembalikan nilai di satu jalur, tetapi ada jalur lain yang selesai "
            "TANPA return — jadi diam-diam mengembalikan None. Kalau bug yang Anda kejar bertipe "
            "'NoneType', sumbernya kemungkinan besar di sini. Perjelas kontraknya: selalu "
            "kembalikan nilai, atau lempar exception, atau nyatakan None sebagai hasil yang sah "
            "dan pastikan setiap pemanggil di daftar caller menanganinya."
        )

    # --- caller ---
    if include_callers:
        callers = find_callers(workspace, unit.name, abs_path, (unit.start, unit.end),
                               exts=ext_family(abs_path))
        parts.append("")
        parts.append(f"--- YANG MEMANGGIL '{unit.name}' (caller) ---")
        if unit.name in _BUILTIN_NAMES:
            parts.append(
                f"  [Perhatian: '{unit.name}' juga nama builtin/umum, jadi sebagian baris di bawah "
                f"mungkin tidak berhubungan dengan unit ini.]"
            )
        if callers:
            parts.extend(f"  {c}" for c in callers)
            parts.append(
                "  CATATAN: perubahan pada signature/perilaku unit ini berdampak ke baris-baris di atas — "
                "periksa sebelum mengubah kontraknya."
            )
        else:
            parts.append("  Tidak ada pemanggil yang ditemukan di repo (entry point, dipanggil dinamis, atau kode mati).")

    # --- sibling ---
    parent_qual = unit.qualname.rpartition(".")[0]
    if parent_qual:
        siblings = _outline(units, parent=parent_qual, limit=25)
        if siblings:
            parts.append("")
            parts.append(f"--- ANGGOTA LAIN DI {parent_qual} ---")
            parts.append(siblings)

    parts.append("")
    parts.append(
        f"[Yang sudah Anda lihat dari file ini: baris {unit.start}-{unit.end}. "
        f"File ditandai sudah dibaca sehingga edit_file boleh dipakai untuk unit ini. "
        f"Untuk mengubah bagian file DI LUAR rentang itu, baca dulu dengan read_file — jangan menebak.]"
    )
    return "\n".join(parts)


def _render_generic_report(workspace: str, abs_path: str, rel_path: str, lines: list[str],
                           units: list[Unit], unit: Unit, include_callers: bool) -> str:
    parts = [
        f"KONTEKS KODE — {rel_path}:{unit.start} → {unit.name}",
        "",
        "[Bahasa non-Python: batas unit ditentukan secara heuristik (keseimbangan kurung/indentasi). "
        "Periksa sekali lagi bila batasnya terlihat aneh.]",
        "",
        f"Unit      : {unit.kind} {unit.name} (baris {unit.start}-{unit.end}), panjang {unit.length} baris",
        f"Signature : {unit.signature}",
        "",
        f"--- SUMBER (baris {unit.start}-{unit.end}) ---",
        render_lines(lines, unit.start, min(unit.end, unit.start + MAX_UNIT_LINES)),
    ]

    import_lines = [
        f"  baris {i}: {ln.strip()}"
        for i, ln in enumerate(lines[:60], start=1)
        if re.match(r"\s*(?:import|from|require|using|#include|use)\b", ln)
        or re.search(r"=\s*require\(", ln)
    ]
    if import_lines:
        parts += ["", "--- IMPORT DI FILE INI ---", *import_lines[:25]]

    body = "\n".join(lines[unit.start - 1:unit.end])
    called = sorted(set(
        m.group(1) for m in re.finditer(r"(?<![\w.])([A-Za-z_$][\w$]*)\s*\(", body)
    ) - {unit.name, "if", "for", "while", "switch", "catch", "return", "function", "typeof", "new"})
    if called:
        parts += ["", "--- NAMA YANG DIPANGGIL DI DALAM UNIT ---", "  " + ", ".join(called[:40])]
        definitions = find_definitions(workspace, called[:12])
        if definitions:
            parts.append("  Definisi yang ditemukan di repo:")
            for name, hits in list(definitions.items())[:12]:
                parts.append(f"    {name:<24} {hits[0]}")

    if include_callers:
        callers = find_callers(workspace, unit.name, abs_path, (unit.start, unit.end),
                               exts=ext_family(abs_path))
        parts += ["", f"--- YANG MEMANGGIL '{unit.name}' (caller) ---"]
        if unit.name in _BUILTIN_NAMES:
            parts.append(
                f"  [Perhatian: '{unit.name}' juga nama umum/builtin — sebagian baris di bawah "
                f"mungkin tidak berhubungan dengan unit ini.]"
            )
        parts += [f"  {c}" for c in callers] if callers else ["  Tidak ditemukan pemanggil di repo."]

    outline = _outline(units, limit=40)
    if outline:
        parts += ["", "--- UNIT LAIN DI FILE INI ---", outline]

    parts += ["", f"[Yang sudah Anda lihat: baris {unit.start}-{unit.end} dari {rel_path}. "
                  f"Baca dulu dengan read_file untuk mengubah bagian di luar rentang itu.]"]
    return "\n".join(parts)


def _render_file_outline(rel_path: str, lines: list[str], units: list[Unit]) -> str:
    parts = [
        f"PETA FILE — {rel_path} ({len(lines)} baris, {len(units)} unit)",
        "",
        "--- 25 BARIS PERTAMA ---",
        render_lines(lines, 1, 25),
        "",
        "--- DAFTAR UNIT (baris  jenis  nama) ---",
        _outline(units, limit=120) or "  (tidak ada fungsi/kelas terdeteksi)",
        "",
        "Panggil code_context lagi dengan target 'file:nama_fungsi' atau 'file:nomor_baris' "
        "untuk mendapatkan konteks lengkap salah satu unit di atas.",
    ]
    return "\n".join(parts)


# --------------------------------------------------------------------- tool

class CodeContextTool(BaseTool):
    @property
    def name(self) -> str:
        return "code_context"

    @property
    def description(self) -> str:
        return (
            "Memahami satu fungsi/method/kelas secara utuh SEBELUM mengubahnya. "
            "Kembaliannya: batas unit yang tepat, signature, docstring, sumber lengkap bernomor baris, "
            "import yang dipakai, simbol yang dipanggil beserta lokasi definisinya, siapa saja yang memanggil "
            "unit ini (untuk menilai dampak perubahan), serta titik return/raise-nya. "
            "PAKAI INI sebagai langkah pertama saat memperbaiki bug pada fungsi tertentu, atau saat perlu tahu "
            "kontrak sebuah fungsi (input, output, efek samping) — jauh lebih hemat langkah daripada beberapa kali "
            "read_file + grep. Target bisa 'file.py:120', 'file.py:nama_fungsi', 'nama_fungsi', "
            "'Kelas.method', atau 'file.py' saja untuk peta seluruh file."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": (
                        "Yang ingin dipahami: 'core/agent.py:349', 'core/agent.py:_dispatch', "
                        "'_dispatch', 'CodingAgent._dispatch', atau 'core/agent.py'."
                    ),
                },
                "include_callers": {
                    "type": "boolean",
                    "description": "Cari pemanggil unit ini di seluruh repo. Default true.",
                },
            },
            "required": ["target"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"context {kwargs.get('target') or kwargs.get('symbol') or '?'}"

    # ------------------------------------------------------------- parsing arg

    @staticmethod
    def _parse_target(workspace: str, kwargs: dict) -> tuple[str, int | None, str]:
        """Mengembalikan (path_relatif_atau_kosong, line, symbol)."""
        target = (
            kwargs.get("target") or kwargs.get("query") or kwargs.get("name")
            or kwargs.get("symbol") or ""
        )
        path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("file_path") or kwargs.get("file") or ""
        )
        line = kwargs.get("line") or kwargs.get("lineno") or kwargs.get("line_number")
        symbol = kwargs.get("symbol") or kwargs.get("function") or kwargs.get("name") or ""

        target = str(target).strip()
        if target and not path:
            # 'file.py:123' / 'file.py:nama' / 'file.py' / 'nama'
            head, sep, tail = target.rpartition(":")
            if sep and head:
                path = head.strip()
                tail = tail.strip()
                if tail.isdigit():
                    line = tail
                else:
                    symbol = symbol or tail
            elif os.path.sep in target or os.path.splitext(target)[1].lower() in CODE_EXT \
                    or os.path.isfile(os.path.join(workspace, target)):
                path = target
            else:
                # 'Kelas.method' juga jatuh ke sini: titiknya bagian dari nama simbol,
                # bukan ekstensi file.
                symbol = symbol or target

        try:
            line = int(line) if line not in (None, "") else None
        except (TypeError, ValueError):
            line = None
        return path.strip(), line, symbol.strip()

    # ---------------------------------------------------------------- execute

    def execute(self, workspace_path: str, **kwargs) -> str:
        workspace = os.path.abspath(os.path.expanduser(workspace_path))
        rel_path, line, symbol = self._parse_target(workspace, kwargs)
        include_callers = kwargs.get("include_callers", True)
        if isinstance(include_callers, str):
            include_callers = include_callers.strip().lower() not in ("false", "0", "no")

        if not rel_path and not symbol:
            return (
                "Error: parameter 'target' wajib diisi. Contoh: 'core/agent.py:349', "
                "'core/agent.py:_dispatch', atau '_dispatch'."
            )

        abs_path = ""
        if rel_path:
            try:
                abs_path = resolve_path(workspace, rel_path)
            except ValueError as ve:
                return f"Error: {ve}"
            if is_secret_path(abs_path):
                return secret_refusal(rel_path)
            if not os.path.exists(abs_path):
                if os.path.splitext(rel_path)[1].lower() in CODE_EXT:
                    return (
                        f"Error: file '{rel_path}' tidak ada di workspace ini. "
                        f"Pakai `glob` untuk menemukan path yang benar"
                        f"{f', atau sebut saja nama simbolnya: {symbol}' if symbol else ''}."
                    )
                # Bukan nama file yang dikenal — mungkin yang dimaksud memang nama simbol.
                if not symbol:
                    symbol = os.path.basename(rel_path)
                abs_path = ""
            elif os.path.isdir(abs_path):
                return f"Error: '{rel_path}' adalah direktori, bukan file kode."

        # --- cari berdasarkan simbol bila lokasi belum pasti ---
        if symbol and (not abs_path or line is None):
            matches = resolve_symbol(workspace, symbol, abs_path)
            if not matches:
                return (
                    f"Tidak ditemukan fungsi/kelas bernama '{symbol}'"
                    f"{f' di {rel_path}' if rel_path else ' di repo ini'}. "
                    f"Coba `grep` dengan pola 'def {symbol}|class {symbol}' untuk memastikan namanya, "
                    f"atau sebut target sebagai 'file.py:nomor_baris'."
                )
            if len(matches) > 1 and not abs_path:
                same_name = [
                    f"  {os.path.relpath(p, workspace)}:{u.start}  {u.kind} {u.qualname}"
                    for p, u in matches[:10]
                ]
                # Bila hanya satu file yang punya nama itu, langsung pakai.
                unique_files = {p for p, _ in matches}
                if len(unique_files) > 1 or len(matches) > 3:
                    return (
                        f"'{symbol}' ditemukan di {len(matches)} tempat — sebutkan yang mana "
                        f"(pakai target 'file:baris'):\n" + "\n".join(same_name)
                    )
            abs_path, unit_hit = matches[0]
            line = unit_hit.start

        if not abs_path:
            return f"Error: file '{rel_path}' tidak ditemukan."

        lines = read_lines(abs_path)
        if lines is None:
            return f"Error: '{rel_path}' tidak bisa dibaca sebagai teks."
        rel_display = os.path.relpath(abs_path, workspace)

        # --- kumpulkan unit ---
        python = is_python(abs_path)
        tree = None
        syntax_note = ""
        if python:
            try:
                tree = ast.parse("\n".join(lines))
                units = python_units(tree, lines)
            except (SyntaxError, ValueError) as e:
                syntax_note = (
                    f"\n[PERINGATAN: file ini TIDAK BISA di-parse sebagai Python — {type(e).__name__}: {e}. "
                    f"Kalau ini yang sedang Anda perbaiki, itulah bug pertama yang harus dibereskan. "
                    f"Analisis di bawah memakai heuristik.]\n"
                )
                units = generic_units(lines)
                python = False
        else:
            units = generic_units(lines)

        # --- tanpa baris/simbol: tampilkan peta file ---
        if line is None:
            return truncate_output(syntax_note + _render_file_outline(rel_display, lines, units))

        if line < 1 or line > len(lines):
            return (
                f"Error: baris {line} di luar jangkauan '{rel_display}' "
                f"(file punya {len(lines)} baris)."
            )

        unit = innermost_unit(units, line)
        if unit is None:
            lo, hi = max(1, line - 15), min(len(lines), line + 15)
            return truncate_output(
                syntax_note
                + f"KONTEKS KODE — {rel_display}:{line}\n\n"
                f"Baris ini tidak berada di dalam fungsi/kelas mana pun (kode level modul).\n\n"
                f"--- SEKITAR BARIS {line} ---\n"
                + render_lines(lines, lo, hi, highlight=line)
                + f"\n\n--- UNIT DI FILE INI ---\n{_outline(units, limit=40)}"
            )

        tracker.mark_read(abs_path)

        if python and tree is not None:
            report = _render_python_report(
                workspace, abs_path, rel_display, lines, tree, units, unit, bool(include_callers)
            )
        else:
            report = _render_generic_report(
                workspace, abs_path, rel_display, lines, units, unit, bool(include_callers)
            )
        return truncate_output(syntax_note + report, limit=26000)
