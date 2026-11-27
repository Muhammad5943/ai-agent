# kopi-pay

API pembayaran untuk aplikasi Toko Kopi Senja.

## POST /payments

Header:
- `X-User-Id` — id user (diisi API gateway setelah login)
- `Idempotency-Key` — UUID yang dibuat aplikasi mobile **sekali per percobaan checkout**.
  Aplikasi mobile mengulang request yang sama (key yang sama) sampai 3x bila koneksi
  timeout. Checkout web lama belum mengirim header ini.

Body: `{ "orderId": "ORD-1", "amount": 125000 }`

Respons `201`: objek pembayaran `{ id, userId, orderId, amount, chargeId, status }`.

## Struktur

routes → controllers → services → repositories. Gateway pembayaran dibungkus di
`src/gateway/`. `src/container.js` merakit dependensi; test boleh merakit sendiri.
