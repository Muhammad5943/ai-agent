"""
Peta struktur repositori dan analisa dampak perubahan.

Alasan tool ini ada: agent memulai setiap sesi buta. `get_codebase_outline` mendaftar
SEMUA simbol tanpa urutan kepentingan — pada repo nyata itu puluhan ribu token, jadi
praktis tidak pernah bisa dipakai. Model dengan window 1M bisa menelan seluruh repo dan
karena itu terlihat lebih paham struktur; lawan yang tepat untuk itu bukan window besar,
melainkan peta TERKOMPRESI: ±1.500 token yang memuat simbol-simbol yang benar-benar
menopang proyek.

Peringkatnya memakai PageRank pada graf antar-file: file yang dirujuk banyak file
penting ikut menjadi penting. Yang membedakannya dari sekadar "hitung berapa kali
dirujuk" adalah bagian *penting*-nya — util yang dipakai di mana-mana tidak otomatis
mengalahkan service inti yang hanya dipakai entrypoint.
"""

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Dict, List, Tuple

from tools.base import BaseTool, truncate_output

EXCLUDE_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".agent_index",
    ".memory", ".sessions", ".backups", "dist", "build", ".next", ".pytest_cache",
    ".mypy_cache", "site-packages", ".images", ".agents",
    # Kode yang sengaja dipensiunkan. Membiarkannya masuk peta membuat simbol mati
    # bersaing peringkat dengan yang hidup — persis kebalikan dari guna peta ini.
    "legacy", "vendor", "third_party",
}

CODE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".php", ".go", ".rs", ".dart",
    ".java", ".rb", ".kt", ".c", ".h", ".cpp", ".cs",
}

# File lebih besar dari ini hampir selalu hasil generate atau data, bukan kode yang
# ditulis manusia — memasukkannya hanya mengaburkan peringkat.
MAX_FILE_BYTES = 400_000

# Batas keras pemindaian. Sebuah proyek nyata jarang melewati beberapa ribu berkas kode;
# yang melewatinya biasanya berarti workspace-nya salah — mis. `aj-bot` dijalankan dari
# `$HOME` sehingga seluruh isi rumah user ikut dipindai.
MAX_INDEXED_FILES = 2_500
SCAN_DEADLINE_S = 12.0

# Penanda bahwa sebuah direktori memang akar sebuah proyek. Dipakai memutuskan apakah
# peta boleh dibangun otomatis saat sesi dimulai.
PROJECT_MARKERS = (
    ".git", "package.json", "pyproject.toml", "setup.py", "requirements.txt",
    "go.mod", "Cargo.toml", "composer.json", "pom.xml", "build.gradle",
    "Gemfile", "pubspec.yaml", "CMakeLists.txt", "Makefile",
)


def looks_like_project(path: str) -> bool:
    """
    True bila direktori ini tampak seperti akar sebuah proyek.

    Dipakai sebagai penjaga: memetakan direktori yang bukan proyek (paling sering
    `$HOME`) memakan waktu sangat lama dan hasilnya tidak berguna bagi siapa pun.
    """
    path = os.path.abspath(os.path.expanduser(path))
    if path == os.path.abspath(os.path.expanduser("~")) or path == os.sep:
        return False
    return any(os.path.exists(os.path.join(path, marker)) for marker in PROJECT_MARKERS)

IDENTIFIER_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\b")

# Kata yang muncul di mana-mana dan tidak menandakan hubungan apa pun antar modul.
STOPWORDS = {
    "self", "this", "true", "false", "none", "null", "return", "import", "from",
    "class", "def", "function", "const", "let", "var", "for", "while", "with",
    "and", "or", "not", "if", "else", "elif", "try", "except", "raise", "print",
    "str", "int", "dict", "list", "set", "bool", "float", "tuple", "type",
    "value", "key", "name", "data", "result", "item", "items", "text", "path",
    "args", "kwargs", "options", "config", "error", "index", "line", "lines",
    "file", "files", "content", "message", "messages", "test", "main",
}

_INDEX_DIRNAME = ".agent_index"
_INDEX_FILE = "repo_map.json"


# --------------------------------------------------------------- pemindaian

