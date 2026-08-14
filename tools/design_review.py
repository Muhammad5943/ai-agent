"""
Penilaian desain berbasis pengukuran, bukan retorika.

Menyuruh model kecil "terapkan Single Responsibility" hanya menghasilkan kalimat yang
enak dibaca: ia tidak punya cara MENGUKUR apakah sebuah kelas melanggarnya, jadi
jawabannya selalu generik. Yang bisa ia lakukan dengan sangat baik adalah
menindaklanjuti temuan konkret — "method A dan B tidak pernah menyentuh atribut yang
sama" adalah instruksi yang bisa dieksekusi, "pisahkan tanggung jawab" tidak.

Karena itu tool ini menghitung angkanya lebih dulu dan hanya melaporkan PELANGGARAN,
lengkap dengan bukti yang membuat pelanggaran itu bisa dibantah kalau salah.

Analisa memakai AST Python. Untuk bahasa lain, tool ini jujur mengatakan tidak
mendukung daripada memberi penilaian yang tidak berdasar.
"""

import ast
import os
from typing import Dict, List, Set

from tools.base import BaseTool, truncate_output

MAX_FUNCTION_LINES = 50
MAX_PARAMS = 5
MAX_COMPLEXITY = 10
MAX_ABSTRACT_METHODS = 7
MIN_BRANCH_CHAIN = 4

_BRANCH_NODES = (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.With,
                 ast.Assert, ast.BoolOp, ast.IfExp)


def cyclomatic_complexity(node: ast.AST) -> int:
    """McCabe sederhana: satu jalur dasar + satu untuk tiap titik percabangan."""
    score = 1
    for child in ast.walk(node):
        if isinstance(child, _BRANCH_NODES):
            score += 1
        elif isinstance(child, ast.comprehension):
            score += 1 + len(child.ifs)
        elif isinstance(child, ast.match_case):
            score += 1
    return score


def _node_lines(node: ast.AST) -> int:
    end = getattr(node, "end_lineno", None) or node.lineno
    return end - node.lineno + 1


def _param_names(node) -> List[str]:
    a = node.args
    names = [p.arg for p in (a.posonlyargs + a.args + a.kwonlyargs)]
    return [n for n in names if n not in ("self", "cls")]


def _self_attributes(func: ast.AST, method_names: Set[str] = frozenset()) -> Set[str]:
    """
    Atribut DATA instance yang disentuh sebuah method.

    Pemanggilan method sendiri (`self.hitung()`) sengaja tidak dihitung. Kalau ikut
    dihitung, setiap method yang memanggil method lain akan terlihat "berbagi state"
    dan pengelompokan SRP jadi tidak ada artinya — dua tanggung jawab yang benar-benar
    terpisah akan tersambung hanya karena satu memanggil yang lain.
    """
    used = set()
    for child in ast.walk(func):
        if not isinstance(child, ast.Attribute) or not isinstance(child.value, ast.Name):
            continue
        if child.value.id not in ("self", "cls"):
            continue
        if child.attr in method_names:
            continue
        used.add(child.attr)
    return used


def _cluster_methods(methods: Dict[str, Set[str]]) -> List[List[str]]:
    """
    Mengelompokkan method yang berbagi atribut instance (union-find sederhana).

    Dua kelompok yang sama sekali tidak beririsan berarti kelas ini menyimpan dua
    state yang tidak saling berhubungan — bentuk pelanggaran SRP yang paling bisa
    dibuktikan, dan sekaligus paling mudah diperbaiki (pisahkan jadi dua kelas).
    """
    names = [n for n, attrs in methods.items() if attrs]
    parent = {n: n for n in names}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if methods[a] & methods[b]:
                union(a, b)

    groups: Dict[str, List[str]] = {}
    for n in names:
        groups.setdefault(find(n), []).append(n)
    return [sorted(g) for g in groups.values()]


