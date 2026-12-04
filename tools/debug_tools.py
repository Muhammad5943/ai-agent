"""
Tool debugging: `analyze_traceback` dan `code_check`.

`analyze_traceback` memotong jalan yang paling mahal saat debugging: biasanya agent
harus membaca tiap frame satu per satu (4-6 pemanggilan tool) baru paham di mana
errornya. Tool ini menerima teks traceback apa adanya, lalu langsung mengembalikan
fungsi pembungkus setiap frame kode proyek dengan baris pemicu ditandai, plus peta
hipotesis akar masalah untuk jenis error tersebut.

`code_check` menutup loop verifikasi: sintaks + linter proyek + pola bermasalah,
untuk file yang baru saja diubah.
"""

import os
import re
import subprocess

from tools.base import BaseTool, truncate_output
from tools.code_context import (
    enclosing_unit,
    iter_code_files,
    read_lines,
    render_lines,
)
from tools.file_tools import resolve_path
from tools.regression_check import changed_line_ranges, is_git_repo, regression_report, related_tests
from tools.js_scope_check import JS_SCOPE_EXT, js_pattern_findings
from tools.render_check import RENDER_EXT, render_report
from tools.rab_check import RAB_EXT, rab_findings
from tools.syntax_check import (
    CERTAIN_MARK,
    CHECKABLE_EXT,
    checker_available,
    certain_findings,
    check_file,
    external_linter,
    python_pattern_findings,
    PYTHON_EXT,
    RUST_EXT,
    DART_EXT,
    JAVA_EXT,
)

MAX_FRAMES = 40
MAX_EXPANDED_FRAMES = 3
MAX_CHECK_FILES = 25
# Build pertama crate ber-dependency berat (axum, sqlx, tokio) bisa makan beberapa menit.
CARGO_CHECK_TIMEOUT = 600


def _is_cargo_workspace(manifest_dir: str) -> bool:
    try:
        with open(os.path.join(manifest_dir, "Cargo.toml"), encoding="utf-8", errors="replace") as f:
            return any(ln.strip() == "[workspace]" for ln in f)
    except OSError:
        return False


def _cargo_root(abs_path: str, workspace: str) -> str | None:
    """
    Direktori tempat `cargo check` dijalankan, tanpa keluar dari workspace: root `[workspace]`
    bila crate file ini anggota workspace cargo, selain itu Cargo.toml terdekat.

    Revisi #8 (s28): mengubah tipe di crate `shared` hanya memeriksa `shared` bila cargo
    dijalankan dari Cargo.toml terdekat — backend dan cli yang patah tidak terlihat dan
    code_check melaporkan "bersih".
    """
    stop = os.path.abspath(workspace)
    cur = os.path.dirname(os.path.abspath(abs_path))
    nearest = None
    while True:
        if os.path.isfile(os.path.join(cur, "Cargo.toml")):
            if _is_cargo_workspace(cur):
                return cur
            nearest = nearest or cur
        if cur == stop or os.path.dirname(cur) == cur or not cur.startswith(stop):
            return nearest
        cur = os.path.dirname(cur)


_OFFLINE_MISS = re.compile(r"--offline|attempting to make an HTTP request|no matching package named")


def cargo_check_errors(crate_dir: str) -> tuple[list[str], str]:
    """
    `cargo check` sekali untuk satu crate: (daftar error berformat 'file:baris:kolom: error...', catatan).

    Sintaks yang benar belum berarti kode Rust bisa dikompilasi — tipe yang tidak cocok
    dan pelanggaran borrow checker adalah sebagian besar kesalahan Rust, dan hanya
    kompilernya yang bisa melihatnya. Tanpa ini code_check melaporkan file .rs "bersih"
    pada crate yang bahkan tidak bisa di-build.
    """
    import shutil as _shutil
    if not _shutil.which("cargo"):
        return [], "cargo tidak terpasang — error kompilasi Rust tidak diperiksa"
    # --keep-going: tanpa ini cargo berhenti di crate pertama yang gagal ("build failed,
    # waiting for other jobs") — di ~/skyhotel-booking satu E0308 di test `shared`
    # menyembunyikan backend & frontend. --workspace: semua anggota, bukan hanya root.
    cmd = ["cargo", "check", "--all-targets", "--keep-going", "--quiet", "--message-format", "short"]
    if _is_cargo_workspace(crate_dir):
        cmd.append("--workspace")
    # Offline dulu bila lockfile ada (cepat, jalan di sandbox tanpa jaringan); crate yang
    # belum ada di cache → ulang online sekali.
    offline = os.path.isfile(os.path.join(crate_dir, "Cargo.lock"))
    try:
        proc = subprocess.run(cmd + (["--offline"] if offline else []), cwd=crate_dir,
                              capture_output=True, text=True, timeout=CARGO_CHECK_TIMEOUT)
        if offline and proc.returncode != 0 and _OFFLINE_MISS.search(proc.stderr or ""):
            proc = subprocess.run(cmd, cwd=crate_dir, capture_output=True, text=True,
                                  timeout=CARGO_CHECK_TIMEOUT)
    except subprocess.TimeoutExpired:
        return [], f"cargo check melewati {CARGO_CHECK_TIMEOUT} detik — error kompilasi tidak diperiksa"
    except OSError as e:
        return [], f"cargo check tidak bisa dijalankan ({e})"
    if proc.returncode == 0:
        return [], ""
    lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ": error" in ln]
    if not lines:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
        lines = ["cargo check gagal: " + " | ".join(tail)]
    return lines, ""

# --- revisi #7: lapisan semantik Dart & Java (setara cargo check untuk Rust) ---

def _marker_root(abs_path: str, workspace: str, *markers: str) -> str | None:
    """Direktori terdekat di atas file yang memuat salah satu marker, tanpa keluar workspace."""
    stop = os.path.abspath(workspace)
    cur = os.path.dirname(os.path.abspath(abs_path))
    while True:
        if any(os.path.exists(os.path.join(cur, m)) for m in markers):
            return cur
        if cur == stop or os.path.dirname(cur) == cur or not cur.startswith(stop):
            return None
        cur = os.path.dirname(cur)


def dart_semantic_errors(abs_path: str, workspace: str) -> tuple[list[str], str]:
    """
    Error tipe/nama Dart lewat `dart analyze`, HANYA bila `pub get` sudah dijalankan
    (`.dart_tool/package_config.json` ada). Tanpa itu setiap `import 'package:…'` dituduh
    "Target of URI doesn't exist" — tuduhan palsu massal.
    """
    import shutil as _shutil
    from tools.syntax_check import dart_machine_rows
    root = _marker_root(abs_path, workspace, "pubspec.yaml")
    if not root or not _shutil.which("dart"):
        return [], ""
    if not os.path.isfile(os.path.join(root, ".dart_tool", "package_config.json")):
        return [], ("error tipe Dart tidak diperiksa: dependency belum di-resolve — jalankan "
                    "`flutter pub get` (atau `dart pub get`) di " + (os.path.relpath(root, workspace) or "."))
    try:
        proc = subprocess.run(["dart", "analyze", "--format=machine", abs_path], cwd=root,
                              capture_output=True, text=True, timeout=CARGO_CHECK_TIMEOUT)
    except (subprocess.TimeoutExpired, OSError) as e:
        return [], f"dart analyze tidak selesai ({e.__class__.__name__}) — error tipe tidak diperiksa"
    rows = [r for r in dart_machine_rows((proc.stdout or "") + (proc.stderr or ""))
            if r["severity"] == "ERROR" and r["type"] != "SYNTACTIC_ERROR"]
    return [f"baris {r['line']}:{r['col']}: {r['message']} [{r['code'].lower()}]" for r in rows], ""


_JAVA_ERR = re.compile(r"^(?:\[ERROR\]\s+)?(?P<path>\S+\.java):(?:\[(?P<l1>\d+),\d+\]|(?P<l2>\d+):)\s*(?:error:)?\s*(?P<msg>.+)$")
_JAVA_MISSING_DEP = re.compile(r"package \S+ does not exist|cannot access \S+|class file for \S+ not found")


