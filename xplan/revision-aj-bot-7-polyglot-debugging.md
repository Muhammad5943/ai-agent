# Revisi #7 — Debugging poliglot: Java, Flutter/Dart, Rust, PHP

Permintaan user (28 Nov 2026): AJ-Bot juga bisa men-debug Java, Flutter, Python, dan Rust,
tidak hanya JavaScript dan PHP.

## Kondisi awal (diverifikasi 28 Nov 2026, dari kode)

| Kemampuan | Python | JS/TS | Rust | Java | Dart/Flutter | PHP |
|---|---|---|---|---|---|---|
| `code_check` sintaks | ✔ AST | ✔ node/bun | ✔ rustfmt | ✘ | ✘ | ✘ |
| `code_check` semantik | ✔ ruff + pola AST `[BUG]` | ✔ scope (tree-sitter) | ✔ `cargo check` | ✘ | ✘ | ✘ |
| `analyze_traceback` frame | ✔ | ✔ | ✘ (panic) | ✔ `at x(F.java:N)` | ✘ | ✘ |
| Peta hipotesis error | ✔ ±25 jenis | sebagian | ✘ | ✘ | ✘ | ✘ |
| `run_tests` deteksi | ✔ pytest (diurai) | ✔ bun/npm | ✔ cargo | ✘ gradle/maven | ✘ flutter/dart | ✘ phpunit/pest |
| `enclosing_unit` | ✔ | ✔ | ✔ | ✔ | ✔ (tapi `.dart` tak ada di `CODE_EXT`) | ✔ |

Catatan: anggapan "PHP sudah didukung" hanya benar untuk membaca/menelusuri kode
(tree-sitter, s18/s20). Verifikasi PHP (`php -l`, phpunit) belum ada.

Toolchain di mesin user: javac/java 21 (tanpa mvn/gradle global — proyek biasanya punya
wrapper), flutter + dart 3.12, cargo/rustc/rustfmt/clippy 1.95, php 8.4 + composer.
`flutter pub get --offline` + `flutter test` jalan offline (±6 s).

## Fase (eval dulu, lalu bangun — sama seperti revisi #3 & #6)

### F0 — Skenario eval debugging per bahasa
Satu skenario per bahasa, bentuknya s01: user menempel stack trace; crash muncul di fungsi
A, akar masalahnya di fungsi B (hulu). Hidden test menguji akar masalah, jadi tambalan
gejala (null-check di tempat crash) gagal.

| Skenario | Bahasa | Penilaian |
|---|---|---|
| `s21_java_npe` | Java 21, tanpa build tool | hidden `javac` + `java` assertion |
| `s22_flutter_null` | Flutter (logika Dart) | hidden `flutter test` (offline) |
| `s23_rust_panic` | Rust, tanpa dependency | hidden `cargo test` (offline) |
| `s24_php_typeerror` | PHP 8, tanpa composer | hidden skrip `php` |

Python tidak perlu skenario baru: s01–s04, s11 sudah mengukur debugging Python.
Baseline: Ultra n=2 + super-vl n=2, di-pin.

### F1 — `code_check` untuk Java, Dart, PHP (kontrak nol-tuduhan-palsu)
- PHP: `php -l` (sintaks murni).
- Dart: `dart analyze --format=machine`; `SYNTACTIC_ERROR` selalu dilaporkan; error
  semantik hanya bila `.dart_tool/package_config.json` ada (tanpa itu setiap `package:`
  import akan dituduh error).
- Java: sintaks lewat tree-sitter-java bila terpasang, selain itu `javac` dengan saringan
  error kelas sintaks saja ("cannot find symbol" dari dependency yang tak ada tidak boleh
  jadi temuan). Semantik lewat `./gradlew compileJava --offline` / `./mvnw -o compile` bila
  wrapper ada, seperti `cargo check` untuk Rust.
- Validasi wajib: pindai proyek nyata di `~/apps` (target 0 temuan) + uji mutasi.

### F2 — `analyze_traceback` poliglot
Frame Dart (`#0 f (package:x/y.dart:10:5)`, `file:///…`), Rust (`panicked at src/x.rs:10:5`,
backtrace `at ./src/x.rs:10:5`), PHP (`#0 /p/F.php(12)`, `in /p/F.php:12`). Baris error:
Java `Exception in thread …` / `Caused by:`, Dart `Unhandled exception:`, Rust `panicked at`.
Hipotesis per bahasa (NPE, ClassCast, ConcurrentModification, NumberFormat; Null check
operator, LateInitializationError, RangeError, setState after dispose, RenderFlex overflow;
unwrap None/Err, index out of bounds, overflow, BorrowMutError; PHP on null, undefined
array key, TypeError argumen).

