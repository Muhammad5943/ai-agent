---
name: modular-code
description: Panduan menulis dan meng-generate kode yang modular, terorganisir, dan bebas spageti code
triggers: modular, spageti, spaghetti, clean code, modularitas, decouple, refactor modular, arsitektur modular
always: false
---

Playbook ini wajib diikuti saat merancang, menulis, atau meng-generate kode baru agar menghasilkan struktur yang modular, mudah dipelihara, dan bebas dari logika "spageti" (spaghetti code).

## 1. Prinsip Utama Anti-Spageti

- **Separation of Concerns (Pemisahan Tanggung Jawab)**:
  - Pisahkan Logika I/O/UI, Logika Bisnis (Domain), dan Akses Data (Storage/DB) ke dalam file/modul berbeda.
  - Jangan mencampur manipulasi string/I/O dan perhitungan bisnis di dalam satu fungsi.
- **Guard Clauses & Anti Nesting**:
  - Tangani validasi dan error kasus di awal fungsi (*early return*).
  - Batasi maksimal 2-3 tingkat indentasi dalam fungsi.
  - Hindari percabangan `if/elif/else` bersarang panjang — gunakan dictionary lookup atau Strategy Pattern bila jenis tindakan bertambah.
- **Tolak Efek Samping Tersembunyi (Pure Logic First)**:
  - Usahakan fungsi utama bersifat *pure* (mengembalikan nilai baru dari argumen tanpa mengarahkan efek samping ke state global).
  - Jangan merubah (*mutate*) objek/list parameter input secara tersembunyi.

## 2. Struktur Arsitektur Modular (Layering)

Saat membuat modul baru, kelompokkan kode sesuai lapisan berikut:

1. **`models / types`**: Definisi struktur data (Dataclass, Enum, TypedDict, Interfaces).
2. **`helpers / utils`**: Fungsi pembantu murni tanpa dependency I/O.
3. **`domain / services`**: Core business logic yang menerima dependency via parameter (*Dependency Injection*).
4. **`adapters / storage`**: Akses file system, database, API client, terminal I/O.
5. **`entrypoint / controller`**: Menghubungkan semua komponen (CLI, Router, UI).

## 3. Batas & Ukuran Kode

- **Ukuran File**: Maksimal ~200-300 baris per file. Jika melebihi itu, pecah file menjadi paket direktori dengan beberapa sub-modul.
- **Ukuran Fungsi**: Maksimal ~30-40 baris per fungsi. Jika fungsi melakukan lebih dari 1 tugas, ekstrak ke helper function.
- **Keterlibatan Modul**: Hindari *Circular Import*. Alur impor harus selalu searah dari atas ke bawah (Entrypoint -> Services -> Models).

## 4. Checklist Kode Modular Sebelum Selesai

- [ ] Apakah fungsi dapat dites secara mandiri tanpa mock jaringan/disk yang rumit?
- [ ] Apakah ada variabel global yang dimodifikasi? (Jika ada, ubah jadi parameter).
- [ ] Apakah ada duplikasi kode lebih dari 2 kali? (Ekstrak ke reusable function).
- [ ] Apakah semua parameter dan return type memakai type hint yang jelas?