def java_compile_errors(abs_path: str, workspace: str) -> tuple[list[str], str]:
    """
    Error kompilasi Java. Gradle/Maven wrapper bila ada (offline), selain itu javac atas semua
    .java di source root. Dependency yang tidak tersedia ("package X does not exist") membuat
    SELURUH hasil tidak bisa dipercaya: simbol dari paket itu juga akan "cannot find symbol".
    Hasil seperti itu jadi catatan, bukan temuan.
    """
    import shutil as _shutil
    import tempfile as _tempfile
    build = _marker_root(abs_path, workspace, "gradlew", "mvnw", "build.gradle", "build.gradle.kts", "pom.xml")
    out_dir = None
    if build and os.path.exists(os.path.join(build, "gradlew")):
        cmd, cwd = ["./gradlew", "compileJava", "--offline", "-q"], build
    elif build and os.path.exists(os.path.join(build, "mvnw")):
        cmd, cwd = ["./mvnw", "-o", "-q", "compile"], build
    elif build:
        return [], "error kompilasi Java tidak diperiksa: proyek Gradle/Maven tanpa wrapper (gradlew/mvnw)"
    else:
        if not _shutil.which("javac"):
            return [], ""
        root = _java_source_root(abs_path)
        sources = [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs if f.endswith(".java")]
        if not sources or len(sources) > 400:
            return [], ""
        out_dir = _tempfile.mkdtemp(prefix="ajbot-javac-")
        cmd = ["javac", "-proc:none", "-nowarn", "-encoding", "UTF-8", "-d", out_dir, *sources]
        cwd = root
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=CARGO_CHECK_TIMEOUT)
    except (subprocess.TimeoutExpired, OSError) as e:
        return [], f"kompilasi Java tidak selesai ({e.__class__.__name__}) — tidak diperiksa"
    finally:
        if out_dir:
            import shutil as _sh
            _sh.rmtree(out_dir, ignore_errors=True)
    if proc.returncode == 0:
        return [], ""
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if _JAVA_MISSING_DEP.search(text):
        return [], ("error kompilasi Java tidak bisa dipercaya: ada dependency yang tidak tersedia "
                    "(mis. 'package … does not exist') — jalankan build proyek sekali secara online")
    errors = []
    for ln in text.splitlines():
        m = _JAVA_ERR.match(ln.strip())
        if m and ("error" in ln or ln.startswith("[ERROR]")):
            path = os.path.relpath(m.group("path"), workspace) if os.path.isabs(m.group("path")) else m.group("path")
            errors.append(f"{path}:{m.group('l1') or m.group('l2')}: {m.group('msg').removeprefix('error:').strip()}")
    if not errors:
        return [], "build Java gagal tanpa error kompilasi yang bisa diurai — periksa manual"
    return errors, ""


def _java_source_root(abs_path: str) -> str:
    """Source root dari deklarasi `package a.b;` (src/a/b/X.java → src)."""
    try:
        head = open(abs_path, encoding="utf-8", errors="replace").read(4000)
    except OSError:
        return os.path.dirname(abs_path)
    m = re.search(r"^\s*package\s+([\w.]+)\s*;", head, re.M)
    d = os.path.dirname(os.path.abspath(abs_path))
    if m:
        for _ in m.group(1).split("."):
            d = os.path.dirname(d)
    return d


# --- pola frame per bahasa ---

_PY_FRAME = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>\S+))?')
# pytest / ipython style: 'path/to/file.py:123: in func' atau 'path/to/file.py:123: Error'
_PYTEST_FRAME = re.compile(r"^\s*(?P<path>[^\s:]+\.pyi?):(?P<line>\d+):(?:\s+in\s+(?P<func>\S+))?")
_JS_FRAME = re.compile(
    r"^\s*at\s+(?:(?P<func>[\w$.<>\[\] ]+?)\s+\()?(?P<path>[^\s()]+?):(?P<line>\d+):(?P<col>\d+)\)?"
)
_JAVA_FRAME = re.compile(
    r"^\s*at\s+(?P<func>[\w$.]+)\((?P<file>[\w$]+\.(?:java|kt)):(?P<line>\d+)\)"
)
# Revisi #7 — frame poliglot.
# Dart/Flutter: `#0      Cart.total.<anonymous closure> (package:kasir/models/cart.dart:20:41)`
_DART_FRAME = re.compile(
    r"^\s*#\d+\s+(?P<func>.+?)\s+\((?P<path>(?:package:|file://|dart:)[^\s()]+?):(?P<line>\d+)(?::\d+)?\)\s*$"
)
# Rust: lokasi panic, dan baris `at ./src/x.rs:10:5` di backtrace (fungsinya di baris sebelumnya).
_RUST_PANIC = re.compile(r"panicked at (?P<path>[^\s:]+\.rs):(?P<line>\d+):\d+")
_RUST_AT = re.compile(r"^\s+at\s+(?P<path>[^\s()]+\.rs):(?P<line>\d+)(?::\d+)?\s*$")
_RUST_FN = re.compile(r"^\s*\d+:\s+(?P<func>[\w:<>$ ]+?)(?:::h[0-9a-f]{16})?\s*$")
# PHP: `#0 /var/www/src/X.php(13): Kelas->metode()`, plus lokasi di pesan fatal error.
_PHP_FRAME = re.compile(r"^\s*#\d+\s+(?P<path>[^\s(]+\.php)\((?P<line>\d+)\):\s*(?P<func>.*?)\s*$")
_PHP_LOC = re.compile(r"(?:thrown|defined|called) in (?P<path>\S+\.php)(?: on line |:)(?P<line>\d+)")
_ERROR_LINE = re.compile(
    r"^\s*(?P<type>[A-Za-z_][\w.]*(?:Error|Exception|Exit|Warning|Fault|Failure))\b\s*:?\s*(?P<msg>.*)$"
)

# --- peta hipotesis akar masalah ---
#
# Isinya bukan definisi error (model sudah tahu), melainkan LANGKAH pemeriksaan
# konkret berikutnya — bagian yang paling sering dilewati agent.

