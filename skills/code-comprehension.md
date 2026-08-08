---
name: code-comprehension
description: Prosedur pemahaman mendalam untuk kode fungsi/kelas kompleks serta kewajiban menuliskan narasi PEMAHAMAN SAYA di chat secara transparan sebelum bertindak.
triggers: pahami, jelaskan kode, baca kode, apa yang dilakukan, cara kerja, bagaimana fungsi ini, understand, explain code, how does this work, what does this do, trace, telusuri, alur, flow, kompleks, sulit dipahami, bingung, gak paham, refactor, ubah fungsi, edit fungsi
always: false
---

Saat bertugas membaca, menganalisis, atau mengubah fungsi/kelas kompleks (panjang >30 baris atau memiliki logika bercabang), ikuti standar pemahaman mendalam berikut.

## 1. Kewajiban Narasi "PEMAHAMAN SAYA" (Transparan di Chat)

Sebelum melakukan perubahan kode pada unit kompleks atau memberikan penjelasan, Anda **WAJIB** mencetak secara transparan di teks pesan chat blok narasi dengan format:

```markdown
### 🔍 PEMAHAMAN SAYA:
- **Kontrak & Tujuan**: [Fungsi ini menerima X, mengolah Y, dan mengembalikan Z]
- **Aliran Data & State**: [Data bergerak dari A -> B -> C; variabel X dan state Y di-mutate di baris L1-L2]
- **Cabang Logika & Edge Cases**: [Cabang utama: A. Cabang alternatif: B. Jalur bahaya/edge case: jika input None atau list kosong maka ...]
- **Dampak ke Pemanggil (Callers)**: [Pemanggil unit ini adalah P1 (file:baris) dan P2 (file:baris); perubahan X berisiko merusak P1 karena ...]
- **Metrik Kompleksitas & Evaluasi**: [McCabe Cyclomatic: N, Cognitive Complexity: N - Status: Normal/Kompleks]
```

**ATURAN KERAS:** Jangan pernah langsung mengedit kode fungsi kompleks tanpa mencetak blok "PEMAHAMAN SAYA" terlebih dahulu!

## 2. Langkah-Langkah Penalaran Prosedural

1. **Jalankan `code_context` Pada Unit Target**:
   - Dapatkan batas baris unit secara presisi, daftar `caller`, daftar `callee`, serta metrik kompleksitasnya.
2. **Telusuri Sumber Data & Mutasi State**:
   - Periksa dari mana variabel utama diinisialisasi.
   - Tandai semua baris di mana properti objek (`self.*` / `this.*`) diubah nilainya.
3. **Analisis Jalur Percabangan & Titik Keluar**:
   - Petakan setiap `if/else`, `switch/match`, `try/catch`, dan kumpulkan semua statement `return` atau `throw/raise`.
   - Periksa apakah ada jalur yang berisiko mengembalikan `None`/`null` tanpa sengaja (*falls through to None*).
4. **Verifikasi Terhadap Database & Dependency Eksternal**:
   - Jika fungsi berinteraksi dengan database (query ORM / SQL / NoSQL), gunakan skill `database-analysis` untuk mengecek skema dan sampel data fisik.

## 3. Evaluasi Refactoring & Optimasi

Jika nilai Cyclomatic Complexity > 10 atau Cognitive Complexity tinggi:
- Rencanakan pemecahan fungsi kompleks tersebut menjadi fungsi-fungsi helper kecil (*Single Responsibility Principle*).
- Eliminasi nesting yang terlalu dalam (*deep nesting*) menggunakan *guard clause*.
