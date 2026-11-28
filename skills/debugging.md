---
name: debugging
description: Prosedur problem solving bug — reproduksi, buktikan akar masalah, pilih perbaikan dengan trade-off, eksekusi, verifikasi
triggers: error:, uncaught, panic, panicked, fatal error, is not a function, cannot read, is not defined, bug, error, errornya, debug, debugging, crash, traceback, stack trace, exception, gagal, failed, failing, broken, rusak, tidak jalan, ga jalan, gak jalan, nggak jalan, kenapa, why, tidak bekerja, hang, freeze, lambat sekali, salah hasil, unexpected, regression, regresi, test gagal, exit code, problem solving, troubleshoot, akar masalah, root cause, solusi, trade off, tradeoff
always: false
---

Aturan tunggal yang menentukan: **jangan mengubah satu baris kode pun sebelum Anda bisa
menjelaskan MENGAPA baris itu salah — dan sudah melihat bug itu gagal dengan mata sendiri.**
Perbaikan tanpa bukti sebab adalah tebakan; tebakan yang kebetulan lolos test kembali sebagai
bug lain.

## Alur kerja (jangan lompati langkah)

**0. Ingat dulu: `recall_bug_lessons`** dengan potongan error paling khas. Lihat skill
`debug-learning` untuk cara memakai hasilnya dan cara mencatat pelajaran di akhir.

**1. Pahami laporan.** Tulis satu kalimat: input/langkah apa → hasil apa yang terjadi → hasil
apa yang BENAR. Kalau "yang benar" tidak jelas dari laporan maupun kode, tanyakan ke user dulu.

**2. Reproduksi: `reproduce_bug` phase='before'.**
Buat test repro SEKECIL mungkin yang meng-assert perilaku yang BENAR (jadi ia merah selama bug
ada). Isi `expected_error` dengan potongan error/assert yang diharapkan — itu yang memastikan
merahnya karena bug, bukan karena import atau path yang salah. Untuk bug non-crash (hasil salah,
lambat, hang) assert nilainya atau batas waktunya. Hanya lanjut bila status
**BUG TERREPRODUKSI**. Status lain berarti repro-nya yang perlu diperbaiki, bukan kodenya.

**3. Lokalisasi — tentukan LAPISAN dulu, baru baris.**
Bug bisa tinggal di lapisan mana pun dari rantai ini:
`sumber → build/bundle → artefak yang disajikan → proses yang berjalan → dependensi & versinya
→ lingkungan (env, config, cwd) → data/state`.
Sebelum membaca logika, pastikan **kode yang Anda baca = kode yang benar-benar berjalan**:
bundle sudah di-rebuild? server sudah restart? proses mana yang memegang port itu? venv/
node_modules yang mana? versi library apa yang benar-benar termuat (bisa ada DUA)? Satu
perintah murah (`grep` di artefak build, `lsof -i :PORT`, `pip show`/`grep version
node_modules/x/package.json`, `curl` file yang disajikan) sering menghemat satu jam.

Lalu `analyze_traceback` untuk teks error (baca dari bawah ke atas). **Kalau semua frame ada
di dalam library/framework** dan kode proyek terlihat benar, curigai KONTRAK di perbatasan:
versi tidak cocok, dua salinan library, tipe/objek dari versi lain, konfigurasi build. Jangan
menulis ulang komponen yang tidak salah. Lalu `code_context` pada fungsi tersangka: kontraknya,
**siapa pemanggilnya**, apa yang dipanggilnya, titik keluar mana yang terpakai pada input
bermasalah. Untuk regresi, tanyakan "apa yang BERUBAH?": `git log -p <file>`, `git diff`,
lockfile, versi dependensi, config. Itu petunjuk tercepat.

**Riset web** (bila error dari dalam library/toolchain, pesannya asing, muncul setelah upgrade,
atau aturan dua kegagalan terpicu): `stackoverflow_search` / `github_issue_search` /
`google_search` → `fetch_url`. Kueri = bagian error yang stabil dalam tanda petik + library &
versi mayor, tanpa path/rahasia. Pesan yang sama ≠ penyebab yang sama: cocokkan konteks,
tanggal, dan versi dengan bukti Anda, lalu jadikan HIPOTESIS yang dicek lokal. Jangan
menempel perbaikan mentah. Detail: skill `web-debugging`.