HYPOTHESES: list[tuple[str, str]] = [
    # --- Java / Kotlin (revisi #7) ---
    (r"NullPointerException", (
        "Nilai null dipakai sebagai objek. Pesan JDK 14+ menyebut ekspresinya (\"because X is null\"). "
        "Jangan tambal dengan `if (x != null)` di baris crash — telusuri ke HULU siapa yang menghasilkan "
        "null itu: method yang `return null` di satu cabang (parse/find/lookup), `Map.get()` tanpa "
        "default, field yang tidak di-set di konstruktor, atau injeksi (@Autowired) yang gagal. Putuskan "
        "kontraknya di sumber: lewati, lempar exception, atau kembalikan Optional."
    )),
    (r"ConcurrentModificationException", (
        "Koleksi diubah saat di-iterasi (for-each lalu remove/add). Pakai `iterator.remove()`, "
        "`removeIf(...)`, atau kumpulkan perubahan dulu lalu terapkan setelah loop."
    )),
    (r"NumberFormatException", (
        "String yang di-parse bukan angka dalam format yang diharapkan — pemisah ribuan ('1.500'), "
        "spasi, string kosong, atau desimal ke parseInt. Perbaiki di batas masuk data (parser), "
        "dan putuskan apakah input salah ditolak dengan jelas atau dilewati."
    )),
    (r"ClassCastException", (
        "Objek bertipe lain dari yang di-cast — sering dari koleksi mentah, deserialisasi JSON "
        "(Integer vs Long, LinkedHashMap alih-alih DTO), atau generic yang tercampur. Lacak asal objeknya."
    )),
    (r"(?:ArrayIndex|StringIndex|Index)OutOfBoundsException", (
        "Indeks melewati batas: hasil `split()` lebih pendek dari dugaan, list kosong, atau off-by-one. "
        "Cetak ukuran nyata sebelum baris itu dan cek asumsi format datanya."
    )),
    (r"NoSuchElementException", (
        "`Optional.get()`/`iterator.next()`/`orElseThrow()` pada data kosong. Cari kenapa datanya "
        "kosong (query/filter), lalu tentukan perilaku eksplisit untuk kasus 'tidak ada'."
    )),
    (r"LazyInitializationException|could not initialize proxy", (
        "Hibernate: relasi lazy dibaca di luar sesi/transaksi. Ambil relasinya di query (JOIN FETCH / "
        "@EntityGraph) atau di dalam @Transactional, jangan ubah semua relasi jadi EAGER."
    )),
    # --- Dart / Flutter (revisi #7) ---
    (r"Null check operator used on a null value", (
        "Operator `!` dipakai pada nilai null. Jangan ganti `!` dengan `?? 0`/`?.` di tempat crash — "
        "itu menyembunyikan bug. Telusuri ke HULU siapa yang menghasilkan null: lookup yang tidak "
        "menemukan hasil, `map[key]`, hasil API, atau state yang belum diisi. Perbaiki di sumbernya."
    )),
    (r"LateInitializationError", (
        "Field `late` dibaca sebelum diisi — biasanya diisi di proses async (initState + await) atau "
        "di cabang yang tidak selalu jalan. Isi sebelum dipakai, atau jadikan nullable + tampilkan loading."
    )),
    (r"setState\(\) called after dispose|setState.*dispose", (
        "setState setelah widget dibuang: hasil `await` datang setelah halaman ditutup. Cek `if (!mounted) "
        "return;` setelah setiap await di State, atau batalkan subscription/timer di dispose()."
    )),
    (r"RenderFlex overflowed|overflowed by", (
        "Masalah layout, bukan logika: isi Row/Column melebihi ruang. Bungkus anak yang panjang dengan "
        "Expanded/Flexible, pakai `overflow: TextOverflow.ellipsis`, atau SingleChildScrollView."
    )),
    (r"is not a subtype of type", (
        "Tipe runtime tidak cocok dengan yang diharapkan — hampir selalu dari JSON (`int` vs `double`, "
        "`List<dynamic>` vs `List<String>`, null). Perbaiki di `fromJson`: konversi eksplisit "
        "(`(json['x'] as num).toDouble()`, `.cast<String>()`), bukan di tempat crash."
    )),
    (r"Bad state: No element", (
        "`first`/`firstWhere`/`single` pada koleksi kosong atau tanpa elemen yang cocok. Cari kenapa "
        "tidak ada yang cocok; pakai `firstWhereOrNull` hanya bila 'tidak ada' memang kasus sah."
    )),
    (r"RangeError", (
        "Indeks di luar rentang list — sering `itemCount` ListView tidak sama dengan panjang data, atau "
        "list berubah di antara build. Pastikan sumber `itemCount` dan data yang diakses sama."
    )),
    # --- Rust (revisi #7) ---
    (r"called `Option::unwrap\(\)` on a `None`|called `Result::unwrap\(\)` on an `Err`", (
        "`unwrap()` pada None/Err. Cari siapa yang menghasilkan None/Err dan kenapa; tangani dengan "
        "`?`/match di tempat yang memang tahu harus berbuat apa. `unwrap_or(default)` hanya benar bila "
        "default itu memang kontraknya — jangan dipakai untuk membungkam bug."
    )),
    (r"attempt to divide by zero|attempt to (?:add|subtract|multiply) with overflow", (
        "Aritmetika pada nilai yang tidak terduga. Cetak input fungsi itu dan lacak asalnya ke hulu "
        "sebelum menambah guard: guard di tempat crash menyembunyikan penyebabnya. Ingat bahwa "
        "`.ok()`/`unwrap_or` di hulu bisa mengubah error menjadi data yang diam-diam hilang."
    )),
    (r"index out of bounds", (
        "Indeks melewati panjang Vec/slice. Cek asumsi panjang (hasil split, data kosong) dan pakai "
        "`.get(i)` bila 'tidak ada' adalah kasus sah."
    )),
    (r"already (?:mutably )?borrowed|BorrowMutError|BorrowError", (
        "RefCell dipinjam dua kali bersamaan: borrow_mut() selagi borrow lain masih hidup (sering "
        "lewat callback/rekursi). Perpendek umur borrow (ambil nilai, lepas, baru panggil) atau ubah struktur."
    )),
    # --- PHP / Laravel (revisi #7) ---
    (r"Call to a member function \S+ on null", (
        "Method dipanggil pada null — biasanya hasil `find()`/`first()`/relasi Eloquent yang kosong, "
        "atau properti yang belum di-set. Telusuri siapa yang menghasilkan null dan putuskan: "
        "`findOrFail()`/404, nilai default yang sah, atau perbaiki data di hulu."
    )),
    (r"Undefined (?:array key|index|offset)", (
        "Kunci array tidak ada. Bandingkan nama kunci dengan sumber datanya (header file, input request, "
        "struktur JSON) — dump kuncinya dengan `var_dump(array_keys($row))`. Perbaiki di tempat data "
        "dibaca, bukan dengan `?? ''` di pemakai."
    )),
    (r"must be of type \S+, \S+ given", (
        "Tipe argumen salah — nilai yang salah (sering null dari kunci yang hilang, atau string dari "
        "request) datang dari HULU. Baca 'called in' di pesan: itu pemanggilnya; telusuri asal nilainya "
        "sebelum melonggarkan type hint jadi nullable."
    )),
    (r"Class \"?[\w\\\\]+\"? not found", (
        "Autoload: namespace/nama file tidak cocok PSR-4, `use` yang hilang, atau perlu "
        "`composer dump-autoload`. Cek namespace di file kelasnya vs path-nya."
    )),
    (r"SQLSTATE", (
        "Error database: cek pesan SQLSTATE (kolom/tabel tidak ada = migrasi belum jalan; duplicate entry "
        "= unique constraint; foreign key). Bandingkan skema nyata dengan query/model."
    )),
    (r"Allowed memory size of \d+ bytes exhausted", (
        "Kehabisan memori — biasanya memuat semua baris sekaligus (`->get()` pada tabel besar) atau "
        "rekursi. Pakai `chunk()`/`cursor()`/`lazy()`, bukan menaikkan memory_limit."
    )),
    (r"NoneType", (
        "Sebuah nilai None dipakai seperti objek/koleksi. Jangan tambal di tempat error — telusuri "
        "ke ATAS untuk menemukan siapa yang MENGHASILKAN None itu. Tersangka paling umum: fungsi "
        "yang punya cabang tanpa `return` (jatuh ke akhir fungsi = None), `dict.get()` tanpa default, "
        "regex `search()` yang tidak cocok, query yang tidak menemukan baris, atau atribut yang belum "
        "di-set. Pakai code_context pada fungsi penghasil nilai itu dan periksa SEMUA titik keluarnya; "
        "lalu putuskan kontraknya: selalu mengembalikan nilai, melempar exception, atau pemanggil yang "
        "wajib memeriksa None."
    )),
    (r"object is not subscriptable|not iterable|object has no len", (
        "Tipe nilainya bukan yang Anda kira (mis. angka/None/objek dipakai seperti list atau dict). "
        "Cetak `type(x)` tepat sebelum baris itu, lalu lacak dari mana nilainya datang."
    )),
    (r"AttributeError.*'NoneType'", (
        "Sebuah ekspresi bernilai None padahal diharapkan objek. Telusuri ke ATAS: siapa yang "
        "menghasilkan None itu — fungsi yang `return` tanpa nilai di satu cabang, `dict.get()` "
        "yang gagal, regex `search()` yang tidak cocok, atau atribut yang belum di-set di "
        "`__init__`. Perbaiki di sumbernya, bukan dengan menambah `if x:` di tempat error."
    )),
    (r"AttributeError.*has no attribute", (
        "Nama atribut/method salah, atau objeknya bertipe lain dari yang Anda kira. "
        "Pakai code_context pada kelas yang bersangkutan untuk melihat daftar anggota yang "
        "sebenarnya, dan cek apakah nama itu baru saja diubah (grep nama lamanya)."
    )),
    (r"\bKeyError\b", (
        "Kunci tidak ada di dict. Cek dari mana dict itu diisi: apakah struktur data berubah "
        "(mis. respons API/format JSON), apakah kuncinya salah tulis, atau memang opsional "
        "sehingga seharusnya `.get(key, default)`."
    )),
    (r"\bIndexError\b", (
        "Indeks melewati batas. Cek asumsi panjang list — hasil `split()` yang lebih pendek dari "
        "dugaan, loop `range` yang off-by-one, atau list kosong karena filter tidak cocok apa pun."
    )),
    (r"TypeError.*positional argument|TypeError.*unexpected keyword|TypeError.*missing \d+ required", (
        "Signature tidak cocok dengan cara pemanggilan. Pakai code_context pada fungsi yang "
        "dipanggil untuk melihat signature aslinya, lalu periksa SEMUA pemanggil (bagian 'caller' "
        "di output code_context) — signature yang baru diubah biasanya menyisakan pemanggil lama."
    )),
    (r"TypeError.*not callable", (
        "Nama itu ternyata bukan fungsi: kemungkinan tertimpa (shadowed) oleh variabel dengan nama "
        "sama, atau Anda memanggil hasil pemanggilan (`f()()`). Grep nama tersebut di file yang sama."
    )),
    (r"TypeError.*unsupported operand|TypeError.*can only concatenate|TypeError.*must be str", (
        "Tipe bercampur (mis. str + int, atau None ikut dihitung). Lacak asal nilainya: input user, "
        "hasil parsing, atau kolom JSON yang bertipe lain dari dugaan. Konversi di batas masuk data, "
        "bukan di tengah logika."
    )),
    (r"ModuleNotFoundError|ImportError", (
        "Modul tidak ditemukan atau impornya melingkar. Periksa: (a) apakah paketnya memang "
        "terpasang di interpreter yang dipakai (`python3 -c 'import x'` dengan interpreter yang sama), "
        "(b) nama file/paket lokal yang menutupi modul standar, (c) circular import — modul A "
        "mengimpor B yang mengimpor A; pindahkan impor ke dalam fungsi bila perlu."
    )),
    (r"\bValueError\b.*unpack", (
        "Jumlah nilai tidak cocok saat unpacking. Cetak/periksa bentuk nyata data sebelum baris itu; "
        "biasanya sumbernya baris data yang tidak seragam."
    )),
    (r"JSONDecodeError|Expecting value", (
        "Teks yang di-parse bukan JSON valid. Lihat 30 karakter pertama isi mentahnya — sering kali "
        "itu halaman error HTML, respons kosong, atau ada teks tambahan sebelum JSON."
    )),
    (r"RecursionError", (
        "Rekursi tanpa kondisi berhenti yang benar, atau `__getattr__`/property yang memanggil "
        "dirinya sendiri. Periksa base case dan pastikan argumen benar-benar menyusut tiap panggilan."
    )),
    (r"ZeroDivisionError", (
        "Pembagi bernilai nol — biasanya karena koleksi kosong (rata-rata dari list kosong). "
        "Tangani kasus kosong di awal fungsi."
    )),
    (r"UnicodeDecodeError|UnicodeEncodeError", (
        "Masalah encoding. Buka file dengan `encoding='utf-8'` eksplisit dan `errors='replace'` "
        "bila datanya memang campur, atau perlakukan sebagai biner."
    )),
    (r"PermissionError|EACCES", (
        "Izin akses. Cek pemilik & mode file, dan apakah proses menulis ke direktori yang benar."
    )),
    (r"FileNotFoundError|ENOENT", (
        "Path tidak ada. Cetak path absolut yang benar-benar dipakai — hampir selalu masalah "
        "direktori kerja (relatif vs absolut), bukan file yang hilang."
    )),
    (r"ConnectionError|ConnectionRefused|Timeout|TimeoutError", (
        "Gangguan jaringan/servis. Pastikan servisnya jalan dan URL/port-nya benar sebelum "
        "mengubah kode; untuk Ollama cek `curl http://localhost:11434/api/tags`."
    )),
    (r"AssertionError", (
        "Assertion gagal. Baca dulu apa yang diharapkan test — jangan mengubah test agar lulus. "
        "Bandingkan nilai yang diharapkan vs yang didapat, lalu telusuri fungsi yang menghasilkannya. "
        "Kalau rumusnya sudah benar dan hanya angkanya yang beda, jangan tambahkan konstanta "
        "koreksi — kemungkinan test-nya yang salah; laporkan ke user."
    )),
    (r"IndentationError|TabError", (
        "Campuran tab dan spasi, atau blok yang tidak konsisten. Periksa baris yang disebut dan "
        "satu baris di atasnya; samakan dengan gaya indentasi file (biasanya 4 spasi)."
    )),
    (r"SyntaxError", (
        "Sintaks rusak. Penyebab sebenarnya sering satu-dua baris DI ATAS baris yang dilaporkan "
        "(kurung/kutip yang belum ditutup). Periksa keseimbangan tanda kurung dan kutip di sekitarnya."
    )),
    (r"NameError", (
        "Nama belum terdefinisi di scope itu: salah tulis, impor yang belum ada, atau variabel yang "
        "hanya dibuat di dalam satu cabang `if`. Grep nama itu di file yang sama."
    )),
    (r"UnboundLocalError", (
        "Variabel dipakai sebelum diberi nilai di scope lokal — biasanya karena ada assignment ke "
        "nama itu di bawah, sehingga Python menganggapnya lokal. Pakai parameter/return, "
        "atau inisialisasi di awal fungsi."
    )),
    (r"OperationalError|IntegrityError|no such table|no such column", (
        "Skema database tidak cocok dengan kode: migrasi belum dijalankan, atau menunjuk file DB "
        "yang salah. Cek path DB yang dipakai dan daftar tabel/kolom nyata."
    )),
    (r"segmentation fault|Segmentation", (
        "Crash di lapisan native. Kurangi dulu ke kasus terkecil yang masih crash, lalu curigai "
        "library C/ekstensi, versi yang tidak cocok, atau rekursi sangat dalam."
    )),
]


