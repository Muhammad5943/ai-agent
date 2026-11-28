Akar masalah: `parse_amounts()` mem-parse "15.000" langsung sebagai u64; titik pemisah ribuan
membuat parse gagal dan `filter_map` diam-diam membuang SEMUA baris, sehingga daftar kosong
dan `average()` membagi dengan nol. Perbaikan: buang pemisah ribuan sebelum parse.
