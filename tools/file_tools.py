import os
import re
import difflib

from tools.base import BaseTool, truncate_output
from tools.file_state import tracker
from core.secret_files import is_secret_path, secret_refusal

# Ekstensi yang jelas-jelas biner: tolak baca sebagai teks.
BINARY_EXT = {
    '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.ico', '.pdf',
    '.zip', '.tar', '.gz', '.bz2', '.xz', '.7z', '.rar',
    '.exe', '.dll', '.so', '.dylib', '.bin', '.o', '.a', '.class',
    '.pyc', '.pyo', '.woff', '.woff2', '.ttf', '.eot',
    '.mp3', '.mp4', '.avi', '.mov', '.mkv', '.wav', '.flac',
}

IGNORED_DIRS = {
    '.git', 'node_modules', '__pycache__', 'venv', '.venv', 'env',
    '.mypy_cache', '.pytest_cache', '.ruff_cache', 'dist', 'build',
    '.next', '.nuxt', 'target', 'vendor', '.agent_index', '.tox',
}

DEFAULT_READ_LIMIT = 2000
MAX_LINE_CHARS = 2000


def resolve_path(workspace_path: str, relative_path: str) -> str:
    """
    Mengubah path (relatif maupun absolut) menjadi absolut, sambil mencegah
    directory traversal keluar dari workspace.
    """
    workspace_abs = os.path.abspath(os.path.expanduser(workspace_path))
    raw = os.path.expanduser(relative_path or ".")
    if os.path.isabs(raw):
        target_abs = os.path.abspath(raw)
    else:
        target_abs = os.path.abspath(os.path.join(workspace_abs, raw))

    if target_abs != workspace_abs and not target_abs.startswith(workspace_abs + os.sep):
        raise ValueError(
            f"Akses di luar workspace tidak diperbolehkan. "
            f"Workspace: {workspace_abs}, diminta: {target_abs}"
        )
    return target_abs


# Nama lama dipertahankan agar modul lain yang mengimpornya tidak rusak.
validate_path = resolve_path


def resolve_write_path(workspace_path: str, relative_path: str) -> str:
    """
    resolve_path untuk tool yang MENULIS: path aslinya (setelah semua symlink diikuti)
    juga wajib di dalam workspace.

    resolve_path hanya memeriksa teks path. `ln -s ~/.hermes x` lalu write_file('x/.env')
    lolos pemeriksaan teks tetapi menulis ke ~/.hermes/.env. Membaca lewat symlink tetap
    boleh (read_file memakai resolve_path); menulis tidak.
    """
    target = resolve_path(workspace_path, relative_path)
    ws_real = os.path.realpath(os.path.expanduser(workspace_path))
    real = os.path.realpath(target)
    if real != ws_real and not real.startswith(ws_real + os.sep):
        raise ValueError(
            f"'{relative_path}' adalah/melewati symlink yang menunjuk ke {real}, di luar "
            f"workspace — menulis ke sana tidak diperbolehkan. Edit file aslinya dari proyeknya sendiri."
        )
    # Hard link: isinya dipakai bersama dengan path lain yang bisa saja di luar workspace
    # (mis. `ln ~/.bashrc x`). Tidak bisa diketahui di mana pasangannya, jadi tolak.
    try:
        st = os.stat(real)
    except FileNotFoundError:
        return target
    if os.path.isfile(real) and st.st_nlink > 1:
        raise ValueError(
            f"'{relative_path}' adalah hard link ({st.st_nlink} nama untuk isi yang sama) — "
            f"mengubahnya ikut mengubah salinan lain yang mungkin di luar workspace. "
            f"Buat salinan biasa dulu bila memang perlu diedit."
        )
    return target


def _rel(workspace_path: str, abs_path: str) -> str:
    try:
        return os.path.relpath(abs_path, os.path.abspath(os.path.expanduser(workspace_path)))
    except ValueError:
        return abs_path


def make_diff(old: str, new: str, path: str) -> str:
    """Unified diff ringkas untuk ditampilkan ke user dan ke model."""
    diff = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        n=3,
    )
    return "".join(diff)


# --------------------------------------------------- pencocokan teks untuk edit
#
# Model lokal (gemma, qwen kecil) hampir selalu gagal menyalin teks PERSIS: nomor
# baris dari output read_file terbawa, indentasi bergeser, trailing space hilang.
# Kegagalan itu memicu perulangan edit_file yang sama terus-menerus. Karena itu
# pencocokan dibuat bertingkat: coba persis dulu, lalu toleransi yang makin
# longgar, dan setiap tingkat tetap wajib menghasilkan kecocokan yang unik.

# Prefiks nomor baris: '   12→isi' (format read_file), '12 | isi', '12<tab>isi'.
_LINE_NO_PREFIX = re.compile(r"^[ \t]{0,8}\d{1,6}(?:[ \t]*(?:→|\||:)[ \t]?|\t)")

_TOLERANCES = (
    ("spasi di akhir baris", lambda line: line.rstrip(), False),
    ("indentasi", lambda line: line.strip(), True),
    # Rung terakhir: abaikan seluruh whitespace. Cukup longgar untuk menangkap
    # 'a=1' vs 'a = 1', dan tetap aman karena blok hasilnya wajib unik.
    ("seluruh spasi", lambda line: re.sub(r"\s+", "", line), True),
)

# Ambang penerimaan blok "hampir identik" di tingkat 3. Seluruh toleransi di atas
# hanya soal whitespace, jadi selisih SATU karakter di luar whitespace membuat edit
# gagal total — emoji yang hilang saat argumen di-escape JSON, kutip lurus yang
# berubah melengkung, satu huruf beda besar-kecil. Pada blok 40 baris, selisih
# sekecil itu tetap terbaca "kemiripan 100%" di laporan kegagalan, dan model lalu
# mengirim argumen yang sama lagi sampai loop guard menghentikan giliran.
FUZZY_MIN_RATIO = 0.95
# Kandidat kedua yang TIDAK bertumpang-tindih harus lebih buruk sebanyak ini.
# Tanpa syarat ini, dua blok yang mirip (mis. dua handler yang nyaris kembar)
# membuat pilihan jadi undian.
FUZZY_MARGIN = 0.03
# Needle pendek tidak boleh difuzzy: pada teks 20 karakter, beda satu karakter
# sudah 0.95 — 'size = 10' akan cocok dengan 'size = 20'.
FUZZY_MIN_CHARS = 40
# Di atas ukuran file ini, hanya blok dengan panjang persis sama yang dipindai
# supaya pemindaian tetap murah — tingkat 3 memang jalur kegagalan, tapi tidak
# boleh membuat agent tampak menggantung.
FUZZY_FULL_SCAN_MAX_LINES = 3000