class Frame:
    def __init__(self, raw_path: str, line: int, func: str = "", raw: str = ""):
        self.order = 0          # nomor baris di teks traceback (untuk 'Caused by')
        self.raw_path = raw_path
        self.line = line
        self.func = func or "?"
        self.raw = raw
        self.abs_path: str = ""
        # True bila baris ini termasuk kode yang belum di-commit. Ini sinyal
        # lokalisasi terkuat yang ada: kalau sebuah error muncul di baris yang baru
        # diubah, hipotesis "perubahan itu penyebabnya" jauh lebih mungkin benar
        # daripada hipotesis apa pun yang diturunkan dari jenis exception-nya.
        self.recent = False

    @property
    def in_project(self) -> bool:
        return bool(self.abs_path)


def _looks_like_library(path: str) -> bool:
    lowered = path.replace("\\", "/").lower()
    if lowered.startswith(("dart:", "package:flutter/", "package:flutter_test/")):
        return True
    return any(
        part in lowered
        for part in (
            "/site-packages/", "/dist-packages/", "/lib/python", "/node_modules/",
            "/venv/", "/.venv/", "<frozen", "/usr/lib/", "/lib64/",
            "/vendor/", "/rustc/", "/.cargo/registry/", "/.pub-cache/", "/flutter/packages/",
        )
    )


