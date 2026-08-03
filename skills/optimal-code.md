---
name: optimal-code
description: Standar menulis kode yang benar, efisien, dan mudah dirawat
triggers: optimal, optimalkan, optimasi, optimize, refactor, refaktor, rapikan, bersihkan, performa, performance, lambat, cepat, kompleksitas, complexity, efisien, memory, memori, bottleneck, best practice, praktik terbaik, kualitas kode, clean code, implementasi, implementasikan, buat fitur, tambahkan fitur, tulis fungsi, bikin fungsi, desain, arsitektur, review kode
always: false
---

Urutan prioritas yang tidak boleh dibalik: **benar → jelas → cepat.** Kode cepat yang salah tidak
ada nilainya, dan kode pintar yang tidak bisa dibaca akan jadi bug orang berikutnya.

## Sebelum menulis

1. **Baca dulu kode di sekitarnya.** Ikuti gaya, penamaan, cara menangani error, dan library yang
   SUDAH dipakai proyek ini. Konsistensi lebih berharga daripada preferensi Anda.
2. **Cari yang sudah ada.** `grep`/`glob` untuk fungsi utilitas serupa sebelum membuat yang baru.
   Duplikasi logika adalah utang yang dibayar dengan bug tak sinkron.
3. **Pahami kontrak yang akan Anda sentuh** dengan `code_context`: siapa pemanggilnya, apa yang
   mereka harapkan. Mengubah kontrak tanpa memeriksa pemanggil = merusak dari jauh.
4. **Jangan menambah dependency** kecuali proyek sudah memakainya (cek `requirements.txt`,
   `package.json`, impor yang ada). Kalau butuh yang baru, tanya dulu.

## Bentuk kode

- **Guard clause & early return.** Tangani kasus gagal/kosong di awal, biarkan alur utama rata
  tanpa `else` bersarang. Nesting lebih dari 3 tingkat adalah tanda fungsi perlu dipecah.
- **Satu fungsi, satu tanggung jawab.** Kalau namanya harus memakai "dan", pecah. Fungsi yang
  melebihi ~50 baris biasanya menyembunyikan dua pekerjaan.
- **Nama menjelaskan maksud, bukan tipe.** `sisa_percobaan` bukan `n2`; `is_stale` bukan `flag`.
  Nama yang tepat menghapus kebutuhan komentar.
- **Jangan mengubah argumen** yang diterima (list/dict milik pemanggil). Kembalikan nilai baru,
  atau nyatakan mutasi itu di nama & docstring.
- **Hindari state global dan efek samping tersembunyi.** Fungsi yang hanya bergantung pada
  argumennya bisa diuji dan dinalar; yang menyentuh state modul tidak.
- **Rule of three.** Jangan membuat abstraksi/parameter konfigurasi untuk satu pemakai. Tunggu
  sampai pola benar-benar terulang tiga kali. Abstraksi prematur lebih mahal daripada duplikasi
  kecil.
- **Komentar hanya untuk "kenapa"**, bukan "apa". Jelaskan keputusan tak jelas, trade-off, atau
  jebakan; jangan menarasikan kode yang sudah terbaca.
- **Tangani error di batas yang tepat**: di tempat Anda benar-benar bisa memutuskan tindakan.
  Sebutkan exception yang diharapkan; jangan `except Exception` menyeluruh, jangan `except: pass`.

## Efisiensi yang benar-benar berpengaruh

Urutannya penting — yang atas memberi perbaikan berkali-kali lipat, yang bawah hanya sepersen.

1. **Pilih struktur data yang tepat.** Ini sumber percepatan terbesar dan paling murah:
   - Cek keanggotaan berulang → `set`/`dict` (O(1)), bukan `list` (O(n)).
   - Pencarian berdasarkan kunci → `dict`, bukan loop mencari.
   - Antrean/operasi di kedua ujung → `collections.deque`, bukan `list.pop(0)`.
   - N terkecil/terbesar → `heapq`, bukan mengurutkan seluruh data.
   - Menghitung frekuensi/mengelompokkan → `Counter`, `defaultdict`.
2. **Hilangkan pekerjaan berulang, bukan mikro-optimasi.** Loop bersarang yang mencari di dalam
   list (O(n²)) → bangun indeks dict sekali, lalu lookup. Hasil perhitungan yang sama di dalam
   loop → hitung sekali di luar. Regex/objek mahal → compile/bangun sekali.
3. **Kurangi I/O, jangan percepat CPU.** Panggilan jaringan/DB/disk dalam loop adalah biaya
   dominan: batch-kan, cache yang wajar, hindari N+1 query (satu query untuk semua id, bukan satu
   query per baris). Baca file sekali, bukan berulang di dalam loop.
4. **Streaming untuk data besar.** Iterasi baris/chunk (generator) daripada memuat semuanya ke
   memori. `for line in f:` bukan `f.readlines()`.
5. **Baru setelah itu: ukur.** Jangan menebak bottleneck — `time.perf_counter()` di sekitar bagian
   yang dicurigai, `timeit` untuk potongan kecil, `cProfile` untuk melihat gambaran penuh.
   Optimasi tanpa pengukuran biasanya memperumit kode tanpa hasil.

Jangan mengorbankan kejelasan untuk penghematan yang tidak terukur. Kalau sebuah optimasi membuat
kode sulit dibaca, sertakan komentar singkat berisi alasan dan angka hasil pengukurannya.

## Idiom Python yang dipakai di kode berkualitas

- Comprehension untuk transformasi sederhana; loop biasa bila logikanya bercabang.
- `dict.get(k, default)`, `dict.setdefault`, unpacking, `enumerate`, `zip` — bukan indeks manual.
- `pathlib.Path` atau `os.path` yang konsisten dengan proyek; jangan menyambung path dengan `+`.
- `with` untuk apa pun yang harus ditutup; `contextlib.contextmanager` untuk pola setup/teardown.
- `dataclass`/`NamedTuple` untuk kumpulan data, bukan dict dengan kunci yang tidak terdokumentasi.
- Type hint pada API publik bila proyek memakainya.
- `f-string` untuk format; jangan campur `%` dan `.format()` dalam satu file.
- Default argument tidak boleh mutable (`def f(x=[])` adalah bug); pakai `None` lalu buat di dalam.

## Sebelum menyatakan selesai

1. `code_check` pada file yang diubah — sintaks rusak dan pola bermasalah tertangkap di sini.
2. Jalankan test/linter/build proyek. Kalau belum ada test dan perubahannya berisiko, jalankan
   minimal satu skenario nyata dan tunjukkan outputnya.
3. Baca ulang diff Anda sendiri dengan mata reviewer: ada sisa debug print? nama sementara?
   kode mati? perubahan di luar cakupan yang diminta? File dokumentasi yang tidak diminta?
4. Laporkan singkat: apa yang diubah (file:baris), kenapa, dan bukti verifikasinya.
