"""
Deteksi regresi lintas file: apa yang RUSAK di tempat lain karena perubahan di sini.

Pemeriksaan sintaks dan linter hanya melihat satu file. Kerusakan yang paling mahal
justru tidak kelihatan di file yang diedit: fungsi diganti nama sementara pemanggilnya
tidak, parameter wajib ditambahkan sementara pemanggil lama masih memanggil dengan
argumen lama, atau simbol dihapus padahal masih diimpor modul lain. Semuanya lolos
`compile()`, lolos ruff pada file yang diedit, dan baru muncul sebagai ImportError /
TypeError saat jalur itu benar-benar dijalankan — kadang jauh setelah agent melapor
"sudah selesai".

Modul ini membandingkan file yang berubah terhadap versi git HEAD-nya, lalu mencari
pemakaian yang tidak lagi cocok. Pembanding wajib berupa git HEAD dan bukan sekadar
"kondisi awal sesi": agent bisa mengedit satu file beberapa kali dalam satu giliran,
dan yang perlu dinilai adalah selisih terhadap keadaan yang diketahui baik.
"""

import ast
import os
import re
import subprocess

MAX_SCAN_FILES = 600
MAX_REPORT_ITEMS = 12
GIT_TIMEOUT = 20


# ------------------------------------------------------------------------ git

def _git(workspace: str, args: list[str]) -> str | None:
    """Menjalankan git; None bila gagal (bukan repo, file baru, git tidak ada)."""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=workspace,
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def is_git_repo(workspace: str) -> bool:
    return _git(workspace, ["rev-parse", "--git-dir"]) is not None


def head_source(workspace: str, rel: str) -> str | None:
    """Isi file menurut commit HEAD. None untuk file yang belum pernah di-commit."""
    return _git(workspace, ["show", f"HEAD:{rel.replace(os.sep, '/')}"])


def changed_line_ranges(workspace: str, rel: str) -> list[tuple[int, int]]:
    """
    Rentang baris yang berubah terhadap HEAD, dalam penomoran file SEKARANG.

    Dipakai untuk menandai frame traceback yang menyentuh kode yang baru diubah —
    hipotesis dengan bobot tertinggi saat sebuah error muncul setelah pengeditan.
    """
    out = _git(workspace, ["diff", "-U0", "HEAD", "--", rel])
    if out is None:
        return []
    ranges: list[tuple[int, int]] = []
    for line in out.splitlines():
        if not line.startswith("@@"):
            continue
        m = re.search(r"\+(\d+)(?:,(\d+))?", line)
        if not m:
            continue
        start = int(m.group(1))
        count = int(m.group(2) or 1)
        if count == 0:                       # penghapusan murni
            ranges.append((start, start))
        else:
            ranges.append((start, start + count - 1))
    return ranges


def changed_files(workspace: str, exts: set[str] | None = None) -> list[str]:
    """File yang berubah menurut git, termasuk yang belum di-track."""
    out = _git(workspace, ["status", "--porcelain", "--untracked-files=all"])
    if out is None:
        return []
    paths = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ")[-1]
        path = path.strip('"')
        if exts and os.path.splitext(path)[1].lower() not in exts:
            continue
        paths.append(path)
    return paths


# ------------------------------------------------------------- API sebuah modul