def _parse_frames(text: str) -> tuple[list[Frame], str]:
    """
    Mengurai frame dari teks traceback.

    Returns:
        (frames, gaya) dengan gaya 'python' (terluar dulu) atau 'js' (terdalam dulu).
        Java/Kotlin, Dart, PHP, dan Rust memakai gaya 'js'.
    """
    frames: list[Frame] = []
    style = "python"
    lines = text.splitlines()
    cause_at = None

    for i, raw in enumerate(lines):
        def add(path: str, line: str, func: str = "", innermost_first: bool = True) -> None:
            nonlocal style
            if innermost_first:
                style = "js"
            frame = Frame(path, int(line), (func or "").strip(), raw)
            frame.order = i
            frames.append(frame)

        if raw.lstrip().startswith("Caused by:"):
            cause_at = i
        if m := _PY_FRAME.match(raw):
            add(m.group("path"), m.group("line"), m.group("func"), innermost_first=False)
        elif m := _RUST_AT.match(raw):
            # Sebelum _JS_FRAME: `at ./src/x.rs:10:5` juga cocok dengan pola JS.
            fn = _RUST_FN.match(lines[i - 1]) if i else None
            add(m.group("path"), m.group("line"), fn.group("func") if fn else "")
        elif m := _JS_FRAME.match(raw):
            add(m.group("path"), m.group("line"), m.group("func"))
        elif m := _JAVA_FRAME.match(raw):
            add(m.group("file"), m.group("line"), m.group("func"))
        elif m := _DART_FRAME.match(raw):
            add(m.group("path"), m.group("line"), m.group("func"))
        elif m := _PHP_FRAME.match(raw):
            add(m.group("path"), m.group("line"), m.group("func"))
        elif m := _RUST_PANIC.search(raw):
            add(m.group("path"), m.group("line"), "panic")
        elif locs := list(_PHP_LOC.finditer(raw)):
            # Lokasi di pesan fatal error PHP datang sebelum `#0 …`. 'defined/thrown in' =
            # tempat exception dilempar (terdalam), 'called in' = pemanggilnya.
            for m in sorted(locs, key=lambda m: m.group(0).startswith("called")):
                add(m.group("path"), m.group("line"))
        elif m := _PYTEST_FRAME.match(raw):
            add(m.group("path"), m.group("line"), m.group("func"), innermost_first=False)

    if cause_at is not None:
        # Java/Kotlin: frame milik 'Caused by' terakhir adalah akar masalah — taruh di depan
        # supaya dianggap frame terdalam (gaya 'js' = terdalam dulu).
        frames = [f for f in frames if f.order > cause_at] + [f for f in frames if f.order <= cause_at]
    return _dedupe(frames)[:MAX_FRAMES], style


def _dedupe(frames: list[Frame]) -> list[Frame]:
    """PHP menyebut lokasi yang sama di pesan ('called in X on line 13') dan di `#0 X(13)`."""
    seen, out = set(), []
    for f in frames:
        key = (f.raw_path.removeprefix("./"), f.line)
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


_DART_THROWN = re.compile(r"The following (?P<type>\S+) was thrown")
_JAVA_CAUSE = re.compile(r"^\s*(?:Caused by:|Exception in thread \"[^\"]*\")\s*(?P<err>\S.*)$")
_PHP_FATAL = re.compile(r"(?:PHP )?Fatal error:\s+(?:Uncaught )?(?P<err>.+?)"
                        r"(?:, called in \S+| in \S+\.php(?::\d+| on line \d+))?$")


def _is_frame(raw: str) -> bool:
    return any(p.match(raw) for p in (_PY_FRAME, _JS_FRAME, _JAVA_FRAME, _DART_FRAME, _PHP_FRAME, _RUST_AT))


def _language_error(lines: list[str]) -> str:
    """Pesan error dengan bentuk khas per bahasa (revisi #7); "" bila tidak dikenali."""
    def after(i: int) -> str:
        for nxt in lines[i + 1:i + 3]:
            if not nxt.lstrip().startswith(("note:", "#", "The relevant")):
                return nxt.strip()
        return ""
    causes = [m.group("err") for m in (_JAVA_CAUSE.match(l) for l in lines) if m]
    if causes:
        return causes[-1]          # 'Caused by' terakhir = akar rantai exception
    for i, raw in enumerate(lines):
        if _RUST_PANIC.search(raw):
            return f"panic: {after(i)}".strip()
        m = _DART_THROWN.search(raw)
        if m:
            return f"{m.group('type')}: {after(i)}"
        if raw.strip() == "Unhandled exception:":
            return after(i)
        m = _PHP_FATAL.search(raw)
        if m:
            return m.group("err").strip()
    return ""


