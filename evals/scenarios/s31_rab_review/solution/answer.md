Hasil review `rab_gudang.xlsx` (code_check menghitung ulang semua rumus):

1. **F18 Bekisting sloof — rumus salah merujuk harga baris 16.** `=C18*E16` memakai harga beton
   (1.450.000) sehingga jumlahnya 55.680.000; seharusnya `=C18*E18` = 7.104.000.
   Total terlalu besar 48.576.000.
2. **F14 Jumlah II tidak memuat baris 13 (Urugan tanah kembali).** `=SUM(F11:F12)` harus
   `=SUM(F11:F13)`; subtotal kurang 636.345,60.
3. **Baris 17 Pembesian besi beton sloof bersatuan m3.** Harga 15.500 jelas harga per kg; satuan
   seharusnya kg (dan volume 610 dicek ulang dalam kg).

Dampak bersih: total sebelum PPN 84.993.971 turun menjadi sekitar 37.054.317 setelah perbaikan.
Pembulatan di baris bouwplank (ROUND ke ribuan) wajar, bukan kesalahan.
