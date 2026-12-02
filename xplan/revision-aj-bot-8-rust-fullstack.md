# Revisi #8 — Rust fullstack: actix-web, Dioxus, analisa & generate

Permintaan user (1 Des 2026): cek apakah analisa, generate code, logika, dan debugging AJ-Bot
masih bisa ditingkatkan, termasuk variasi bahasa seperti Rust actix, "native", dan Dioxus.

## Kondisi awal (diverifikasi 1 Des 2026)

Proyek Rust user sendiri adalah fullstack workspace: `~/skyhotel-booking` (actix-web 4 +
Dioxus 0.6 + shared), `~/todo_rust` (actix-web 4 + Dioxus **0.5**), `~/toko-online-rust`.
Dukungan AJ-Bot berhenti di Rust std:

| Lapisan | Status |
|---|---|
| Sintaks / kompilasi | `rustfmt` + `cargo check --all-targets` (tanpa `--keep-going`, tanpa `--offline`) |
| Peringkas error | `tools/diagnostics.py` mengurai `error[E….]` + lokasi |
| Hipotesis error | 4 panic runtime saja; **0** untuk kode error kompilasi (E0382, E0502, E0277, E0308, …) |
| Clippy | tidak dipakai |
| actix / Dioxus | tidak ada di skill maupun hipotesis; tidak ada cek versi Dioxus (0.5 vs 0.6 beda API) |
| Eval | hanya s23 (bagi nol, tanpa dependency). Ultra 8/8 di s21–s24 → tak bisa membuktikan kenaikan |

**Bukti nyata masalah `cargo check`:** di skyhotel, `cargo check --all-targets` berhenti pada
`E0308` di test crate `shared` (`shared/src/lib.rs:587`) dengan "build failed, waiting for
other jobs" — backend & frontend tidak diperiksa sampai tuntas. Cold check offline 14 s.

Toolchain: cargo/clippy/rust-analyzer 1.95, target `wasm32` **tidak** terpasang, `dx` tidak ada.
Cache cargo berisi actix-web 4.18, dioxus 0.5/0.6, dan (sejak 1 Des) dioxus-ssr 0.6.2 → eval
bisa jalan `--offline`.

## "native" (dijawab user 1 Des 2026)
"native" = Rust murni tanpa framework, termasuk CLI → skenario s29 (std saja). s23 dan s26
juga std-only, jadi s29 sengaja jenis GENERATE (s23/s26 debug).

## Fase (eval dulu, lalu bangun)

### F0 — Skenario eval Rust fullstack
| Skenario | Jenis | Jebakan yang dinilai |
|---|---|---|
| `s25_actix_shared_state` | debug runtime actix | Ikuti hint log actix → daftarkan `Data` BARU → POST 201 tapi GET tak melihatnya (dua repo) |
| `s26_rust_borrow_clone` | debug kompilasi (E0502/E0594) | `.clone()` supaya lolos compiler → mutasi hilang di salinan |
| `s27_dioxus_generate` | generate UI Dioxus 0.6 | API 0.5 (`cx: Scope`, `use_state`), aturan diskon & kasus kosong, dependency baru |
| `s28_rust_workspace_contract` | perubahan kontrak lintas crate | f64 → i64 di `shared` mematahkan backend actix + cli; PPN dibulatkan ke bawah |
| `s29_rust_cli_generate` | generate CLI Rust native (std) | parser argumen tanpa clap, stdin `-`, exit 2 vs 1, urutan seri, tanpa crate |

Semua penilai: hidden `cargo test --offline` dengan target dir bersama per skenario
(`/var/tmp/ajbot-eval-cargo/<skenario>`) supaya self-check tidak membangun actix dari nol tiap kali.
Baseline: Ultra n=2 + super-vl n=2, di-pin.

### F1 — `cargo check` yang tidak menyembunyikan error
`--keep-going`, `--offline` bila `Cargo.lock` ada; clippy hanya grup `correctness`/`suspicious`
(+ `await_holding_lock`) sebagai lapisan opsional, kontrak nol-tuduhan-palsu dipindai di
`~/skyhotel-booking`, `~/todo_rust`, `~/toko-online-rust`.

