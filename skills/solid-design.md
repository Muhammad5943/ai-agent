---
name: solid-design
description: Prinsip S.O.L.I.D saat menulis/memperbaiki kode, dan cara berubah tanpa merusak fungsi lain
triggers: solid, srp, buat fungsi, bikin fungsi, buatkan fungsi, tulis fungsi, fungsi baru, buat kode, bikin kode, tulis kode, generate, generate kode, buatkan, bikinin, tambahkan, tambahin, implementasi, implementasikan, fitur baru, buat class, buat kelas, class baru, modul baru, module, refactor, refaktor, perbaiki, perbaikan, memperbaiki, benerin, betulkan, fixing, fix, bug, error, arsitektur, desain, coupling, dependency injection, testable, bisa diuji, unit test, maintenance, maintain, dirawat, regresi, regression, breaking change, jangan rusak, jangan merusak, signature, kontrak fungsi
always: false
---

Tulis setiap kode baru dan setiap perbaikan dengan dua asumsi ini: **fungsi yang Anda buat akan
diubah lagi nanti oleh orang yang tidak ingat konteks hari ini, dan fungsi lain di repo ini tidak
boleh ikut jadi korban.** S.O.L.I.D adalah alat untuk itu, bukan hiasan teori. Efek sampingnya
nyata: unit kecil dengan kontrak jelas cukup dipahami satu fungsi saja — tidak perlu membaca
seluruh file untuk mengubahnya dengan aman.

## Lima prinsip dalam bentuk keputusan konkret

**S — Single responsibility.** Satu fungsi/kelas punya satu alasan untuk berubah. Tanda
pelanggaran: namanya butuh kata "dan"; ada blok yang bisa diberi komentar judul; satu fungsi
mengambil data + mengolah + menyimpan/mencetak sekaligus. Pisahkan I/O dari logika — bagian logika
murni itulah yang bisa diuji tanpa jaringan, disk, atau model.

**O — Open/closed.** Menambah kasus baru sebaiknya dengan menambah kode, bukan menyunting cabang
yang sudah terbukti jalan. `if/elif` yang terus tumbuh berdasarkan satu nilai → pemetaan
`{jenis: handler}` plus satu jalur default. Tapi jangan membangun kerangka plugin untuk dua kasus:
patuhi rule of three (skill `optimal-code`) — abstraksi baru sah setelah pola benar-benar terulang
tiga kali.

**L — Liskov.** Implementasi/subclass wajib memenuhi kontrak induknya: tipe kembalian sama, syarat
input tidak dipersempit, tidak melempar exception baru yang tak diduga pemanggil. Aturan yang sama
berlaku untuk versi baru sebuah fungsi biasa: selama pemanggil lama masih ada, kontraknya tidak
boleh menyempit.

**I — Interface segregation.** Minta parameter seminimal mungkin — nilai yang benar-benar dipakai,
bukan objek besar "supaya lengkap". `def kirim(email: str)` lebih mudah dipakai dan diuji daripada
`def kirim(user)` yang hanya butuh satu field. Kelas dengan method yang sebagian implementasinya
`pass`/`NotImplementedError` adalah tanda interface-nya terlalu lebar.

**D — Dependency inversion.** Kode yang berisi aturan inti jangan memanggil langsung hal konkret
(klien HTTP, koneksi DB, jam sistem, `print`, `input`). Terima lewat parameter dengan default yang
wajar: `def proses(data, simpan=simpan_ke_disk)`. Inilah yang membuat fungsi bisa diuji tanpa mock
berlapis, dan yang membuat penggantian provider tidak menyentuh logikanya.

## Batas yang tidak boleh dilewati

SOLID melayani keterbacaan, bukan sebaliknya. Lapisan abstraksi tanpa pemakai kedua, interface
untuk satu implementasi, atau satu fungsi dipecah jadi lima demi "kerapian" adalah kerugian bersih:
lebih banyak yang harus dibaca, lebih banyak tempat bug bersembunyi. Kalau ragu, pilih bentuk
paling sederhana yang masih memisahkan I/O dari logika.

## Prosedur agar perubahan tidak merusak fungsi lain

1. **Petakan dampak sebelum mengubah.** `code_context` pada fungsi target, lalu baca daftar
   `caller`-nya. Kalau daftar itu kosong padahal fungsinya publik, `grep` namanya di repo —
   termasuk pemakaian sebagai string atau atribut (`getattr`, tabel handler, config).
2. **Utamakan perubahan aditif.** Urutan preferensi: tambah fungsi baru → tambah parameter opsional
   berdefault yang mempertahankan perilaku lama → baru terakhir mengubah signature atau nilai
   kembalian yang sudah dipakai.
3. **Kalau kontrak memang harus berubah, ubah semua pemanggilnya dalam pekerjaan yang sama.**
   Setengah jalan lebih buruk daripada belum mulai. Sebutkan daftar file yang tersentuh ke user.
4. **Satu perbaikan = satu sebab.** Jangan sekalian merapikan kode di sekitarnya saat memperbaiki
   bug; kalau nanti ada regresi, tidak ada yang bisa ditelusuri. Temuan lain cukup disebutkan.
5. **Ekstraksi harus setara.** Saat memecah fungsi, potongan yang dipindah memakai nama variabel
   dan urutan operasi yang sama, lalu fungsi lama memanggil yang baru. Refactor dan perubahan
   perilaku tidak boleh berada dalam satu langkah.
6. **Verifikasi sampai ke pemanggil, bukan hanya file yang diubah.** `code_check` pada file yang
   berubah → jalankan test yang relevan (seluruh berkas test terkait, bukan satu fungsi test) →
   jalankan minimal satu skenario nyata dari sisi pemanggil, mis. entry point atau perintah CLI.
   Belum ada bukti eksekusi = pekerjaan belum selesai.

## Saat melapor

Sebut prinsipnya hanya bila memang memengaruhi keputusan — mis. "penyimpanan dipisah dari
perhitungan supaya bisa diuji tanpa disk". Selalu sebutkan: fungsi/pemanggil mana yang ikut
tersentuh, dan mana yang sengaja dibiarkan apa adanya.
