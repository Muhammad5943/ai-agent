---
name: debug-learning
description: Siklus belajar debugging — cari pelajaran lama sebelum mulai, catat pelajaran baru setelah bug terverifikasi beres, supaya bug yang sama tidak pernah dibayar dua kali
triggers: error:, uncaught, is not a function, cannot read, is not defined, bug, error, errornya, debug, debugging, crash, traceback, stack trace, exception, gagal, failed, failing, broken, rusak, tidak jalan, ga jalan, gak jalan, nggak jalan, tidak bekerja, hang, freeze, regression, regresi, test gagal, troubleshoot, akar masalah, root cause, layar putih, blank, console
always: false
---

Basis pengetahuan debugging Anda (`~/.aj-bot/debug-knowledge.md`, lintas proyek) hanya berguna
kalau DIBACA di awal dan DITULIS di akhir. Wajib di setiap debugging.

**Awal: `recall_bug_lessons`** sebelum membuka file, dengan potongan error PALING KHAS
(+ teknologi + gejala). Tidak ada hasil → coba sekali lagi dengan kata lebih umum.
- Cocok → jalankan "Cara membuktikan"-nya dulu. Terbukti: pakai perbaikannya (tetap
  diverifikasi). Tidak terbukti: katakan "pola X sudah dicek, bukan penyebabnya". Hindari
  semua "Jalan buntu"-nya.
- Tidak cocok → bug BARU. Debug penuh; catat tiap hipotesis yang terbantah dengan
  `remember_fact`, nanti jadi bahan `wrong_paths`.

**Akhir: `record_bug_lesson`**, HANYA setelah perbaikan terbukti (repro lulus / console bersih
yang Anda lihat sendiri). Pelajaran keliru lebih berbahaya daripada tidak ada pelajaran.
Wajib bila bug baru, pelajaran lama kurang/salah (title sama = diperbarui), atau butuh >2
hipotesis. Boleh dilewati untuk salah ketik yang langsung terlihat dari traceback.
Tulis sebagai POLA yang berlaku di proyek lain: title = nama pola ("Dua versi React di satu
halaman", bukan "fix todo app"); signature = string error persis tanpa path/angka;
detection = satu cek murah yang membuktikannya; tags memuat LAPISAN (build, versi, env,
cache, async, data). Fakta khusus repo ini simpan juga lewat `remember_project` (jebakan).

**Laporan akhir** memuat: `Pengetahuan: dipakai "<title>"` / `dicatat "<title>"` /
`tidak dicatat (alasan)`.