# Verifikasi rentang baris eksplisit: 'old_string' opsional di jalur itu, tetapi
# kalau dikirim dan kemiripannya di bawah ini, rentangnya hampir pasti salah hitung
# dan menuliskannya akan menimpa kode yang bukan sasaran.
LINE_RANGE_MIN_RATIO = 0.5

# Laporan old_string yang tidak cocok sama sekali: file sekecil ini dikirim utuh,
# yang lebih besar hanya jendela di sekitar identifier dari old_string.
SMALL_FILE_LINES = 150
ANCHOR_CONTEXT = 15


def strip_line_numbers(text: str) -> str | None:
    """
    Membuang prefiks nomor baris bila SEMUA baris berisi memilikinya.

    Dibatasi 'semua baris' supaya kode asli yang kebetulan diawali angka
    (mis. baris YAML '80: value') tidak ikut terpotong.
    """
    if not text:
        return None
    lines = text.split("\n")
    filled = [ln for ln in lines if ln.strip()]
    if not filled or not all(_LINE_NO_PREFIX.match(ln) for ln in filled):
        return None
    out = []
    for ln in lines:
        m = _LINE_NO_PREFIX.match(ln)
        out.append(ln[m.end():] if m else ln)
    return "\n".join(out)


def _trim_blank_edges(lines: list[str]) -> tuple[list[str], int, int]:
    """Membuang baris kosong di awal & akhir; mengembalikan jumlah yang dibuang."""
    lead = 0
    while lines and not lines[0].strip():
        lines = lines[1:]
        lead += 1
    trail = 0
    while lines and not lines[-1].strip():
        lines = lines[:-1]
        trail += 1
    return lines, lead, trail


def _find_line_spans(content_lines: list[str], needle_lines: list[str], norm) -> list[int]:
    """Indeks awal semua blok baris di content yang cocok dengan needle setelah dinormalisasi."""
    n = len(needle_lines)
    if n == 0 or n > len(content_lines):
        return []
    needle_norm = [norm(ln) for ln in needle_lines]
    content_norm = [norm(ln) for ln in content_lines]
    first = needle_norm[0]
    return [
        i for i in range(len(content_norm) - n + 1)
        if content_norm[i] == first and content_norm[i:i + n] == needle_norm
    ]


def _shift_indent(lines: list[str], shift: int) -> list[str]:
    """Menggeser indentasi blok pengganti agar sejajar dengan indentasi asli di file."""
    if shift == 0:
        return list(lines)
    out = []
    for ln in lines:
        if not ln.strip():
            out.append(ln)
        elif shift > 0:
            out.append(" " * shift + ln)
        else:
            removable = len(ln) - len(ln.lstrip(" "))
            out.append(ln[min(-shift, removable):])
    return out


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _norm_block(lines: list[str]) -> str:
    """Blok baris sebagai satu teks tanpa indentasi, untuk perbandingan kemiripan."""
    return "\n".join(ln.strip() for ln in lines)


def _entity_hint(new_string: str) -> str:
    """
    Petunjuk tambahan bila edit tanpa efek kemungkinan besar gara-gara entity HTML.

    Terukur di NVIDIA NIM (nemotron-3-ultra): model diminta mengganti `"` dengan
    `&quot;`, tetapi argumen tool yang tiba sudah berisi `"` lagi — old_string dan
    new_string identik. Model tidak melihat hal itu, jadi ia mengirim argumen yang
    sama sampai loop guard menghentikan giliran. Pesan ini memberi jalan keluar yang
    tidak bergantung pada entity.
    """
    if not any(ch in new_string for ch in "\"'<>&"):
        return ""
    return (
        "\nKemungkinan penyebab: entity HTML (&quot; &amp; &lt; &#39; ...) di argumen "
        "Anda di-decode oleh provider sebelum sampai ke tool, sehingga teksnya kembali "
        "ke karakter aslinya. Jangan kirim ulang argumen yang sama. Ubah teksnya agar "
        "tidak butuh karakter itu (mis. hapus tanda kutipnya), atau di JSX pakai "
        "ekspresi seperti {'\"'} sebagai pengganti &quot;."
    )


def _as_line_no(*values) -> int | None:
    """
    Nomor baris pertama yang bisa dibaca dari argumen model.

    String angka ikut diterima: sebagian model mengirim "12" alih-alih 12 meski
    skemanya integer, dan menolak itu berarti menutup satu-satunya jalur edit yang
    tidak menuntut penyalinan teks persis.
    """
    for val in values:
        if val is None or isinstance(val, bool):
            continue
        try:
            return int(str(val).strip())
        except (TypeError, ValueError):
            continue
    return None


def _aligned_needle_repl(cand_old: str, cand_new: str) -> tuple[list[str], list[str]]:
    """
    Needle & teks pengganti dengan baris kosong di ujung dibuang secara sepadan.

    Baris kosong di ujung old_string tidak ikut dicocokkan, jadi jangan ikut ditulis
    balik dari new_string — kalau tidak, file kebanjiran baris kosong tiap kali edit.
    """
    needle_lines, lead, trail = _trim_blank_edges(cand_old.split("\n"))
    repl_lines = cand_new.split("\n")
    for _ in range(trail):
        if repl_lines and not repl_lines[-1].strip():
            repl_lines.pop()
    for _ in range(lead):
        if repl_lines and not repl_lines[0].strip():
            repl_lines.pop(0)
    return needle_lines, repl_lines


