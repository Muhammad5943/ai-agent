---
name: code-review
description: Review kode & mencari bug tanpa tuduhan palsu — klaim runtime dibuktikan dengan menjalankan baris aslinya sebelum ditulis
triggers: review, code review, tinjau, sebelum merge, sebelum saya merge, pull request, pr ini, sebutkan bug, cari bug, temukan bug, bug yang ada, audit kode
always: false
---

Tuduhan bug yang salah lebih mahal daripada bug yang terlewat: user akan "memperbaiki" kode
yang sudah benar, dan berhenti memercayai review berikutnya.

**Sebelum menulis temuan yang menyebut nilai runtime** (NaN, undefined, null, None, error,
throw, hasil hitungan salah), jalankan dulu baris ASLINYA dengan input yang Anda tuduhkan:
`node -e "…; console.log(v)"`, `python3 -c "…"`, `php -r "…"`. Salin ruas kanan baris itu
utuh — `||`, `??`, nilai default, dan guard di sekitarnya ikut dievaluasi lebih dulu.
Menjalankan potongan yang Anda susun sendiri (mis. `total / count` padahal kodenya
`total / (count || 1)`) tidak membuktikan apa pun.

- Klaim yang terbantah JANGAN ditulis sama sekali — jangan tulis lalu diralat di bawah;
  user membaca jawaban dari atas.
- Klaim yang tidak bisa dijalankan ditandai "dugaan", bukan fakta.
- Komentar `TODO`/`FIXME`/`HACK` di kode adalah klaim orang lain, bukan bukti. Verifikasi.
- Verifikasi tanpa jejak di repo: ekspresi murni lewat `-e`/`-c`, bukan install/file baru.

**Format temuan**, diurutkan dari yang paling parah:
`file:baris` — masalahnya, input konkret yang memicunya, dampaknya, saran perbaikan.
Pisahkan "nit" (gaya, penamaan) dari bug nyata. Jangan mengisi daftar dengan temuan bernilai
rendah (docstring, panjang pesan error) — recall pada bug nyata lebih penting dari jumlah.
