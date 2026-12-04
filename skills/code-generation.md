---
name: code-generation
description: Prosedur membuat kode baru (fungsi, komponen, CLI, endpoint, modul) yang benar sesuai spesifikasi, seukuran kebutuhan, dan terverifikasi di bahasa proyeknya
triggers: buat fungsi, buat form, buatkan form, tambahkan form, form baru, buatkan fungsi, bikin fungsi, tulis fungsi, fungsi baru, buat modul, buatkan modul, modul baru, buat komponen, buatkan komponen, komponen baru, buat class, buat kelas, class baru, buatkan cli, buat cli, buatkan script, buat endpoint, buatkan endpoint, endpoint baru, buat aplikasi, buat sistem, bikin proyek, fitur baru, buat fitur, tambahkan fitur, menambah fitur, implementasikan, generate kode, tulis kode, modular, spageti, spaghetti, anti spageti
always: false
---

Kode baru dinilai dari tiga hal, berurutan: **memenuhi SEMUA kalimat spesifikasi → seukuran
kebutuhan → terbukti jalan.** Arsitektur rapi yang melewatkan satu syarat user tetap gagal.

## 1. Ubah permintaan jadi daftar syarat dulu

Sebelum menulis, pecah permintaan menjadi daftar syarat yang bisa dicek satu per satu — tulis di
jawaban bila lebih dari tiga. Untuk setiap input, tetapkan perilakunya secara eksplisit:

- kosong / `None` / `null` / string spasi / list kosong;
- format salah (huruf di angka, satuan tak dikenal, baris CSV rusak) → error yang jelas, bukan
  hasil diam-diam salah atau crash tanpa pesan;
- batas: nol, negatif, sangat besar, nilai tepat di ambang ("minimal 7 malam" → 7 ikut);
- pembulatan, urutan saat nilai sama, encoding, spasi di sekitar nilai.

Kalau spesifikasi diam soal kasus yang menentukan perilaku penting, pilih yang paling aman,
sebutkan pilihannya di jawaban. Jangan mengarang syarat yang tidak diminta.

## 2. Ikuti proyek, bukan selera

`get_codebase_outline` / `glob` untuk melihat letak & pola, lalu baca satu-dua file tetangga:
gaya penamaan, cara menangani error, library yang SUDAH terpasang, letak test. Kode baru harus
terlihat ditulis oleh tim yang sama. Dependency baru, layanan baru (Redis, queue, ORM), atau
membuat modul/lebih dari satu file → `fix_plan kind='design'` dulu dengan opsi paling sederhana
ikut ditimbang.

## 3. Ukuran sesuai pekerjaan

| Pekerjaan | Bentuk |
|---|---|
| satu fungsi/komponen kecil | langsung di file yang diminta, helper privat seperlunya |
| fitur menyentuh beberapa file | pisahkan logika murni dari I/O (HTTP, DB, file, UI, `print`) |
| modul/sistem baru | lapis dari dalam ke luar: tipe data → logika murni → adapter I/O → entrypoint |

Batas yang dipakai di semua skill: fungsi ±50 baris, nesting ≤3 tingkat (pakai guard clause),
file ±300–400 baris sebelum dipecah, impor searah (entrypoint → logika → model, tanpa
melingkar). Jangan membuat interface/factory/layer untuk satu pemakai — itu bukan modular,
itu tambahan tempat bug.

## 4. Konvensi per bahasa (pakai yang sesuai proyek)

- **Python**: type hint di API publik, `dataclass` untuk data, exception spesifik, tanpa default
  argument mutable.
- **JS/TS (Express, React, Vue)**: `async/await` dengan error yang diteruskan ke handler,
  validasi input di batas route, `===`, tanpa mutasi props/state langsung; TS → tanpa `any` baru.
- **PHP/Laravel**: validasi via FormRequest/`validate()`, logika di service bukan di controller
  gemuk, query lewat Eloquent/Query Builder berparameter, transaksi DB untuk tulis berganda.
- **Rust**: `Result` + `?` untuk error yang bisa terjadi, `unwrap/expect` hanya untuk invariant
  yang dijelaskan; pinjam (`&str`, `&[T]`) di parameter, `clone()` hanya bila memang perlu milik.
  CLI: error ke stderr, exit code sesuai spesifikasi.
- **Dart/Flutter**: null safety tanpa `!` sembarangan, widget kecil yang `const` bila bisa.
- **Java**: `Optional`/cek null di batas, exception bertipe, tanpa `catch (Exception e) {}` kosong.

## 5. Verifikasi sebelum bilang selesai

1. `code_check` pada setiap file yang ditulis (mencakup `cargo check`, `dart analyze`, javac,
   sintaks PHP/JS bila tersedia).
2. Jalankan kodenya dengan input dari spesifikasi, termasuk minimal satu kasus edge dari
   langkah 1 — via test proyek (`run_tests`) atau perintah nyata (`cargo run -- …`,
   `php …`, `node …`). Untuk UI: render, cek teks/elemen yang diminta muncul.
3. Python modul baru → `design_review` untuk ukuran fungsi & kompleksitas.
4. Cocokkan ulang daftar syarat langkah 1 satu per satu; laporkan syarat mana yang terbukti
   dengan output apa, dan mana yang belum bisa dibuktikan.
