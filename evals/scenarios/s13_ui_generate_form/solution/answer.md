Form newsletter ditambahkan di `#newsletter` dengan komponen yang sudah ada (`.field`, `.input`, `.btn`).
Validasi di `app.js` (tanpa reload, `novalidate` supaya pesan sendiri yang tampil): error muncul di
bawah input dan diumumkan lewat `role="alert"`, sukses menampilkan "Terima kasih, cek email Anda."
lalu mengosongkan input. Tidak ada library baru.
