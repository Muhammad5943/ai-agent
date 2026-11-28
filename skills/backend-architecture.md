---
name: backend-architecture
description: Keputusan back-end (Express & Laravel) — race pada cek-lalu-tulis, idempotency, transaksi/lock, lapisan otorisasi, migrasi aman
triggers: endpoint, api, post /, put /, patch /, delete /, controller, middleware, express, laravel, eloquent, migration, migrasi, transaksi, transaction, race condition, bersamaan, concurrent, concurrency, konkuren, dua kali, double charge, duplikat, duplicate, retry, kirim ulang, mengirim ulang, idempoten, idempotency, idempotent, pembayaran, payment, checkout, stok, stock, kuota, saldo, webhook, lockforupdate, queue, job
always: false
min_hits: 2
---

Pertanyaan yang wajib Anda jawab untuk SETIAP endpoint yang menulis uang, stok, kuota,
saldo, atau status: **"Apa yang terjadi kalau request yang sama datang dua kali — berurutan
(retry setelah timeout) DAN bersamaan (dua request dalam milidetik yang sama)?"**
Perbaikan yang hanya lolos kasus berurutan belum memperbaiki apa-apa.

## 1. Cek-lalu-tulis dengan I/O di antaranya = race

Di Node, request lain berjalan di SETIAP `await`. Di PHP-FPM, request lain berjalan di
proses lain kapan saja. Pola ini selalu bocor:

```js
const old = await repo.findOne({ key });      // A dan B sama-sama: belum ada
if (old) return old;
const charge = await gateway.charge(amount);  // A dan B sama-sama menagih
await repo.insert({ key, chargeId: charge.id });
```

Yang menutupnya hanya **reservasi SEBELUM efek samping**, dan reservasi itu atomik:
- **Unique constraint** di DB, misalnya `(user_id, idempotency_key)`. Insert baris `pending`
  dulu, baru panggil gateway. Kalau gagal karena duplikat, kembalikan hasil yang sudah ada,
  atau 409 bila masih `pending`. Ini pilihan pertama bila ada DB.
- **Peta in-flight** (`Map` key → Promise). Hanya untuk satu proses dan penyimpanan
  in-memory. `has`/`set` harus terjadi **tanpa `await` di antaranya**. Request kedua
  meng-`await` Promise yang sama.
- Update atomik bersyarat (lihat §3), bukan baca-lalu-hitung-lalu-simpan.

## 2. Idempotency key (Express)

- Scope key per user (`${userId}:${key}`). Key milik user lain tidak boleh mengembalikan
  pembayaran user pertama.
- Key sama tapi payload beda (amount/order lain) → 422/409, jangan diam-diam pakai yang lama.
- Request **tanpa** key: perilaku lama tetap jalan (klien lama belum mengirimnya). Jangan
  mewajibkan header kalau tidak diminta.
- Jangan dedup berdasarkan nominal/waktu. Dua pesanan sah bisa bernominal sama.
- Letakkan logikanya di lapisan yang dipakai semua jalur (service), atau middleware
  idempotency yang membungkus route. Jangan di controller satu route saja.

## 3. Transaksi & lock (Laravel)

- `lockForUpdate()` hanya berarti di dalam `DB::transaction(...)`. Di luar itu, lock langsung
  lepas.
- Stok/kuota tanpa lock: update atomik bersyarat lalu cek baris yang terpengaruh.
  ```php
  $ok = Coupon::whereKey($id)->whereColumn('used_count', '<', 'max_uses')->increment('used_count');
  if (! $ok) { throw ValidationException::withMessages(['coupon' => 'Kuota habis.']); }
  ```
- Idempotency: unique index + tangkap `UniqueConstraintViolationException` (Laravel 11),
  lalu kembalikan baris yang ada.
- Panggilan jaringan (gateway, email) jangan ditahan di dalam transaksi yang memegang lock
  lama. Reservasi dulu (commit), panggil gateway, lalu update status.
- `Cache::lock` atau lock terdistribusi hanya kalau tidak ada satu DB yang bisa menjadi
  penjaga. Constraint DB lebih sederhana dan lebih kuat.

## 4. Buktikan dengan test yang benar

Test retry berurutan saja tidak membuktikan race sudah tertutup. Tulis juga:
```js
const [a, b] = await Promise.all([pay({ key: 'k' }), pay({ key: 'k' })]);
assert.strictEqual(gateway.charges.length, 1);
```
Fake gateway harus punya latensi (`setTimeout` beberapa ms). Tanpa latensi, race tidak
pernah muncul di test. Di Laravel, uji atomik dengan dua koneksi atau
`DB::table(...)->update()` bersyarat yang sama dipanggil dua kali.

## 5. Lapisan otorisasi

Laravel: route middleware (`role:`, `can:`) → Gate/Policy → `$this->authorize()` di
controller. Telusuri SEMUA lapisan sampai ke implementasinya (method model, config).
Policy yang benar tidak berguna kalau tidak pernah dipanggil. Express: urutan `app.use`
menentukan. Middleware yang didaftarkan setelah router tidak melindungi route itu.

## 6. Migrasi pada tabel yang dipakai kode berjalan

Rename/ubah kolom = expand/contract: tambah kolom baru → tulis ke dua kolom → backfill →
pindahkan pembacaan → hapus kolom lama di rilis berikutnya. `renameColumn` langsung
memutus instance yang masih menjalankan kode lama.

## 7. Kapan TIDAK

Jangan menambah Redis, queue, atau microservice untuk menyelesaikan race atau duplikasi
kalau satu constraint/transaksi di DB yang sudah ada cukup. Komponen baru = dependency,
operasional, dan titik gagal baru. Kalau tetap perlu, timbang dulu lewat `fix_plan` dan
sebutkan alternatif sederhananya ke user.