class Finding:
    __slots__ = ("principle", "line", "title", "evidence", "advice")

    def __init__(self, principle, line, title, evidence, advice):
        self.principle = principle
        self.line = line
        self.title = title
        self.evidence = evidence
        self.advice = advice

    def render(self, path: str) -> str:
        out = [f"  ⚠ {self.principle}: {self.title}  ({path}:{self.line})"]
        for ev in self.evidence:
            out.append(f"      {ev}")
        if self.advice:
            out.append(f"    Saran: {self.advice}")
        return "\n".join(out)


class DesignAnalyzer:
    """Menghitung metrik desain satu modul Python."""

    def __init__(self, tree: ast.Module, source: str):
        self.tree = tree
        self.source = source
        self.findings: List[Finding] = []

    def run(self) -> List[Finding]:
        for node in self.tree.body:
            if isinstance(node, ast.ClassDef):
                self._check_class(node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._check_function(node, owner="")
        self._check_dip()
        self.findings.sort(key=lambda f: f.line)
        return self.findings

    # ------------------------------------------------------------- fungsi

    def _check_function(self, node, owner: str) -> None:
        label = f"{owner}.{node.name}" if owner else node.name

        length = _node_lines(node)
        if length > MAX_FUNCTION_LINES:
            self.findings.append(Finding(
                "Ukuran", node.lineno, f"{label}() sepanjang {length} baris",
                [f"ambang {MAX_FUNCTION_LINES} baris"],
                "pecah bagian yang punya nama sendiri jadi fungsi terpisah; "
                "blok yang bisa Anda beri komentar '# lakukan X' biasanya adalah fungsi X",
            ))

        params = _param_names(node)
        if len(params) > MAX_PARAMS:
            self.findings.append(Finding(
                "Ukuran", node.lineno, f"{label}() punya {len(params)} parameter",
                [f"parameter: {', '.join(params)}"],
                "kelompokkan parameter yang selalu berjalan bersama ke dalam satu dataclass",
            ))

        complexity = cyclomatic_complexity(node)
        if complexity > MAX_COMPLEXITY:
            self.findings.append(Finding(
                "Kompleksitas", node.lineno,
                f"{label}() kompleksitas McCabe {complexity}",
                [f"ambang {MAX_COMPLEXITY}; berarti ada ≥{complexity} jalur berbeda yang harus diuji"],
                "tarik keluar percabangan terdalam, atau ganti rantai kondisi dengan tabel/dict",
            ))

        self._check_ocp(node, label)

    def _check_ocp(self, node, label: str) -> None:
        """Rantai if/elif panjang atas nilai konstanta = titik yang harus diedit tiap ada tipe baru."""
        for stmt in ast.walk(node):
            if not isinstance(stmt, ast.If):
                continue
            chain, cursor = 0, stmt
            subjects = []
            while isinstance(cursor, ast.If):
                chain += 1
                subjects.append(self._compare_subject(cursor.test))
                cursor = cursor.orelse[0] if (len(cursor.orelse) == 1 and
                                              isinstance(cursor.orelse[0], ast.If)) else None
            named = [s for s in subjects if s]
            if chain >= MIN_BRANCH_CHAIN and len(set(named)) == 1 and named:
                self.findings.append(Finding(
                    "OCP", stmt.lineno,
                    f"rantai {chain} cabang atas '{named[0]}' di {label}()",
                    ["tiap nilai baru menuntut fungsi ini diedit lagi — itu kebalikan dari "
                     "'terbuka untuk perluasan, tertutup untuk perubahan'"],
                    f"ganti dengan pemetaan dict {{nilai: penangan}} atau polimorfisme, "
                    f"sehingga menambah kasus berarti menambah entri, bukan mengedit percabangan",
                ))
                return

    @staticmethod
    def _compare_subject(test) -> str:
        if isinstance(test, ast.Compare) and isinstance(test.ops[0], (ast.Eq, ast.In)):
            left = test.left
            if isinstance(left, ast.Name):
                return left.id
            if isinstance(left, ast.Attribute):
                return left.attr
        return ""

    # -------------------------------------------------------------- kelas

    def _check_class(self, node: ast.ClassDef) -> None:
        methods = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for m in methods:
            self._check_function(m, owner=node.name)

        attr_map: Dict[str, Set[str]] = {}
        abstract: List[str] = []
        not_implemented: List[str] = []
        method_names = {m.name for m in methods}

        for m in methods:
            if m.name.startswith("__") and m.name.endswith("__"):
                continue
            attr_map[m.name] = _self_attributes(m, method_names)

            decorators = {self._decorator_name(d) for d in m.decorator_list}
            if decorators & {"abstractmethod", "abstractproperty"}:
                abstract.append(m.name)
            if self._only_raises_not_implemented(m) and not (decorators & {"abstractmethod"}):
                not_implemented.append(m.name)

        # SRP — kelompok method yang tidak berbagi state sama sekali.
        clusters = [c for c in _cluster_methods(attr_map) if c]
        if len(clusters) >= 2 and len(methods) >= 4:
            evidence = [
                f"kelompok {chr(65 + i)}: {', '.join(group)}  "
                f"(atribut: {', '.join(sorted(set().union(*(attr_map[m] for m in group)))) or '—'})"
                for i, group in enumerate(sorted(clusters, key=len, reverse=True)[:3])
            ]
            self.findings.append(Finding(
                "SRP", node.lineno,
                f"kelas {node.name} memuat {len(clusters)} kelompok tanggung jawab terpisah",
                evidence + ["kelompok-kelompok ini tidak berbagi satu pun atribut instance"],
                "pindahkan kelompok terkecil ke kelas sendiri, lalu suntikkan lewat konstruktor",
            ))

        stateless = sorted(m for m, attrs in attr_map.items() if not attrs)
        if len(stateless) >= 3 and len(attr_map) > len(stateless):
            shown = ", ".join(stateless[:8])
            if len(stateless) > 8:
                shown += f", +{len(stateless) - 8} lagi"
            self.findings.append(Finding(
                "SRP", node.lineno,
                f"{len(stateless)} method di {node.name} tidak menyentuh state kelas sama sekali",
                [f"method: {shown}"],
                "ini tanda paling kuat bahwa mereka bukan milik kelas ini — jadikan fungsi modul "
                "atau pindahkan ke kelas yang memang memegang datanya",
            ))

        if len(abstract) > MAX_ABSTRACT_METHODS:
            self.findings.append(Finding(
                "ISP", node.lineno,
                f"interface {node.name} menuntut {len(abstract)} method abstract",
                [f"ambang {MAX_ABSTRACT_METHODS}; setiap implementor wajib menulis semuanya"],
                "pecah jadi beberapa interface kecil sesuai kelompok pemakainya",
            ))

        if not_implemented and node.bases:
            self.findings.append(Finding(
                "LSP", node.lineno,
                f"{node.name} meng-override method lalu menolaknya",
                [f"method: {', '.join(not_implemented)}",
                 "subclass yang tidak bisa menggantikan induknya melanggar kontrak pewarisan"],
                "keluarkan method itu dari kelas induk, atau jangan mewarisi kelas ini",
            ))

    @staticmethod
    def _decorator_name(dec) -> str:
        if isinstance(dec, ast.Name):
            return dec.id
        if isinstance(dec, ast.Attribute):
            return dec.attr
        if isinstance(dec, ast.Call):
            return DesignAnalyzer._decorator_name(dec.func)
        return ""

    @staticmethod
    def _only_raises_not_implemented(node) -> bool:
        body = [s for s in node.body if not isinstance(s, ast.Expr) or
                not isinstance(getattr(s, "value", None), ast.Constant)]
        if len(body) != 1 or not isinstance(body[0], ast.Raise):
            return False
        exc = body[0].exc
        name = exc.func if isinstance(exc, ast.Call) else exc
        return isinstance(name, ast.Name) and name.id == "NotImplementedError"

    # ---------------------------------------------------------------- DIP

    def _check_dip(self) -> None:
        """Konstruktor yang membuat sendiri dependensinya tidak bisa diuji atau ditukar."""
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.ClassDef):
                continue
            init = next((n for n in node.body
                         if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None)
            if init is None:
                continue
            built = []
            for child in ast.walk(init):
                if not isinstance(child, ast.Call):
                    continue
                func = child.func
                name = func.id if isinstance(func, ast.Name) else (
                    func.attr if isinstance(func, ast.Attribute) else "")
                # Nama berhuruf besar di awal = kelas, menurut konvensi Python.
                if name and name[0].isupper() and name not in ("Exception", "ValueError", "Path"):
                    built.append(name)
            if len(set(built)) >= 2:
                self.findings.append(Finding(
                    "DIP", init.lineno,
                    f"{node.name}.__init__ membuat sendiri {len(set(built))} dependensi konkret",
                    [f"dibuat langsung: {', '.join(sorted(set(built)))}",
                     "kelas ini terikat ke implementasi tertentu, jadi tidak bisa diuji "
                     "dengan pengganti dan tidak bisa ditukar tanpa mengedit kodenya"],
                    "terima objek jadi lewat parameter konstruktor (Dependency Injection); "
                    "yang membuatnya cukup satu tempat di lapisan paling luar",
                ))


class DesignReviewTool(BaseTool):
    @property
    def name(self) -> str:
        return "design_review"

    @property
    def description(self) -> str:
        return (
            "Mengukur kualitas desain sebuah file Python terhadap prinsip S.O.L.I.D dan "
            "melaporkan HANYA pelanggarannya, lengkap dengan angka dan buktinya "
            "(panjang fungsi, jumlah parameter, kompleksitas McCabe, kelompok tanggung jawab "
            "dalam satu kelas, rantai if/elif, dependensi yang dibuat sendiri di konstruktor). "
            "Pakai SEBELUM menulis refactor, dan SESUDAH menulis modul baru — supaya penilaian "
            "desain berdasarkan pengukuran, bukan kesan."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string",
                    "description": "Path file Python relatif terhadap workspace, mis. 'core/agent.py'.",
                },
            },
            "required": ["relative_path"],
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        rel = str(kwargs.get("relative_path") or "").strip()
        if not rel:
            return "Error: parameter 'relative_path' wajib diisi."

        full = os.path.join(workspace_path, rel)
        if not os.path.isfile(full):
            return f"Error: file '{rel}' tidak ditemukan di workspace."
        if not rel.endswith(".py"):
            return (
                f"Error: design_review baru mendukung Python (.py). File '{rel}' dilewati "
                f"daripada dinilai tanpa dasar — untuk bahasa lain pakai code_context dan "
                f"nilai sendiri berdasarkan kodenya."
            )

        try:
            with open(full, "r", encoding="utf-8", errors="replace") as f:
                source = f.read()
            tree = ast.parse(source)
        except SyntaxError as e:
            return f"Error: '{rel}' tidak bisa di-parse (baris {e.lineno}): {e.msg}"
        except OSError as e:
            return f"Error saat membaca '{rel}': {e}"

        findings = DesignAnalyzer(tree, source).run()
        total_lines = len(source.splitlines())
        classes = sum(1 for n in tree.body if isinstance(n, ast.ClassDef))
        funcs = sum(1 for n in ast.walk(tree)
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))

        header = (f"=== Tinjauan desain: {rel} ===\n"
                  f"{total_lines} baris, {classes} kelas, {funcs} fungsi/method")

        if not findings:
            return (f"{header}\n\nTidak ada pelanggaran terdeteksi pada ambang yang dipakai "
                    f"(fungsi ≤{MAX_FUNCTION_LINES} baris, ≤{MAX_PARAMS} parameter, "
                    f"McCabe ≤{MAX_COMPLEXITY}, tanggung jawab kelas menyatu).")

        by_principle: Dict[str, List[Finding]] = {}
        for f in findings:
            by_principle.setdefault(f.principle, []).append(f)

        body = [header, f"{len(findings)} temuan:", ""]
        for principle in sorted(by_principle):
            for finding in by_principle[principle]:
                body.append(finding.render(rel))
                body.append("")
        body.append(
            "Semua angka di atas terukur dari AST file ini. Kalau sebuah temuan menurut Anda "
            "salah, katakan alasannya ke user — jangan diam-diam mengabaikannya, dan jangan pula "
            "merombak kode hanya untuk mengejar angka."
        )
        return truncate_output("\n".join(body))