def _extract_error(text: str) -> str:
    """Baris tipe+pesan error, dicari dari bawah karena di situ letaknya."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    specific = _language_error(lines)
    if specific:
        return specific
    for raw in reversed(lines):
        if _is_frame(raw):
            continue
        if _ERROR_LINE.match(raw.strip()):
            return raw.strip()
    for raw in reversed(lines):
        if "error" in raw.lower() or "exception" in raw.lower():
            return raw.strip()
    return lines[-1].strip() if lines else ""


def _resolve_frame_path(workspace: str, frame: Frame, basename_index: dict[str, list[str]]) -> None:
    """Mengisi frame.abs_path bila file itu bagian dari proyek."""
    raw = frame.raw_path
    if _looks_like_library(raw):
        return
    if raw.startswith("file://"):
        raw = raw[len("file://"):]
    elif raw.startswith("package:"):
        # `package:<nama>/models/cart.dart` → `lib/models/cart.dart` (paket proyek sendiri;
        # paket pihak ketiga tidak ada di lib/ sehingga jatuh ke pencarian di bawah).
        raw = os.path.join("lib", raw.split("/", 1)[1]) if "/" in raw else raw

    candidates: list[str] = []
    if os.path.isabs(raw):
        candidates.append(raw)
    else:
        candidates.append(os.path.join(workspace, raw))
        # 'src/app.js' dari tool build sering relatif terhadap subdirektori.
        candidates.append(os.path.join(workspace, os.path.basename(raw)))

    for cand in candidates:
        cand = os.path.abspath(cand)
        if os.path.isfile(cand) and (cand == workspace or cand.startswith(workspace + os.sep)):
            frame.abs_path = cand
            return

    # Path absolut dari mesin lain (server, container: /var/www/app/src/X.php): cocokkan
    # akhiran path terpanjang yang ada di workspace.
    parts = [p for p in raw.replace("\\", "/").split("/") if p not in ("", ".")]
    for k in range(min(len(parts), 6), 1, -1):
        cand = os.path.join(workspace, *parts[-k:])
        if os.path.isfile(cand):
            frame.abs_path = os.path.abspath(cand)
            return

    hits = basename_index.get(os.path.basename(raw)) or []
    if len(hits) == 1:
        frame.abs_path = hits[0]


def _mark_recent_frames(workspace: str, frames: list[Frame]) -> int:
    """
    Menandai frame yang barisnya termasuk perubahan yang belum di-commit.

    Rentang diambil sekali per file (satu pemanggilan git per file), dan toleransi
    2 baris dipakai karena penambahan/penghapusan menggeser nomor baris di sekitar
    hunk tanpa benar-benar mengubah baris itu.
    """
    if not is_git_repo(workspace):
        return 0
    cache: dict[str, list[tuple[int, int]]] = {}
    marked = 0
    for frame in frames:
        if not frame.in_project:
            continue
        rel = os.path.relpath(frame.abs_path, workspace)
        if rel not in cache:
            cache[rel] = changed_line_ranges(workspace, rel)
        for lo, hi in cache[rel]:
            if lo - 2 <= frame.line <= hi + 2:
                frame.recent = True
                marked += 1
                break
    return marked


def _basename_index(workspace: str) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    for path in iter_code_files(workspace):
        index.setdefault(os.path.basename(path), []).append(path)
    return index


def _hypotheses(error_line: str) -> list[str]:
    out = []
    for pattern, advice in HYPOTHESES:
        if re.search(pattern, error_line, re.IGNORECASE):
            out.append(advice)
        if len(out) >= 3:
            break
    return out


class AnalyzeTracebackTool(BaseTool):
    @property
    def name(self) -> str:
        return "analyze_traceback"

    @property
    def description(self) -> str:
        return (
            "Menganalisis traceback / stack trace / pesan error dan langsung menampilkan KONTEKS "
            "KODE tiap frame: fungsi pembungkusnya ditampilkan utuh dengan baris pemicu ditandai, "
            "frame library dipisahkan dari frame kode proyek, lalu ditutup dengan peta hipotesis "
            "akar masalah untuk jenis error tersebut. "
            "PAKAI INI segera setelah mendapat error dari run_terminal_command atau dari tempelan "
            "user — satu pemanggilan menggantikan beberapa kali read_file per frame. "
            "Mengenali traceback Python, output pytest, stack trace Node/JS, dan Java."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "traceback": {
                    "type": "string",
                    "description": "Teks traceback / stack trace / pesan error, tempel apa adanya.",
                },
                "max_frames_expanded": {
                    "type": "integer",
                    "description": "Berapa frame kode proyek yang ditampilkan lengkap dengan fungsinya. Default 3.",
                },
            },
            "required": ["traceback"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        text = str(kwargs.get("traceback") or kwargs.get("text") or kwargs.get("error") or "")
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        return f"analisis error: {first[:70]}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        text = kwargs.get("traceback") or kwargs.get("text") or kwargs.get("error") \
            or kwargs.get("stack_trace") or kwargs.get("output") or ""
        text = str(text)
        if not text.strip():
            return "Error: parameter 'traceback' wajib diisi (tempel teks errornya apa adanya)."

        try:
            expand = int(kwargs.get("max_frames_expanded") or MAX_EXPANDED_FRAMES)
        except (TypeError, ValueError):
            expand = MAX_EXPANDED_FRAMES
        expand = max(1, min(expand, 6))

        workspace = os.path.abspath(os.path.expanduser(workspace_path))
        frames, style = _parse_frames(text)
        error_line = _extract_error(text)

        parts: list[str] = ["ANALISIS ERROR", ""]
        if error_line:
            parts.append(f"Error       : {error_line[:400]}")
        parts.append(f"Frame       : {len(frames)} terdeteksi" if frames else
                     "Frame       : tidak ada frame terdeteksi (hanya pesan error)")

        if frames:
            index = _basename_index(workspace)
            for f in frames:
                _resolve_frame_path(workspace, f, index)

            # Normalisasi: selalu urut dari terluar ke terdalam.
            ordered = list(reversed(frames)) if style == "js" else frames
            project_frames = [f for f in ordered if f.in_project]
            parts.append(
                f"Kode proyek : {len(project_frames)} dari {len(ordered)} frame "
                f"(sisanya library/stdlib — jangan diubah)"
            )

            try:
                n_recent = _mark_recent_frames(workspace, project_frames)
            except Exception:
                n_recent = 0

            parts.append("")
            parts.append("--- URUTAN PANGGILAN (atas = terluar, bawah = tempat error dilempar) ---")
            for f in ordered:
                tag = "  " if f.in_project else "· "
                shown = os.path.relpath(f.abs_path, workspace) if f.in_project else f.raw_path
                mark = "   ← BARIS INI BARU DIUBAH (belum di-commit)" if f.recent else ""
                parts.append(f"{tag}{shown}:{f.line}  in {f.func}{mark}")

            # Tersangka utama, dinyatakan eksplisit. Model kecil cenderung berhenti di
            # frame TERAKHIR (yang sering ada di library) atau di frame pertama yang
            # kebetulan dibacanya; menyebutkan satu titik awal yang konkret memotong
            # beberapa putaran eksplorasi yang tidak perlu.
            suspects = [f for f in project_frames if f.recent]
            if suspects:
                target = suspects[-1]
                rel = os.path.relpath(target.abs_path, workspace)
                parts.append("")
                parts.append(
                    f"TERSANGKA UTAMA: {rel}:{target.line} (in {target.func}) — frame kode "
                    f"proyek terdalam yang barisnya BARU DIUBAH dan belum di-commit. "
                    f"Mulai dari sini: bandingkan dengan versi sebelumnya "
                    f"(`git diff -- {rel}`) sebelum menduga penyebab lain. "
                    f"Error yang muncul tepat di kode yang baru diubah hampir selalu "
                    f"disebabkan perubahan itu, bukan oleh bug lama."
                )
            elif project_frames:
                target = project_frames[-1]
                rel = os.path.relpath(target.abs_path, workspace)
                extra = ""
                if n_recent == 0 and is_git_repo(workspace):
                    extra = (" Tidak ada frame yang menyentuh perubahan yang belum di-commit, "
                             "jadi ini kemungkinan bug lama atau dipicu data/kondisi baru — "
                             "bukan akibat edit terakhir.")
                parts.append("")
                parts.append(
                    f"TERSANGKA UTAMA: {rel}:{target.line} (in {target.func}) — frame kode "
                    f"proyek TERDALAM, yaitu baris milik proyek terakhir yang dieksekusi "
                    f"sebelum error dilempar.{extra}"
                )

            # Frame proyek terdalam ditampilkan lengkap: di sanalah kerja dimulai.
            # Frame yang baru diubah selalu ikut ditampilkan meski tidak termasuk
            # yang terdalam — di situlah penyebabnya paling sering berada.
            to_expand = project_frames[-expand:]
            for f in reversed(project_frames):
                if f.recent and f not in to_expand and len(to_expand) < expand + 2:
                    to_expand.insert(0, f)
            if to_expand:
                parts.append("")
                parts.append(
                    f"--- KONTEKS {len(to_expand)} FRAME PROYEK TERDALAM "
                    f"(terdalam disebut paling akhir) ---"
                )
                for f in to_expand:
                    parts.append("")
                    parts.append(self._frame_context(workspace, f))
            elif ordered:
                parts.append("")
                parts.append(
                    "[Tidak ada frame yang bisa dipetakan ke file di workspace ini. Kalau errornya "
                    "berasal dari proyek lain, jalankan agent dengan -w di direktori proyek itu. "
                    "Kalau semua frame di library, penyebabnya hampir selalu cara pemakaian dari "
                    "kode Anda — periksa argumen yang dikirim di frame terakhir milik proyek.]"
                )

        hints = _hypotheses(error_line)
        if hints:
            parts.append("")
            parts.append("--- HIPOTESIS AKAR MASALAH & LANGKAH PEMERIKSAAN ---")
            for i, h in enumerate(hints, start=1):
                parts.append(f"{i}. {h}")

        parts.append("")
        parts.append(
            "LANGKAH BERIKUTNYA (urut, jangan dilompati):\n"
            "1. BUKTIKAN, jangan menebak: buka fungsi tersangka dengan code_context, lalu "
            "tunjukkan baris mana yang menghasilkan nilai/kondisi yang memicu error ini. "
            "Kalau Anda belum bisa menunjuk barisnya, hipotesis Anda belum terbukti.\n"
            "2. Perbaiki PENYEBABNYA, bukan tempat error muncul. Menambahkan `if x is None: "
            "return` di lokasi error hanya memindahkan gejalanya ke tempat lain dan "
            "menyembunyikan bug aslinya.\n"
            "3. Jalankan ULANG perintah yang menghasilkan error ini — itu satu-satunya bukti "
            "bahwa perbaikan Anda bekerja. Traceback yang hilang bukan hasil yang bisa "
            "diasumsikan.\n"
            "4. Jalankan code_check pada file yang Anda ubah. Perbaikan yang membuat error ini "
            "hilang tapi memutus pemanggil di file lain bukan perbaikan."
        )
        return truncate_output("\n".join(parts), limit=26000)

    @staticmethod
    def _frame_context(workspace: str, frame: Frame) -> str:
        rel = os.path.relpath(frame.abs_path, workspace)
        lines = read_lines(frame.abs_path)
        if not lines:
            return f"[{rel}:{frame.line} — file tidak bisa dibaca]"

        unit = enclosing_unit(frame.abs_path, frame.line, lines)
        header = f"▸ {rel}:{frame.line}  in {frame.func}"
        if unit is None:
            lo, hi = max(1, frame.line - 8), min(len(lines), frame.line + 8)
            return (
                f"{header}  (di luar fungsi — kode level modul)\n"
                + render_lines(lines, lo, hi, highlight=frame.line)
            )

        # Fungsi panjang: cukup tampilkan signature + jendela di sekitar baris pemicu.
        if unit.length > 120:
            lo, hi = max(unit.start, frame.line - 20), min(unit.end, frame.line + 12)
            body = render_lines(lines, unit.start, unit.start)
            if lo > unit.start + 1:
                body += f"\n       ... [{lo - unit.start - 1} baris dilewati] ...\n"
                body += render_lines(lines, lo, hi, highlight=frame.line)
            else:
                body += "\n" + render_lines(lines, unit.start + 1, hi, highlight=frame.line)
        else:
            body = render_lines(lines, unit.start, unit.end, highlight=frame.line)

        return (
            f"{header}  →  {unit.kind} {unit.qualname} (baris {unit.start}-{unit.end})\n"
            f"{body}\n"
            f"[Baris bertanda >>> adalah baris yang dieksekusi saat error. "
            f"Panggil code_context('{rel}:{frame.line}') untuk melihat pemanggil & callee unit ini.]"
        )


# ------------------------------------------------------------------ code_check

def _git_changed_files(workspace: str, exts: set | frozenset = CHECKABLE_EXT) -> list[str]:
    """File yang berubah menurut git (termasuk untracked), dibatasi ke ekstensi `exts`."""
    if not os.path.isdir(os.path.join(workspace, ".git")):
        return []
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=workspace, capture_output=True, text=True, timeout=15,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []
    if proc.returncode != 0:
        return []

    paths = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].strip()
        if " -> " in path:               # rename
            path = path.split(" -> ")[-1]
        path = path.strip('"')
        if os.path.splitext(path)[1].lower() in exts:
            paths.append(path)
    return paths


class CodeCheckTool(BaseTool):
    @property
    def name(self) -> str:
        return "code_check"

    @property
    def description(self) -> str:
        return (
            "Memverifikasi kode dengan cepat TANPA menjalankannya: cek sintaks (Python, JSON, YAML, "
            "JavaScript), jalankan linter proyek bila terpasang (ruff/pyflakes), dan tandai pola "
            "yang biasanya bug (default argument mutable, `except: pass`, `== None`, import tak "
            "terpakai). Tanpa argumen: memeriksa semua file yang berubah menurut git. "
            "Untuk HTML/CSS (dan JS yang dimuat halaman) ia MERENDER halaman di Chrome headless "
            "pada lebar 375px & 1280px: elemen terpotong beserta css penyebabnya, luapan "
            "horizontal, error JS, file 404. Itu cara melihat tampilan; jangan memakai curl atau "
            "memasang browser. Untuk RAB/AHSP .xlsx: menghitung ulang rumus, membuktikan "
            "jumlah = volume × harga dan rentang SUM subtotal/total. "
            "PAKAI INI setelah selesai mengedit dan sebelum menyatakan pekerjaan beres — jauh lebih "
            "cepat daripada menjalankan test, dan menangkap kerusakan yang paling memalukan."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "paths": {
                    "type": "string",
                    "description": (
                        "File yang diperiksa, dipisah koma. Kosongkan untuk memeriksa semua file "
                        "yang berubah menurut git."
                    ),
                },
                "include_lint": {
                    "type": "boolean",
                    "description": "Sertakan linter & pemeriksaan pola, bukan hanya sintaks. Default true.",
                },
                "render": {
                    "type": "boolean",
                    "description": (
                        "Render halaman HTML yang terdampak. Default: otomatis bila ada file "
                        ".html/.css (atau .js yang dimuat halaman)."
                    ),
                },
                "screenshot": {
                    "type": "boolean",
                    "description": (
                        "Simpan screenshot render (375px & 1280px) ke .ajbot/render/ untuk "
                        "dibandingkan dengan desain (mis. frame Figma) lewat view_image."
                    ),
                },
                "render_url": {
                    "type": "string",
                    "description": (
                        "URL dev server yang sudah berjalan (mis. http://localhost:5173/) untuk "
                        "proyek ber-build (Vite/React/Bun) yang tidak bisa dibuka dari file."
                    ),
                },
            },
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"check {kwargs.get('paths') or 'file yang berubah (git)'}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        workspace = os.path.abspath(os.path.expanduser(workspace_path))
        include_lint = kwargs.get("include_lint", True)
        if isinstance(include_lint, str):
            include_lint = include_lint.strip().lower() not in ("false", "0", "no")

        render_flag = kwargs.get("render")
        if isinstance(render_flag, str):
            render_flag = render_flag.strip().lower() not in ("false", "0", "no", "")
        render_url = str(kwargs.get("render_url") or "").strip()
        shot_flag = kwargs.get("screenshot")
        if isinstance(shot_flag, str):
            shot_flag = shot_flag.strip().lower() not in ("false", "0", "no", "")
        shot_flag = bool(shot_flag)

        raw_paths = kwargs.get("paths") or kwargs.get("path") or kwargs.get("files") or ""
        if isinstance(raw_paths, (list, tuple)):
            requested = [str(p).strip() for p in raw_paths if str(p).strip()]
        else:
            requested = [p.strip() for p in str(raw_paths).replace("\n", ",").split(",") if p.strip()]

        source_note = ""
        if not requested:
            requested = _git_changed_files(workspace, CHECKABLE_EXT | RENDER_EXT | RAB_EXT)
            source_note = "file yang berubah menurut git"
            if not requested and render_url:
                source_note = f"render {render_url}"
            elif not requested:
                return (
                    "Tidak ada file yang berubah menurut git (atau ini bukan repo git), "
                    "sehingga tidak ada yang diperiksa. Sebutkan file secara eksplisit lewat "
                    "parameter 'paths' bila perlu."
                )
        else:
            source_note = f"{len(requested)} file yang diminta"

        if len(requested) > MAX_CHECK_FILES:
            requested = requested[:MAX_CHECK_FILES]
            source_note += f" (dibatasi {MAX_CHECK_FILES} file pertama)"

        parts = [f"HASIL CODE CHECK — {source_note}", ""]
        problems = 0
        checked = 0
        certain_total = 0
        checked_rel: list[str] = []
        skipped: list[str] = []
        cargo_results: dict = {}
        cargo_reported: set = set()
        env_info: set = set()             # revisi #7: catatan lingkungan Dart/Java
        render_files: list[str] = []      # .html/.css/.js — kandidat mode render

        for rel in requested:
            try:
                abs_path = resolve_path(workspace, rel)
            except ValueError as ve:
                parts.append(f"✗ {rel}: {ve}")
                problems += 1
                continue
            if not os.path.isfile(abs_path):
                skipped.append(f"{rel} (tidak ada / sudah dihapus)")
                continue
            ext = os.path.splitext(abs_path)[1].lower()
            if ext in RENDER_EXT or ext in (".js", ".mjs"):
                render_files.append(os.path.relpath(abs_path, workspace))
            if ext in RENDER_EXT:
                continue                  # diperiksa lewat render di bawah
            if ext in RAB_EXT:
                # Revisi #10: RAB/AHSP di Excel — rumus dievaluasi, aritmetika & SUM dibuktikan.
                checked += 1
                display = os.path.relpath(abs_path, workspace)
                rab_bugs, rab_notes, rab_info = rab_findings(abs_path)
                if rab_bugs:
                    problems += 1
                    certain_total += sum(1 for b in rab_bugs if CERTAIN_MARK in b)
                    parts.append(f"✗ {display} — RAB/Excel: ADA KESALAHAN HITUNG:")
                    parts.extend(f"    {b}" for b in rab_bugs)
                elif rab_notes:
                    problems += 1
                    parts.append(f"⚠ {display} — RAB/Excel: hitungan konsisten, ada catatan:")
                else:
                    parts.append(f"✓ {display} — RAB/Excel: hitungan konsisten")
                if rab_notes:
                    if rab_bugs:
                        parts.append("  catatan lain:")
                    parts.extend(f"    ⚠ {n}" for n in rab_notes)
                if rab_info:
                    parts.append("  nilai dihitung ulang dari rumus (kutip angka INI di jawaban):")
                    parts.extend(f"    {i}" for i in rab_info)
                parts.append("")
                continue
            if ext not in CHECKABLE_EXT:
                skipped.append(f"{rel} (tipe file tidak diperiksa)")
                continue
            if not checker_available(ext):
                skipped.append(f"{rel} (alat pemeriksa {ext} tidak terpasang)")
                continue

            checked += 1
            display = os.path.relpath(abs_path, workspace)
            checked_rel.append(display)
            syntax = check_file(abs_path)
            if syntax:
                problems += 1
                parts.append(f"✗ {display} — SINTAKS RUSAK")
                parts.append("    " + syntax.replace(abs_path, display).replace("\n", "\n    "))
                parts.append("")
                continue

            bugs: list[str] = []
            notes: list[str] = []
            if ext in RUST_EXT:
                crate = _cargo_root(abs_path, workspace)
                if crate and crate not in cargo_results:
                    cargo_results[crate] = cargo_check_errors(crate)
                errors, cargo_note = cargo_results.get(crate, ([], ""))
                if cargo_note:
                    notes.append(f"    {cargo_note}")
                rel_crate = os.path.relpath(abs_path, crate) if crate else ""
                mine = [e for e in errors if e.startswith(rel_crate)] if rel_crate else []
                if errors and crate not in cargo_reported:
                    # Error kompilasi di file LAIN tetap dilaporkan sekali per crate:
                    # crate yang tidak bisa di-build tidak bisa dibilang bersih.
                    cargo_reported.add(crate)
                    shown = mine or errors
                    if not mine:
                        bugs.append("    ↳ file ini lolos, tapi crate/anggota workspace "
                                    "lain gagal dikompilasi (sering: pemakai tipe/fungsi yang diubah):")
                    bugs.extend(f"    {CERTAIN_MARK} cargo check: {e}" for e in shown[:12])
                    if len(shown) > 12:
                        bugs.append(f"    … {len(shown) - 12} error lain")
            if ext in DART_EXT or ext in JAVA_EXT:
                key = ("dart" if ext in DART_EXT else "java",
                       _marker_root(abs_path, workspace, "pubspec.yaml") if ext in DART_EXT
                       else (_marker_root(abs_path, workspace, "gradlew", "mvnw", "build.gradle",
                                          "build.gradle.kts", "pom.xml") or _java_source_root(abs_path)))
                if ext in DART_EXT:
                    errors, note = dart_semantic_errors(abs_path, workspace)  # per file: murah
                else:
                    if key not in cargo_results:
                        cargo_results[key] = java_compile_errors(abs_path, workspace)
                    errors, note = cargo_results[key]
                    base = os.path.basename(abs_path)
                    errors = [e for e in errors if os.path.basename(e.split(":", 1)[0]) == base] or (
                        errors if key not in cargo_reported else [])
                    cargo_reported.add(key)
                if note:
                    # Keadaan lingkungan (belum pub get, dependency tak tersedia), bukan masalah
                    # di file ini: dicetak sekali di akhir dan tidak dihitung "bermasalah".
                    env_info.add(note)
                tool_name = "dart analyze" if ext in DART_EXT else "javac"
                bugs.extend(f"    {CERTAIN_MARK} {tool_name}: {e}" for e in errors[:12])
            if include_lint:
                lint = external_linter(abs_path)
                if lint:
                    name, output = lint
                    notes.append(f"  [{name}]")
                    notes.extend(
                        "    " + ln.replace(abs_path, display)
                        for ln in output.splitlines()[:25]
                    )
                # Pemeriksaan pola dijalankan SELALU, bukan hanya saat linter tidak ada.
                # Linter eksternal tidak menangkap kelas bug yang justru paling sering
                # dibuat agent saat mengedit: definisi ganda di dalam kelas, `return`
                # yang masuk ke dalam loop, handler except yang tertutup handler di
                # atasnya, dan fungsi yang mengembalikan None secara implisit.
                if ext in PYTHON_EXT:
                    try:
                        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                            source = f.read()
                    except OSError:
                        source = None
                    if source is not None:
                        findings = python_pattern_findings(source)
                        bugs = [f"    {f}" for f in certain_findings(findings)[:8]]
                        notes.extend(
                            f"    {f}" for f in findings
                            if CERTAIN_MARK not in f
                        )
                        del notes[25:]
                elif ext in JS_SCOPE_EXT:
                    # Nama tak terdefinisi di JS/TS/JSX/Vue — ReferenceError yang tidak
                    # ditangkap transpiler maupun render tanpa interaksi (eval s16).
                    try:
                        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                            js_source = f.read()
                    except OSError:
                        js_source = None
                    if js_source is not None:
                        bugs.extend(f"    {f}" for f in js_pattern_findings(abs_path, js_source))

            if bugs:
                problems += 1
                certain_total += sum(1 for b in bugs if CERTAIN_MARK in b)
                parts.append(f"✗ {display} — sintaks OK tapi ADA BUG:")
                parts.extend(bugs)
                if notes:
                    parts.append("  catatan lain:")
                    parts.extend(notes)
                parts.append("")
            elif notes:
                problems += 1
                parts.append(f"⚠ {display} — sintaks OK, ada catatan:")
                parts.extend(notes)
                parts.append("")
            else:
                parts.append(f"✓ {display} — sintaks OK, tidak ada catatan")

        # Mode render: satu-satunya bagian code_check yang MELIHAT hasil, bukan teks sumber.
        rendered = None
        if render_flag is not False and (render_files or render_url or render_flag or shot_flag):
            try:
                rendered = render_report(workspace, render_files, url=render_url,
                                         explicit=bool(render_flag or render_url or shot_flag),
                                         screenshot=shot_flag)
            except Exception as e:     # render tidak boleh menjatuhkan cek statis
                parts.append(f"[Render tidak bisa dijalankan: {type(e).__name__}: {e}]")
        if rendered is not None:
            checked += rendered.rendered
            problems += rendered.problems
        if not (rendered and rendered.rendered):
            skipped += [f"{f} (tidak dirender)" for f in render_files
                        if os.path.splitext(f)[1].lower() in RENDER_EXT]

        if env_info:
            parts.append("")
            parts.extend(f"Info: {n}" for n in sorted(env_info))
        if skipped:
            parts.append("")
            parts.append("Dilewati: " + "; ".join(skipped[:10]))
        if rendered is not None and rendered.text:
            parts.append(rendered.text)

        # Regresi lintas file: satu-satunya bagian pemeriksaan yang melihat DAMPAK
        # perubahan, bukan isi file yang diubah. Di sinilah "sudah bersih" paling
        # sering ternyata salah.
        regression = ""
        try:
            regression = regression_report(workspace, checked_rel)
        except Exception as e:
            regression = f"\n[Pemeriksaan regresi tidak bisa dijalankan: {type(e).__name__}: {e}]"
        if regression:
            parts.append(regression)

        parts.append("")
        if checked == 0 and problems == 0 and not regression:
            parts.append(
                "Ringkasan: TIDAK ADA file yang diperiksa — semua dilewati (lihat daftar "
                "'Dilewati' di atas). Ini BUKAN bukti kode benar: jalankan test atau "
                "perintah build/run proyeknya sebagai verifikasi."
            )
        elif problems == 0 and not regression:
            parts.append(
                f"Ringkasan: {checked} file diperiksa, semua bersih, dan tidak ada pemakaian "
                f"di file lain yang rusak karena perubahan ini. "
                f"Catatan: ini masih cek statis — jalankan test/perintah nyata sebagai bukti."
            )
        else:
            head = f"Ringkasan: {checked} file diperiksa, {problems} bermasalah"
            if certain_total:
                head += f", {certain_total} temuan yang hampir pasti bug"
            if regression:
                head += ", DAN ada pemakaian di file lain yang rusak"
            parts.append(head + ".")
            parts.append(
                "Urutan penanganan: (1) ✗ SINTAKS RUSAK — file itu tidak bisa dijalankan sama "
                "sekali; (2) temuan bertanda [BUG], MASALAH RENDER, dan regresi lintas file — itu "
                "kerusakan nyata, "
                f"bukan saran gaya; (3) catatan ⚠ — petunjuk, nilai sendiri relevansinya. "
                "JANGAN menyatakan pekerjaan selesai selama masih ada butir (1) atau (2)."
            )

        tests = []
        try:
            tests = related_tests(workspace, checked_rel)
        except Exception:
            tests = []
        if tests:
            parts.append(
                "Test yang menyentuh file-file ini (scope tercepat untuk membuktikan perbaikan): "
                + ", ".join(tests)
                + f". Jalankan: run_tests(scope='{tests[0]}')."
            )
        return truncate_output("\n".join(parts), limit=20000)
