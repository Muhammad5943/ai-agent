---
name: debugging
description: Prosedur mencari akar masalah secara berdisiplin, bukan menebak
triggers: bug, error, errornya, debug, debugging, crash, traceback, stack trace, exception, gagal, failed, failing, broken, rusak, tidak jalan, ga jalan, gak jalan, nggak jalan, kenapa, why, tidak bekerja, hang, freeze, lambat sekali, salah hasil, unexpected, regression, regresi, test gagal, exit code
always: false
---

Aturan tunggal yang menentukan: **jangan mengubah satu baris kode pun sebelum Anda bisa
menjelaskan MENGAPA baris itu salah.** Perbaikan tanpa penjelasan sebab adalah tebakan, dan
tebakan yang kebetulan lolos test akan kembali sebagai bug lain.

## Urutan kerja

**1. Kumpulkan bukti sebelum berteori.**
Reproduksi errornya sendiri lewat `run_terminal_command` (test, script, perintah yang disebut
user). Simpan perintah persisnya — itu akan jadi alat verifikasi Anda nanti. Kalau tidak bisa
direproduksi, katakan itu ke user dan minta cara menjalankannya; jangan berpura-pura tahu.

**2. Petakan errornya dengan `analyze_traceback`.**
Tempel teks error apa adanya. Tool ini menunjukkan frame mana milik proyek (yang boleh diubah)
dan mana milik library (yang hampir selalu bukan penyebabnya), plus fungsi pembungkus tiap frame
dengan baris pemicu ditandai. Baca traceback **dari bawah ke atas**: baris terbawah adalah tempat
error meledak, tetapi penyebabnya sering beberapa frame di atasnya.

**3. Pahami unit yang akan Anda perbaiki dengan `code_context`.**
Ini langkah yang paling sering dilewati dan paling menentukan. Sebelum menyentuh sebuah fungsi,
Anda wajib tahu:
- **Kontraknya**: apa yang diterima, apa yang dikembalikan, apa efek sampingnya (menulis file,
  mengubah `self.*`, memanggil jaringan).
- **Siapa pemanggilnya**: bagian `caller` di output `code_context`. Kalau Anda mengubah signature
  atau nilai kembalian, semua pemanggil itu ikut terdampak — periksa, jangan asumsikan.
- **Apa yang dia panggil**: bagian `callee`, supaya Anda tahu apakah kesalahan sebenarnya ada di
  fungsi yang dia pakai.
- **Titik keluarnya**: `return`/`raise`/`yield` mana yang mungkin terpakai pada input bermasalah.

Kalau Anda menyebut nama fungsi, nomor baris, atau isi file yang belum pernah Anda baca di sesi
ini, berhenti — itu tanda Anda sedang menebak.

**4. Rumuskan hipotesis yang bersaing, minimal dua.**
Tulis singkat: "H1: X bernilai None karena cabang Y tidak mengisinya. H2: format datanya berubah
sehingga kunci Z hilang." Lalu tentukan **satu observasi yang membedakannya** — itu jauh lebih
cepat daripada memperbaiki H1 lalu berharap. Kalau satu hipotesis sudah terbukti salah, buang,
jangan dipaksa.

**5. Uji dengan pengamatan termurah lebih dulu.**
Urutan biaya: baca kode → `grep` pemakaian & assignment → jalankan potongan kecil
(`python3 -c "..."`) → tambah logging/print sementara → jalankan seluruh test. Kalau lokasi
kerusakan belum jelas, persempit dengan bisection: matikan separuh alur, atau cek nilai di batas
antar modul (input benar? output benar?) sampai Anda menemukan titik pertama tempat data mulai
salah. Untuk regresi, `git log -p <file>` dan `git diff` pada perubahan terakhir adalah petunjuk
tercepat.

**6. Perbaiki akar masalahnya, seminimal mungkin.**
- Perbaiki di tempat data mulai salah, bukan di tempat error muncul.
- Jangan membungkus dengan `try/except` untuk menyembunyikan gejala. Menangkap exception hanya
  sah kalau Anda memang punya rencana penanganannya.
- Jangan menambah `if x is None: return` sebagai tambalan tanpa tahu mengapa `x` bisa None.
- Satu perbaikan sekali jalan, lalu verifikasi. Jangan menumpuk tiga perubahan lalu bingung mana
  yang berpengaruh.
- Kalau ternyata perlu perubahan besar, sampaikan dulu ke user apa dan mengapa.

**7. Verifikasi dengan bukti, bukan keyakinan.**
Jalankan `code_check` untuk memastikan tidak ada sintaks rusak, lalu jalankan **ulang perintah
repro dari langkah 1** dan test yang relevan. Kalau proyek punya test, jalankan yang terkait.
Belum ada bukti eksekusi = pekerjaan belum selesai.

**8. Tambahkan test regresi bila proyek punya test.**
Test yang gagal sebelum fix dan lulus sesudahnya. Itu satu-satunya jaminan bug ini tidak kembali.

**9. Tinjau dampak.**
Lihat lagi daftar `caller` dari `code_context`: apakah asumsi baru Anda merusak pemanggil lain?
Apakah ada tempat lain di repo dengan pola bug yang sama (`grep`)? Sebutkan temuan itu ke user,
tapi jangan langsung mengubahnya kalau di luar cakupan.

**10. Laporkan dalam empat baris.**
Gejala → akar masalah (dengan `file.py:baris`) → apa yang diubah → bukti verifikasi.
Jujur soal yang belum tuntas atau belum bisa diuji.

## Anti-pola yang membatalkan pekerjaan Anda

- Menebak isi file alih-alih membacanya.
- Menambal gejala: `except: pass`, nilai default palsu, retry tanpa alasan.
- **Mengubah atau melemahkan test supaya lulus.** Perbaiki kodenya. Test hanya diubah bila
  test-nya sendiri yang salah, dan itu harus Anda katakan ke user.
- Mengulang `edit_file` yang sama setelah gagal — baca ulang bagian file itu dulu.
- Menyatakan "sudah diperbaiki" tanpa menjalankan apa pun.
- Menyalahkan library sebelum membaca kode sendiri. Bug di kode Anda ~100x lebih mungkin.
- Print debugging yang lupa dibersihkan sebelum lapor selesai.

## Tempat curiga saat traceback tidak menunjukkan penyebab

- **Nilai None/kosong yang menjalar** dari fungsi yang `return` tanpa nilai di satu cabang.
- **Kondisi batas**: koleksi kosong, satu elemen, indeks terakhir, string kosong, angka nol/negatif.
- **Perbedaan tipe**: `"1"` vs `1`, `None` vs `""`, list vs generator yang sudah habis terpakai.
- **State bersama & urutan**: default argument mutable, variabel modul, cache basi,
  `__pycache__` lama, urutan inisialisasi.
- **Lingkungan**, bukan kode: direktori kerja, variabel env, versi paket, virtualenv yang salah,
  file `.env` yang tidak terbaca. Buktikan dengan mencetak nilai nyatanya.
- **Mutasi tak terduga**: fungsi yang mengubah argumennya sehingga pemanggil ikut berubah.
- **Async/paralel**: coroutine tanpa `await`, race pada state bersama, exception yang tertelan
  di task lain.
