---
name: rab
description: RAB & AHSP teknik sipil — volume, analisa harga satuan, rekap, Excel berumus, dan pembuktian hitungan lewat code_check
triggers: rab, rencana anggaran, anggaran biaya, ahsp, analisa harga satuan, harga satuan pekerjaan, hspk, boq, bill of quantit, estimasi biaya bangun, cost estimat, volume pekerjaan, volume beton, volume galian, volume bata, kurva s, rekap biaya, bouwplank, sloof, ring balok, plesteran, pembesian, bekisting, teknik sipil
always: false
---

RAB dipakai orang untuk mengeluarkan uang sungguhan. Satu baris yang terlewat dari subtotal
atau satu angka yang dihitung "di kepala" lebih merugikan daripada RAB yang terlambat.

## 1. Sumber angka — JANGAN mengarang

Ada tiga jenis angka. Masing-masing punya sumbernya sendiri:

| Angka | Sumber yang sah | Kalau tidak ada |
|---|---|---|
| Volume | gambar/denah/dimensi dari user → hitung dengan rumus yang ditulis | tanya dimensi; jangan menebak ukuran |
| Koefisien AHSP | file AHSP user (mis. lampiran Permen PUPR yang dipakai user) | tanya; atau tandai ASUMSI |
| Harga upah/bahan | daftar harga daerah dari user (HSPK/SHS/survei toko) | tanya; atau tandai ASUMSI |

- Cari dulu di workspace: `search_files`/`list_files` untuk `*.xlsx`, `*.csv`, `*.pdf` bernama
  ahsp/harga/hspk/shs/upah/bahan. Baca isinya sebelum memakai.
- Koefisien dan harga dari ingatan Anda tidak bisa dibedakan dari karangan. Kalau user
  meminta tetap jalan tanpa data: taruh SEMUA angka asumsi di sheet `Asumsi` (kolom: item,
  nilai, satuan, "ASUMSI — ganti dengan data resmi"). Rumus RAB merujuk sel di sheet itu,
  supaya user cukup mengganti satu tempat. Sebutkan hal ini di jawaban akhir.
- Jangan mencampur tahun/daerah harga tanpa menyebutnya.

## 2. Struktur RAB yang diperiksa code_check

Satu tabel per sheet dengan header persis berisi kata-kata ini (urutan bebas):
`No | Uraian Pekerjaan | Volume | Satuan | Harga Satuan (Rp) | Jumlah Harga (Rp)`
Untuk sheet AHSP: `Kode | Uraian | Satuan | Koefisien | Harga Satuan | Jumlah Harga`.

- Baris item: `Jumlah = volume × harga satuan` SEBAGAI RUMUS (`=C10*E10`), bukan angka.
- Harga satuan RAB merujuk ke sheet AHSP (`=AHSP!F24`), bukan disalin angkanya.
- Per bagian (I. Persiapan, II. Tanah, ...): baris `Jumlah I` = `=SUM(F6:F12)` yang mencakup
  SEMUA item bagian itu. Setelah menyisipkan baris, perluas rentangnya.
- Total = jumlah dari subtotal (`=F13+F25+...`), JANGAN `=SUM()` atas item DAN subtotal
  (terhitung dua kali).
- Setelah total: PPN (tulis tarifnya di label, mis. `PPN 11%`), lalu `Dibulatkan`.
  Overhead & keuntungan pelaksana bila diminta: dalam AHSP (per item), bukan dobel di rekap.
- Satuan: galian/urugan m³, beton cor m³, bekisting m², pembesian kg, plesteran/acian/cat/
  keramik m², kusen m³ atau m', pekerjaan lump sum `ls`.

## 3. Cara mengerjakan

1. Kumpulkan data (§1). Tulis daftar asumsi sebelum menghitung.
2. Hitung volume di skrip Python, satu fungsi per item dengan dimensi tertulis di komentar
   (mis. `galian = panjang_pondasi * lebar * dalam`). JANGAN menghitung di kepala atau
   di teks jawaban.
3. Tulis Excel dengan openpyxl memakai RUMUS (§2). Format angka `#,##0`, lebar kolom wajar,
   header tebal. Bila diminta PDF/kurva S, buat dari angka yang sama, bukan hitungan ulang.
4. `code_check(paths="rab.xlsx")`. Temuan `[BUG]` = hitungan salah: perbaiki lalu ulangi.
   Catatan `⚠` dinilai sendiri (mis. satuan janggal yang memang benar untuk kasus ini).
5. Jawaban akhir: kutip total dari baris "nilai dihitung ulang dari rumus" hasil
   code_check, bukan dari hitungan Anda sendiri. Sebutkan asumsi dan sumber harga.

## 4. Mereview RAB orang lain

Jalankan `code_check` pada file-nya dulu. Lalu laporkan hanya yang terbukti: baris yang
salah hitung, subtotal yang melewatkan baris, total dobel, satuan yang tidak masuk akal,
koefisien yang menyimpang dari file AHSP acuan user. Harga yang "terasa mahal" tanpa data
pembanding bukan temuan — sebut sebagai pertanyaan.