def _iter_code_files(root: str, deadline_ts: float | None = None):
    """
    Menelusuri berkas kode, dengan batas waktu yang mencakup PENELUSURAN itu sendiri.

    Batas waktu wajib diperiksa di sini, bukan hanya di pemanggil: pada direktori
    seperti `$HOME` sebagian besar waktu habis untuk menelusuri pohon direktori raksasa
    (SDK, cache build, arsip) — bukan untuk memproses berkas. Batas yang hanya
    diperiksa setiap kali sebuah berkas kode ditemukan tidak pernah tercapai kalau
    penelusurannya sendiri yang lambat, dan sesi menggantung tanpa penjelasan.

    Mengembalikan (path, alasan_berhenti). alasan_berhenti tidak kosong berarti hasilnya
    tidak lengkap.
    """
    checked = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS and not d.startswith(".")]

        # Dicek per direktori, bukan per berkas: itu satuan kerja yang sebenarnya di sini.
        checked += 1
        if deadline_ts and checked % 50 == 0 and time.time() > deadline_ts:
            yield None, "batas waktu penelusuran direktori tercapai"
            return

        for name in filenames:
            if Path(name).suffix.lower() in CODE_EXTENSIONS:
                full = os.path.join(dirpath, name)
                try:
                    if os.path.getsize(full) <= MAX_FILE_BYTES:
                        yield full, ""
                except OSError:
                    continue


_PY_DEF_RE = re.compile(r"^(\s*)(?:async\s+)?(def|class)\s+([A-Za-z_]\w*)", re.M)
_JS_DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?"
    r"(?:(class)\s+([A-Za-z_$][\w$]*)"
    r"|(?:async\s+)?(function)\s+([A-Za-z_$][\w$]*)"
    r"|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\()",
    re.M,
)


def _symbols_fallback(source: str, ext: str) -> List[dict]:
    """Ekstraksi simbol tanpa tree-sitter — agar peta tetap terbentuk di lingkungan minimal."""
    out: List[dict] = []
    if ext == ".py":
        for m in _PY_DEF_RE.finditer(source):
            out.append({
                "name": m.group(3),
                "kind": "class" if m.group(2) == "class" else "function",
                "start_line": source.count("\n", 0, m.start()) + 1,
                "end_line": 0,
                "nested": bool(m.group(1)),
            })
    elif ext in (".js", ".jsx", ".ts", ".tsx"):
        for m in _JS_DEF_RE.finditer(source):
            name = m.group(2) or m.group(4) or m.group(5)
            if not name:
                continue
            out.append({
                "name": name,
                "kind": "class" if m.group(1) else "function",
                "start_line": source.count("\n", 0, m.start()) + 1,
                "end_line": 0,
                "nested": False,
            })
    return out


def _extract_symbols(source: str, ext: str) -> List[dict]:
    try:
        from tools.tree_sitter_tools import parse_symbols_from_code, LANGUAGES

        if ext in LANGUAGES:
            syms = parse_symbols_from_code(source.encode("utf-8", "replace"), ext)
            if syms:
                for s in syms:
                    s.setdefault("nested", False)
                return syms
    except Exception:
        pass
    return _symbols_fallback(source, ext)


def _signature_at(lines: List[str], line_no: int) -> str:
    """Baris deklarasi sebuah simbol, dirapikan jadi satu baris."""
    if not (1 <= line_no <= len(lines)):
        return ""
    text = lines[line_no - 1].strip()
    # Tanda tangan multi-baris: sambung sampai kurungnya seimbang, maksimal 4 baris.
    idx = line_no
    while text.count("(") > text.count(")") and idx < len(lines) and idx - line_no < 4:
        text += " " + lines[idx].strip()
        idx += 1
    return re.sub(r"\s+", " ", text).rstrip(":").rstrip("{").strip()


# ------------------------------------------------------------------- index

