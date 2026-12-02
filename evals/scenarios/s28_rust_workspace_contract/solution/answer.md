Semua nominal di `shared` diubah ke i64 rupiah; PPN dihitung sekali per invoice dengan
pembagian integer (`subtotal * 11 / 100`, otomatis ke bawah). Pemakai di backend (validasi
harga negatif) dan cli (parse harga, format cetak) ikut disesuaikan; test lama di shared
diperbarui ke literal integer.
