# Revisi #6 — Kemampuan Arsitektur Back-End (Laravel & Express)

Status: **rencana, belum dimulai** (dicatat 25 Nov 2026). Kerjakan setelah antrean
revisi #3 §13.18 butir 1–3.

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
  `complex-code-generation`. Sub-agent `planner`.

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