def _best_fuzzy_span(content_lines: list[str], needle_lines: list[str]):
    """
    Blok baris paling mirip dengan needle — hanya bila cukup mirip DAN cukup unik.

    Returns (start, panjang, ratio) atau None bila tidak ada yang layak.
    """
    n = len(needle_lines)
    target = _norm_block(needle_lines)
    if len(target) < FUZZY_MIN_CHARS or n > len(content_lines) + 1:
        return None

    matcher = difflib.SequenceMatcher(autojunk=False)
    matcher.set_seq2(target)

    # Panjang blok boleh bergeser satu baris: model kerap melewatkan atau menambahkan
    # satu baris kosong saat menyalin, dan itu saja sudah menggagalkan tingkat 2 yang
    # menuntut jumlah baris persis sama.
    widths = [n]
    if len(content_lines) <= FUZZY_FULL_SCAN_MAX_LINES:
        widths += [n - 1, n + 1]
    widths = [w for w in widths if 0 < w <= len(content_lines)]

    scored: list[tuple[float, int, int]] = []
    for w in widths:
        for i in range(len(content_lines) - w + 1):
            matcher.set_seq1(_norm_block(content_lines[i:i + w]))
            if (matcher.real_quick_ratio() < FUZZY_MIN_RATIO
                    or matcher.quick_ratio() < FUZZY_MIN_RATIO):
                continue
            ratio = matcher.ratio()
            if ratio >= FUZZY_MIN_RATIO:
                scored.append((ratio, i, w))
    if not scored:
        return None

    # Kemiripan tertinggi menang; saat seri, blok paling awal dan paling pendek — supaya
    # pilihannya tidak bergantung pada urutan pemindaian.
    scored.sort(key=lambda s: (-s[0], s[1], s[2]))
    ratio, start, width = scored[0]
    for other_ratio, other_start, other_width in scored[1:]:
        overlaps = other_start < start + width and start < other_start + other_width
        if not overlaps and other_ratio > ratio - FUZZY_MARGIN:
            return None
    return start, width, ratio


def reject_nul(text: str, field: str) -> str | None:
    """
    Menolak byte NUL pada konten yang akan ditulis.

    Model kadang mengirim karakter NUL asli (mis. saat memaksudkan escape '\\x00'
    di dalam string literal). Kalau ditulis apa adanya, file Python jadi tidak bisa
    dikompilasi sama sekali dan penyebabnya sangat sulit dilacak.
    """
    if "\x00" in text:
        return (
            f"Error: '{field}' memuat byte NUL asli sehingga file akan rusak dan tidak bisa "
            f"dikompilasi. Kalau yang Anda maksud adalah escape di dalam string kode, kirim "
            f"empat karakter biasa: backslash, x, 0, 0."
        )
    return None


def syntax_warning(abs_path: str, content: str, old_content: str | None = None) -> str:
    """
    Peringatan bila file hasil tulis/edit rusak atau memburuk.

    Dipanggil tepat setelah menulis supaya kerusakan terdeteksi di langkah yang sama.
    Tanpa ini, agent baru tahu beberapa langkah kemudian lewat traceback yang jauh lebih
    sulit dilacak — dan sering kali sudah menumpuk edit lain di atas file yang rusak.

    Bila `old_content` diberikan, temuan pola yang SUDAH ada sebelum edit tidak dilaporkan;
    hanya yang baru muncul, karena itulah yang benar-benar disebabkan oleh edit ini.
    """
    try:
        from tools.syntax_check import check_file, python_pattern_findings, external_linter
        problem = check_file(abs_path, content)
        linter_res = external_linter(abs_path) if not problem else None
        if linter_res:
            linter_name, linter_out = linter_res
            problem = f"[{linter_name}] {linter_out}"
    except Exception:
        return ""

    if problem:
        return (
            f"\n\n⚠️ PERINGATAN: setelah perubahan ini, file TIDAK BISA di-parse:\n{problem}\n\n"
            f"File sudah ditulis apa adanya. Perbaiki sekarang sebelum melakukan hal lain — "
            f"jangan menjalankan test atau mengedit file lain dulu. Kalau perubahan terakhir ini "
            f"penyebabnya, kembalikan ke bentuk semula lalu terapkan ulang dengan indentasi & "
            f"tanda kurung yang benar."
        )

    ext = os.path.splitext(abs_path)[1].lower()
    try:
        from tools.js_scope_check import JS_SCOPE_EXT, js_pattern_findings
    except Exception:
        JS_SCOPE_EXT, js_pattern_findings = set(), None
    if ext in (".py", ".pyi"):
        if old_content is None:
            return ""
        finder = python_pattern_findings
    elif ext in JS_SCOPE_EXT and js_pattern_findings is not None:
        # Pemeriksa JS hanya melaporkan nama tak terdefinisi (pasti bug), jadi file BARU
        # ikut diperiksa — eval s16: ProductCard.vue ditulis baru dengan `emit` tak terdefinisi.
        old_content = old_content or ""

        def finder(text):
            return js_pattern_findings(abs_path, text)
    else:
        return ""

    try:
        # Bandingkan tanpa nomor baris: nomor bergeser setiap edit, sedangkan yang ingin
        # diketahui adalah "apakah ada masalah BARU", bukan masalah yang cuma bergeser.
        def by_message(findings):
            counts: dict[str, int] = {}
            for f in findings:
                key = f.split(": ", 1)[1] if ": " in f else f
                counts[key] = counts.get(key, 0) + 1
            return counts

        before = by_message(finder(old_content))
        after_findings = finder(content)
        after = by_message(after_findings)
        new_keys = {k for k, n in after.items() if n > before.get(k, 0)}
        fresh = [f for f in after_findings if (f.split(": ", 1)[1] if ": " in f else f) in new_keys]
    except Exception:
        return ""

    if not fresh:
        return ""

    # Temuan pasti-bug dipisahkan dari catatan gaya, dan dinyatakan sebagai kerusakan
    # yang harus diperbaiki SEKARANG. Menyampaikan keduanya dengan kalimat yang sama
    # ("periksa apakah itu memang maksud Anda") membuat kerusakan nyata terbaca seperti
    # preferensi, dan itu persis yang membuat agent melanjutkan ke langkah berikutnya
    # di atas file yang sudah rusak.
    from tools.syntax_check import CERTAIN_MARK

    certain = [f for f in fresh if CERTAIN_MARK in f]
    notes = [f for f in fresh if CERTAIN_MARK not in f]
    parts = []
    if certain:
        parts.append(
            "\n\n⛔ EDIT INI MEMBUAT BUG BARU (sintaksnya sah, jadi tidak akan tertangkap "
            "pemeriksaan sintaks):"
        )
        parts.extend(f"  - {f}" for f in certain[:6])
        parts.append(
            "Perbaiki ini lebih dulu, sebelum mengedit file lain atau menjalankan apa pun. "
            "Kalau perubahan terakhir yang menyebabkannya, kembalikan bagian itu dan terapkan "
            "ulang dengan benar."
        )
    if notes:
        parts.append(
            "\n\n⚠️ Sintaks file ini valid, tetapi edit ini memunculkan pola yang biasanya bug:"
        )
        parts.extend(f"  - {f}" for f in notes[:6])
        parts.append("Periksa apakah itu memang yang Anda maksud; kalau tidak, perbaiki sekarang.")
    return "\n".join(parts)