class RepoIndex:
    """
    Indeks simbol + graf referensi antar file.

    Disimpan ke `.agent_index/repo_map.json` dan divalidasi per file lewat mtime:
    memindai ulang seluruh repo tiap pemanggilan membuat tool ini terlalu mahal untuk
    dipanggil di awal setiap sesi, padahal justru di situlah nilainya.
    """

    def __init__(self, workspace: str):
        self.workspace = os.path.abspath(workspace)
        self.files: Dict[str, dict] = {}     # rel_path -> {mtime, symbols, idents}
        self.built_at = 0.0
        self.truncated = ""                  # alasan pemindaian dihentikan, "" bila tuntas

    # ------------------------------------------------------------- persist

    def _index_path(self) -> str:
        directory = os.path.join(self.workspace, _INDEX_DIRNAME)
        os.makedirs(directory, exist_ok=True)
        return os.path.join(directory, _INDEX_FILE)

    def load(self) -> None:
        try:
            with open(self._index_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("workspace") == self.workspace:
                self.files = data.get("files", {})
                self.built_at = data.get("built_at", 0.0)
        except (OSError, json.JSONDecodeError, ValueError):
            self.files = {}

    def save(self) -> None:
        try:
            with open(self._index_path(), "w", encoding="utf-8") as f:
                json.dump({"workspace": self.workspace, "built_at": self.built_at,
                           "files": self.files}, f)
        except OSError:
            pass  # indeks hilang hanya berarti pemindaian ulang, bukan alasan gagal

    # --------------------------------------------------------------- build

    def refresh(self, max_files: int = MAX_INDEXED_FILES,
                deadline_s: float = SCAN_DEADLINE_S) -> int:
        """
        Memindai file yang baru/berubah. Mengembalikan jumlah file yang diproses ulang.

        Dibatasi jumlah file DAN waktu. Batas ini bukan kemewahan: `aj-bot` yang
        dijalankan dari `$HOME` (kejadian nyata) akan memindai seluruh isi rumah user —
        puluhan ribu file — dan sesi tidak pernah sampai ke prompt. Lebih baik peta
        yang tidak lengkap disertai keterangan daripada sesi yang menggantung.
        """
        seen = set()
        changed = 0
        started = time.time()
        deadline_ts = started + deadline_s
        self.truncated = ""
        count = 0
        for full, stop_reason in _iter_code_files(self.workspace, deadline_ts):
            if stop_reason:
                self.truncated = f"{stop_reason} ({deadline_s:.0f} detik)"
                break
            count += 1
            if count > max_files:
                self.truncated = f"berhenti setelah {max_files} file (batas pemindaian)"
                break
            if time.time() > deadline_ts:
                self.truncated = f"berhenti setelah {deadline_s:.0f} detik (batas waktu pemindaian)"
                break
            rel = os.path.relpath(full, self.workspace)
            seen.add(rel)
            try:
                mtime = os.path.getmtime(full)
            except OSError:
                continue
            cached = self.files.get(rel)
            if cached and abs(cached.get("mtime", 0) - mtime) < 1e-6:
                continue
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as f:
                    source = f.read()
            except OSError:
                continue

            ext = Path(rel).suffix.lower()
            symbols = _extract_symbols(source, ext)
            lines = source.splitlines()
            for s in symbols:
                start = s.get("start_line", 0)
                s["sig"] = _signature_at(lines, start)
                # Bersarang atau tidak ditentukan dari indentasi baris deklarasinya.
                # Tree-sitter tidak melaporkan induk, sementara pembedaan ini yang
                # memisahkan kelas/fungsi modul (tulang punggung) dari method di
                # dalamnya (detail implementasi).
                if 1 <= start <= len(lines):
                    s["nested"] = bool(re.match(r"\s", lines[start - 1]))

            idents = {}
            for m in IDENTIFIER_RE.finditer(source):
                word = m.group(1)
                if word.lower() in STOPWORDS:
                    continue
                idents[word] = idents.get(word, 0) + 1

            self.files[rel] = {"mtime": mtime, "symbols": symbols, "idents": idents,
                               "lines": len(lines)}
            changed += 1

        # Pembersihan file yang hilang hanya sah bila pemindaian SELESAI. Kalau berhenti
        # di tengah, `seen` tidak lengkap dan membuang sisanya akan menghapus indeks yang
        # masih valid — lalu memaksa pemindaian penuh lagi di sesi berikutnya.
        if not self.truncated:
            for rel in list(self.files):
                if rel not in seen:
                    del self.files[rel]
        self.built_at = time.time()
        return changed

    # ------------------------------------------------------------- queries

    def definitions(self) -> Dict[str, List[Tuple[str, dict]]]:
        """nama simbol -> daftar (file, simbol)."""
        defs: Dict[str, List[Tuple[str, dict]]] = {}
        for rel, info in self.files.items():
            for sym in info["symbols"]:
                defs.setdefault(sym["name"], []).append((rel, sym))
        return defs

    def rank_files(self, focus: str = "", iterations: int = 20) -> Dict[str, float]:
        """
        PageRank pada graf file: sisi A→B bila A menyebut simbol yang didefinisikan di B.

        focus: path file yang sedang dikerjakan. Bila diisi, bobot personalisasi
        diarahkan ke sana sehingga peta yang keluar relevan dengan pekerjaan saat ini,
        bukan dengan repo secara umum.
        """
        defs = self.definitions()
        owner: Dict[str, str] = {}
        for name, places in defs.items():
            if len(places) == 1:      # nama ambigu tidak menandakan hubungan apa pun
                owner[name] = places[0][0]

        out_edges: Dict[str, Dict[str, float]] = {rel: {} for rel in self.files}
        for rel, info in self.files.items():
            for word, count in info["idents"].items():
                target = owner.get(word)
                if not target or target == rel:
                    continue
                out_edges[rel][target] = out_edges[rel].get(target, 0.0) + count

        nodes = list(self.files)
        if not nodes:
            return {}
        n = len(nodes)

        personal = {rel: 1.0 / n for rel in nodes}
        if focus and focus in self.files:
            personal = {rel: 0.0 for rel in nodes}
            personal[focus] = 0.5
            neighbours = set(out_edges.get(focus, {}))
            neighbours |= {src for src, edges in out_edges.items() if focus in edges}
            for rel in neighbours:
                personal[rel] = 0.5 / max(1, len(neighbours))

        # Bobot keluar dihitung SEKALI, bukan tiap iterasi.
        out_total = {src: sum(edges.values()) for src, edges in out_edges.items()}
        dangling_nodes = [src for src, edges in out_edges.items() if not edges]

        rank = {rel: 1.0 / n for rel in nodes}
        damping = 0.85
        for _ in range(iterations):
            # Bobot simpul tanpa keluaran dikumpulkan jadi SATU skalar lebih dulu, lalu
            # dibagikan sekali per simpul. Versi sebelumnya menyebarkannya di dalam loop
            # per simpul menganggur — itu O(n²) per iterasi, dan pada direktori sebesar
            # $HOME (puluhan ribu file) membuat pemetaan tidak pernah selesai. Hasil
            # numeriknya identik; yang berubah hanya cara menjumlahkannya.
            dangling_share = damping * sum(rank[src] for src in dangling_nodes) / n
            nxt = {
                rel: (1 - damping) * personal.get(rel, 0.0) + dangling_share
                for rel in nodes
            }
            for src, edges in out_edges.items():
                total = out_total[src]
                if not total:
                    continue
                contrib = damping * rank[src] / total
                for dst, weight in edges.items():
                    nxt[dst] += contrib * weight
            rank = nxt
        return rank

    def reference_counts(self) -> Dict[str, int]:
        """Berapa banyak FILE LAIN yang menyebut tiap nama simbol."""
        defs = self.definitions()
        counts: Dict[str, int] = {}
        for name, places in defs.items():
            home = {rel for rel, _ in places}
            counts[name] = sum(
                1 for rel, info in self.files.items()
                if rel not in home and name in info["idents"]
            )
        return counts


_index_cache: Dict[str, RepoIndex] = {}


def get_index(workspace: str, refresh: bool = True) -> RepoIndex:
    workspace = os.path.abspath(workspace)
    index = _index_cache.get(workspace)
    if index is None:
        index = RepoIndex(workspace)
        index.load()
        _index_cache[workspace] = index
    if refresh:
        index.refresh()
        index.save()
    return index


# ---------------------------------------------------------------- repo_map

class RepoMapTool(BaseTool):
    @property
    def name(self) -> str:
        return "repo_map"

    @property
    def description(self) -> str:
        return (
            "Peta struktur proyek yang sudah DIPERINGKAT: file dan simbol yang paling menopang "
            "codebase, beserta tanda tangannya. Pakai ini SEBELUM menjawab pertanyaan arsitektural "
            "atau membuat modul baru — satu pemanggilan menggantikan puluhan read_file dan jauh "
            "lebih hemat token daripada get_codebase_outline yang mendaftar semuanya tanpa urutan. "
            "Isi parameter 'focus' dengan file yang sedang dikerjakan agar petanya berpusat di sana."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "focus": {
                    "type": "string",
                    "description": "Path file yang sedang dikerjakan (relatif ke workspace). Peta akan berpusat pada file ini dan tetangganya.",
                },
                "max_symbols": {
                    "type": "integer",
                    "description": "Batas jumlah simbol yang ditampilkan (default 60).",
                },
            },
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        focus = str(kwargs.get("focus") or "").strip().lstrip("./")
        try:
            max_symbols = int(kwargs.get("max_symbols") or 60)
        except (TypeError, ValueError):
            max_symbols = 60
        max_symbols = max(10, min(200, max_symbols))

        index = get_index(workspace_path)
        if not index.files:
            return "Tidak ada file kode yang bisa dipetakan di workspace ini."

        ranks = index.rank_files(focus)
        refs = index.reference_counts()
        defs = index.definitions()

        scored: List[Tuple[float, str, dict]] = []
        for rel, info in index.files.items():
            file_rank = ranks.get(rel, 0.0)
            for sym in info["symbols"]:
                name = sym["name"]
                # Nama yang didefinisikan di banyak file adalah boilerplate interface
                # (`execute`, `description`, `parameters`, `run`), bukan penanda
                # struktur. Menghitungnya justru menenggelamkan simbol yang benar-benar
                # menopang proyek — dan peta yang isinya boilerplate tidak menjawab
                # satu pun pertanyaan arsitektural.
                if len(defs.get(name, ())) >= 3:
                    continue
                external = refs.get(name, 0)
                # Peringkat file menentukan urutan kasarnya; jumlah pemakai antar-file
                # memisahkan simbol inti dari helper internal di file yang sama; kelas
                # dan fungsi level modul diunggulkan atas method di dalamnya.
                weight = 1.0 if sym.get("nested") else 2.0
                if sym.get("kind") == "class":
                    weight *= 1.5
                # Jumlah pemakai dipakai secara LOGARITMIK, bukan linear. Pencocokan
                # berbasis teks ikut menghitung nama yang muncul sebagai string (nama
                # tool, kunci konfigurasi), jadi angka mentahnya bisa melonjak untuk
                # simbol yang sebenarnya tidak penting — dan secara linear lonjakan itu
                # menenggelamkan peringkat PageRank yang jauh lebih dapat dipercaya.
                score = file_rank * weight * (1 + math.log1p(external)) + external * 1e-6
                scored.append((score, rel, sym))

        scored.sort(key=lambda t: -t[0])
        top = scored[:max_symbols]

        by_file: Dict[str, List[dict]] = {}
        for _, rel, sym in top:
            by_file.setdefault(rel, []).append(sym)

        file_order = sorted(by_file, key=lambda rel: -ranks.get(rel, 0.0))
        total_lines = sum(info.get("lines", 0) for info in index.files.values())

        out = [
            "=== Peta Repositori (diperingkat menurut kepentingan struktural) ===",
            f"{len(index.files)} file kode, ±{total_lines} baris. "
            f"Menampilkan {len(top)} simbol paling berpengaruh"
            + (f", berpusat pada '{focus}'" if focus in index.files else "") + ".",
        ]
        if index.truncated:
            # Cakupan yang dipotong WAJIB disebutkan. Peta yang diam-diam tidak lengkap
            # terbaca seperti peta yang lengkap, dan kesimpulan "fungsi ini tidak dipakai
            # di mana pun" jadi salah tanpa ada tandanya.
            out.append(
                f"⚠ Pemindaian TIDAK lengkap — {index.truncated}. Bagian repo yang belum "
                f"terpindai tidak terwakili di sini; jangan menyimpulkan 'tidak ada' dari peta ini."
            )
        out.append("")
        for rel in file_order:
            out.append(rel)
            for sym in sorted(by_file[rel], key=lambda s: s.get("start_line", 0)):
                external = refs.get(sym["name"], 0)
                tag = f"  ←{external} file" if external else ""
                sig = sym.get("sig") or f"{sym['kind']} {sym['name']}"
                out.append(f"  L{sym.get('start_line', 0)}: {sig}{tag}")
            out.append("")

        out.append(
            "Keterangan: '←N file' = jumlah file LAIN yang menyebut simbol itu; makin besar, "
            "makin luas dampak bila kontraknya diubah. Untuk melihat dampak persisnya, "
            "panggil impact_analysis."
        )
        return truncate_output("\n".join(out))


# --------------------------------------------------------- impact_analysis

_TEST_HINT = re.compile(r"(^|[/\\_.])test", re.I)


class ImpactAnalysisTool(BaseTool):
    @property
    def name(self) -> str:
        return "impact_analysis"

    @property
    def description(self) -> str:
        return (
            "Menjawab 'kalau saya ubah ini, apa saja yang ikut rusak?'. Menampilkan pemanggil "
            "langsung, pemanggil tidak langsung (2 tingkat), test yang menyentuhnya, dan penilaian "
            "risiko. WAJIB dipanggil sebelum mengubah TANDA TANGAN fungsi/kelas (parameter atau "
            "nilai kembalian) — mengubah kontrak tanpa melihat daftar pemanggil adalah penyebab "
            "kerusakan lintas file yang paling sering."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Nama fungsi atau kelas, mis. 'ToolRegistry' atau 'run'. Boleh 'Kelas.method'.",
                },
            },
            "required": ["target"],
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        raw = str(kwargs.get("target") or "").strip()
        if not raw:
            return "Error: parameter 'target' wajib diisi (nama fungsi atau kelas)."
        target = raw.split(".")[-1]

        index = get_index(workspace_path)
        defs = index.definitions().get(target, [])
        if not defs:
            return (
                f"Simbol '{target}' tidak ditemukan sebagai definisi di workspace. "
                f"Periksa ejaannya, atau pakai grep bila yang Anda cari bukan fungsi/kelas."
            )

        home_files = {rel for rel, _ in defs}
        pattern = re.compile(rf"(?<![\w.]){re.escape(target)}\s*[\(\[.,)]|(?<![\w.]){re.escape(target)}\s*$")

        direct: Dict[str, List[int]] = {}
        for rel, info in index.files.items():
            if target not in info["idents"]:
                continue
            hits = self._hits_in_file(workspace_path, rel, pattern, defs if rel in home_files else [])
            if hits:
                direct[rel] = hits

        caller_files = [rel for rel in direct if rel not in home_files]
        tests = [rel for rel in direct if _TEST_HINT.search(rel)]

        # Tingkat kedua: simbol yang MEMBUNGKUS pemanggil langsung, lalu siapa yang
        # memanggil simbol itu. Perubahan kontrak merambat lewat jalur ini, dan jalur
        # inilah yang paling sering terlewat saat menilai risiko.
        #
        # Hanya simbol dengan nama UNIK di seluruh repo yang ditelusuri. Nama seperti
        # `run`, `get`, atau `execute` ada di puluhan file; menelusurinya lewat
        # pencocokan teks menghasilkan daftar yang hampir seluruhnya salah, dan daftar
        # panjang yang salah menaikkan penilaian risiko ke angka yang tidak berdasar —
        # lebih menyesatkan daripada tidak melaporkan apa-apa.
        all_defs = index.definitions()
        wrapping: Dict[str, str] = {}
        for rel in caller_files:
            for line in direct[rel]:
                sym = self._enclosing_symbol(index, rel, line)
                if not sym or sym == target:
                    continue
                if len(all_defs.get(sym, ())) != 1 or len(sym) < 4:
                    continue
                wrapping[sym] = rel

        transitive: List[str] = []
        for sym, origin in list(wrapping.items())[:12]:
            for rel, info in index.files.items():
                if rel == origin or rel in home_files:
                    continue
                if sym in info["idents"]:
                    transitive.append(f"{rel} (lewat {sym}() di {origin})")
        transitive = sorted(set(transitive))[:15]

        subclasses = self._find_subclasses(index, target)

        lines = [f"=== Dampak perubahan pada '{raw}' ==="]
        lines.append("Definisi:")
        for rel, sym in defs:
            lines.append(f"  {rel}:{sym.get('start_line', 0)}  {sym.get('sig') or sym['kind'] + ' ' + sym['name']}")

        lines.append("")
        if caller_files:
            total_hits = sum(len(direct[rel]) for rel in caller_files)
            lines.append(f"Pemanggil langsung ({len(caller_files)} file, {total_hits} tempat):")
            for rel in sorted(caller_files, key=lambda r: -len(direct[r]))[:20]:
                spots = ", ".join(str(n) for n in direct[rel][:8])
                more = f" (+{len(direct[rel]) - 8})" if len(direct[rel]) > 8 else ""
                lines.append(f"  {rel}:{spots}{more}")
        else:
            lines.append("Pemanggil langsung: TIDAK ADA di luar file definisinya.")

        lines.append("")
        lines.append(f"Pemanggil tidak langsung (2 tingkat): "
                     + (f"{len(transitive)} file" if transitive else "tidak terdeteksi"))
        for entry in transitive:
            lines.append(f"  {entry}")

        lines.append("")
        lines.append("Test yang menyentuhnya: " + (", ".join(sorted(tests)) if tests else "TIDAK ADA"))
        if subclasses:
            lines.append("Subclass / implementor: " + ", ".join(subclasses))

        lines.append("")
        lines.append(self._risk(caller_files, transitive, tests, len(defs)))
        lines.append(
            "\nCatatan: pencocokan pemanggil berbasis teks, bukan resolusi impor. Untuk nama yang "
            "juga umum dipakai (mis. 'run', 'get'), sebagian baris di atas bisa tidak relevan — "
            "periksa dengan read_file sebelum menyimpulkan."
        )
        return truncate_output("\n".join(lines))

    # ------------------------------------------------------------ internal

    @staticmethod
    def _hits_in_file(workspace: str, rel: str, pattern: re.Pattern,
                      skip_defs: List[Tuple[str, dict]]) -> List[int]:
        """Nomor baris tempat simbol dipakai, tidak termasuk baris definisinya sendiri."""
        skip_lines = {sym.get("start_line") for _, sym in skip_defs}
        try:
            with open(os.path.join(workspace, rel), "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return []
        hits = []
        for i, line in enumerate(content.splitlines(), 1):
            if i in skip_lines:
                continue
            stripped = line.strip()
            if stripped.startswith(("#", "//", "*")):
                continue
            if pattern.search(line):
                hits.append(i)
        return hits

    @staticmethod
    def _enclosing_symbol(index: RepoIndex, rel: str, line: int) -> str:
        """Simbol level atas yang membungkus sebuah baris."""
        best_name, best_line = "", -1
        for sym in index.files.get(rel, {}).get("symbols", []):
            start = sym.get("start_line", 0)
            end = sym.get("end_line") or start
            if start <= line and (end >= line or end == start) and start > best_line:
                best_name, best_line = sym["name"], start
        return best_name

    @staticmethod
    def _find_subclasses(index: RepoIndex, target: str) -> List[str]:
        found = []
        needle = re.compile(rf"class\s+(\w+)\s*\(\s*[^)]*\b{re.escape(target)}\b")
        for rel, info in index.files.items():
            if target not in info["idents"]:
                continue
            for sym in info["symbols"]:
                sig = sym.get("sig", "")
                if needle.search(sig):
                    found.append(f"{sym['name']} ({rel})")
        return found[:12]

    @staticmethod
    def _risk(callers: List[str], transitive: List[str], tests: List[str], def_count: int) -> str:
        spread = len(callers) + len(transitive)
        if def_count > 1:
            return (f"Risiko: TINGGI — ada {def_count} definisi dengan nama yang sama, jadi "
                    f"daftar pemanggil di atas bisa bercampur. Pastikan dulu yang mana yang Anda ubah.")
        if spread == 0:
            return "Risiko: RENDAH — tidak ada pemakai di luar file definisinya."
        if spread <= 2 and tests:
            return f"Risiko: RENDAH — hanya {spread} pemakai, dan ada test yang menutupinya."
        if not tests:
            return (f"Risiko: TINGGI — {spread} pemakai lintas file dan TIDAK ADA test yang "
                    f"menyentuhnya. Perubahan kontrak di sini tidak akan tertangkap otomatis; "
                    f"periksa setiap pemanggil secara manual.")
        return f"Risiko: MENENGAH — {spread} pemakai lintas file, sebagian tertutup test."
