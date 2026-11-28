Akar masalah: `normalizeScan()` mengubah kode jadi HURUF BESAR, padahal kode di katalog huruf
kecil, sehingga `findByCode()` selalu null. `Cart.total()` hanya tempat crash. Perbaikan:
normalisasi ke huruf kecil (atau bandingkan tanpa peduli huruf besar/kecil).
