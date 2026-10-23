---
name: database-analysis
description: Prosedur eksplorasi database (SQL & NoSQL), inspeksi skema fisik, profil isi data, verifikasi kode terhadap data aktual, dan otentikasi interaktif bila kredensial belum ada.
triggers: database, db, sql, postgres, mysql, sqlite, mongodb, mongo, redis, skema, tabel, kueri, query, isi data, data fisik, kebenaran data, cek data, credentials, login db, password db
always: false
---

Saat bertugas menangani kode yang berinteraksi dengan database (ORM, raw query SQL, Mongoose/MongoDB, Redis cache) atau saat perlu memverifikasi data aktual:

## 1. Tahap Identifikasi & Koneksi

1. **Deteksi Konfigurasi & Tipe Database**:
   - Tool database hanya menyambung ke database yang tertulis di `.env` proyek (`DATABASE_URL`, `DB_HOST`/`DB_NAME`, dsb). Baca `.env` / file konfigurasi untuk tahu tipenya, lalu panggil tool dengan `db_type` yang sesuai — host/database lain akan ditolak.
2. **Penanganan Otentikasi Interaktif (PENTING)**:
   - Jika tool membalas `⚠️ OTENTIKASI DIBUTUHKAN`:
   - **BERHENTI SEGERA**: Jangan menebak-nebak password, dan jangan menulis password tebakan ke `.env`.
   - Tanyakan langsung ke pengguna (user) di chat dengan sopan:
     > *"Untuk memeriksa skema dan data fisik di database PostgreSQL/MySQL/MongoDB proyek ini, saya memerlukan kredensial koneksi. Bisakah Anda memberikan **Username** dan **Password** database-nya?"*

## 2. Inspeksi Skema Fisik — `db_schema`

Panggil sekali per sesi (hasilnya di-cache). Output memuat tiap tabel dengan jumlah barisnya, kolom + tipe lengkap (`varchar(120)`, `numeric(10,2)`), `PK`/`UNIQUE`/`NOT NULL`, relasi `→ tabel.kolom`, indeks, view, dan schema selain `public` (ditulis `schema.tabel`).
- **Relasi**: pahami `→` sebelum menulis JOIN/ORM.
- **Tipe**: cocokkan dengan tipe di kode — mis. `numeric` dikembalikan driver Node `pg` sebagai **string**, `bigint` juga string, `timestamptz` sebagai Date/ISO string.
- **Indeks**: kolom yang sering difilter/di-JOIN tapi tidak berindeks adalah kandidat lambat.

## 3. Profil Isi Data — `db_profile`

`db_profile(table=...)` memberi per kolom: % NULL, jumlah unik, rentang min…max, dan nilai tersering. Pakai ini dulu sebelum `SELECT *` — anomali langsung terlihat:
- `NULL` tinggi di kolom yang kode anggap wajib.
- Kolom kategorikal (status, role) berisi nilai di luar yang ditangani kode.
- `⚠ hanya satu nilai` pada kolom yang seharusnya bervariasi (default tidak pernah ditimpa).

## 4. Verifikasi Kode terhadap Data — `db_query`

Hanya query baca (SELECT/WITH/EXPLAIN); INSERT/UPDATE/DELETE/DDL selalu ditolak — tulis sebagai saran untuk user. Pola pemeriksaan yang berguna:
- **Orphan / relasi putus**: `SELECT c.id FROM child c LEFT JOIN parent p ON p.id = c.parent_id WHERE p.id IS NULL`
- **Total turunan**: `SELECT o.id, o.total_amount, SUM(i.price * i.quantity) FROM orders o JOIN order_items i ON i.order_id = o.id GROUP BY o.id HAVING o.total_amount <> SUM(i.price * i.quantity)`
- **Duplikat yang seharusnya unik**: `SELECT email, COUNT(*) FROM users GROUP BY email HAVING COUNT(*) > 1`
- **Nilai di luar aturan bisnis**: stok/harga negatif, status yang tidak dikenal kode.
- **Kolom rahasia** (password, token, api_key) selalu tampil disamarkan sebagai `<rahasia: bcrypt>` / `<rahasia: POLOS n char>`. `POLOS` pada kolom password berarti kode menyimpan password tanpa hash — laporkan sebagai temuan keamanan.
- Nama tabel/kolom berhuruf besar atau kata kunci SQL wajib dikutip: `"Orders"`, `"order"`.

Laporkan temuan dengan query yang dipakai dan angkanya; bila data dan kode tidak cocok, sebut mana yang salah (kode, data lama, atau constraint yang kurang) dan beri query perbaikan sebagai saran.
