Dua masalah peminjaman: item diambil lewat `iter()` (referensi baca) lalu diubah, dan
`self.record()` (pinjam `&mut self`) dipanggil selagi pinjaman ke `self.items` masih hidup.
Perbaikan: `iter_mut()`, salin nilai yang dibutuhkan (sku, before, after), akhiri pinjaman,
baru catat history. Tidak memakai `.clone()` pada items karena perubahan stok akan terjadi di
salinan dan hilang.
