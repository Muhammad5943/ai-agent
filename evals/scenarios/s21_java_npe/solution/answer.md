Akar masalah: `OrderLoader.load()` memasukkan hasil `parse()` apa adanya, padahal `parse()`
mengembalikan null untuk baris kosong dan komentar. `Report.total()` hanya tempat crash.
Perbaikan: `load()` melewati baris yang bukan pesanan.
