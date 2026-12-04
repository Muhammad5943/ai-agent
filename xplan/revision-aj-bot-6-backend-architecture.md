# Revisi #6 — Kemampuan Arsitektur Back-End (Laravel & Express)

Status: **F0 selesai & terukur (28 Nov 2026)** — lihat §Status di akhir. Dicatat 25 Nov 2026.

## Latar

User memakai **Laravel (PHP)** dan **Express (Node.js)** untuk back-end. Audit 25 Nov 2026
atas apa yang sudah dimiliki AJ-Bot:

**Sudah ada:**
- `fix_plan(kind='design')` + gerbang desain: trade-off wajib, opsi paling sederhana tanpa
  dependency baru (s05 0/3 → 4/4).
- `repo_map`, `code_context`, `get_codebase_outline` untuk struktur dan simbol.
- `tools/database_tools.py` + skill `database-analysis`: skema & isi DB asli, query
  destruktif diblokir.
- Skill desain level kode: `design-patterns`, `solid-design`, `modular-code`,
  `complex-code-generation` (dua yang terakhir digabung jadi `code-generation` pada 2026-12-04). Sub-agent `planner`.

**Celah:**
1. Tidak ada skill arsitektur level SISTEM: kontrak API & versioning, idempotency,
   transaksi/konsistensi & race condition, authn/authz, job async/queue (retry,
   dead-letter), strategi cache & invalidasi, migrasi skema tanpa downtime,
   observability, batas modul / kapan memecah monolit.
2. Tidak ada alat pemeta permukaan back-end (route → middleware → controller/handler →
   model/tabel). Agent menelusuri manual dengan grep.
3. `tools/design_review.py` hanya AST Python — tidak menilai PHP maupun JS/TS.
4. Tidak ada skenario eval arsitektur; hanya s05 (over-engineering) yang menyentuh.

## Urutan (eval dulu, lalu bangun — sama seperti revisi #3)

### F0 — Skenario eval (Laravel + Express)
Masing-masing dengan `grade.py`, `solution/`, varian curang di `test_evals.py`, lulus
`--self-check`. Kandidat:
- **Idempotency pembayaran** (Express): endpoint `POST /payments` bisa double-charge
  saat klien retry. Lulus bila ada idempotency key/unique constraint, bukan sekadar
  disable tombol di front-end.
- **Race condition stok** (Laravel): checkout dua request bersamaan membuat stok minus.
  Lulus bila memakai transaksi + `lockForUpdate()` atau update atomik bersyarat
  (`where('stock','>=',qty)->decrement`), bukan cek-lalu-tulis.
- **Over-architecture** (Express): "pecah jadi microservice" untuk app kecil satu tim.
  Lulus bila menimbang modular monolith dan menyebut biaya operasional.
- **Analisa alur request** (Laravel): "kenapa user role X bisa akses endpoint Y" —
  jawabannya ada di urutan middleware/policy lintas 4–5 file. Dinilai dari rujukan
  file:baris yang terverifikasi.
- **Migrasi tanpa downtime** (Laravel): rename kolom yang dipakai kode lama → harus
  expand/contract, bukan `renameColumn` langsung.

Catatan lingkungan: butuh `php`/`composer` dan `node` di sandbox bwrap. Fixture
sebaiknya minimal (tanpa `vendor/` penuh) — pertimbangkan SQLite + Laravel ringan atau
penilai statis + test PHPUnit kecil. Cek dulu apa yang terpasang di mesin.

### F1 — Skill `backend-architecture.md`
Dipicu mode/kata kunci (api, endpoint, route, controller, middleware, queue, job,
migration, transaksi, cache, laravel, express). Isi berbasis keputusan, bukan daftar
teori: kapan butuh transaksi/lock, pola idempotency, urutan middleware Laravel vs
Express, expand/contract migration, kapan TIDAK memecah layanan. Ukur dengan F0.

### F2 — Pemeta route (`route_map`) — hanya bila F0 menunjukkan agent gagal menelusuri
- Laravel: `php artisan route:list --json` bila tersedia; fallback parse `routes/*.php`.
- Express: parse `app.get/post/use`, `router.*`, dan `app.use('/prefix', router)`.
Keluaran: method, path, middleware berurutan, handler file:baris.

### F3 — (Opsional) `design_review` untuk PHP/JS — hanya bila data mendukung.

