Akar masalah: createPayment (src/services/paymentService.js) menagih gateway tanpa melihat
Idempotency-Key, jadi setiap retry dari mobile menjadi charge baru. Sekarang key dicek per
user, dan request yang datang bersamaan dengan key yang sama menunggu hasil yang sama.
Checkout web tanpa key tetap berjalan seperti sebelumnya.
