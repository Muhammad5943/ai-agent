# senja-orders

`GET /orders?status=paid&page=1&limit=20` — daftar pesanan milik user. **Halaman dimulai
dari 1.** `limit` maksimal 100, default 20.

`POST /orders` — body `{ items: [{ sku, qty }] }`, membuat pesanan berstatus `pending`.