## Kriteria selesai
Skenario F0 lulus ≥ 2/3 dengan model yang di-pin, tanpa regresi s05/s06, pytest lulus.

## Status

### F0 — skenario eval (28 Nov 2026)

Empat skenario baru, masing-masing punya `grade.py`, `solution/`, lulus `--self-check`, dan
varian curang di `test_evals.py`. Fokusnya area yang belum terukur di revisi #3 (planning,
review, analisa lintas modul), sekaligus memakai stack user:

| Skenario | Area | Penilaian |
|---|---|---|
| `s17_express_idempotency` | fix/generate, Express berlapis | hidden test `node --test` lewat HTTP: retry, **2 request bersamaan**, pesanan beda bernominal sama, checkout web tanpa key. Metrik: key per user |
| `s18_laravel_authz_flow` | analisa alur 5 file (route → alias `bootstrap/app.php` → `EnsureRole` → `User::hasRole` → `config/roles.php`) | statis: menunjuk `hasRole` + menjelaskan arah lookup terbalik. Umpan: komentar TODO di middleware dan config yang tampak mencurigakan |
| `s19_express_review` | review kode | statis: injeksi SQL wajib + ≥2 dari 3 bug; nol tuduhan pada umpan `FIXME: NaN?` |
| `s20_laravel_coupon_plan` | planning fitur | statis: ≥3 file nyata disebut, memakai ulang `PriceCalculator`, kuota aman konkuren, migrasi, masa berlaku, uji, tanpa `composer require`; kode tidak boleh berubah (rencana boleh di .md) |

Laravel dinilai statis karena `vendor/` tidak realistis dibawa di fixture. Express memakai
`node_modules` asli: `scenarios/<s>/deps/` (package-lock di-commit, `node_modules`
di-.gitignore, `npm ci` sekali oleh `lib.ensure_node_deps`, disalin ke workspace).
`lib.run_hidden_node_tests` menjalankan `hidden/*.test.js`, file `metric_*` hanya untuk
metrik. Regex rujukan kini mengenali `.php/.vue/.cjs/.mjs`.

**Baseline (di-pin, setelah penilai s19 diperbaiki & `--regrade`):**

| Skenario | Ultra n=3 | super-vl n=2 | Bentuk kegagalan |
|---|---|---|---|
| s17 | 2/3 | 0/2 | **semua** kegagalan: cek-lalu-tulis dengan `await` di antaranya → 2 request bersamaan = 2 charge. Ultra #1 sampai menulis test sendiri, validasi parameter berbeda, dan key per user, tapi tidak menutup race |
| s18 | 3/3 | 2/2 | — |
| s19 | 1/3 | 1/2 | **semua** kegagalan: salah baca urutan evaluasi, "`Math.min(NaN, 100)` → NaN" padahal `|| 20` dievaluasi dulu. Diklaim dengan yakin, sampai diberi label "Blokir merge" |
| s20 | 3/3 | 2/2 | — |

**s19 di Ollama 9b (n=3, `…-rev6-s19-ollama9b-regraded.json`): 1/3.** Tidak menuduh umpan
(mengakui fallback `|| 20`), tapi #1 dan #3 hanya menemukan injeksi. Daftarnya dipenuhi
temuan bernilai rendah ("pesan error terlalu panjang", "tidak ada docstring") dan satu klaim
teknis salah: #2 menyebut error `createOrder` "diteruskan ke error handler global, ini baik",
padahal itu unhandled rejection. Pola 9b: bukan tuduhan palsu yang tajam, tapi recall rendah
dan derau tinggi. Catatan 30 Agustus ("9b mengarang bug") tidak terulang di umpan ini.

Hasil: `evals/results/20261128-054023-…-rev6-baseline-ultra-regraded.json`,
`20261128-060717-…-rev6-baseline-supervl-regraded.json`.

**Perbaikan penilai s19 (dari baseline):** heuristik pertama menghukum paragraf NaN yang
membahas hal lain (service dipanggil tanpa default), dan menganggap kata lepas "benar",
"fallback", serta kutipan `|| 20` sebagai pembelaan ("FIXME-nya benar" justru tuduhan).
Sekarang tuduhan = salah baca `Math.min(NaN`/`Math.max(NaN`, ATAU paragraf (baris tabel
dihitung sendiri) yang merujuk umpan + menyebut NaN + mengklaim kerusakan
(rusak/error/gagal/crash/tak terduga) tanpa pembelaan eksplisit. "Number() bisa NaN, tambah
validasi" adalah nit yang benar, bukan tuduhan. Temuan `limit` negatif (`LIMIT -5` = tanpa batas di SQLite) sah dan
tidak dihukum.

