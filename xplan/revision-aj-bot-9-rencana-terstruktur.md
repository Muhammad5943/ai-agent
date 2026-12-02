# Revisi #9 — Rencana terstruktur (dibaca user, di-parse AJ-Bot)

**Mulai:** 2026-12-02
**Permintaan:** AJ-Bot bisa membuat rencana yang dimengerti tepat oleh AJ-Bot sendiri DAN oleh
user, untuk fitur maupun perintah lain, supaya eksekusi (generate kode & perintah) lebih tepat.

## 1. Kondisi sebelum revisi

- `/plan` menolak tool tulis; model menulis 5 bagian teks bebas yang berorientasi bug
  (Analisa Logika, Masalah, Rencana Perubahan, Verifikasi, Risiko).
- CLI menyalin balasan TERAKHIR ke `xplan/*.md` / `.ajbot/plans/*.md`.
- Saat `/auto` disetujui, teks mentah dipotong 6000 karakter lalu disuntik sebagai tugas.

Celah:
1. Tidak ada langkah ber-ID → saat eksekusi agent tidak tahu langkah aktif, file yang dituju,
   kapan langkah selesai, dan perintah pembuktiannya.
2. Tidak ada validasi: path karangan dan langkah tanpa verifikasi lolos ke eksekusi.
3. Progres tidak kembali ke dokumen; rencana dari sesi lain tidak bisa dilanjutkan.
4. Bug: jawaban pertanyaan biasa di plan mode ("kenapa opsi A?") MENIMPA dokumen rencana.
5. Format tidak cocok untuk fitur baru / perintah non-bug.

## 2. Desain

Satu dokumen markdown = satu sumber kebenaran (user boleh menyuntingnya). Bukan JSON/tool call:
model lokal sering gagal menyusun argumen tool panjang, tapi hampir selalu bisa menulis markdown.

```
## Tujuan / ## Analisa / ## Keputusan (ASUMSI:) / ## Langkah / ## Kriteria Selesai /
## Risiko & Dampak / ## Pertanyaan untuk User

### [ ] L1. Judul imperatif
- File: `a.py` (ubah), `b.py` (baru)
- Ubah: ...
- Selesai bila: ...
- Verifikasi: `pytest ...` / `code_check a.py`
- Bergantung pada: L? (opsional, hanya langkah sebelumnya)
```

| Komponen | Tempat | Fungsi |
|---|---|---|
| parser/validator/state | `core/plan_doc.py` | parse toleran (bold, alias, multi-baris), validasi mekanis, sinkron status |
| instruksi | `core/permissions.py` PLAN_BLOCK | format di atas; contohnya diuji bisa di-parse |
| pasca-giliran plan | `cli.py` `jalankan_giliran` | simpan → validasi → 1x perbaikan otomatis → tampilkan pertanyaan user |
| serah-terima | `cli.py` `_handoff_terstruktur` | dari DOKUMEN di disk (suntingan user menang), langkah lengkap, bukan potongan 6000 char |
| eksekusi | `core/agent.py` | papan status memuat langkah aktif; edit file di luar rencana diberi catatan `[RENCANA]` (bukan penolakan) |
| progres | `cli.py` finally run_turn | todo_write berawalan `L<n>` → kotak centang `[x]` di dokumen |
| lanjutkan | `/plan run <file.md>`, `/plan status` | juga one-shot: `aj-bot --mode auto "/plan run x.md"` |

Validator hanya melaporkan hal yang terbukti mekanis (kontrak nol-tuduhan-palsu): Tujuan kosong,
tidak ada langkah, field wajib hilang, path `(ubah)` tidak ada di disk, ID ganda,
ketergantungan ke langkah yang tidak ada / tidak sebelumnya.

Tidak menambah tool baru → tidak ada biaya token skema.

## 3. Status

- [x] F1 parser/validator/state + test (`test_plan_doc.py`, 10 test)
- [x] F2 PLAN_BLOCK baru, serah-terima terstruktur, perbaikan otomatis, `/plan run|status`
- [x] F3 catatan file di luar rencana + papan status (`plan_offscope` di last_stats)
- [x] F4 uji hidup nemotron-3-ultra (lihat §4)
- [ ] F5 eval perilaku: skenario fitur multi-langkah, bandingkan dengan/ tanpa rencana (belum)

## 4. Temuan uji hidup (2026-12-02, workspace /var/tmp)

- Ultra langsung menulis format yang benar (3 langkah, field lengkap, Pertanyaan `-`).
- **Bug desain ditemukan:** field awalnya bernama `Setelah:`. Ultra menulisnya di L1 sebagai
  "langkah berikutnya: L2" → rantai L1→L2→L3 terbalik dan `next_step()` memilih L3. Perbaikan:
  nama `Bergantung pada:` + penjelasan di PLAN_BLOCK, validator menolak ketergantungan ke langkah
  yang tidak sebelumnya, `next_step()` mengabaikan panah terbalik. Regresi:
  `test_ketergantungan_terbalik_ditangkap`.
- `/plan run` dari proses baru (mode auto): agent menandai L1→L2→L3 in_progress/completed
  berurutan, test 4/4 lulus, dokumen di disk tercentang `[x]` semua.
- Panel Task menelan `[x]` (Rich markup) — sudah di-escape.