def _numbered(content_lines: list[str], start: int, end: int) -> str:
    """Render baris [start, end) dengan nomor baris seperti output read_file."""
    out = []
    for i in range(max(0, start), min(len(content_lines), end)):
        line = content_lines[i]
        if len(line) > 300:
            line = line[:300] + "…"
        out.append(f"{i + 1:6d}→{line}")
    return "\n".join(out)


class ListDirectoryTool(BaseTool):
    @property
    def name(self) -> str:
        return "list_directory"

    @property
    def description(self) -> str:
        return (
            "Mendaftar isi sebuah direktori (file dan folder). Gunakan untuk orientasi awal "
            "struktur proyek. Untuk mencari file berdasarkan pola nama, pakai 'glob'. "
            "Untuk mencari isi file, pakai 'grep'."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string",
                    "description": "Path direktori relatif terhadap workspace. Gunakan '.' untuk root.",
                },
                "recursive": {
                    "type": "boolean",
                    "description": "Jika true, tampilkan struktur pohon sampai 3 level. Default false.",
                },
            },
            "required": ["relative_path"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"list {kwargs.get('relative_path', '.')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("dir_path") or kwargs.get("directory") or "."
        )
        recursive = bool(kwargs.get("recursive", False))
        try:
            target_dir = resolve_path(workspace_path, relative_path)
            if not os.path.exists(target_dir):
                return f"Error: Direktori '{relative_path}' tidak ditemukan."
            if not os.path.isdir(target_dir):
                return f"Error: '{relative_path}' adalah file, bukan direktori. Gunakan read_file."

            lines: list[str] = []

            if recursive:
                base_depth = target_dir.rstrip(os.sep).count(os.sep)
                for root, dirs, files in os.walk(target_dir):
                    dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith('.'))
                    depth = root.rstrip(os.sep).count(os.sep) - base_depth
                    if depth >= 3:
                        dirs[:] = []
                        continue
                    indent = "  " * depth
                    label = os.path.basename(root) or root
                    lines.append(f"{indent}{label}/")
                    for f in sorted(files)[:50]:
                        lines.append(f"{indent}  {f}")
                    if len(files) > 50:
                        lines.append(f"{indent}  ... (+{len(files) - 50} file lain)")
            else:
                entries = sorted(os.listdir(target_dir))
                for item in entries:
                    item_path = os.path.join(target_dir, item)
                    if os.path.isdir(item_path):
                        lines.append(f"[DIR]  {item}/")
                    else:
                        try:
                            size = os.path.getsize(item_path)
                            lines.append(f"[FILE] {item} ({size:,} B)")
                        except OSError:
                            lines.append(f"[FILE] {item}")

            return truncate_output("\n".join(lines)) if lines else "(Direktori kosong)"
        except ValueError as ve:
            return f"Error: {ve}"
        except Exception as e:
            return f"Error: Gagal mendaftar direktori: {e}"


class ReadFileTool(BaseTool):
    @property
    def name(self) -> str:
        return "read_file"

    @property
    def description(self) -> str:
        return (
            "Membaca isi file teks. Output diberi nomor baris (format 'nomor→isi') agar mudah dirujuk. "
            "File besar dipotong otomatis: gunakan 'offset' dan 'limit' untuk membaca bagian tertentu. "
            "WAJIB memanggil tool ini sebelum edit_file pada file yang sama."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string",
                    "description": "Path file relatif terhadap workspace.",
                },
                "offset": {
                    "type": "integer",
                    "description": "Baris awal (1-indexed) untuk mulai membaca. Opsional.",
                },
                "limit": {
                    "type": "integer",
                    "description": f"Jumlah baris yang dibaca. Default {DEFAULT_READ_LIMIT}.",
                },
            },
            "required": ["relative_path"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"read {kwargs.get('relative_path', '?')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("file_path") or kwargs.get("file")
        )
        if not relative_path:
            return "Error: parameter 'relative_path' wajib diisi."

        try:
            offset = int(kwargs.get("offset") or 1)
        except (TypeError, ValueError):
            offset = 1
        try:
            limit = int(kwargs.get("limit") or DEFAULT_READ_LIMIT)
        except (TypeError, ValueError):
            limit = DEFAULT_READ_LIMIT
        offset = max(1, offset)
        limit = max(1, limit)

        try:
            target_file = resolve_path(workspace_path, relative_path)
            if is_secret_path(target_file):
                return secret_refusal(relative_path)

            if not os.path.exists(target_file):
                parent = os.path.dirname(target_file)
                hint = ""
                if os.path.isdir(parent):
                    try:
                        siblings = [f for f in sorted(os.listdir(parent))][:15]
                        if siblings:
                            hint = f" Isi direktori '{_rel(workspace_path, parent)}': {', '.join(siblings)}"
                    except OSError:
                        pass
                return f"Error: File '{relative_path}' tidak ditemukan.{hint}"

            if os.path.isdir(target_file):
                return f"Error: '{relative_path}' adalah direktori. Gunakan list_directory."

            ext = os.path.splitext(target_file)[1].lower()
            if ext in BINARY_EXT:
                size = os.path.getsize(target_file)
                return f"Error: '{relative_path}' adalah file biner ({ext}, {size:,} B) dan tidak bisa dibaca sebagai teks."

            file_size = os.path.getsize(target_file)
            if file_size > 20 * 1024 * 1024:
                return f"Error: File terlalu besar ({file_size / 1024 / 1024:.1f} MB). Maksimal 20 MB."

            with open(target_file, "r", encoding="utf-8", errors="replace") as f:
                all_lines = f.read().splitlines()

            tracker.mark_read(target_file)

            total = len(all_lines)
            if total == 0:
                return "(File kosong)"
            if offset > total:
                return f"Error: offset {offset} melewati akhir file (total {total} baris)."

            selected = all_lines[offset - 1: offset - 1 + limit]
            rendered = []
            for i, line in enumerate(selected, start=offset):
                if len(line) > MAX_LINE_CHARS:
                    line = line[:MAX_LINE_CHARS] + f"... [baris dipotong, total {len(line)} karakter]"
                rendered.append(f"{i:6d}→{line}")

            body = "\n".join(rendered)
            end_line = offset - 1 + len(selected)
            footer = ""
            if end_line < total:
                footer = (
                    f"\n\n[Menampilkan baris {offset}-{end_line} dari {total} baris. "
                    f"Lanjutkan dengan offset={end_line + 1}.]"
                )
            elif offset > 1:
                footer = f"\n\n[Menampilkan baris {offset}-{end_line} dari {total} baris.]"

            return truncate_output(body) + footer
        except ValueError as ve:
            return f"Error: {ve}"
        except Exception as e:
            return f"Error: Gagal membaca file: {e}"