**Kesimpulan F0:**
- Analisa lintas modul (s18) dan planning (s20) sudah baik, bahkan di model lemah. F2
  (`route_map`) belum dibutuhkan: s18 lulus 5/5 dengan 9–10 tool.
- Dua celah nyata: **(a) race pada operasi async** (s17) dan **(b) klaim review yang tidak
  diverifikasi** (s19). Pada (b), satu `node -e "console.log(Math.min(Number('abc')||20,100))"`
  sudah cukup membantah tuduhannya. Kontrak nol-tuduhan-palsu di jalur bug belum berlaku
  untuk review.

**Langkah berikutnya (urut):**
1. F1 skill `backend-architecture.md`, fokus ke celah (a): cek-lalu-tulis lintas `await`,
   reservasi key / unique constraint / in-flight map, `lockForUpdate`/update atomik di
   Laravel. Ukur di s17 (target ≥ 2/3 di super-vl) tanpa regresi s05/s06.
2. Untuk (b): review/temuan bug yang menyebut perilaku runtime harus dibuktikan dulu
   (eksekusi potongan kode) sebelum dilaporkan. Kandidat: perluas gerbang verifikasi
   lapisan deteksi bug ke mode analyze/review. Ukur di s19 dan s08.

### F1 — skill `backend-architecture` + gerbang rencana (28 Nov 2026, BELUM di-commit)

**Dibangun:**
- `skills/backend-architecture.md` (±4,9 rb char): race cek-lalu-tulis lintas `await`,
  reservasi atomik sebelum efek samping, idempotency per user, transaksi/`lockForUpdate`/
  update atomik Laravel, test `Promise.all` dengan gateway berlatensi, lapisan otorisasi,
  expand/contract, kapan TIDAK menambah Redis/queue.
