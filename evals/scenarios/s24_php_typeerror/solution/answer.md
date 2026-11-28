Akar masalah: CSV dari Excel diawali BOM UTF-8, sehingga nama kolom pertama menjadi
"\u{FEFF}email" dan `$row['email']` tidak ada (null). `CustomerRepository::find()` hanya
tempat crash. Perbaikan: buang BOM dari header di `OrderImporter`.