class Signature:
    """Bentuk pemanggilan sebuah fungsi — cukup untuk menilai satu call site sah atau tidak."""

    __slots__ = ("name", "params", "required", "has_vararg", "has_kwarg",
                 "kwonly", "kwonly_required", "lineno")

    def __init__(self, node: ast.FunctionDef | ast.AsyncFunctionDef, drop_self: bool = False):
        args = node.args
        positional = [a.arg for a in (list(args.posonlyargs) + list(args.args))]
        if drop_self and positional and positional[0] in ("self", "cls"):
            positional = positional[1:]
        ndefaults = len(args.defaults)
        self.name = node.name
        self.params = positional
        self.required = positional[:len(positional) - ndefaults] if ndefaults else list(positional)
        self.has_vararg = args.vararg is not None
        self.has_kwarg = args.kwarg is not None
        self.kwonly = [a.arg for a in args.kwonlyargs]
        self.kwonly_required = [
            a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is None
        ]
        self.lineno = node.lineno

    def shape(self) -> tuple:
        return (tuple(self.params), tuple(self.required), self.has_vararg,
                self.has_kwarg, tuple(self.kwonly), tuple(self.kwonly_required))

    def render(self) -> str:
        parts = list(self.params)
        for i, p in enumerate(parts):
            if p not in self.required:
                parts[i] = f"{p}=..."
        if self.has_vararg:
            parts.append("*args")
        elif self.kwonly:
            parts.append("*")
        for k in self.kwonly:
            parts.append(k if k in self.kwonly_required else f"{k}=...")
        if self.has_kwarg:
            parts.append("**kwargs")
        return f"{self.name}({', '.join(parts)})"

    def accepts(self, npos: int, kwnames: list[str]) -> str:
        """Alasan pemanggilan ini TIDAK sah, atau string kosong bila sah."""
        maxpos = len(self.params)
        if not self.has_vararg and npos > maxpos:
            return f"dipanggil dengan {npos} argumen posisional, maksimum {maxpos}"

        filled = set(self.params[:npos])
        unknown = [
            k for k in kwnames
            if k not in self.params and k not in self.kwonly and not self.has_kwarg
        ]
        if unknown:
            return f"argumen '{unknown[0]}=' tidak ada di signature yang baru"

        duplicated = [k for k in kwnames if k in filled]
        if duplicated:
            return f"argumen '{duplicated[0]}' diisi dua kali (posisional dan keyword)"

        missing = [p for p in self.required if p not in filled and p not in kwnames]
        missing += [k for k in self.kwonly_required if k not in kwnames]
        if missing:
            return f"parameter wajib '{', '.join(missing)}' tidak dikirim"
        return ""