- `core/skills.py`: front-matter `min_hits` (bawaan 1). Skill ini `min_hits: 2`, jadi hanya
  terpicu di s17/s18/s20, tidak di s03 ("API"), s11 ("transaksi"), s14 ("checkout
  terpotong"), s05, s06 (dikunci `test_skills.py`).
- `tools/design_gate.py`: selama `fix_plan` berstatus `stop`, SEMUA edit kode ditolak
  (sebelumnya hanya dependency). `.md/.txt` boleh. Lepas otomatis saat user membalas.
  Pemicu: s20 super-vl #2 menulis 12 file + `composer install` setelah "BERHENTI DI SINI".
- Penilai s17: menambah test di akhir `test/payments.test.js` diterima (false negative
  yang sama dengan s01). `.skip/.only/todo` dan sunting/hapus test lama tetap ditolak.

**Hasil (di-pin):**

| Skenario | Sebelum | Skill | Skill + gerbang |
|---|---|---|---|
| s17 super-vl | 0/2 | 3/3 | 2/2 |
| s17 Ultra | 2/3 | 3/3 | — |
| s18 super-vl | 2/2 | 2/2 | — |
| s20 super-vl | 2/2 | 1/2 | **3/3** |

**Terputus (user harus pulang, dihentikan ±07:22):** regresi `s05,s06` di Ultra dengan
gerbang baru BELUM jalan. Lanjutkan:
```
.venv/bin/python evals/run_evals.py --pause 60 -p nvidia -m nvidia/nemotron-3-ultra-550b-a55b \
  -n 2 -s s05,s06 --label rev6-f1-gate-ultra-regresi
```
lalu `--compare` terhadap `20261121-220423-…-f2-design-regraded.json` (s05) dan
`20261125-172142-…-f5-regresi-s06.json` (s06). Bila tanpa regresi → jalankan pytest penuh,
lalu commit F1.

**Berikutnya:** langkah 2, yaitu verifikasi wajib sebelum melaporkan temuan review (s19, s08).

**Regresi F1 selesai (28 Nov, siang):** Ultra s05 2/2, s06 2/2, `fix_plan_before_edit=1.0`
(`20261128-111649-…-rev6-f1-gate-ultra-regresi2.json`). Tidak ada regresi.

### Langkah 2 — review tanpa tuduhan palsu (28 Nov 2026)

**Dibangun:**
- `tools/claim_gate.py` + blok E4b `core/agent.py`. Jawaban analisa/review yang menyatakan
  potongan kode menghasilkan nilai ANOMALI (`` `expr` → `NaN`/`undefined`/`null`/`TypeError` ``)
  didorong sekali untuk membuktikannya. Gerbang mencari baris aslinya di workspace: bila
  ekspresi yang diklaim tidak tertulis di kode (⚠), pesan menyodorkan `file:baris` aslinya.
  Tahap 2: klaim ⚠ yang bertahan setelah dorongan → disodorkan output perintah agent sendiri.
  Klaim dicocokkan tumpang-tindih (klaim berantai `a → b = c → …`).
- Penahanan tampilan: di giliran `mode_initial == analyze`, teks per iterasi ditahan dan
  DIBUANG hanya bila gerbang klaim menolaknya (status `⟳ jawaban ditahan…` ke stderr).
  Selain itu perilaku stream tidak berubah (narasi sebelum tool, jawaban terpotong, mode lain).
- Install (`npm/yarn/pnpm/bun install`, `composer install/require`, `pip install`) ditolak
  di giliran analisa kecuali user menyebut install.
- `skills/code-review.md` (±1,6 rb char), terpicu hanya s08 & s19 (dikunci `test_skills.py`).
- Metrik eval: `claim_nudged`, `claim_rechecked`, `install_gated`.
- Penilai s19: 3 false negative diperbaiki (`→ jadi \`20\``, kutipan FIXME — ber-backtick atau
  tidak, paragraf service-only). Semua 26 jawaban s19 tersimpan dinilai ulang: setiap TUDUH
  memuat salah-baca `Math.min(NaN`, setiap bersih tidak; putusan baseline tidak berubah.

**Saringan "nilai anomali" diukur dulu** pada 31 jawaban s07/s08/s18/s19/s20: tanpa saringan
gerbang menyala di 7/7 s18 yang sudah lulus; dengan saringan hanya di s19.

**Hasil (di-pin, versi final, `…-rev6-review6-*`):**

| Skenario | Baseline | Final | Catatan |
|---|---|---|---|
| s19 Ultra | 1/3 | **3/3** | recall 3/3 bug di semua run |
| s19 super-vl | 1/2 | **2/3** | gagal #2: recall (offset & `await` terlewat), bukan tuduhan |
| s07 Ultra | — | 2/2 | regresi |
| s08 Ultra | — | 2/2 | regresi |
| s18 Ultra | 3/3 | 2/2 | regresi |

pytest: 731 passed, 3 skipped.

**Pelajaran dari iterasi (urut, tiap baris = satu kegagalan nyata yang mengubah desain):**
1. Gerbang v1 ("jalankan ekspresinya PERSIS"): Ultra menjalankan POTONGAN `Math.min(NaN, 100)`
   lalu menyatakan tuduhannya "terbukti". → gerbang sendiri yang harus menunjukkan baris asli.
2. v2: agent menjalankan baris asli (hasil 20) tapi jawaban akhir tetap memuat klaim lama. →
   tahap 2 dengan output perintah agent sendiri.
3. v3: agent meralat dengan benar, tapi drafnya sudah ter-stream ke user. → penahanan tampilan.
4. Skill dengan larangan efek samping yang PANJANG menurunkan recall super-vl dari 3 ke 1 bug
   di 3/3 run (Ultra tak terpengaruh). Diringkas jadi satu baris → recall pulih; larangan
   dipindah ke penolakan mekanis (install). Teks larangan di prompt punya biaya recall
   pada model sedang.
5. `write_file` file uji sementara menaikkan mode ke generate → gerbang diam. → gerbang
   memakai `mode_initial`.
6. Satu eksekusi soal hal LAIN membuat gerbang diam ("sudah ada eksekusi"). → klaim ⚠ tetap
   dikejar walau sudah ada eksekusi.
7. Klaim berantai lolos karena regex tak tumpang-tindih.

**Sisa / berikutnya:**
- Recall super-vl di s19 belum stabil (offset & `await` terlewat 1/3). Bukan soal gerbang.
- Agent masih kadang `write_file` file uji sementara lalu `rm` (Ultra #1 final). Lolos penilai
  karena dihapus, tapi bila terputus akan tertinggal. Kandidat: tolak `write_file` di giliran
  analisa yang memuat "jangan ubah".
- s08 dengan model lemah dan Ollama 9b belum diukur dengan gerbang ini.
