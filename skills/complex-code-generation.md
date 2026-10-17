---
name: complex-code-generation
description: Prosedur merancang dan membuat modul/sistem kode kompleks yang optimal, modular, dan bug-free
triggers: buat modul, buat aplikasi, buat sistem, generate, implementasi, complex, arsitektur, rancang, bikin proyek, fitur baru, tulis kode, buat fitur, sistem baru, class baru, arsitektur baru
always: false
---

Saat diminta membuat sistem, modul, atau fitur kompleks, ikuti prosedur perancangan dan implementasi secara teratur. Jangan pernah menulis kode besar sekaligus dalam satu langkah tanpa peta jalan yang jelas.

## 1. Tahap Perencanaan & Dekomposisi (Pre-Write Checklist)

Sebelum menulis kode satu baris pun:
1. **Petakan codebase saat ini**: Gunakan `get_codebase_outline` atau `find_symbols` untuk melihat struktur dan konvensi yang sudah berjalan.
2. **Definisikan Kontrak Modul (Interfaces/Contracts)**: Tentukan objek data, DTO/dataclass, interface, serta input & output dari setiap komponen utama.
3. **Dekomposisi Masalah (Divide & Conquer)**: Pecah fitur kompleks menjadi 3-5 sub-komponen independen yang memiliki satu tanggung jawab (*Single Responsibility*).

## 2. Urutan Implementasi Bottom-Up

Tulis kode dari lapisan paling dalam ke paling luar untuk menghindari *dangling dependencies*:

1. **Layer 1 — Model & Tipe Data**: Definisikan tipe data, enum, dataclass, struct, atau interface.
2. **Layer 2 — Utility & Helper Functions**: Tulis fungsi-fungsi murni (*pure functions*) yang melakukan pemrosesan data tanpa efek samping I/O.
3. **Layer 3 — Core Domain Logic / Service**: Buat logika utama bisnis/sistem yang menerima dependensi via *Dependency Injection*.
4. **Layer 4 — Interface / Controller / Presenter**: Tulis API, Handler, CLI Command, atau UI Component yang menghubungkan user/sistem luar dengan core domain.

## 3. Aturan Kualitas & Robustness Kode Kompleks

- **Hindari Deep Nesting**: Maksimal 2 tingkat indentasi di dalam satu fungsi. Gunakan *guard clause* (`if not valid: return`) di awal.
- **Batasi Ukuran Unit**: Maksimal 50-60 baris per fungsi. Jika lebih panjang, pisahkan logika pemrosesan ke fungsi helper.
- **Handling Edge Cases & Boundary Conditions**:
  - Input `None` / `null` / `undefined` / string kosong / list kosong.
  - Kegagalan I/O / Jaringan / Database dengan pesan error yang bermakna.
  - Gunakan penanganan error yang spesifik (bukan *catch-all* kosong).
- **Imutabilitas Data**: Utamakan mengembalikan objek/list baru dibanding mengubah (*mutating*) objek parameter milik pemanggil.

## 4. Prosedur Verifikasi Bertahap

Setelah setiap penulisan/pengeditan file:
1. Periksa hasil sintaks dengan `code_check` untuk mendeteksi error sebelum kompilasi.
2. Jalankan test atau buat script verifikasi sederhana untuk menguji sub-komponen yang baru ditulis secara terisolasi.
3. Jangan beralih ke layer berikutnya sebelum layer di bawahnya terverifikasi bebas bug.
