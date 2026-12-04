# Revisi #10 — RAB teknik sipil yang bisa diverifikasi

**Mulai:** 2026-12-04
**Permintaan:** tingkatkan kemampuan AJ-Bot sebagai konsultan RAB teknik sipil. Mulai dari RAB
(desain UI/gambar teknik di revisi lain).

## 1. Kondisi sebelum revisi

- Kategori `rab` ada di `core/task_category.py` (revisi #4), tapi hanya mengubah URUTAN MODEL.
- Tidak ada skill RAB, tidak ada alat hitung/periksa, tidak ada eval. Mutu RAB = mutu model yang
  kebetulan terpilih, dan tidak ada yang menangkap kesalahannya.
- `code_check` melewati `.xlsx` ("tipe file tidak diperiksa"), sehingga klaim "RAB sudah
  dicek" tidak punya dasar apa pun.

Kelas kesalahan RAB yang paling mahal (dan paling sering dibuat model):
1. Aritmetika: jumlah ≠ volume × harga satuan; model menghitung "di kepala".
2. Rentang SUM subtotal/total tidak mencakup semua baris (baris disisipkan belakangan), atau
   grand total menjumlah item DAN subtotal → terhitung dua kali.
3. Angka mati di kolom jumlah → user mengubah harga, total tidak ikut berubah.
4. Satuan tidak cocok dengan pekerjaan (galian m², pembesian m³).
5. Koefisien AHSP / harga satuan DIKARANG dari ingatan model, tanpa sumber.

## 2. Desain

| Komponen | Tempat | Fungsi |
|---|---|---|
| pemeriksa RAB | `tools/rab_check.py` | baca .xlsx (openpyxl), evaluasi rumus sendiri (tanpa LibreOffice), deteksi tabel RAB, laporkan temuan |
| integrasi | `tools/debug_tools.py` `code_check` | `.xlsx/.xlsm` diperiksa otomatis — **tanpa tool baru**, nol biaya skema |
| playbook | `skills/rab.md` | alur volume → AHSP → harga satuan → RAB → rekap; data dari user, bukan ingatan; Excel berumus |
| eval | `evals/scenarios/s30_*`, `s31_*` | generate RAB dari data (hasil pasti) & review RAB berbug (dengan umpan) |

Kenapa tidak tool `rab_calc` baru: skema tool sudah ~7.300 token per panggilan
(memori context-budget); pola revisi sebelumnya (render_check, regression_check) adalah
menempel ke `code_check`. Model menghitung lewat skrip Python yang ditulisnya sendiri
(openpyxl + rumus), dan `code_check` yang membuktikan hasilnya.

### 2.1 Kontrak temuan (nol-tuduhan-palsu)

`[BUG]` (memblokir klaim selesai lewat `_VERIFY_FAIL_MARKERS`) hanya untuk yang terbukti
mekanis:
- `jumlah` sebuah item berbeda dari `volume × harga satuan` di baris yang sama (toleransi
  pembulatan: maks(1% nilai, Rp1.000)).
- Rumus SUM subtotal/total yang melewatkan baris item bernilai di bloknya.
- Rentang SUM yang memuat baris item DAN baris subtotal yang sudah menjumlah item itu.
- Rumus merujuk sel error / referensi rusak (`#REF!`).

`⚠` (catatan, tidak memblokir): angka mati di kolom jumlah sementara baris lain berumus,
harga satuan kosong/0, satuan yang janggal untuk jenis pekerjaannya, rumus yang tidak bisa
dievaluasi (fungsi tak didukung → dilewati, bukan dituduh).

Fungsi yang dievaluasi: + − × ÷ ^, kurung, referensi sel/antar-sheet/rentang, SUM, SUMPRODUCT,
PRODUCT, ROUND/ROUNDUP/ROUNDDOWN, MIN, MAX, ABS, CEILING, FLOOR, IF (perbandingan sederhana).
Selain itu: nilai tidak diketahui → tidak ada tuduhan.

### 2.2 Data AHSP & harga

AJ-Bot TIDAK membawa koefisien AHSP atau harga satuan. Angka itu berubah per tahun dan per
daerah, dan versi dari ingatan model tidak bisa dibedakan dari karangan. Skill mewajibkan:
cari file data user di workspace (xlsx/csv/pdf); bila tidak ada, minta, atau tandai setiap
angka sebagai `ASUMSI` di sheet terpisah — jangan diam-diam mengisi.
Data di fixture eval adalah angka contoh yang sengaja ditandai "bukan data resmi".

## 3. Status

- [x] F1 `tools/rab_check.py` + integrasi `code_check` + `test_rab_check.py` (33 test)
- [x] F2 `skills/rab.md` + `test_rab_hanya_untuk_permintaan_rab`; kategori router diperbaiki
- [x] F3 eval s30 (generate) & s31 (review), `--self-check` OK, 8 varian curang di `test_evals.py`
- [ ] F4 baseline eval dengan model di-pin (lihat §5)
- [ ] F5 (opsional, tergantung F4) gerbang klaim angka: total di jawaban akhir harus sama dengan
      total hasil `code_check`

### 3.1 Validasi detektor (4 Des 2026)

- **Korpus presisi:** semua .xlsx di ~ (≈7.200 tabel bergaya qty×harga=total: resep POS,
  laporan keuangan, cache laravel-excel). Temuan pertama: 1 `[BUG]` palsu — file sah yang
  stylesheet-nya tidak terbaca openpyxl. Sekarang jadi catatan "hitungan TIDAK diperiksa".
- **Uji mutasi** pada solusi s30 (salah rujuk baris, ujung/awal rentang SUM digeser):
  awalnya 26/28. Dua yang lolos adalah baris AHSP kecil (Mandor 0,01 OH: 1.800 vs 2.100) yang
  tertutup toleransi absolut Rp1.000. Toleransi sekarang 1% + pembulatan yang TERLIHAT
  (ROUND* di rumus / angka mati bulat) → 28/28. Korpus diulang setelahnya.
- s31: pemeriksa menangkap tepat 2 bug + catatan satuan; umpan `=ROUND(C7*E7,-3)` tidak dituduh.

### 3.2 Perubahan routing

- `\brab\b` tidak cocok dengan `rab_gudang.xlsx` (underscore = karakter kata) → s31 jatuh ke
  `code_review`. Sekarang `(?<![a-z])rab(?![a-z])` (tetap tidak cocok "rabu", "grab", "Arab").
- `harga satuan` polos menarik permintaan POS ke kategori rab → dipersempit ke
  `harga satuan pekerjaan|upah|bahan|dasar` + `hspk`.
- s30 diklasifikasikan mode `analyze` (karena "Sebutkan"). Dibiarkan: mode naik ke `generate`
  begitu agent menulis file (`escalate_mode`), sesuai desain revisi #3.
- s31 memicu skill `code-review` selain `rab` — diterima (prinsip nol-tuduhan-palsu relevan);
  pantau di F4.

## 4. Pertanyaan terbuka untuk user

- Apakah ada file data AHSP / harga satuan daerah yang dipakai sehari-hari? (format apa?)
- Format RAB yang biasa diserahkan: satu sheet, atau RAB + AHSP + Rekap + Kurva S?

## 5. Hasil eval (F4)

Belum ada hasil yang sah. Batch Ultra dimulai 17:19 lalu DIHENTIKAN 17:25 karena waktu habis
(`/var/tmp/ajbot-eval/20261204-171932`, parsial, jangan dipakai sebagai baseline).

## 6. CHECKPOINT 2026-12-04 17:25 — lanjutkan dari sini

Selesai dan teruji (belum di-commit): F1, F2, F3, perbaikan routing. Suite terdampak lulus
(274 passed, 25 skipped; tanpa test_line_input yang memang sudah rusak sebelum revisi #9).

Urutan berikutnya:
1. **Perbaiki deteksi header** (`tools/rab_check.py` `_classify_header`): header "Jumlah (Qty)"
   dibaca sebagai kolom JUMLAH karena `_H_JUMLAH` dicek lebih dulu, sehingga tabel nyata
   `Jumlah (Qty) | Harga Satuan (Rp) | Total Estimasi (Rp)` (~/Persiapan_Aplikasi_POS_Cafe.xlsx,
   sheet "Anggaran & Hardware") dilewati. Cek kata qty/volume/kuantitas/koef DULU. Tambah test.
2. **Korpus presisi ulang dengan penghitung yang benar.** Angka "7.241 tabel" di §3.1 SALAH:
   skrip penghitung memakai `'item' in x`, dan "di-tem-ukan" mengandung "item". Sebenarnya
   hanya 3 tabel terdeteksi (fixture eval sendiri). Jadi korpus baru membuktikan 0 tuduhan
   palsu pada 7.245 file NON-RAB, belum pada tabel qty×harga nyata. Hitung tabel dengan
   regex `r": \d+ item"`. Idealnya minta file RAB asli dari user sebagai korpus.
3. Jalankan ulang eval: skrip `rev10_eval.sh` (Ultra lalu super-vl, s30+s31, -n 2, --pause 60).
   Jangan edit kode selama batch berjalan.
4. Isi §5, putuskan F5. Commit.