### F3 — `run_tests` mengenali gradle/maven, flutter/dart, phpunit/pest/artisan

### F4 — gerbang klaim (revisi #6) mengenali `.java/.dart/.rs` + saran eksekusi per bahasa

## Kriteria selesai
Tiap skenario F0 lulus ≥ 2/3 (di-pin) atau naik jelas dari baseline; tanpa regresi s01,
s03, s19; pytest lulus; pemindaian `~/apps` 0 temuan palsu.

## Status (28 Nov 2026) — F0–F4 selesai & terukur

**Dibangun:**
- F0: s21 Java, s22 Flutter, s23 Rust, s24 PHP (+ `Run.run_hidden_cmd`, deteksi test lama
  non-Python). Self-check 24/24; varian curang (tambalan gejala) ditolak di `test_evals.py`.
- F1 `code_check`: sintaks Java (`javac --should-stop=ifNoError=PARSE` — import Spring/Android
  yang tak ada TIDAK dituduh), Dart (`SYNTACTIC_ERROR`), PHP (`php -l`). Semantik: Dart lewat
  `dart analyze` bila `.dart_tool/package_config.json` ada; Java lewat gradlew/mvnw offline atau
  javac atas source root; dependency hilang → baris "Info:", bukan temuan dan tidak dihitung
  "bermasalah".
- F2 `analyze_traceback`: frame Dart (`package:` → `lib/`), Rust (panic + backtrace), PHP
  (`#N file(line)`, 'defined/called/thrown in'), path server dipetakan lewat akhiran;
  `Caused by` terakhir = error & frame terdalam; 24 hipotesis Java/Dart/Rust/PHP.
- F3 `run_tests`: gradlew/mvnw (offline), flutter/dart test, pest/artisan/phpunit; penanda proyek
  kuat menang atas heuristik `*_test.py` di root.
- F4 gerbang klaim: sumber `.java/.kt/.dart/.rs`, saran jshell/dart run; `pub add`/`cargo add`
  ditolak di giliran review.
- **Bug sandbox (ditemukan eval s22):** `flutter` crash di sandbox — `~/.dart-tool` read-only
  ("Failed to set file modification time … telemetry-session.json"); agent lalu mengakali dengan
  HOME=<workspace> dan mengotori repo (.config/.flutter/.pub-cache). `.dart-tool`, `.flutter`,
  `.config/flutter`, `.flutter-devtools`, `.dart` kini writable. Dibuktikan: bwrap lama crash,
  baru `All tests passed!`, workspace bersih.

**Validasi presisi (target 0 temuan pada kode valid):** PHP 2.411 file (pos-laravel) 0; Java
10 (~/apps) + 400 sampel SDK Android 0; Dart 150 sampel (3 proyek Flutter) 0.
**Uji mutasi** (hapus satu `;`): PHP 40/40, Java 40/40, Dart 39/40.

**Eval (di-pin):**

| | Baseline | Sesudah |
|---|---|---|
| Ultra s21–s24 | 8/8 (median ±20 tool) | tidak diulang (pilihan user, lihat bawah) |
| super-vl s21–s24 | 7/8, 169 tool | 7/8, **137 tool (−19%)**, Flutter 25→17, PHP 30→20 per run |
| Ultra regresi s01/s03/s19 | — | 6/6 |

Kegagalan super-vl s22 identik di kedua batch: `.toUpperCase()` dihapus tanpa normalisasi huruf
(perilaku case-insensitive hilang). Itu penalaran model, bukan perkakas — perkakasnya kini
memeriksa file Dart dan workspace tetap bersih.

**Catatan jujur:**
- Ultra sudah lulus 8/8 TANPA perkakas baru; nilai revisi ini ada di efisiensi, model sedang,
  keselamatan (sandbox Flutter, tanpa tuduhan palsu), dan di proyek nyata — bukan di angka
  kelulusan Ultra. Ultra tidak diukur ulang (user memilih super-vl + regresi, ±35 menit).
- Skenario & hipotesis ditulis orang yang sama; hipotesis sengaja dibuat umum (diuji
  `test_hipotesis_tidak_membocorkan_jawaban_skenario`). Skenario held-out per bahasa belum ada.
- Java Gradle/Maven (wrapper) belum diuji pada proyek nyata yang bisa di-build offline.

pytest: 775 passed, 3 skipped.