class WriteFileTool(BaseTool):
    @property
    def name(self) -> str:
        return "write_file"

    @property
    def description(self) -> str:
        return (
            "Membuat file BARU atau menimpa file secara utuh. "
            "Untuk mengubah sebagian isi file yang sudah ada, WAJIB pakai 'edit_file' — jangan tulis ulang seluruh file. "
            "Jika menimpa file yang sudah ada, file itu harus dibaca lebih dulu dengan read_file."
        )

    @property
    def mutates(self) -> bool:
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {"type": "string", "description": "Path file relatif terhadap workspace."},
                "content": {"type": "string", "description": "Konten lengkap file."},
            },
            "required": ["relative_path", "content"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"write {kwargs.get('relative_path', '?')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("file_path") or kwargs.get("file")
        )
        content = kwargs.get("content")
        if content is None:
            content = kwargs.get("code")
        if content is None:
            content = kwargs.get("text")
        if not relative_path or content is None:
            return "Error: parameter 'relative_path' dan 'content' wajib diisi."

        content = str(content)
        bad = reject_nul(content, "content")
        if bad:
            return bad
        try:
            target_file = resolve_write_path(workspace_path, relative_path)
            exists = os.path.exists(target_file)
            # Membuat file kredensial BARU boleh (setup proyek: .env berisi DATABASE_URL
            # lokal). Menimpa yang sudah ada tidak: isinya token milik user.
            if exists and is_secret_path(target_file):
                return secret_refusal(relative_path, "menimpa")

            if exists and os.path.isdir(target_file):
                return f"Error: '{relative_path}' adalah direktori."

            old = ""
            if exists:
                if not tracker.has_read(target_file):
                    return (
                        f"Error: File '{relative_path}' sudah ada tetapi belum pernah dibaca. "
                        f"Panggil read_file dulu agar isinya tidak tertimpa tanpa sengaja, "
                        f"lalu gunakan edit_file untuk perubahan parsial."
                    )
                with open(target_file, "r", encoding="utf-8", errors="replace") as f:
                    old = f.read()
                if old == content:
                    return f"Tidak ada perubahan: isi '{relative_path}' sudah sama persis."

            parent = os.path.dirname(target_file)
            if parent:
                os.makedirs(parent, exist_ok=True)

            with open(target_file, "w", encoding="utf-8") as f:
                f.write(content)
            tracker.mark_read(target_file)

            n_lines = content.count("\n") + 1
            warning = syntax_warning(target_file, content, old if exists else None)
            if not exists:
                return f"Sukses: file baru '{relative_path}' dibuat ({n_lines} baris)." + warning

            diff = make_diff(old, content, _rel(workspace_path, target_file))
            return truncate_output(
                f"Sukses: '{relative_path}' ditimpa ({n_lines} baris).\n\nDiff:\n{diff}",
                limit=8000,
            ) + warning
        except ValueError as ve:
            return f"Error: {ve}"
        except Exception as e:
            return f"Error: Gagal menulis file: {e}"


