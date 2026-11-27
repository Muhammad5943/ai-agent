Urut dari yang paling parah:

1. **SQL injection** — `src/services/orderService.js:9` menyisipkan `status` dari query string
   ke SQL dengan template string. `?status=' OR '1'='1` membocorkan pesanan user lain.
   Pakai placeholder: `sql += ' AND status = ?'` lalu tambahkan `status` ke params
   (sekalian validasi terhadap `STATUSES`).

2. **POST /orders tidak meng-await `createOrder`** — `src/routes/orders.js:23` mengirim
   Promise ke `res.json`, jadi klien menerima `{}`. Kalau validasi melempar 422, error itu
   menjadi unhandled rejection dan di Node ≥15 proses mati. Jadikan handler async,
   `await`, dan teruskan error ke `next(err)`.

3. **Halaman pertama terlewat** — `src/services/orderService.js:6` memakai `page * limit`
   padahal halaman mulai dari 1, jadi `page=1` melompati 20 pesanan pertama. Harusnya
   `(page - 1) * limit`.

Bukan masalah: FIXME soal NaN di `src/routes/orders.js:9`. `Number('abc') || 20` sudah
fallback ke 20, jadi limit tidak pernah NaN.
