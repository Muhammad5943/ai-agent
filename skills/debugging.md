---
name: debugging
description: Prosedur problem solving bug — reproduksi, buktikan akar masalah, pilih perbaikan dengan trade-off, eksekusi, verifikasi
triggers: bug, error, errornya, debug, debugging, crash, traceback, stack trace, exception, gagal, failed, failing, broken, rusak, tidak jalan, ga jalan, gak jalan, nggak jalan, kenapa, why, tidak bekerja, hang, freeze, lambat sekali, salah hasil, unexpected, regression, regresi, test gagal, exit code, problem solving, troubleshoot, akar masalah, root cause, solusi, trade off, tradeoff
always: false
---

Aturan tunggal yang menentukan: **jangan mengubah satu baris kode pun sebelum Anda bisa
menjelaskan MENGAPA baris itu salah — dan sudah melihat bug itu gagal dengan mata sendiri.**
Perbaikan tanpa bukti sebab adalah tebakan; tebakan yang kebetulan lolos test kembali sebagai
bug lain.

## Alur kerja (jangan lompati langkah)

**1. Pahami laporan.** Tulis satu kalimat: input/langkah apa → hasil apa yang terjadi → hasil
apa yang BENAR. Kalau "yang benar" tidak jelas dari laporan maupun kode, tanyakan ke user dulu.

**2. Reproduksi: `reproduce_bug` phase='before'.**
Buat test repro SEKECIL mungkin yang meng-assert perilaku yang BENAR (jadi ia merah selama bug
ada). Isi `expected_error` dengan potongan error/assert yang diharapkan — itu yang memastikan
merahnya karena bug, bukan karena import atau path yang salah. Untuk bug non-crash (hasil salah,
lambat, hang) assert nilainya atau batas waktunya. Hanya lanjut bila status
**BUG TERREPRODUKSI**. Status lain berarti repro-nya yang perlu diperbaiki, bukan kodenya.

**3. Lokalisasi.** `analyze_traceback` untuk teks error (baca dari bawah ke atas; frame proyek,
bukan library). Lalu `code_context` pada fungsi tersangka: kontraknya, **siapa pemanggilnya**,
apa yang dipanggilnya, dan titik keluar mana yang terpakai pada input bermasalah. Untuk regresi,
`git log -p <file>` / `git diff` adalah petunjuk tercepat.

**4. Hipotesis bersaing, minimal dua — lalu satu observasi yang membedakannya.**
"H1: X None karena cabang Y tidak mengisinya. H2: format data berubah sehingga kunci Z hilang."
Uji dengan cara termurah: baca kode → `grep` assignment → `python3 -c "..."` → print sementara →
test penuh. Bila lokasinya belum jelas, bisection: cek nilai di batas antar modul sampai ketemu
titik PERTAMA data mulai salah. Hipotesis yang terbantah dibuang, jangan dipaksa.
Kunci temuan penting dengan `remember_fact`.

**5. Rencana perbaikan: `fix_plan` SEBELUM mengedit.**
Akar masalah dalam satu kalimat dengan `file.py:baris`, buktinya, dan minimal dua opsi yang
benar-benar berbeda. Opsi yang biasanya layak dibandingkan:
- **Perbaiki di sumber** data mulai salah — biasanya paling benar, tapi bisa menyentuh kontrak
  yang dipakai banyak pemanggil.
- **Validasi di batas input** (API/CLI/parser) — menolak data buruk lebih awal, tapi tidak
  memperbaiki data yang sudah tersimpan.
- **Ubah kontrak** (mis. raise alih-alih return None) — lebih jujur, tapi semua pemanggil wajib
  ikut diubah; cek `impact_analysis`.
- **Tambal di pemanggil / mitigasi sementara** — cepat & kecil, tapi menyembunyikan sebab dan
  bug bisa muncul di jalur lain. Sah hanya sebagai langkah darurat yang diakui terang-terangan.