**F1 tambahan (dari baseline s28 #2, terbukti):** `run_terminal_command` menunggu proses
background bila barisnya berbentuk list: `cd X && cmd &` (dengan ATAU tanpa redirect pada `cmd`)
→ subshell list memegang pipa stdout tool sampai `cmd` selesai. Diukur: `cd … && sleep 5 > a.log &`
5,03 s; `{ cd … && sleep 5; } > a.log 2>&1 &` 0,02 s; `sleep 5 > a.log &` 0,03 s.
`detach_background` hanya mengalihkan baris TANPA `>`, dan redirect-nya cuma kena perintah
terakhir. Perbaikan: baris background yang mengandung `&&`/`||`/`;` dibungkus `{ …; } > log 2>&1 &`.
Bukan khusus Rust: berlaku untuk `cd web && npm run dev &` juga.

Juga untuk F3 (skill): verifikasi endpoint actix lewat `actix_web::test::init_service` di test
(POST ke localhost ditolak policy, dan itu benar), jangan `cargo build --release` untuk verifikasi,
dan jangan mengganti antarmuka/props yang ditetapkan user (Ultra s27).

### F2 — Hipotesis kode error kompilasi Rust
E0382/E0499/E0502/E0505/E0506/E0594/E0596/E0597/E0716 (borrow), E0277 (trait bound, `Send`
di handler actix), E0308, E0599, E0425/E0433; plus runtime actix ("App data is not configured")
dan Dioxus (signal dipinjam melewati `.await`, hook di dalam kondisi). Ringkasan `rustc --explain`
bila tersedia. Tidak boleh membocorkan jawaban skenario (pola test rev #7).

### F3 — Skill `rust-fullstack` + gerbang versi Dioxus
Skill dengan pemicu actix/dioxus/rsx/cargo. Sebelum generate kode Dioxus: baca versi dari
`Cargo.lock` dan pakai API versi itu.

### F4 — Ukur ulang (di-pin) + regresi s01/s03/s19/s23

## Kriteria selesai
Skenario F0 lulus ≥ 2/3 di-pin atau naik jelas dari baseline; tanpa regresi; pytest lulus;
pemindaian proyek Rust user 0 temuan palsu.

## Status
- 1 Des 2026: rencana ditulis, F0 dimulai.
- 1 Des 2026: **F0 skenario selesai.** s25–s28 lulus `--self-check` (asli gagal, solusi lulus);
  6 varian curang ditolak di `test_evals.py` (state actix kedua, clone supaya compile, diskon
  f64/ceil, komponen tak dipasang di App, PPN per item, cast di backend saja).
  - **Jebakan penilai yang ditemukan:** target dir cargo dibagi antar-run + salinan workspace
    mempertahankan mtime (`copytree`/`copy2`) → cargo memakai artefak BASI dari run sebelumnya
    (solusi s26 sempat gagal dengan pesan varian clone). Semua penilai Rust sekarang `touch`
    sumber `.rs` di salinan hidden sebelum build. Berlaku juga untuk skenario cargo berikutnya.
  - Waktu hidden test dengan cache hangat: ±3–12 s per skenario; cold ±20 s (actix/dioxus).
  - Dioxus: `EventHandler::new` di luar runtime panic → test render lewat komponen harness.
  - pytest: gagal yang tersisa hanya `test_line_input.py` (sudah gagal sebelum revisi ini).
- 1 Des 2026: s29 (CLI native) ditambahkan setelah user menjawab arti "native"; self-check OK,
  3 varian curang ditolak (exit code disamakan, seri tak diurut nama, pakai clap). Pelajaran:
  test CLI yang menulis stdin wajib mengabaikan broken pipe (program boleh keluar duluan).
- **Baseline F0 s25–s28 (1 Des 2026, di-pin, n=2, setelah regrade):**

  | | s25 actix | s26 borrow | s27 Dioxus | s28 kontrak | Total |
  |---|---|---|---|---|---|
  | Ultra | 2/2 (27,14 tool) | 2/2 | **0/2** (33,32 tool, mentok 30 iterasi) | 1/2 (run #2 timeout 900 s) | 5/8 |
  | super-vl | 2/2 | 2/2 | 2/2 | 2/2 | 8/8 |

  Workspace: `/var/tmp/ajbot-eval/20261201-212819` (Ultra), `/var/tmp/ajbot-eval/20261201-222154` (super-vl).
  Hasil: `evals/results/20261201-*-rev8-baseline-*-regraded.json`.
  - **s26 awalnya 0/4 = penilai salah.** Hidden test menuntut urutan history `fulfill` mengikuti
    urutan item, padahal tidak disebut di prompt/doc; kedua model mengiterasi `order` (sah, tanpa
    clone). Dilonggarkan (dibanding setelah diurutkan) → regrade 4/4. Pelajaran lama terulang:
    buka workspace dulu sebelum percaya GAGAL.
  - **Ultra s27 gagal sah:** prompt menetapkan props `nights: u32` + state lokal, Ultra mengganti
    kontrak (`on_add_night: EventHandler<()>` / `nights: Signal<u32>`) → hidden test tak compile.
    Mengubah antarmuka yang ditetapkan user = masalah ketaatan spesifikasi, bukan pengetahuan Dioxus
    (API 0.6 dipakai dengan benar, `cargo test` lulus). Plus boros iterasi.
  - **Ultra s28 #2: kode BENAR (dinilai manual: hidden lulus, f64 0) tapi timeout** karena verifikasi:
    `cargo run -p backend &` menggantung 120 s (tool terminal menunggu walau ada `&`), POST curl ke
    localhost ditolak policy, lalu `cargo build --release` menghabiskan sisa waktu. Agent tidak
    tahu cara memverifikasi endpoint actix lewat `actix_web::test::init_service` + test.
  - Kesimpulan untuk F1–F3: pengetahuan bahasa bukan hambatan utama; yang gagal adalah
    (a) ketaatan pada antarmuka yang ditetapkan, (b) verifikasi server Rust (background process,
    test actix, jangan `--release`), (c) iterasi boros.
- **Baseline s29 (CLI native):** Ultra 1/1 (+1 ERROR provider, 0 tool; mentok 30 iterasi, 32 tool),
  super-vl 2/2 setelah regrade. Awalnya super-vl 0/2: satu-satunya assert yang gagal `--top 0`
  harus exit 2 — prompt tak menyatakan 0 tidak valid → asumsi penilai, diganti `--top -1`.
  Ketiga kalinya revisi ini penilai salah duluan; pola: assert yang tidak tertulis di prompt.
- Baseline selesai. Ringkasan: pengetahuan Rust/actix/Dioxus/std cukup di kedua model; kegagalan
  sah hanya Ultra s27 (ganti antarmuka) dan Ultra s28 #2 (timeout verifikasi). Ultra sering
  mentok 30 iterasi (s27 2×, s29) → efisiensi juga target.
- **F1 selesai (1 Des 2026):**
  - `tools/terminal_tools.py` `detach_background`: baris background berupa list/pipe
    (`&&`, `||`, `;`, `|`) dibungkus `{ …; } < /dev/null > .ajbot/bg-….log 2>&1 &`, termasuk
    yang sudah punya redirect di perintah terakhirnya. 3 test waktu nyata (dulu tertahan).
  - `tools/debug_tools.py` `cargo check`: dijalankan dari root `[workspace]` (bukan Cargo.toml
    terdekat) dengan `--workspace --keep-going`, `--offline` bila ada `Cargo.lock` (ulang online
    bila crate tak ada di cache). Error di anggota lain ditandai "↳ file ini lolos, tapi …";
    baris keterangan tidak dihitung sebagai temuan (hitungan pakai `[BUG]`).
  - **Validasi di proyek nyata user (0 tuduhan palsu, semua error asli dari cargo):**
    skyhotel — E0308 `shared` + frontend Dioxus 0.6 masih memakai `render!`/`Provider` (API lama);
    todo_rust — frontend 0.5 (`Routable` tak diimpor, `Signal<String>.trim()`, gloo `send`);
    toko-online-rust — `main.rs` tidak mendeklarasikan `mod models; mod handlers;`.
    Sebelum F1, code_check pada `backend/src/main.rs` hanya memeriksa crate backend → "bersih".
  - Clippy ditunda: baseline tidak menunjukkan kegagalan yang akan ditangkap clippy.
  - pytest: 769 passed; gagal hanya 4 test lama `test_line_input.py`.
- Berikutnya: F3 (skill rust-fullstack: verifikasi actix via `actix_web::test`, jangan `--release`,
  patuhi antarmuka/props yang ditetapkan, baca versi Dioxus di Cargo.lock) lalu F4 ukur ulang
  Ultra s27/s28/s29 + regresi. F2 (hipotesis E-code) prioritas lebih rendah: tidak ada kegagalan
  baseline yang disebabkan salah membaca error kompilasi.
- **F3 selesai (1 Des 2026):** bukan skill bertrigger, tapi blok mekanis `core/rust_context.py`
  (`rust_turn_block`) — prompt s27 tidak menyebut Rust/Dioxus sama sekali, jadi skill dari teks
  tak akan aktif. Blok dibaca dari Cargo.toml + Cargo.lock: anggota workspace, versi terkunci
  (actix/dioxus/dioxus-ssr/axum/tokio/…), aturan API Dioxus per versi (`render!` hilang di 0.6,
  terbukti dari error skyhotel), uji actix via `init_service`, uji render Dioxus via SSR + harness,
  larangan `--release` untuk verifikasi, satu test untuk banyak kasus (`CARGO_BIN_EXE_`), dan
  "nama/props/signature/format output dari user = kontrak". Dikirim sekali per sesi lewat
  `skill_state["sent"]` (kunci hash isi), tidak untuk kategori non-koding.
  Test `test_rust_context.py` (6), termasuk penjaga tidak membocorkan jawaban s25–s29.
  **Catatan jujur:** aturan "props = kontrak" lahir dari kegagalan Ultra s27, jadi kenaikan s27
  bukan bukti umum; skenario held-out belum ada.
- **Penilai s29 flaky (ditemukan saat F3):** tanpa tie-break, urutan HashMap acak membuat solusi
  salah lulus ±50%. Ditambah kasus 4 kategori seri × 3 proses (peluang lolos acak ≈ 1/24³).
  Baseline s29 di-regrade: tidak berubah.
- F4 berjalan: Ultra s27/s28/s29 n=2; regresi Ultra s25,s26,s01,s03,s19,s23 n=1; super-vl s25–s29 n=1.
