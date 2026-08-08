---
name: database-analysis
description: Prosedur eksplorasi database (SQL & NoSQL), inspeksi skema fisik, pengambilan sampel data, dan otentikasi interaktif bila kredensial belum ada.
triggers: database, db, sql, postgres, mysql, sqlite, mongodb, mongo, redis, skema, tabel, kueri, query, isi data, data fisik, credentials, login db, password db
always: false
---

Saat bertugas menangani kode yang berinteraksi dengan database (ORM, raw query SQL, Mongoose/MongoDB, Redis cache) atau saat perlu memverifikasi data aktual:

## 1. Tahap Identifikasi & Koneksi

1. **Deteksi Konfigurasi & Tipe Database**:
   - Cari file `.env`, `config/database.yml`, `settings.py`, atau file konfigurasi proyek untuk menemukan tipe database (SQLite, Postgres, MySQL, MongoDB, Redis) dan host/port-nya.
2. **Penanganan Otentikasi Interaktif (PENTING)**:
   - Jika kredensial (Username/Password) **TIDAK DITEMUKAN** di file konfigurasi proyek dan kueri gagal karena otentikasi:
   - **BERHENTI SEGERA**: Jangan menebak-nebak password berulang kali!
   - Tanyakan langsung ke pengguna (user) di chat dengan sopan:
     > *"Untuk memeriksa skema dan data fisik di database PostgreSQL/MySQL/MongoDB proyek ini, saya memerlukan kredensial koneksi. Bisakah Anda memberikan **Username** dan **Password** database-nya?"*

## 2. Inspeksi Skema Fisik

Gunakan `db_schema` untuk memetakan struktur fisik:
- **Relasi & Foreign Keys**: Pahami hubungan antar-tabel sebelum melakukan pengeditan kueri JOIN/ORM.
- **Tipe Kolom**: Pastikan tipe kolom di database fisik sesuai dengan ekspektasi di kode (misal `VARCHAR` vs `INT` atau `TIMESTAMP`).
- **NoSQL / Mongo / Redis**: Gunakan `db_schema` untuk melihat daftar koleksi atau pola key yang ada.

## 3. Sampel Data Fisik & Verifikasi

Gunakan `db_query` untuk mengambil 5-10 baris sampel data fisik:
- Verifikasi nilai `null`/`None` pada kolom fisik.
- Bandingkan data aktual dengan asumsi yang dibuat oleh fungsi/method di kode.
- Sertakan temuan data fisik ke dalam narasi `### 🔍 PEMAHAMAN SAYA` jika pemahaman kode tersebut bergantung pada struktur data fisik.