**4. Hipotesis bersaing, minimal dua — lalu satu observasi yang membedakannya.**
"H1: X None karena cabang Y tidak mengisinya. H2: format data berubah sehingga kunci Z hilang."
Setiap hipotesis wajib menyebut **prediksi**: "kalau H1 benar, maka saya akan melihat ___".
Hipotesis yang tidak memprediksi apa pun tidak bisa diuji, jadi buang. Minimal satu hipotesis
harus dari lapisan di luar logika (build, versi, env, data). Urutkan menurut
(kemungkinan × murahnya diuji). Uji dengan cara termurah: baca kode → `grep` assignment → `python3 -c "..."`/`node -e`/`php -r`/`jshell`/`dart run` → print sementara →
test penuh. Bila lokasinya belum jelas, bisection: cek nilai di batas antar modul sampai ketemu
titik PERTAMA data mulai salah. Bila repro besar, kecilkan dengan **delta debugging**: buang
separuh input/kode/langkah, cek apakah masih gagal, ulangi sampai tersisa bagian minimal.
Bila ada versi yang jalan dan yang rusak, `git bisect`. Hipotesis yang terbantah dibuang,
jangan dipaksa. Kunci temuan penting (termasuk hipotesis yang terbantah) dengan `remember_fact`.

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
untuk cakupan terkait → `code_check`. Untuk UI/web, verifikasi di tempat user melihatnya:
rebuild, muat ulang halaman, baca console & network, bukan sekadar "build sukses".
Kalau BELUM TERPERBAIKI: revert tambalan yang terbukti salah, jangan menumpuk tambalan baru.

**Aturan dua kegagalan.** Dua perbaikan gagal berturut-turut = model mental Anda tentang
sistem SALAH, bukan kodenya yang kurang ditambal. BERHENTI mengedit. Tulis daftar asumsi
yang selama ini Anda pegang ("file ini yang dijalankan", "versi library X", "fungsi ini
dipanggil", "data berbentuk Y"), lalu buktikan SATU PER SATU dengan observasi, mulai dari
lapisan terbawah (lingkungan → versi → build → proses berjalan). Kembali ke langkah 3 dengan
hasilnya. Laporkan ke user bahwa Anda sedang memeriksa ulang asumsi, bukan menambal lagi.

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
Pengetahuan: dipakai / dicatat "<title>" lewat record_bug_lesson / tidak dicatat (alasan)
```
Jujur soal yang belum tuntas atau tidak bisa diuji.

**10. Belajar.** Bila bug baru atau butuh >2 hipotesis: `record_bug_lesson` (lihat skill
`debug-learning`). Hanya setelah TERVERIFIKASI.

## Anti-pola yang membatalkan pekerjaan Anda

- Mengedit kode produksi sebelum repro berstatus BUG TERREPRODUKSI.
- Menebak isi file alih-alih membacanya; menyebut baris yang belum pernah dibaca.
- Menambal gejala: `except: pass`, nilai default palsu, `if x is None: return`, retry tanpa
  alasan — kecuali itu opsi yang dipilih secara sadar di `fix_plan` dan diakui sebagai tambalan.
- **Mengubah atau melemahkan test supaya lulus.** Test hanya diubah bila test-nya sendiri yang
  salah, dan itu harus Anda katakan ke user.
- **Mengakali kode agar cocok dengan angka test.** Konstanta koreksi (`- 0.05`), offset, atau
  `if` khusus untuk input test. Bila rumus standar menghasilkan angka lain dari harapan test,
  kemungkinan test-nya yang salah: biarkan gagal dan laporkan kedua angka beserta perhitungannya.
- Opsi "trade-off" yang kekurangannya kosong atau dibuat-buat supaya rekomendasi terlihat bagus.
- Mengulang `edit_file` yang sama setelah gagal — baca ulang bagian file itu dulu.
- Menyatakan "sudah diperbaiki" tanpa phase='after' yang TERVERIFIKASI.
- Menyalahkan library sebelum membaca kode sendiri. Bug di kode Anda ~100x lebih mungkin.
  Tetapi "kode sendiri" termasuk cara Anda MEMASANG library: versi, cara memuat, config build.
- Mengedit sumber lalu menguji artefak lama (bundle tidak di-rebuild, server tidak restart,
  cache browser), lalu menyimpulkan "perbaikan tidak berhasil".
- Mengulang strategi yang sama untuk ketiga kalinya (lihat aturan dua kegagalan).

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
- **Artefak basi & duplikat**: bundle/dist lama, cache browser, `?v=` tidak berubah, dua
  salinan library (CDN + bundle, dua versi di node_modules), proses lama masih memegang port.
- **Frontend/web**: layar putih = cek console dulu; Promise tanpa `.catch`; CORS; path
  relatif salah; content-type salah dari server; data API berbentuk lain dari yang diasumsikan.