class ModuleApi:
    """Simbol yang dilihat modul lain: fungsi, kelas beserta method-nya, konstanta."""

    def __init__(self, source: str):
        self.functions: dict[str, Signature] = {}
        self.classes: dict[str, dict[str, Signature]] = {}
        self.names: set[str] = set()
        self.ok = False
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            return
        self.ok = True
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions[node.name] = Signature(node)
                self.names.add(node.name)
            elif isinstance(node, ast.ClassDef):
                methods: dict[str, Signature] = {}
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        methods[sub.name] = Signature(sub, drop_self=True)
                self.classes[node.name] = methods
                self.names.add(node.name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.names.add(target.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                self.names.add(node.target.id)


# -------------------------------------------------------- pencarian call site

def _module_dotted(rel: str) -> str:
    return os.path.splitext(rel.replace(os.sep, "/"))[0].replace("/", ".")


def _iter_python_files(workspace: str):
    skip = {".git", "__pycache__", "node_modules", "venv", ".venv", "env",
            "site-packages", "build", "dist", ".mypy_cache", ".pytest_cache",
            ".tox", ".agent_index", ".agent_memory"}
    count = 0
    for dirpath, dirnames, filenames in os.walk(workspace):
        dirnames[:] = [d for d in dirnames if d not in skip]
        for fn in filenames:
            if not fn.endswith(".py"):
                continue
            full = os.path.join(dirpath, fn)
            try:
                if os.path.getsize(full) > 800_000:
                    continue
            except OSError:
                continue
            yield full
            count += 1
            if count >= MAX_SCAN_FILES:
                return


def _references_module(source: str, dotted: str, basename: str) -> bool:
    """Apakah file ini mengimpor modul yang berubah (langsung atau relatif)."""
    tail = dotted.rsplit(".", 1)[-1]
    patterns = (
        rf"\bfrom\s+{re.escape(dotted)}\s+import\b",
        rf"\bimport\s+{re.escape(dotted)}\b",
        rf"\bfrom\s+\.+\s*{re.escape(tail)}\s+import\b",
        rf"\bfrom\s+\.+{re.escape(tail)}\s+import\b",
        rf"\bimport\s+{re.escape(basename)}\b",
        rf"\bfrom\s+{re.escape(basename)}\s+import\b",
    )
    return any(re.search(p, source) for p in patterns)


def _imported_names(tree: ast.Module, dotted: str, tail: str) -> set[str]:
    """Nama yang di-import dari modul target di file ini."""
    out: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        mod = node.module or ""
        if mod == dotted or mod.rsplit(".", 1)[-1] == tail:
            for alias in node.names:
                out.add(alias.asname or alias.name)
    return out


def _call_shape(call: ast.Call) -> tuple[int, list[str], bool]:
    """(jumlah posisional, nama keyword, ada unpacking) — unpacking membuat penilaian batal."""
    npos = 0
    dynamic = False
    for arg in call.args:
        if isinstance(arg, ast.Starred):
            dynamic = True
        else:
            npos += 1
    kwnames = []
    for kw in call.keywords:
        if kw.arg is None:
            dynamic = True
        else:
            kwnames.append(kw.arg)
    return npos, kwnames, dynamic


# ------------------------------------------------------------------ laporan

def regression_report(workspace: str, rel_paths: list[str]) -> str:
    """
    Laporan regresi untuk file Python yang baru diubah. String kosong bila bersih.

    Hanya melaporkan hal yang bisa dibuktikan dari kode: nama yang HILANG tapi masih
    diimpor, dan call site yang tidak lagi cocok dengan signature baru. Perubahan yang
    kompatibel (menambah parameter opsional, menambah fungsi baru) tidak dilaporkan —
    peringatan yang tidak akurat membuat agent belajar mengabaikan laporan ini.
    """
    workspace = os.path.abspath(os.path.expanduser(workspace))
    if not is_git_repo(workspace):
        return ""

    py_rel = [r for r in rel_paths if r.endswith((".py", ".pyi"))]
    if not py_rel:
        return ""

    broken_imports: list[str] = []
    broken_calls: list[str] = []
    renames: list[str] = []
    scanned_cache: dict[str, tuple[str, ast.Module | None]] = {}

    def load(path: str) -> tuple[str, ast.Module | None]:
        if path not in scanned_cache:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                scanned_cache[path] = ("", None)
                return scanned_cache[path]
            try:
                scanned_cache[path] = (text, ast.parse(text))
            except (SyntaxError, ValueError):
                scanned_cache[path] = (text, None)
        return scanned_cache[path]

    for rel in py_rel:
        abs_path = os.path.join(workspace, rel)
        if not os.path.isfile(abs_path):
            continue
        old_src = head_source(workspace, rel)
        if old_src is None:
            continue                          # file baru: tidak ada yang bisa rusak
        new_src, _ = load(abs_path)
        old_api, new_api = ModuleApi(old_src), ModuleApi(new_src)
        if not (old_api.ok and new_api.ok):
            continue

        removed = sorted(old_api.names - new_api.names)
        added = sorted(new_api.names - old_api.names)
        changed_sigs = {
            name: (old_api.functions[name], new_api.functions[name])
            for name in old_api.functions
            if name in new_api.functions
            and old_api.functions[name].shape() != new_api.functions[name].shape()
        }
        changed_methods = {
            (cls, meth): (old_m, new_api.classes[cls][meth])
            for cls, old_methods in old_api.classes.items()
            if cls in new_api.classes
            for meth, old_m in old_methods.items()
            if meth in new_api.classes[cls]
            and old_m.shape() != new_api.classes[cls][meth].shape()
        }
        if not (removed or changed_sigs or changed_methods):
            continue

        dotted = _module_dotted(rel)
        tail = dotted.rsplit(".", 1)[-1]
        basename = os.path.splitext(os.path.basename(rel))[0]

        if removed and added:
            for name in removed:
                near = [a for a in added if a.lower() != name.lower()
                        and (a.lower().startswith(name.lower()[:4])
                             or name.lower().startswith(a.lower()[:4]))]
                if near:
                    renames.append(
                        f"{rel}: '{name}' hilang, dan ada nama baru yang mirip "
                        f"({', '.join(near[:3])}) — kalau ini penggantian nama, semua "
                        f"pemanggil harus ikut diganti."
                    )

        for path in _iter_python_files(workspace):
            rel_other = os.path.relpath(path, workspace)
            source, tree = load(path)
            if tree is None:
                continue
            same_file = os.path.abspath(path) == os.path.abspath(abs_path)
            if not same_file and not _references_module(source, dotted, basename):
                continue

            imported = set() if same_file else _imported_names(tree, dotted, tail)

            # (1) Simbol yang dihapus tapi masih diimpor: ImportError saat modul dimuat.
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if mod != dotted and mod.rsplit(".", 1)[-1] != tail:
                        continue
                    for alias in node.names:
                        if alias.name in removed:
                            broken_imports.append(
                                f"{rel_other}:{node.lineno} mengimpor '{alias.name}' dari "
                                f"{dotted}, tapi nama itu sudah tidak ada di sana → "
                                f"ImportError begitu modul ini dimuat."
                            )

            # (2) Call site yang tidak cocok dengan signature baru.
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                npos, kwnames, dynamic = _call_shape(node)
                if dynamic:
                    continue                  # *args/**kwargs: bentuk nyata tidak diketahui

                func = node.func
                target: Signature | None = None
                label = ""
                if isinstance(func, ast.Name) and func.id in changed_sigs:
                    if same_file or func.id in imported:
                        target = changed_sigs[func.id][1]
                        label = func.id
                elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                    base = func.value.id
                    if base in (tail, basename) and func.attr in changed_sigs:
                        target = changed_sigs[func.attr][1]
                        label = f"{base}.{func.attr}"
                    elif base == "self":
                        for (cls, meth), (_, new_m) in changed_methods.items():
                            if meth == func.attr and _inside_class(tree, node, cls):
                                target = new_m
                                label = f"self.{meth}"
                                break
                if target is None:
                    continue
                reason = target.accepts(npos, kwnames)
                if reason:
                    broken_calls.append(
                        f"{rel_other}:{node.lineno} — `{label}(...)` {reason}. "
                        f"Signature sekarang: {target.render()}"
                    )

    if not (broken_imports or broken_calls or renames):
        return ""

    lines = ["", "--- REGRESI YANG TERDETEKSI DI FILE LAIN ---"]
    for title, items in (
        ("Import yang akan gagal:", broken_imports),
        ("Pemanggilan yang tidak cocok dengan signature baru:", broken_calls),
        ("Kemungkinan penggantian nama:", renames),
    ):
        if not items:
            continue
        lines.append("")
        lines.append(title)
        seen: set[str] = set()
        shown = 0
        for item in items:
            if item in seen:
                continue
            seen.add(item)
            lines.append(f"  ✗ {item}")
            shown += 1
            if shown >= MAX_REPORT_ITEMS:
                extra = len({i for i in items}) - shown
                if extra > 0:
                    lines.append(f"  ... dan {extra} lagi.")
                break
    lines.append("")
    lines.append(
        "Perbaikan Anda memutus kode di file LAIN. Ini tetap dihitung sebagai bug baru, "
        "bahkan bila file yang Anda edit sendiri sudah bersih. Pilih satu: perbarui semua "
        "pemakaian di atas, atau buat perubahan ini kompatibel ke belakang (parameter baru "
        "diberi nilai default, nama lama dipertahankan sebagai alias)."
    )
    return "\n".join(lines)


def _inside_class(tree: ast.Module, target: ast.AST, class_name: str) -> bool:
    """Apakah node berada di dalam body kelas tertentu."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for sub in ast.walk(node):
                if sub is target:
                    return True
    return False


def related_tests(workspace: str, rel_paths: list[str], limit: int = 6) -> list[str]:
    """
    File test yang menyebut modul yang berubah — scope tercepat untuk memverifikasi.

    Menjalankan seluruh suite sering terlalu lambat sehingga agent melewatkannya
    sama sekali; menunjuk test yang relevan membuat verifikasi jadi murah.
    """
    workspace = os.path.abspath(os.path.expanduser(workspace))
    stems = {
        os.path.splitext(os.path.basename(r))[0]
        for r in rel_paths if r.endswith((".py", ".pyi"))
    }
    stems.discard("__init__")
    if not stems:
        return []

    found: list[str] = []
    for path in _iter_python_files(workspace):
        name = os.path.basename(path)
        if not (name.startswith("test_") or name.endswith("_test.py")):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        if any(re.search(rf"\b{re.escape(s)}\b", text) for s in stems):
            found.append(os.path.relpath(path, workspace))
        if len(found) >= limit:
            break
    return found