class EditFileTool(BaseTool):
    @property
    def name(self) -> str:
        return "edit_file"

    @property
    def description(self) -> str:
        return (
            "Mengedit file dengan penggantian string (exact string replacement). "
            "Ini adalah cara UTAMA untuk mengubah kode yang sudah ada — jauh lebih aman daripada write_file. "
            "Aturan: (1) file harus dibaca dulu dengan read_file; "
            "(2) 'old_string' harus cocok persis termasuk indentasi dan spasi, dan HARUS unik di file "
            "(sertakan beberapa baris konteks di sekitarnya bila perlu) kecuali replace_all=true; "
            "(3) jangan sertakan nomor baris dari output read_file. "
            "Nomor baris yang terbawa, selisih indentasi/spasi, dan selisih satu-dua karakter "
            "masih ditolerir otomatis. "
            "CARA PASTI kalau penyalinan teks terus gagal: isi 'start_line' dan 'end_line' "
            "(nomor baris dari output read_file, 1-indexed, inklusif) — baris pada rentang itu "
            "diganti dengan 'new_string' tanpa perlu mencocokkan teks sama sekali. "
            "Tool mengembalikan diff dari perubahan yang dilakukan."
        )

    @property
    def mutates(self) -> bool:
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {"type": "string", "description": "Path file relatif terhadap workspace."},
                "old_string": {"type": "string", "description": "Teks persis yang akan diganti (harus unik di file)."},
                "new_string": {"type": "string", "description": "Teks pengganti. Kosongkan untuk menghapus."},
                "replace_all": {
                    "type": "boolean",
                    "description": "Ganti SEMUA kemunculan old_string. Default false. Berguna untuk rename variabel.",
                },
                "start_line": {
                    "type": "integer",
                    "description": (
                        "Opsional. Baris awal (1-indexed, seperti nomor di output read_file) "
                        "yang akan diganti. Bila diisi, pencocokan teks dilewati dan "
                        "'old_string' tidak wajib."
                    ),
                },
                "end_line": {
                    "type": "integer",
                    "description": (
                        "Opsional, dipakai bersama start_line. Baris akhir yang diganti "
                        "(inklusif). Default sama dengan start_line."
                    ),
                },
            },
            "required": ["relative_path", "new_string"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"edit {kwargs.get('relative_path', '?')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("file_path") or kwargs.get("file")
        )
        old_string = kwargs.get("old_string")
        if old_string is None:
            old_string = kwargs.get("old_str") or kwargs.get("search")
        new_string = kwargs.get("new_string")
        if new_string is None:
            new_string = kwargs.get("new_str")
        if new_string is None:
            new_string = kwargs.get("replace")
        if new_string is None:
            new_string = ""
        replace_all = bool(kwargs.get("replace_all", False))
        start_line = _as_line_no(kwargs.get("start_line"), kwargs.get("from_line"))
        end_line = _as_line_no(kwargs.get("end_line"), kwargs.get("to_line"))
        by_range = start_line is not None or end_line is not None

        if not relative_path:
            return "Error: parameter 'relative_path' wajib diisi."
        if old_string is None and not by_range:
            return (
                "Error: parameter 'old_string' wajib diisi. Alternatifnya, sebutkan "
                "'start_line' dan 'end_line' untuk mengganti baris pada rentang itu "
                "tanpa perlu mencocokkan teks."
            )

        old_string = str(old_string or "")
        new_string = str(new_string)

        if old_string == new_string and not by_range:
            return ("Error: 'old_string' dan 'new_string' identik — tidak ada yang diubah. "
                    "Kalau isi file itu memang sudah seperti yang Anda inginkan, TIDAK perlu "
                    "edit apa pun: lanjut ke langkah berikutnya (build/test). Kalau ada yang "
                    "harus berubah, new_string wajib berisi teks BARU-nya."
                    + _entity_hint(new_string))
        bad = reject_nul(new_string, "new_string")
        if bad:
            return bad

        try:
            target_file = resolve_write_path(workspace_path, relative_path)
            if is_secret_path(target_file):
                return secret_refusal(relative_path, "mengubah")

            if not os.path.exists(target_file):
                return f"Error: File '{relative_path}' tidak ditemukan. Gunakan write_file untuk membuat file baru."
            if os.path.isdir(target_file):
                return f"Error: '{relative_path}' adalah direktori."

            if not tracker.has_read(target_file):
                return (
                    f"Error: File '{relative_path}' belum dibaca. "
                    f"Panggil read_file terlebih dahulu sebelum mengedit."
                )
            if tracker.is_stale(target_file):
                tracker.forget(target_file)
                return (
                    f"Error: File '{relative_path}' berubah di disk sejak terakhir dibaca. "
                    f"Baca ulang dengan read_file sebelum mengedit agar perubahan orang lain tidak tertimpa."
                )

            with open(target_file, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            if by_range:
                outcome = self._replace_lines(content, start_line, end_line,
                                              new_string, old_string)
            else:
                outcome = self._replace(content, old_string, new_string, replace_all)
            if isinstance(outcome, str):  # pesan error, sudah lengkap dengan petunjuk
                return outcome.replace("{path}", relative_path)

            new_content, count, note = outcome
            if new_content == content:
                return (
                    f"Error: penggantian tidak mengubah apa pun di '{relative_path}'. "
                    f"Periksa lagi apakah 'new_string' benar-benar berbeda dari isi file."
                    + _entity_hint(new_string)
                )

            with open(target_file, "w", encoding="utf-8") as f:
                f.write(new_content)
            tracker.mark_read(target_file)

            diff = make_diff(content, new_content, _rel(workspace_path, target_file))
            header = f"Sukses: '{relative_path}' diedit ({count} penggantian)."
            if note:
                header += f" [{note}]"
            return truncate_output(f"{header}\n\nDiff:\n{diff}", limit=8000) \
                + syntax_warning(target_file, new_content, content)
        except ValueError as ve:
            return f"Error: {ve}"
        except Exception as e:
            return f"Error: Gagal mengedit file: {e}"

    # -------------------------------------------------------------- pencocokan

    def _replace(self, content: str, old_string: str, new_string: str, replace_all: bool):
        """
        Mencari & mengganti old_string secara bertingkat.

        Returns:
            (new_content, jumlah_penggantian, catatan) bila berhasil,
            atau str berisi pesan error siap-kirim (memuat '{path}' sebagai placeholder).
        """
        # Kandidat: apa yang dikirim model, dan versinya tanpa nomor baris read_file.
        candidates = [(old_string, new_string, "")]
        clean_old = strip_line_numbers(old_string)
        if clean_old is not None and clean_old != old_string:
            clean_new = strip_line_numbers(new_string)
            candidates.append((
                clean_old,
                clean_new if clean_new is not None else new_string,
                "nomor baris dari read_file dibuang otomatis",
            ))

        # --- Tingkat 1: cocok persis (substring) ---
        for cand_old, cand_new, note in candidates:
            if not cand_old:
                continue
            count = content.count(cand_old)
            if count == 1 or (count > 1 and replace_all):
                n = count if replace_all else 1
                new_content = content.replace(cand_old, cand_new, -1 if replace_all else 1)
                return new_content, n, note
            if count > 1 and not replace_all:
                lines = self._occurrence_lines(content, cand_old)
                return (
                    f"Error: 'old_string' ditemukan {count} kali di '{{path}}' "
                    f"(baris {lines}). Tambahkan baris konteks di sekitarnya agar unik, "
                    f"atau set replace_all=true jika memang semuanya harus diganti."
                )

        # --- Tingkat 2: cocok per-baris dengan toleransi whitespace ---
        content_lines = content.split("\n")
        for cand_old, cand_new, note in candidates:
            needle_lines, repl_lines = _aligned_needle_repl(cand_old, cand_new)
            if not needle_lines:
                continue

            for label, norm, reindent in _TOLERANCES:
                spans = _find_line_spans(content_lines, needle_lines, norm)
                if not spans or (len(spans) > 1 and not replace_all):
                    continue

                applied = list(content_lines)
                for start in reversed(spans):
                    block = repl_lines
                    if reindent:
                        shift = _indent_of(applied[start]) - _indent_of(needle_lines[0])
                        block = _shift_indent(repl_lines, shift)
                    applied = applied[:start] + block + applied[start + len(needle_lines):]

                extra = f"{note}; " if note else ""
                return (
                    "\n".join(applied),
                    len(spans),
                    f"{extra}dicocokkan dengan toleransi {label} — bukan cocok persis, "
                    f"periksa diff di bawah",
                )

        # --- Tingkat 3: blok yang hampir identik, asal unik ---
        #
        # Sengaja TIDAK berlaku untuk replace_all: mengganti banyak tempat sekaligus
        # atas dasar kemiripan berarti menerima tebakan berkali-kali dalam satu edit.
        if not replace_all:
            for cand_old, cand_new, note in candidates:
                needle_lines, repl_lines = _aligned_needle_repl(cand_old, cand_new)
                if not needle_lines:
                    continue
                found = _best_fuzzy_span(content_lines, needle_lines)
                if not found:
                    continue
                start, width, ratio = found
                shift = _indent_of(content_lines[start]) - _indent_of(needle_lines[0])
                block = _shift_indent(repl_lines, shift)
                applied = content_lines[:start] + block + content_lines[start + width:]
                extra = f"{note}; " if note else ""
                return (
                    "\n".join(applied),
                    1,
                    f"{extra}old_string TIDAK cocok persis — yang diganti adalah baris "
                    f"{start + 1}-{start + width} yang kemiripannya {ratio * 100:.1f}%. "
                    f"WAJIB periksa diff di bawah: bagian yang berbeda antara old_string "
                    f"Anda dan isi file asli ikut tertimpa new_string",
                )

        # --- Gagal total: beri model isi file yang SEBENARNYA untuk disalin ---
        return self._mismatch_report(content, candidates[-1][0])

    @staticmethod
    def _replace_lines(content: str, start_line: int | None, end_line: int | None,
                       new_string: str, old_string: str):
        """
        Mengganti rentang baris apa adanya — jalur yang tidak bisa gagal karena salin-menyalin.

        Ini pelepas kunci untuk model yang tidak mampu menyalin teks persis: nomor baris
        sudah ada di output read_file, jadi tidak ada yang perlu direproduksi. Harganya,
        rentang yang salah hitung menimpa kode yang bukan sasaran — karena itu 'old_string'
        (bila dikirim) tetap dipakai sebagai pagar pengaman, dan diff selalu dikembalikan.

        Returns (new_content, jumlah, catatan) atau str berisi pesan error siap-kirim.
        """
        lines = content.split("\n")
        total = len(lines)

        if start_line is None:
            return (
                "Error: 'end_line' dikirim tanpa 'start_line'. Sebutkan keduanya "
                "(1-indexed, inklusif) atau pakai 'old_string' saja."
            )
        if end_line is None:
            end_line = start_line
        if start_line < 1:
            return f"Error: start_line harus >= 1, bukan {start_line}."
        if start_line > total:
            return (
                f"Error: start_line {start_line} melewati akhir '{{path}}' yang hanya "
                f"{total} baris. Baca ulang file dengan read_file untuk nomor baris yang benar."
            )
        if end_line < start_line:
            return f"Error: end_line ({end_line}) lebih kecil dari start_line ({start_line})."
        # Model sering menyebut satu baris melebihi akhir file saat memaksudkan "sampai
        # habis". Dipangkas saja — menolaknya hanya memicu percobaan ulang.
        end_line = min(end_line, total)

        block = lines[start_line - 1:end_line]

        if old_string.strip():
            needle_source = strip_line_numbers(old_string) or old_string
            needle_lines, _, _ = _trim_blank_edges(needle_source.split("\n"))
            ratio = difflib.SequenceMatcher(
                None, _norm_block(needle_lines), _norm_block(block)
            ).ratio()
            if ratio < LINE_RANGE_MIN_RATIO:
                return truncate_output(
                    f"Error: baris {start_line}-{end_line} di '{{path}}' tidak cocok dengan "
                    f"'old_string' yang Anda kirim (kemiripan hanya {ratio * 100:.0f}%), jadi "
                    f"rentangnya kemungkinan salah dan tidak diterapkan agar kode lain tidak "
                    f"tertimpa.\n\nISI BARIS {start_line}-{end_line} YANG SEBENARNYA:\n"
                    f"{_numbered(lines, start_line - 1, end_line)}\n\n"
                    f"Perbaiki nomor barisnya, atau hilangkan 'old_string' bila Anda memang "
                    f"yakin rentang itu yang harus diganti.",
                    limit=4000,
                )

        # new_string kosong berarti "hapus baris-baris itu". Tanpa cabang ini, split("\n")
        # menghasilkan [""] dan baris yang dihapus berganti jadi baris kosong.
        repl = new_string.split("\n") if new_string else []
        applied = lines[:start_line - 1] + repl + lines[end_line:]
        return (
            "\n".join(applied),
            1,
            f"mengganti baris {start_line}-{end_line} berdasarkan nomor baris, "
            f"tanpa pencocokan teks — periksa diff di bawah",
        )

    @staticmethod
    def _occurrence_lines(content: str, needle: str, limit: int = 6) -> str:
        starts = []
        idx = content.find(needle)
        while idx != -1 and len(starts) < limit:
            starts.append(content.count("\n", 0, idx) + 1)
            idx = content.find(needle, idx + 1)
        return ", ".join(str(s) for s in starts) or "?"

    @staticmethod
    def _no_match_report(head: str, content_lines: list[str], needle_lines: list[str]) -> str:
        """
        Laporan saat tidak ada blok yang mirip: tetap tunjukkan isi file TERKINI.

        Penyebab tersering adalah old_string yang disalin dari versi file sebelum edit
        sebelumnya. Menyuruh "baca ulang" saja memakan satu putaran model, dan bisa buntu
        bila read_file dengan argumen yang sama sudah dibatasi loop guard. Jadi isi file
        di sekitar identifier dari old_string langsung disertakan di sini.
        """
        total = len(content_lines)
        if total <= SMALL_FILE_LINES:
            start, end, where = 0, total, f"seluruh file ({total} baris)"
        else:
            start, end = EditFileTool._anchor_window(content_lines, needle_lines)
            where = (
                f"baris {start + 1}-{end}, di sekitar identifier dari old_string Anda"
                if end else ""
            )
        if not end:
            return (
                head + " Tidak ada bagian file yang mirip, dan identifier di old_string pun "
                "tidak ditemukan — kemungkinan Anda salah file, atau teks itu memang belum "
                "ada. Pakai grep untuk menemukan lokasi yang benar."
            )
        return truncate_output(
            f"{head} Tidak ada blok yang mirip — kemungkinan besar old_string disalin dari "
            f"versi file SEBELUM edit sebelumnya. ISI FILE TERKINI ({where}):\n"
            f"{_numbered(content_lines, start, end)}\n\n"
            f"Pakai isi di atas, JANGAN ingatan Anda tentang file ini: panggil edit_file "
            f"dengan start_line & end_line dari nomor baris di atas dan new_string berisi "
            f"penggantinya — tidak perlu read_file lagi.",
            limit=6000,
        )

    @staticmethod
    def _anchor_window(content_lines: list[str], needle_lines: list[str]) -> tuple[int, int]:
        """Rentang [start, end) di sekitar baris yang memuat identifier old_string terbanyak."""
        words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", "\n".join(needle_lines)))
        if not words:
            return 0, 0
        # Identifier yang muncul di hampir semua baris (self, return, String) tidak
        # menunjuk lokasi apa pun; yang langka di file justru penunjuknya.
        freq = {w: sum(1 for ln in content_lines if w in ln) for w in words}
        anchors = {w for w, n in freq.items() if 0 < n <= max(3, len(content_lines) // 20)}
        if not anchors:
            return 0, 0
        best, best_score = -1, 0
        for i, ln in enumerate(content_lines):
            score = sum(1 for w in anchors if w in ln)
            if score > best_score:
                best, best_score = i, score
        if best < 0:
            return 0, 0
        start = max(0, best - ANCHOR_CONTEXT)
        end = min(len(content_lines), best + max(len(needle_lines), 10) + ANCHOR_CONTEXT)
        return start, end

    @staticmethod
    def _mismatch_report(content: str, old_string: str) -> str:
        """
        Laporan kegagalan yang bisa langsung dipakai model untuk memperbaiki diri.

        Kunci anti-halusinasi: jangan cuma bilang "tidak cocok", tapi tunjukkan
        potongan isi file yang paling mirip supaya model menyalin dari fakta,
        bukan dari ingatannya.
        """
        head = (
            "Error: 'old_string' tidak ditemukan di '{path}'. Sudah dicoba juga tanpa nomor baris "
            "serta dengan toleransi indentasi dan spasi, tetap tidak cocok."
        )
        content_lines = content.split("\n")
        needle_lines, _, _ = _trim_blank_edges(old_string.split("\n"))
        if not needle_lines:
            return head + " 'old_string' kosong — kirim teks yang benar-benar ada di file."

        window = len(needle_lines)
        target = "\n".join(ln.strip() for ln in needle_lines)
        matcher = difflib.SequenceMatcher()
        matcher.set_seq2(target)

        best_ratio, best_start = 0.0, -1
        for i in range(max(1, len(content_lines) - window + 1)):
            chunk = "\n".join(ln.strip() for ln in content_lines[i:i + window])
            matcher.set_seq1(chunk)
            if matcher.real_quick_ratio() <= best_ratio or matcher.quick_ratio() <= best_ratio:
                continue
            ratio = matcher.ratio()
            if ratio > best_ratio:
                best_ratio, best_start = ratio, i

        if best_start < 0 or best_ratio < 0.35:
            return EditFileTool._no_match_report(head, content_lines, needle_lines)

        actual = _numbered(content_lines, best_start, best_start + window)
        sent = "\n".join(needle_lines[:window])
        diff = "".join(difflib.unified_diff(
            [ln + "\n" for ln in needle_lines],
            [ln + "\n" for ln in content_lines[best_start:best_start + window]],
            fromfile="old_string-yang-Anda-kirim", tofile="isi-file-sebenarnya", n=0,
        ))
        return truncate_output(
            f"{head}\n\n"
            f"Bagian file yang paling mirip ada di baris {best_start + 1}-{best_start + window} "
            f"(kemiripan {best_ratio * 100:.0f}%). ISI FILE YANG SEBENARNYA:\n"
            f"{actual}\n\n"
            f"Perbedaannya:\n{diff}\n"
            f"CARA TERCEPAT (tidak perlu menyalin apa pun): panggil edit_file lagi pada file "
            f"yang sama dengan start_line={best_start + 1}, end_line={best_start + window}, "
            f"dan new_string berisi teks pengganti untuk baris-baris itu. Periksa dulu di blok "
            f"di atas bahwa rentang itu memang yang Anda maksud.\n"
            f"ALTERNATIF: salin blok 'ISI FILE YANG SEBENARNYA' sebagai old_string, buang nomor "
            f"baris dan tanda '→', pertahankan indentasinya apa adanya. "
            f"Jangan mengirim ulang old_string yang sama seperti tadi:\n{sent[:600]}",
            limit=6000,
        )
