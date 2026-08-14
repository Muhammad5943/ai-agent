# Revisi AJ-Bot #1 — Dari Coding Agent Menjadi Coding Partner

**Tanggal:** 8 Agustus 2026
**Cakupan:** `cli.py`, `core/`, `tools/`, `skills/`
**Tujuan:** menutup jarak kualitas dengan Claude Code (Opus) pada lima kemampuan yang diminta —
analisa kode, analisa struktur kode, analisa data di database, debugging, dan generate code
berprinsip S.O.L.I.D — tanpa mengganti model menjadi model berbayar kelas atas.

**Status implementasi:** dieksekusi 8 Agustus 2026 — lihat [§8 Status Pelaksanaan](#8-status-pelaksanaan).

---

## 0. Ringkasan Eksekutif

Keluhan Anda ("sering kehilangan context dan halu, kalau pertanyaan diulang beberapa kali
dia berhenti") **bukan** murni soal kepintaran model. Setelah membaca kodenya, tiga dari empat
gejala itu punya penyebab mekanis yang bisa ditunjuk barisnya, dan semuanya ada di lapisan
manajemen context — bukan di prompt, bukan di pilihan model.

Urutan dampaknya:

| Prioritas | Masalah | Akibat yang Anda rasakan |
|---|---|---|
| **P0** | Anggaran context 240.000 karakter dikirim ke model ber-window 32.768 token | Ollama membuang token TERTUA secara diam-diam — termasuk system prompt & permintaan asli → **halu** |
| **P0** | `_compact()` membuang pesan tanpa menjaga pasangan `assistant.tool_calls` ↔ `tool` | Riwayat cacat → provider balas HTTP 400 → giliran mati → **"kalau diulang dia berhenti"** |
| **P0** | Pemangkasan menyuruh "panggil ulang tool bila butuh detail", tapi loop guard memblokir pemanggilan yang sama | Agent terkunci: disuruh mengulang lalu dilarang mengulang → **buntu, lalu menyerah** |
| **P1** | Sub-agent hanya flag CLI (`-r planner`), bukan tool yang bisa dipanggil agent | Semua hasil eksplorasi menumpuk di satu context → context habis lebih cepat |
| **P1** | Tidak ada repo map / peta struktur proyek | Analisa struktur kode kalah dari Gemini Pro yang punya window 1M dan bisa "melihat" lebih banyak |
| **P1** | S.O.L.I.D hanya teks prompt, tanpa pengukuran | Model kecil tidak punya FAKTA untuk menilai desain → hasilnya generik |
| **P2** | `db_query` tidak ditandai `mutates` → `DROP TABLE` jalan tanpa konfirmasi | Risiko kehilangan data |

**Tesis perbaikan:** model lokal/gratis tidak akan pernah menang lomba "pintar" melawan
Gemini Pro. Yang bisa dimenangkan adalah lomba **fakta per token**. Claude Code terasa pintar
bukan karena modelnya menebak lebih baik, tetapi karena setiap token dalam context-nya adalah
fakta yang relevan dan masih valid. Seluruh rencana di bawah adalah penerapan prinsip itu.

---

## 1. Diagnosa Akar Masalah (dengan bukti kode)

### 1.1 — P0: Anggaran context dua kali lipat dari window model

```
core/agent.py:9      DEFAULT_CONTEXT_CHAR_BUDGET = 240_000   # ≈ 60.000 token
core/ollama_provider.py:9  DEFAULT_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "32768"))
```

`_compact()` baru bekerja setelah percakapan melewati 240k karakter. Padahal pada 131k karakter
(≈32k token) window Ollama sudah penuh. Yang terjadi di antara dua angka itu: **Ollama membuang
token tertua tanpa memberi tahu siapa pun.** Token tertua adalah system prompt (seluruh aturan
kerja, disiplin tool, larangan menebak) dan permintaan asli user.

Ini penjelasan paling langsung untuk "kehilangan context dan halu": agent secara harfiah tidak
lagi melihat aturan yang melarangnya menebak.

Masalah yang sama berlaku untuk provider cloud dengan bentuk berbeda: angka 240k dipakai untuk
SEMUA kandidat router, padahal window mereka berbeda-beda (Gemini 1M, beberapa model `:free`
OpenRouter hanya 32k–64k). Router bisa turun tingkat ke model ber-window kecil di tengah sesi
panjang, dan tidak ada satu pun mekanisme yang menyesuaikan.

### 1.2 — P0: `_compact()` merusak pasangan tool call

```python
# core/agent.py:265-267
while total > budget and len(result) > keep_recent + 2:
    removed = result.pop(1)
    total -= self._msg_size(removed)
```

`result.pop(1)` membuang pesan tertua setelah system prompt **tanpa memeriksa perannya**. Kalau
yang terbuang adalah `assistant` yang membawa `tool_calls`, maka pesan `role: "tool"` miliknya
tetap tinggal di riwayat sebagai yatim.

API OpenAI-compatible menolak riwayat semacam itu dengan HTTP 400 (`messages with role 'tool'
must be a response to a preceding message with 'tool_calls'`). Di `core/model_router.py` error
400 dihitung sebagai kegagalan kandidat → router turun tingkat → kandidat berikutnya menerima
riwayat cacat yang sama → gagal lagi → seluruh rantai habis → giliran dihentikan.

**Inilah "kalau saya ulangi pertanyaan yang sama beberapa kali, dia berhenti".** Setiap
pengulangan menambah panjang riwayat; begitu melewati ambang, pemangkasan mulai memutus pasangan
tool call, dan sejak titik itu tidak ada giliran yang bisa berhasil lagi.

Efek samping kedua: `_compact()` dijalankan **setiap iterasi** dan memotong di titik yang
bergeser terus. Setiap pergeseran membatalkan prefix cache Ollama untuk seluruh percakapan —
prefill kembali dari nol (terukur sebelumnya: 0,1 detik → 18,7 detik).

### 1.3 — P0: Dua subsistem saling bertentangan

Pemangkasan meninggalkan pesan ini di riwayat (`core/agent.py:254`):

> `[hasil tool lama dipangkas ... Panggil ulang tool bila detailnya masih dibutuhkan.]`

Tetapi loop guard (`core/agent.py:690`) menjawab pemanggilan ulang itu dengan:

> `Error: '{tool}' dengan argumen yang sama sudah dipanggil 2 kali di giliran ini, jadi tidak
> dijalankan lagi — hasilnya sudah ada di percakapan di atas. Pakai hasil itu.`

Hasilnya sudah ada di percakapan? Tidak — baru saja dipangkas. Agent diperintahkan memakai
sesuatu yang sudah dihapus, sambil dilarang mengambilnya kembali. Setelah `MAX_BLOCKED_CALLS = 3`
kali, `_give_up()` menghentikan giliran.

### 1.4 — P1: Sub-agent tidak bisa dipanggil agent

`core/subagents.py` mendefinisikan Planner / Researcher / Coder dengan benar, tetapi satu-satunya
jalan mengaktifkannya adalah flag CLI `-r planner` (`cli.py:396`) atau perintah `/role`. Agent
utama **tidak punya tool untuk mendelegasikan**.

Konsekuensinya besar: di Claude Code, eksplorasi ("cari di mana fungsi X dipakai di 40 file")
dijalankan sub-agent terpisah yang context-nya dibuang setelah selesai — yang kembali ke agent
utama hanya kesimpulan 10 baris. Di AJ-Bot, ke-40 hasil `grep` dan `read_file` itu menumpuk di
context utama sampai penuh. **Isolasi context adalah mekanisme anti-halu yang paling kuat, dan
AJ-Bot belum memilikinya.**

### 1.5 — P1: Tidak ada peta struktur proyek

Agent memulai setiap sesi buta. `get_codebase_outline` dan `find_symbols` ada, tetapi harus
dipanggil manual dan mengembalikan teks mentah. Tidak ada:

- peta impor / graf dependensi antar-modul
- peringkat simbol berdasarkan seberapa banyak yang memakainya
- deteksi lapisan arsitektur (entrypoint → service → tool → util)

Untuk pertanyaan "analisa struktur kode proyek ini", Gemini Pro menang bukan karena lebih pintar
tetapi karena bisa menelan seluruh repo. Lawan yang tepat bukan window besar, melainkan **repo
map terkompresi** — 1.500 token yang memuat 80% informasi struktural.

### 1.6 — P1: S.O.L.I.D tanpa pengukuran

`skills/solid-design.md` dan `core/prompts.py:118` menyuruh agent menerapkan S.O.L.I.D. Tetapi
model kecil yang disuruh "terapkan Single Responsibility" hanya bisa menghasilkan retorika, sebab
ia tidak punya cara mengukur apakah sebuah kelas melanggarnya.

Yang membuat penilaian desain jadi konkret adalah angka: panjang fungsi, jumlah parameter, jumlah
cabang, fan-in/fan-out, jumlah tanggung jawab yang tercermin dari kelompok atribut yang dipakai
tiap method. Angka-angka itu bisa dihitung secara statis dan **disuntikkan sebagai fakta** —
persis strategi yang sama dengan `code_context`.

### 1.7 — P2: Lubang keamanan database

`tools/database_tools.py` `DatabaseQueryTool` tidak meng-override `mutates` (default `False`),
dan `db_query` tidak ada di `READ_ONLY_TOOLS` (`cli.py:48-53`). Alur `needs_approval`
(`cli.py:599-612`) karena itu mengembalikan `None` di mode normal → **`DELETE FROM users` atau
`DROP TABLE` dieksekusi tanpa konfirmasi apa pun.**

Bug kedua di file yang sama, `tools/database_tools.py:279-281`: query `SHOW FULL COLUMNS`
disusun ke variabel `query` lalu dibuang; yang dikirim tetap `SHOW TABLES;`. Jadi `db_schema`
untuk MySQL tidak pernah mengembalikan kolom.

### 1.8 — P2: Kode mati membebani pemeliharaan

Tidak diimpor sama sekali oleh jalur CLI: `core/learning_engine.py`, `core/enhanced_agent.py`,
`core/advanced_tools.py`, `core/advanced_prompts.py`, `core/bilingual_support.py`,
`agentic_tools.py`, `ai_agent.py`, `agent_core.py`, `skills/*.py`. Sekitar 2.500 baris yang
membuat setiap analisa berikutnya lebih lambat dan membingungkan.

---

## 2. Kesenjangan terhadap Claude Code

| Kemampuan | Claude Code | AJ-Bot sekarang | Rencana |
|---|---|---|---|
| Manajemen context | Token-aware, summarize otomatis, tool call pairing dijaga | Karakter, potong buta, pairing rusak | Fase 1 |
| Isolasi context | Sub-agent sebagai tool, hasil diringkas | Flag CLI saja | Fase 2 |
| Peta proyek | Repo map + glob paralel | Manual, teks mentah | Fase 3 |
| Rencana kerja | Todo persist + di-inject ulang | `todo_write` ada, tidak di-inject | Fase 1 |
| Verifikasi | Wajib, hasil masuk context | Diminta prompt, tidak ditegakkan | Fase 4 |
| Analisa DB | — | Ada, dangkal & tidak aman | Fase 5 |
| Kualitas desain | Model kuat | Prompt saja | Fase 4 |
| Memori proyek | CLAUDE.md + memory | `AGENTS.md` dibaca, tidak ditulis | Fase 6 |

---

## 3. Rencana Perbaikan Berfase

### FASE 0 — Stabilisasi (½ hari) · **kerjakan lebih dulu, jangan dilewati**

Tanpa fase ini, semua fitur di fase berikutnya akan dibangun di atas context yang bocor.

**0.1 Samakan anggaran context dengan window model**

- Tambahkan properti `context_window` pada `LLMProvider` (`core/llm_provider.py`).
  - `OllamaProvider` → `self.num_ctx`.
  - `OpenAIProvider` → dari tabel per-model, default konservatif 32.000.
  - `RouterProvider` → window kandidat yang sedang aktif (**bukan** yang terbesar).
- Di `CodingAgent.run`, hitung anggaran dari provider, bukan konstanta:
  `budget_tokens = int(provider.context_window * 0.55)`.
  Sisa 45% dicadangkan untuk: output (`max_tokens`), skema tool (±2.000 token untuk 19 tool),
  dan hasil tool berikutnya yang belum ada saat kalkulasi.
- Hapus `DEFAULT_CONTEXT_CHAR_BUDGET`, ganti dengan hitungan token nyata (§0.3).

**0.2 Pemangkasan yang sadar pasangan tool call**

Ganti seluruh `_compact()` dengan pemangkasan berbasis **unit atomik**:

```
unit = [assistant(tool_calls=[a,b,c])] + [tool(a), tool(b), tool(c)]
```

Aturan:
1. Sebuah unit hanya boleh dibuang/diringkas **seluruhnya**, tidak pernah sebagian.
2. Pesan `system` dan pesan `user` asli (bukan blok skill, bukan pesan `[SISTEM]`) **tidak
   pernah dibuang** — inilah jangkar tugas.
3. Tiga unit terakhir selalu utuh.

Tambahkan unit test `test_agent.py::test_compact_preserves_tool_pairing` yang memastikan setiap
pesan `role:"tool"` di hasil pemangkasan selalu didahului `assistant` dengan `tool_calls` berisi
`tool_call_id`-nya. Ini regression test untuk bug 1.2.

**0.3 Hitung token, bukan karakter**

`len(str) / 4` meleset jauh untuk kode (banyak simbol) dan untuk bahasa Indonesia. Pakai
`tiktoken` bila tersedia (`cl100k_base` cukup akurat sebagai perkiraan lintas model), fallback
ke heuristik `len(text) / 3.2` untuk konten kode. Cache hasil per pesan (`id(msg)` → jumlah
token) supaya tidak dihitung ulang tiap iterasi.

**0.4 Putus kontradiksi pemangkasan ↔ loop guard**

- Saat sebuah hasil tool diringkas, catat signature-nya ke `guard["evicted"]`.
- Di `_loop_block`, pemanggilan yang signature-nya ada di `guard["evicted"]` **diizinkan sekali
  lagi** (dan dihapus dari set itu), karena hasilnya memang sudah tidak ada di context.
- Ubah teks pemangkasan agar jujur: alih-alih "panggil ulang bila butuh", tulis ringkasan
  substansial (§1.2 Fase 1) sehingga pemanggilan ulang jarang diperlukan.

**0.5 Tutup lubang keamanan DB**

- `DatabaseQueryTool.mutates` → `True` bila query bukan `SELECT`/`SHOW`/`EXPLAIN`/`DESCRIBE`/
  `PRAGMA`/`WITH ... SELECT`. Deteksi lewat token pertama setelah komentar dibuang.
- Tambahkan `db_schema` ke `READ_ONLY_TOOLS`.
- Di `needs_approval`, tangani `db_query` secara khusus: query tulis → `"menjalankan perintah
  yang MENGUBAH data di database"`, dan tampilkan query lengkapnya di prompt konfirmasi.
- Mode `--yolo` **tetap** meminta konfirmasi untuk `DROP`/`TRUNCATE`/`DELETE` tanpa `WHERE`.
- Perbaiki `database_tools.py:279-281` (query MySQL yang dibuang).

**Kriteria selesai Fase 0:** sesi 60+ giliran pada satu proyek nyata tidak pernah menghasilkan
HTTP 400, dan jawaban di giliran ke-50 masih mematuhi aturan system prompt (uji: minta agent
mengubah file tanpa membacanya lebih dulu — ia harus menolak).

---

### FASE 1 — Context yang Hidup (2 hari)

Setelah context tidak lagi bocor, isinya harus dibuat berkualitas.

**1.1 Ringkasan bergulir, bukan pemotongan**

Ganti "potong 800 karakter pertama" dengan ringkasan yang dihasilkan **secara mekanis** (tanpa
panggilan LLM tambahan — itu mahal pada model lokal):

| Tool | Yang dipertahankan saat diringkas |
|---|---|
| `read_file` | path, rentang baris, daftar nama fungsi/kelas di dalamnya |
| `grep` | pola, jumlah hit, daftar `file:baris` (tanpa isi baris) |
| `glob` / `list_directory` | jumlah + 10 path pertama |
| `run_terminal_command` | perintah, exit code, 5 baris terakhir stderr |
| `code_context` | nama unit, tanda tangan fungsi, daftar pemanggil |
| `edit_file` / `write_file` | path + ringkasan "N baris diubah di sekitar baris X" |
| `db_query` | query, jumlah baris, nama kolom |

Ringkasan ini rata-rata 10× lebih kecil dari aslinya dan mempertahankan hal yang benar-benar
dipakai model untuk mengambil keputusan berikutnya.

**1.2 Papan Status Tugas yang di-inject ulang**

Masalah paling halus dari agent berjalan panjang: tujuan asli tenggelam. Solusinya bukan
mengulang seluruh permintaan, tetapi menjaga satu blok pendek yang selalu berada di **posisi
terakhir** context (posisi terakhir = perhatian model paling tinggi, dan tidak merusak prefix
cache):

```
## Status Kerja
Tujuan: <permintaan user, 1 kalimat>
Selesai: [x] baca cli.py:814-870  [x] identifikasi run_turn
Sedang:  [ ] tambah context_window ke LLMProvider
Berikut: [ ] test pairing tool call
Fakta terkunci:
  - CodingAgent.run dipanggil dari cli.py:845
  - budget context saat ini 240_000 char (core/agent.py:9)
```

Implementasi:
- Perluas `tools/todo_tools.py` `TodoState` agar menyimpan juga "fakta terkunci" — fakta yang
  didapat dari hasil tool dan **tidak boleh hilang** meski hasil tool-nya diringkas.
- Tambahkan tool `remember_fact(fact, source)` — agent memanggilnya saat menemukan fakta kunci
  (lokasi fungsi, nilai konfigurasi, akar masalah bug). Murah, dan langsung menyerang halusinasi:
  fakta terkunci selalu punya `source` berupa `file:baris`.
- `CodingAgent.run` menyisipkan blok status ini di ujung `api_messages` setiap iterasi ≥ 3.

**1.3 Deteksi file basi**

`tools/file_state.py` sudah bisa mendeteksi file yang berubah di disk (`is_stale`), tetapi
informasinya hanya dipakai untuk menolak `edit_file`. Perluas: bila sebuah file yang sudah dibaca
berubah (karena agent mengeditnya sendiri, atau Anda mengeditnya di editor), sisipkan catatan di
blok status — `⚠ cli.py berubah sejak Anda baca; isi di context sudah usang`. Ini menutup kelas
halusinasi "mengedit berdasarkan versi lama".

**Kriteria selesai:** pada tugas 30 langkah, `remember_fact` terpanggil ≥ 3 kali dan agent masih
bisa menyebut lokasi file yang benar di langkah terakhir tanpa membaca ulang.

---

### FASE 2 — Sub-Agent sebagai Tool (2 hari) · **dampak terbesar**

Ini perubahan yang paling mengubah rasa AJ-Bot, karena inilah cara Claude Code menjaga
context-nya tetap bersih.

**2.1 Tool `delegate_task`**

```
delegate_task(role, task, context_hint)
  role         : "researcher" | "planner" | "reviewer"
  task         : instruksi mandiri & spesifik, satu paragraf
  context_hint : fakta yang sudah diketahui agent utama (opsional)
→ mengembalikan HANYA laporan akhir sub-agent (dibatasi ~2.000 karakter)
```

Mekanisme:
- Membuat `CodingAgent` baru dengan `subagent_role` (mesin ini **sudah ada** di
  `core/agent.py:113-119` — tinggal dipanggil).
- Riwayatnya kosong dan terpisah total dari agent utama.
- Sub-agent berjalan `max_iterations=15`, tanpa callback izin (semua tool-nya read-only, jadi
  aman berjalan otomatis).
- Yang masuk ke context agent utama hanya pesan terakhir sub-agent.

Contoh nyata dampaknya: "di mana saja `ToolRegistry` dipakai dan bagaimana pola registrasinya"
saat ini memakan 8 pemanggilan tool dan ±14.000 token di context utama. Lewat `delegate_task`,
biayanya menjadi ±600 token.

**2.2 Peran `reviewer` (baru)**

Peran keempat, read-only, dengan instruksi yang bersifat adversarial:

> Anda adalah REVIEWER. Tugas Anda mencari alasan mengapa perubahan ini SALAH. Baca diff dan
> kode di sekitarnya. Laporkan hanya masalah yang bisa Anda tunjuk barisnya, dengan skenario
> kegagalan konkret (input apa → hasil salah apa). Jangan memuji.

Dipanggil otomatis oleh agent utama sebelum melaporkan "selesai" pada tugas yang menyentuh ≥ 2
file. Verifikasi oleh pihak yang tidak punya bias "saya sudah bekerja keras untuk ini" adalah
salah satu alasan terbesar output Claude Code terasa lebih dapat dipercaya.

**2.3 Routing model per peran — memanfaatkan pipeline Anda**

Pipeline model Anda saat ini memilih berdasarkan kuota & latensi. Tambahkan satu dimensi lagi:
**jenis tugas**. Sub-agent boleh memakai model yang berbeda dari agent utama.

| Peran | Karakter tugas | Model yang cocok |
|---|---|---|
| `planner` | penalaran, sekali jalan, output pendek | model reasoning terkuat yang tersedia (Gemini) |
| `researcher` | banyak panggilan, output pendek | model tercepat & termurah |
| `coder` (utama) | patuh format tool, edit presisi | model coder (qwen2.5-coder) |
| `reviewer` | penalaran kritis | model reasoning terkuat |

Implementasi: `RouterProvider.for_role(role)` yang menyusun ulang urutan kandidat berdasarkan
profil peran. Ini membuat model lemah tidak pernah dipaksa mengerjakan bagian yang menuntut
penalaran — dan itulah sumber kekalahan Anda dari Gemini Pro selama ini, bukan kualitas prompt.

**Kriteria selesai:** tugas "petakan seluruh alur eksekusi dari input user sampai file diedit"
selesai dengan context utama < 20.000 token.

---

### FASE 3 — Pemahaman Struktur Kode (2 hari)

**3.1 Repo map otomatis**

Tool baru `repo_map(focus=None, budget_tokens=1500)`:

1. Pindai seluruh file kode dengan tree-sitter (`tools/tree_sitter_tools.py` sudah menyediakan
   parsernya).
2. Bangun graf: simpul = simbol (fungsi/kelas), sisi = referensi antar-simbol.
3. Beri peringkat dengan PageRank — simbol yang dipakai banyak simbol penting ikut menjadi
   penting. Bila `focus` diisi (mis. file yang sedang dikerjakan), bobot personalisasi PageRank
   diarahkan ke sana.
4. Keluarkan hanya tanda tangan simbol berperingkat teratas sampai anggaran token habis:

```
core/agent.py
  class CodingAgent
    def run(messages, model, workspace_path, temperature, max_tokens, ...) -> list[dict]
    def _dispatch(tool_name, tool_args, workspace_path, guard, ...) -> str
    def _compact(api_messages, budget) -> list[dict]
tools/terminal_tools.py
  class ToolRegistry
    def register(tool=None, **kwargs)
    def to_openai_tools() -> list[dict]
```

Cache di `.agent_index/repo_map.json`, di-invalidate per file lewat mtime. Ini bukan ide baru —
ini pendekatan Aider, dan terbukti membuat model 7B bisa menjawab pertanyaan arsitektural yang
sebelumnya butuh window besar.

**3.2 Suntikkan repo map saat sesi dimulai**

Kirim repo map sebagai pesan pertama setelah system prompt, sekali per sesi. Karena isinya stabil
sepanjang sesi, prefix cache tetap terjaga (aturan dari
`memory/ajbot-latency-and-prefix-cache.md` tetap dipatuhi: apa pun yang berubah tidak boleh
berada di awal prompt).

**3.3 Tool `impact_analysis(target)`**

Menjawab satu pertanyaan yang paling sering menjadi sumber kerusakan: *"kalau saya ubah ini, apa
saja yang ikut rusak?"*

```
impact_analysis("ToolRegistry.register")
→ Pemanggil langsung (7):  tools/__init__.py:27,28,29 ...
→ Pemanggil transitif (2 level): cli.py:520
→ Test yang menyentuh: test_agent.py:41
→ Subclass / implementor: (tidak ada)
→ Risiko: MENENGAH — dipakai lintas 3 modul, tanpa test langsung
```

Wajib dipanggil sebelum mengubah tanda tangan fungsi publik. Tambahkan aturannya ke
`core/prompts.py`, dan tambahkan pemeriksaan lunak: bila `edit_file` mengubah baris `def` yang
menandakan perubahan parameter dan `impact_analysis` belum pernah dipanggil untuk simbol itu,
hasil edit disertai peringatan (bukan penolakan).

---

### FASE 4 — Kualitas Kode & Debugging (2 hari)

**4.1 Tool `design_review(path)` — S.O.L.I.D yang terukur**

Ganti retorika dengan angka. Analisa statis per file, keluarkan hanya pelanggaran:

| Prinsip | Metrik yang dihitung | Ambang laporan |
|---|---|---|
| SRP | jumlah "klaster" method berdasarkan atribut instance yang dipakai | ≥ 2 klaster terpisah |
| SRP | panjang fungsi | > 50 baris |
| OCP | rantai `if/elif` atas tipe atau string konstanta | ≥ 4 cabang |
| LSP | subclass yang meng-override method lalu `raise NotImplementedError` | ada |
| ISP | jumlah abstract method di sebuah ABC | > 7 |
| DIP | modul level tinggi mengimpor kelas konkret alih-alih abstraksi | terdeteksi |
| — | jumlah parameter | > 5 |
| — | kompleksitas siklomatik | > 10 |

Contoh output:

```
core/agent.py — CodingAgent
  ⚠ SRP: 2 kelompok tanggung jawab terdeteksi
      A. loop percakapan   → run, _dispatch                (pakai: provider, tool_registry)
      B. manajemen context → _compact, _msg_size           (tidak pakai atribut instance)
    Saran: pindahkan B ke ContextManager terpisah; B tidak menyentuh state kelas ini
           sama sekali, itu tanda paling kuat ia bukan milik CodingAgent.
  ⚠ Panjang: run() = 246 baris (ambang 50)
```

Perhatikan bentuk sarannya: **berdasarkan bukti, bukan pola umum**. Model kecil sangat sanggup
menindaklanjuti saran seperti ini — yang tidak sanggup ia lakukan adalah menemukannya sendiri.

**4.2 Tool `run_tests(scope)`**

`run_terminal_command` mengembalikan output pytest mentah — bisa ribuan baris, dan model kecil
tenggelam di dalamnya. `run_tests` mem-parsingnya menjadi terstruktur:

```
Ringkasan: 47 lulus, 2 GAGAL, 1 dilewati (8,3 detik)

GAGAL 1 — test_agent.py::test_compact_preserves_pairing
  Assert: assert 'tool_call_id' in msg
  Lokasi: test_agent.py:88
  Kode proyek terdekat di traceback: core/agent.py:266  (result.pop(1))
  Diff nilai: expected 3 pesan, actual 2
```

Baris "kode proyek terdekat" memakai logika yang sudah ada di `tools/debug_tools.py`
(`analyze_traceback`) — memisahkan frame proyek dari frame library. Menyatukan keduanya berarti
debugging tidak lagi memerlukan langkah manual apa pun dari model.

**4.3 Gerbang verifikasi**

Agent tidak boleh menulis kalimat "selesai / sudah diperbaiki / berhasil" pada giliran yang
mengandung `edit_file`/`write_file` **kecuali** giliran itu juga mengandung `code_check` yang
bersih atau `run_tests` yang lulus. Penegakannya di `CodingAgent.run` blok E: bila pola itu
terdeteksi, jangan akhiri giliran — sisipkan satu pesan:

> `[SISTEM] Anda menyatakan pekerjaan selesai, tetapi belum ada verifikasi yang lulus di giliran
> ini. Jalankan code_check pada file yang Anda ubah, atau run_tests, lalu laporkan hasil
> sebenarnya.`

Batasi satu kali per giliran agar tidak menjadi loop. Ini menyerang langsung kebiasaan "mengaku
selesai tanpa bukti" yang menjadi perbedaan rasa paling besar dengan Claude Code.

---

### FASE 5 — Analisa Data & Database (1½ hari)

Selain perbaikan keamanan di Fase 0:

**5.1 `db_schema` yang sungguh memetakan**

Saat ini hanya daftar kolom. Yang dibutuhkan untuk analisa nyata:

- Foreign key & relasi (arah, kolom, tabel tujuan) — inilah yang menjadikannya "peta", bukan
  "daftar".
- Indeks, unique constraint, primary key.
- Perkiraan jumlah baris per tabel (`reltuples` di Postgres, `information_schema.TABLES` di
  MySQL, `COUNT(*)` di SQLite yang kecil) — menentukan tabel mana yang layak diselidiki.
- Output berbentuk teks ringkas dan bisa dicerna:

```
users (≈12.400 baris)
  id PK int | email uniq varchar | created_at timestamptz | org_id → organizations.id
  index: idx_users_email(email), idx_users_org(org_id)
orders (≈98.200 baris)
  id PK | user_id → users.id | status varchar | total numeric | created_at
  index: idx_orders_user(user_id)
```

**5.2 Tool `db_profile(table)`**

Untuk analisa data (bukan sekadar skema): per kolom — persentase NULL, jumlah nilai unik, min/max
untuk numerik & tanggal, 5 nilai tersering untuk kategorikal, contoh 3 baris. Inilah yang
sebenarnya Anda butuhkan saat bertanya "kenapa laporan bulan ini janggal" — dan yang saat ini
harus Anda gali manual lewat belasan `db_query`.

**5.3 Driver Python sebagai fallback**

Sekarang semuanya bergantung CLI eksternal (`psql`, `mysql`, `mongosh`). Bila tidak terpasang,
tool langsung menyerah. Tambahkan fallback berurutan: `psycopg`/`psycopg2` → `pymysql` →
`sqlalchemy`. Deteksi sekali, cache hasilnya.

**5.4 `EXPLAIN` otomatis untuk query lambat**

Bila `db_query` berjalan > 2 detik, jalankan `EXPLAIN ANALYZE` dan lampirkan ringkasannya
(seq scan pada tabel besar, index tidak terpakai). Menjadikan AJ-Bot berguna untuk optimasi,
bukan hanya inspeksi.

**5.5 Cache skema per sesi**

Simpan hasil `db_schema` di state sesi. Skema jarang berubah dalam satu sesi, dan memanggilnya
ulang memboroskan context yang sama berulang kali — pola yang persis sama dengan blok skill.

---

### FASE 6 — Memori Proyek (1 hari)

**6.1 Tulis, jangan cuma baca `AJBOT.md`**

`core/prompts.py:157` sudah membaca `AGENTS.md`/`AJBOT.md`/`CLAUDE.md`. Yang belum ada:
kemampuan menulisnya. Tambahkan tool `remember_project(fact, category)` yang menambahkan baris
ke `<workspace>/.ajbot/PROJECT.md`, dengan kategori: `arsitektur`, `konvensi`, `jebakan`,
`perintah`.

Nilainya baru terasa di sesi berikutnya: agent tidak perlu menemukan ulang bahwa "test dijalankan
dengan `.venv/bin/python -m pytest`" atau "entry point adalah cli.py, bukan app.py". Itu persis
jenis fakta yang selama ini Anda simpan di memori saya, dan seharusnya AJ-Bot menyimpannya
sendiri.

**6.2 Perintah `/compact`**

Meringkas sesi berjalan menjadi satu ringkasan terstruktur (yang sudah dikerjakan, keputusan yang
diambil, fakta terkunci, langkah berikutnya) lalu memulai ulang context dengan ringkasan itu
sebagai fondasi. Ini katup pelepas manual saat sesi menjadi sangat panjang — dan cara paling
sederhana menghindari batas window tanpa kehilangan alur kerja.

**6.3 Bersihkan kode mati**

Pindahkan modul di §1.8 ke `legacy/` atau hapus. Ini bukan kosmetik: setiap analisa berikutnya
(oleh Anda, oleh saya, atau oleh AJ-Bot sendiri) melambat karena harus memilah mana yang hidup.

---

## 4. Urutan Kerja yang Disarankan

Fase 0 wajib lebih dulu. Setelah itu urutannya bisa disesuaikan, tetapi ini urutan dengan rasio
dampak/usaha terbaik:

```
Hari 1      Fase 0        stabilisasi context + keamanan DB
Hari 2-3    Fase 2        sub-agent sebagai tool + routing per peran
Hari 4-5    Fase 1        ringkasan bergulir + papan status + fakta terkunci
Hari 6-7    Fase 3        repo map + impact_analysis
Hari 8-9    Fase 4        design_review + run_tests + gerbang verifikasi
Hari 10     Fase 5        database
Hari 11     Fase 6        memori proyek + bersih-bersih
```

Fase 2 diletakkan sebelum Fase 1 dengan sengaja: begitu sub-agent tersedia, tekanan pada context
utama turun drastis, dan Fase 1 bisa dikalibrasi terhadap beban yang sudah realistis.

---

## 5. Cara Mengukur Keberhasilan

Buat berkas tugas uji tetap, `xplan/benchmark-tasks.md`, berisi 10 tugas nyata dari proyek Anda
sendiri. Jalankan seluruhnya sebelum dan sesudah setiap fase.

| Metrik | Cara ukur | Sekarang (perkiraan) | Target |
|---|---|---|---|
| Tugas selesai tanpa intervensi | manual, 10 tugas | ~4/10 | ≥ 8/10 |
| Halusinasi (menyebut kode yang tidak ada) | hitung manual per sesi | sering | ≤ 1 per 10 tugas |
| Giliran mati karena error provider | log | terjadi | 0 |
| Token context di langkah ke-20 | `last_stats["in_tokens"]` | ~30k+ (meluap) | < 20k |
| Perubahan diverifikasi | ada `code_check`/`run_tests` lulus | jarang | 100% |
| Pemanggilan tool per tugas | `last_stats["tool_calls"]` | tinggi | turun ≥ 30% |

Sepuluh tugas uji sebaiknya mencakup: 2 debugging dari traceback nyata, 2 fitur baru lintas file,
2 refactor S.O.L.I.D, 2 pertanyaan arsitektural, 1 analisa data DB, 1 optimasi query.

Cara uji cepat tanpa jaringan tetap memakai `StubProvider` (pola yang sudah ada di
`test_agent.py`) — memutar ulang skenario tool call jauh lebih cepat daripada menunggu model
lokal.

---

## 6. Yang SENGAJA Tidak Dikerjakan

- **Mengejar window context besar.** Jalan menuju kualitas adalah context yang padat, bukan yang
  luas. Model lokal Anda tidak akan pernah punya 1M window; kompensasinya adalah repo map dan
  isolasi sub-agent.
- **Menambah tool baru sembarangan.** Sudah ada 19 tool; setiap tambahan memperbesar skema yang
  dikirim tiap panggilan dan membuat model kecil bimbang. Semua tool baru di rencana ini
  (`delegate_task`, `repo_map`, `impact_analysis`, `design_review`, `run_tests`, `db_profile`,
  `remember_fact`, `remember_project`) harus dibarengi peninjauan ulang: pertimbangkan menyatukan
  `search_code` ke `grep`, dan `find_symbols` ke `repo_map`.
- **Fine-tuning model.** Rasio usaha/hasilnya jauh lebih buruk daripada perbaikan mana pun di
  dokumen ini.
- **Mengganti loop ReAct dengan graf/state machine.** ReAct sudah cukup; yang kurang adalah
  kualitas context yang masuk ke dalamnya.

---

## 7. Catatan Penutup

Yang membuat Claude Code terasa berbeda bukan satu fitur besar, melainkan konsistensi hal-hal
kecil: context-nya selalu valid, setiap klaim punya sumber, setiap perubahan diverifikasi, dan
eksplorasi tidak pernah mengotori ruang kerja utama. Semua itu adalah rekayasa, bukan bobot
model — dan semuanya bisa Anda bangun di AJ-Bot.

Fase 0 saja sudah akan menghilangkan sebagian besar keluhan Anda hari ini, karena dua gejala yang
paling mengganggu (halu dan berhenti mendadak) berasal dari bug, bukan dari keterbatasan model.

---

## 8. Status Pelaksanaan

Dieksekusi 8 Agustus 2026. Ringkasnya: **Fase 0–6 selesai seluruhnya kecuali tiga butir**
yang dicatat di §8.3, ditambah tiga temuan baru yang muncul saat eksekusi dan ikut
diperbaiki.

Verifikasi: **31 test lulus** di tiga berkas (`test_context.py` 16, `test_agent_loop.py` 8,
`test_agent.py` 7 blok), plus satu uji hidup ujung-ke-ujung memakai rantai provider nyata.

### 8.1 Selesai

| Butir | Status | Bukti / berkas |
|---|---|---|
| **0.1** Anggaran context dari window model | ✅ | `LLMProvider.context_window` + `OllamaProvider` (num_ctx), `OpenAIProvider` (tabel `MODEL_CONTEXT_WINDOWS`), `RouterProvider.context_window` (kandidat AKTIF). `CodingAgent.history_budget()` menggantikan `DEFAULT_CONTEXT_CHAR_BUDGET` |
| **0.2** Pemangkasan sadar pasangan tool call | ✅ | Modul baru `core/context.py`: `build_units()` + `ContextManager.fit()`. Test `test_compact_preserves_tool_pairing` |
| **0.3** Hitung token, bukan karakter | ✅ | `core/context.py:count_tokens()` — tiktoken bila ada, fallback 3,2 char/token |
| **0.4** Putus kontradiksi pemangkasan ↔ loop guard | ✅ | `guard["evicted"]` + `CodingAgent._release_evicted()`; `_loop_block` memulihkan izin. Test `test_evicted_tool_may_be_recalled` |
| **0.5** Tutup lubang keamanan DB | ✅ | `classify_sql()` / `is_destructive_sql()` di `tools/database_tools.py`; `needs_approval` memeriksa query perusak **sebelum** `--yolo`. Bug MySQL `SHOW FULL COLUMNS` yang dibuang ikut diperbaiki |
| **1.1** Ringkasan bergulir per jenis tool | ✅ | `summarize_tool_result()` — peringkas khusus untuk read_file, grep, glob, terminal, code_context, db_* |
| **1.2** Papan status + fakta terkunci | ✅ | `CodingAgent._status_board()`, tool baru `remember_fact`, `TodoState.facts` |
| **1.3** Deteksi file basi | ✅ | `FileTracker.stale_paths()`, muncul di papan status |
| **2.1** Tool `delegate_task` | ✅ | `tools/delegate_tools.py` + `run_subagent()` di `cli.py`. Laporan dibatasi 4.000 karakter |
| **2.2** Peran `reviewer` | ✅ | `REVIEWER_ROLE` di `core/subagents.py`, instruksi adversarial, read-only |
| **2.3** Routing model per peran | ✅ | `Candidate.reasoning` (0–3) + `RouterProvider.for_role()`; planner/reviewer → model penalaran terkuat, researcher → tercepat |
| **3.1** Repo map + PageRank | ✅ | `tools/repo_map.py`, cache `.agent_index/repo_map.json` per-mtime. Terukur 0,2 detik untuk 60 file |
| **3.2** Injeksi repo map saat sesi mulai | ✅ | `inject_repo_map()` di `cli.py`, sekali per sesi, matikan dengan `AJBOT_REPO_MAP=0` |
| **3.3** Tool `impact_analysis` | ✅ | `tools/repo_map.py:ImpactAnalysisTool` — pemanggil langsung, transitif, test, penilaian risiko |
| **4.1** `design_review` S.O.L.I.D terukur | ✅ | `tools/design_review.py` — SRP (klaster atribut), OCP (rantai if/elif), LSP, ISP, DIP, McCabe, panjang & parameter |
| **4.2** `run_tests` terstruktur | ✅ | `tools/test_runner.py` — `PytestParser` memisahkan nama test, baris assert, frame kode PROYEK |
| **4.3** Gerbang verifikasi | ✅ | Blok E di `CodingAgent.run`; klaim selesai tanpa `code_check`/`run_tests` yang lulus ditahan sekali. Test `test_verification_gate_*` |
| **5.1** `db_schema` sebagai peta | ✅ | Kolom + PK + FK (`→ tabel.kolom`) + indeks + perkiraan jumlah baris, untuk SQLite/Postgres/MySQL |
| **5.2** `db_profile` | ✅ | Per kolom: %NULL, kardinalitas, min/max, 5 nilai tersering, penanda anomali |
| **5.3** Driver Python sebagai fallback | ✅ | `_pg_connect` (psycopg/psycopg2), `_mysql_connect` (pymysql/MySQLdb), CLI jadi cadangan |
| **5.4** EXPLAIN otomatis untuk query lambat | ✅ | `_explain_hint()` dipicu di atas 2 detik, menandai seq scan / filesort |
| **5.5** Cache skema per sesi | ✅ | `_schema_cache` di `tools/database_tools.py` |
| **6.1** `remember_project` | ✅ | `tools/memory_tools.py` → `.ajbot/PROJECT.md`, dibaca `build_system_prompt()` |
| **6.2** Perintah `/compact` | ✅ | `compact_history()` di `cli.py`, plus `/context` untuk melihat pemakaian window |
| **6.3** Bersihkan kode mati | ⚠️ sebagian | 10 berkas dipindah ke `legacy/` (lihat `legacy/README.md`). **Rantai `core/enhanced_agent.py` sengaja ditahan** — masih diimpor `app.py` |

### 8.2 Temuan baru saat eksekusi (tidak ada di rencana awal)

Tiga hal yang hanya muncul setelah kodenya benar-benar dijalankan:

1. **Satu hasil tool bisa lebih besar daripada seluruh anggaran.** Aturan "tiga unit terakhir
   selalu utuh" justru menjadi jalan keluarnya prompt melewati window — terukur 60.157 token
   pada window 16.000. Ditambahkan Tahap 4 (`ContextManager._hard_truncate`) yang memotong
   keras bahkan pada unit terlindungi; system prompt tetap tidak pernah disentuh.
   Test: `test_history_never_exceeds_window`.
2. **Loop guard memblokir `run_tests` yang diulang.** Terlihat di uji hidup: agent memperbaiki
   bug, menjalankan test lagi untuk membuktikan, lalu **dihukum** karena argumennya sama. Ini
   bertabrakan langsung dengan gerbang verifikasi yang menuntut bukti. Ditambahkan
   `REPEATABLE_TOOLS` — pengulangan setelah ada perubahan diizinkan, pengulangan beruntun
   tanpa apa pun di antaranya tetap dihentikan. Test: `test_verification_tools_may_repeat`.
3. **Skema 29 tool memakan 7.305 token setiap panggilan** — 22% dari window Ollama 32k.
   `history_budget()` sekarang mengurangkannya secara eksplisit, dan bila window terlalu
   sempit AJ-Bot **memperingatkan sekali per sesi** alih-alih membiarkan prompt meluap diam-diam.

Selain itu, dua bug kecil ikut diperbaiki karena berada tepat di jalur yang disentuh:
perintah `/skills` tanpa argumen tidak pernah menampilkan daftarnya (kode daftarnya tidak
terjangkau setelah `continue`), dan `db_schema` MySQL menyusun query kolom lalu membuangnya.

### 8.2b Perbaikan lanjutan: `repo_map` menggantung di direktori besar

Dilaporkan langsung setelah pemakaian pertama: `aj-bot` dijalankan dari `/home/muhammad`
berhenti di "Memetakan struktur proyek..." dan tidak pernah sampai ke prompt. Traceback
Ctrl-C menunjuk `rank_files()` baris 290. Ada **tiga** sebab terpisah, semuanya diperbaiki:

1. **PageRank punya jalur O(n²).** Bobot simpul tanpa sisi keluar disebarkan lewat loop
   `for rel in nodes` DI DALAM loop per simpul menganggur — pada puluhan ribu file itu
   miliaran operasi per iterasi, dikali 20 iterasi. Sekarang bobotnya dikumpulkan jadi
   satu skalar lalu dibagikan sekali per simpul; hasil numeriknya identik.
   Test: `test_pagerank_handles_dangling_nodes`.
2. **Tidak ada batas pemindaian.** Ditambahkan `MAX_INDEXED_FILES = 2500` dan
   `SCAN_DEADLINE_S = 12`. Batas waktu diperiksa **di dalam penelusuran direktori**, bukan
   hanya saat sebuah berkas kode ditemukan — pada `$HOME` sebagian besar waktu habis untuk
   menelusuri pohon raksasa (Android SDK, arsip build), sehingga batas yang hanya dicek
   per berkas tidak pernah tercapai. Pemotongan **selalu disebutkan** di output peta.
   Test: `test_repo_map_scan_is_bounded`.
3. **Direktori yang bukan proyek tetap dipetakan otomatis.** Ditambahkan
   `looks_like_project()` — peta hanya dibangun otomatis bila ada penanda proyek
   (`.git`, `package.json`, `pyproject.toml`, `go.mod`, ...). Dari `$HOME`, AJ-Bot kini
   melewati pemetaan dan mengatakan alasannya. Test: `test_project_root_detection`.

Terukur setelah perbaikan: repo AJ-Bot 0,17 detik; `$HOME` 1,4 detik dengan keterangan
pemindaian tidak lengkap; menjalankan `aj-bot` dari `$HOME` langsung sampai ke prompt dan
tidak lagi menulis `.agent_index/` ke direktori rumah.

### 8.3 Belum dikerjakan

| Butir | Alasan |
|---|---|
| **6.3** memindahkan `core/enhanced_agent.py` + `core/advanced_tools.py` + `core/advanced_prompts.py` + `core/learning_engine.py` + `core/bilingual_support.py` + `skills/*.py` | Masih diimpor `app.py` (antarmuka Streamlit). Memindahkannya mematikan antarmuka itu — keputusan yang harus Anda ambil, bukan efek samping refactor. Semuanya mati bagi jalur CLI. |
| **§5** berkas `xplan/benchmark-tasks.md` berisi 10 tugas uji | Butuh tugas nyata dari proyek Anda sendiri agar angkanya berarti. Kerangkanya sudah ada di §5; isinya perlu Anda tentukan. |
| **§6** penggabungan tool (`search_code`→`grep`, `find_symbols`→`repo_map`) | Jumlah tool naik 19 → 29. Belum digabung karena butuh keputusan Anda soal mana yang benar-benar tidak terpakai; sementara ini dampaknya sudah diukur (7.305 token) dan diperhitungkan di anggaran. |

### 8.4 Cara memverifikasi sendiri

```bash
.venv/bin/python test_context.py        # 13 test: manajemen context, SQL, design_review, repo_map
.venv/bin/python test_agent_loop.py     # 8 test: ReAct loop dengan provider tiruan
.venv/bin/python test_agent.py          # test tool lama, memastikan tidak ada regresi

aj-bot                                  # peta proyek dimuat otomatis di awal sesi
  /context                              # window model, anggaran, pemakaian, jumlah pemangkasan
  /compact                              # ringkas sesi panjang tanpa kehilangan fakta terkunci
  /todo                                 # daftar tugas + fakta terkunci
```

### 8.5 Catatan jujur soal pengujian hidup

Uji ujung-ke-ujung dengan rantai provider nyata **berhasil**: AJ-Bot menjalankan `run_tests`,
menemukan rumus diskon yang salah, memperbaikinya (`persen` → `persen / 100`), menjalankan
test lagi sampai lulus, lalu `code_check` bersih — dan melaporkannya apa adanya.

Uji yang sama dengan `qwen2.5-coder:7b` lokal **tidak selesai** dalam 12 iterasi: model
berputar-putar dan sempat mengubah berkas test alih-alih memperbaiki kode. Perbaikan di
dokumen ini menghilangkan kegagalan MEKANIS (context meluap, riwayat cacat, agent terkunci),
tetapi tidak membuat model 7B menjadi penalar yang baik. Untuk pekerjaan yang menuntut
penalaran, biarkan router memakai tingkat cloud — itulah alasan `for_role()` ada.

Satu kesalahan proses yang perlu dicatat: uji hidup pertama dijalankan dengan `--yolo` di
dalam repositori ini sendiri, dan model lokal mengedit `core/agent.py` sampai rusak. Sudah
dipulihkan dan diverifikasi utuh (8 method identik dengan HEAD, 4 berubah sesuai rencana).
**Jalankan uji agent di workspace terpisah, jangan di repo AJ-Bot.**