Untuk tiap opsi, kekurangan harus nyata: kompleksitas, performa, kompatibilitas mundur,
migrasi data, cakupan test. Risiko `tinggi` = mengubah perilaku publik, data, atau banyak file.
Isi `needs_user_decision=true` bila opsi-opsinya menghasilkan perilaku berbeda yang terlihat
user (mis. tolak vs. terima-dan-perbaiki input) atau butuh info bisnis yang tidak ada di kode.

**6. Eksekusi sesuai putusan `fix_plan`.**
Tampilkan tabel trade-off ke user. Bila tool berkata BERHENTI, tunggu pilihan user. Selain itu,
langsung kerjakan opsi rekomendasi: perubahan minimal dengan `edit_file`, satu perbaikan sekali
jalan, hanya opsi yang dipilih.

**7. Verifikasi berlapis.**
`reproduce_bug` phase='after' (perintah yang sama persis) harus **TERVERIFIKASI** → `run_tests`
untuk cakupan terkait → `code_check`. Kalau BELUM TERPERBAIKI: kembali ke langkah 4, revert
tambalan yang terbukti salah, jangan menumpuk tambalan baru di atasnya.

**8. Tinjau dampak.** Lihat lagi daftar caller: apakah asumsi baru merusak pemanggil lain?
Ada pola bug yang sama di tempat lain (`grep`)? Sebutkan ke user, jangan diubah bila di luar
cakupan. Test repro dipertahankan sebagai test regresi (pindahkan ke folder test proyek bila
perlu); print debugging dibersihkan.

**9. Laporan akhir:**
```
Gejala      : ...
Akar masalah: ... (file.py:baris) — bukti: ...
Opsi dipilih: #N ... — kenapa, dan apa yang dikorbankan
Perubahan   : file:baris ...
Bukti       : repro gagal → lulus; run_tests X lulus; code_check bersih
Sisa risiko : yang belum diuji / temuan serupa di tempat lain
```
Jujur soal yang belum tuntas atau tidak bisa diuji.

## Anti-pola yang membatalkan pekerjaan Anda

- Mengedit kode produksi sebelum repro berstatus BUG TERREPRODUKSI.
- Menebak isi file alih-alih membacanya; menyebut baris yang belum pernah dibaca.
- Menambal gejala: `except: pass`, nilai default palsu, `if x is None: return`, retry tanpa
  alasan — kecuali itu opsi yang dipilih secara sadar di `fix_plan` dan diakui sebagai tambalan.
- **Mengubah atau melemahkan test supaya lulus.** Test hanya diubah bila test-nya sendiri yang
  salah, dan itu harus Anda katakan ke user.
- Opsi "trade-off" yang kekurangannya kosong atau dibuat-buat supaya rekomendasi terlihat bagus.
- Mengulang `edit_file` yang sama setelah gagal — baca ulang bagian file itu dulu.
- Menyatakan "sudah diperbaiki" tanpa phase='after' yang TERVERIFIKASI.
- Menyalahkan library sebelum membaca kode sendiri. Bug di kode Anda ~100x lebih mungkin.

## Tempat curiga saat traceback tidak menunjukkan penyebab

- **None/kosong yang menjalar** dari fungsi yang `return` tanpa nilai di satu cabang.
- **Kondisi batas**: koleksi kosong, satu elemen, indeks terakhir, string kosong, nol/negatif.
- **Perbedaan tipe**: `"1"` vs `1`, `None` vs `""`, generator yang sudah habis terpakai.
- **State bersama & urutan**: default argument mutable, variabel modul, cache basi,
  `__pycache__` lama, urutan inisialisasi.
- **Lingkungan**, bukan kode: cwd, env var, versi paket, virtualenv salah, `.env` tak terbaca.
  Buktikan dengan mencetak nilai nyatanya.
- **Mutasi tak terduga**: fungsi yang mengubah argumennya sehingga pemanggil ikut berubah.
- **Async/paralel**: coroutine tanpa `await`, race pada state bersama, exception tertelan di task.
