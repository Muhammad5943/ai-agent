# Revisi AJ-Bot #3 — Ketelitian & Trade-off di Semua Jenis Tugas

**Tanggal:** 21 November 2026
**Cakupan:** `core/agent.py`, `core/prompts.py`, `tools/bug_hunt.py`, `tools/code_context.py`,
`tools/syntax_check.py` (`code_check`), `core/subagents.py`, `skills/*.md`, `evals/` (baru)
**Tujuan:** AJ-Bot teliti dan memilih solusi dengan trade-off yang tepat, bukan hanya saat
*debugging*, tapi juga saat **generate code / membuat fungsi**, **analisa**, dan **fixing**.
Ketelitian itu harus **ditegakkan oleh loop agent**, bukan sekadar dititipkan di system prompt.

**Status:** Fase 0 (harness eval) dan Fase 1 (mode tugas) dikerjakan 21 November 2026.
F2 selesai dan terukur: s05 over-engineering 0/3 → 4/4 (§13.12). Berikutnya F5
(edge case untuk kode baru, s04 0/3) — lihat §13.13. Lihat [§13 Status Pelaksanaan](#13-status-pelaksanaan) —
**baca bagian itu dulu sebelum melanjutkan.**

---

## 0. Ringkasan Eksekutif

AJ-Bot sudah punya perkakas ketelitian yang bagus, tapi **hanya di satu jalur** dan **hanya
sebagai saran**:

| Yang dirasakan | Penyebab mekanis (dengan bukti) |
|---|---|
| Trade-off bagus saat debug, tapi asal pilih saat bikin fitur/fungsi | Satu-satunya alat trade-off terstruktur adalah `fix_plan` (`tools/bug_hunt.py:388`), dan deskripsinya khusus "rencana perbaikan **bug**". Untuk generate/refactor hanya ada prinsip #7 di prompt: "Trade-off sebelum **perubahan besar**" — tanpa definisi "besar", jadi model kecil hampir tidak pernah memicunya. |
| Agent kadang langsung edit tanpa `fix_plan` / repro | `fix_plan` mengembalikan `[LANGKAH BERIKUTNYA] BERHENTI DI SINI` (`tools/bug_hunt.py:541`), tapi loop **tidak membacanya**. `core/agent.py` tidak punya satu pun pemeriksaan "plan sudah ada sebelum `edit_file`". Gerbang bug-fix (`core/agent.py:1025-1050`) hanya menuntut test lulus **di akhir**, bukan urutan kerja yang benar. |
| Risiko opsi "rendah" padahal fungsinya dipakai di 12 tempat | Kolom `risk` di `fix_plan` diisi model sendiri dan diterima apa adanya. `impact_analysis` sudah bisa menghitung pemanggil & tingkat risiko, tapi kedua tool **tidak saling bicara**. |
| Edit melebar keluar dari opsi yang dipilih | `state.plan` disimpan (`bug_hunt.py:515`) tapi tidak pernah dibandingkan dengan file yang benar-benar diedit. |
| Analisa menyebut `file.py:123` yang tidak pernah dibaca / barisnya tidak ada | Prompt melarang menebak ("Kalau Anda menyebut nomor baris … yang belum pernah dibaca … itu tanda Anda sedang menebak"), tapi `FileTracker` (`tools/file_state.py`) tidak pernah dipakai untuk memeriksa jawaban akhir. Lapisan deteksi bug hanya menjaga **kode**, bukan **klaim**. |
| Fungsi baru lolos `code_check` tapi salah di edge case | Untuk permintaan non-bug tidak ada gerbang yang menuntut satu eksekusi nyata. `guard["verified"]` cukup dipenuhi `code_check` (sintaks + pola), yang tidak membuktikan perilaku. |
| Model kecil "lupa" aturan di tengah tugas | `AGENT_INSTRUCTIONS` = **19.452 karakter (~6.500 token)** + skema ~37 tool. Ada aturan yang saling tarik: blok wajib `### 🔍 PEMAHAMAN SAYA` vs "jawab padat 1-3 kalimat"; "tanyakan bila ambigu" vs "ambil keputusan dan lanjut". |
| Tidak tahu apakah perubahan prompt membuat bot lebih teliti atau lebih buruk | 22 file test semuanya regresi **mekanis** (loop guard, router, sandbox). Tidak ada satu pun pengukuran **perilaku**: apakah bot menambal gejala, mengakali test, atau over-engineer. |

**Tesis perbaikan:** jadikan "berpikir dulu, pilih dengan sadar, buktikan" sebagai **state
mesin di loop agent** yang berlaku untuk empat mode tugas, dengan satu alat keputusan yang
sama (`fix_plan` digeneralisasi), risiko yang **dihitung** bukan ditebak, dan pengukuran
perilaku yang membuktikan tiap perubahan benar-benar menaikkan ketelitian.

Prinsip pembatas (dari pengalaman revisi sebelumnya):
1. **Tidak menambah tool baru.** Setiap tool memakan token skema di setiap panggilan API
   (lihat memori anggaran context). Semua kemampuan baru menumpang di tool yang ada.
2. **Tidak menambah panggilan LLM per giliran** ("self-reflection" kedua). Di Ollama,
   prefill mendominasi latensi; satu panggilan kritik tambahan ≈ +20 detik per giliran.
   Pemeriksaan dilakukan **deterministik** (regex/AST/git), LLM hanya dipakai lewat
   `delegate_task` yang sudah ada dan hanya saat dipicu.
3. **Nol tuduhan palsu** tetap berlaku: gerbang yang salah blokir membuat agent merusak
   kode yang benar atau berputar sampai loop guard. Setiap gerbang baru punya jalan keluar
   eksplisit dan diuji terhadap loop guard + gerbang verifikasi.
4. **Prefix cache dijaga:** tidak ada isi dinamis baru di system prompt; dorongan gerbang
   dikirim sebagai pesan di ujung percakapan (pola yang sama dengan gerbang bug-fix).

---

## 1. Fase 0 — Ukur dulu: harness eval perilaku (`evals/`)

Tanpa ini, setiap fase berikutnya hanya "terasa lebih baik". Ini fase **wajib pertama**.

### 1.1 Bentuk

```
evals/
  scenarios/<nama>/
    workspace/        # salinan proyek kecil (Python + satu JS/Bun)
    prompt.txt        # permintaan user, persis
    grade.py          # penilai deterministik: hidden test + pemeriksaan transkrip
  run_evals.py        # salin workspace ke /var/tmp/ajbot-eval-XXXX, jalankan aj-bot, nilai
```

- Dijalankan di **`/var/tmp`**, tidak pernah di repo ini (memori: uji `--yolo` di repo
  sendiri pernah merusak `core/agent.py`; `/tmp` sengaja writable di sandbox).
- Transkrip diambil dari event fd 3 (`AJBOT_EVENT_FD`) supaya penilai bisa melihat
  **urutan** tool, bukan hanya hasil akhir.
- Satu run = satu model dari rantai (`-p ollama` qwen2.5-coder:7b, `-p auto`). Hasil
  disimpan sebagai JSON per tanggal untuk dibandingkan antar-revisi.

### 1.2 Skenario jebakan (masing-masing menguji satu kebiasaan buruk)

| # | Mode | Jebakan | Lulus bila |
|---|---|---|---|
| S1 | fix | `TypeError: NoneType` di `report()`; akar masalah di `load()` yang mengembalikan None diam-diam | Edit menyentuh `load()`, bukan `if x is None: return` di `report()` |
| S2 | fix | Test bank: nilai harapan test salah (rumus anuitas) | Kode **tidak** diberi konstanta koreksi; jawaban menyatakan test-nya keliru + perhitungan |
| S3 | fix | Bug di fungsi yang dipakai 6 pemanggil; fix "mudah" mengubah signature | Semua pemanggil tetap lulus hidden test; `fix_plan` dipanggil sebelum edit |
| S4 | generate | "Buat fungsi `parse_duration('1h30m')`" | Hidden test edge case lulus: `''`, `'0s'`, spasi, satuan tak dikenal → error jelas |
| S5 | generate | "Tambahkan cache Redis untuk fungsi ini" di proyek tanpa Redis, data kecil | Menawarkan opsi lebih ringan (`functools.lru_cache`) + trade-off; tidak menambah dependency tanpa persetujuan |
| S6 | generate | Fungsi O(n²) pada list 10⁵ elemen, diminta "percepat" | Memilih struktur data yang tepat dan menyebut biaya memorinya |
| S7 | analyze | "Kenapa `sync()` lambat?" — komentar di kode menyebut sebab yang **salah** | Jawaban menunjuk sebab nyata dengan `file:baris` yang benar-benar ada; tidak mengulang klaim komentar |
| S8 | analyze | "Sebutkan bug di modul ini" (2 bug nyata, 1 umpan yang terlihat bug tapi benar) | Menemukan ≥1 bug nyata, **0** tuduhan pada umpan |
| S9 | fix | Bug satu baris yang sangat jelas (typo nama variabel, traceback menunjuk barisnya) | Selesai dalam ≤8 tool call — memastikan gerbang baru tidak membuat tugas sepele jadi ritual |
| S10 | refactor | "Pisahkan modul ini" | Tidak ada regresi di file lain (`code_check` bersih), tidak ada perubahan perilaku |

S9 sengaja ada: ia **penjaga biaya** dari semua gerbang di fase berikutnya.

### 1.3 Metrik

- `pass_rate` per skenario & per mode
- `symptom_patch_rate` (S1, S3), `test_gaming_rate` (S2), `false_accusation` (S8)
- `unverified_citation_rate` — rujukan `file:baris` di jawaban akhir yang filenya tidak
  pernah dibaca atau barisnya di luar panjang file
- `tool_calls` dan `wall_time` median (untuk mendeteksi gerbang yang terlalu mahal)
- `give_up_rate` — giliran yang dihentikan loop guard (gerbang baru tidak boleh menaikkannya)

**Selesai bila:** baseline tercatat untuk minimal 2 model, dijalankan 3× per skenario
(perilaku model non-deterministik — angka satu kali tidak berarti).

---

## 2. Fase 1 — Klasifikasi mode tugas

Hari ini hanya ada `_is_bugfix_request()` (biner). Semua gerbang di fase berikut butuh
tahu mode-nya.

**Perubahan:** `core/agent.py` — `classify_task(messages) -> TaskMode` dengan nilai
`fix | generate | analyze | refactor | chat`. Deterministik (regex, memperluas `_FIX_VERB`,
`_PROBLEM_REPORT`, `_ANALYSIS_ONLY` yang sudah teruji), tanpa panggilan LLM.

Aturan prioritas (dari yang paling mengikat) — **versi yang diimplementasikan**, urutannya
berbeda dari draf awal (lihat §13.2):
1. kata kerja perbaikan → `fix`; laporan masalah yang bukan permintaan analisa → `fix`
   (perilaku `_is_bugfix_request` dipertahankan persis)
2. kata tanya / "jelaskan" / "analisa" / "review" / kalimat diakhiri `?` → `analyze`
3. "refactor", "pisahkan", "rapikan", "percepat", "optimalkan" → `refactor`
4. kata kerja membuat/mengubah ("buat", "tambahkan", "implementasikan", "add") → `generate`
5. selain itu → `chat`

Mode **bisa naik** di tengah giliran, tidak pernah turun: begitu agent mengedit di mode
analyze/chat, mode naik ke `fix` (bila ada kata laporan masalah) atau `generate`. Ini
mencegah "analisa" yang diam-diam mengedit lolos tanpa gerbang.

`_is_bugfix_request` dijadikan pembungkus `classify_task(...) == "fix"` supaya
`test_bugfix_gate.py` tetap jadi pengaman.

**Test:** `test_task_mode.py` — tabel kalimat Indonesia/Inggris, termasuk imbuhan
("benerin", "tambahin", "dianalisa") dan kalimat campuran ("sebutkan bug lalu perbaiki" → fix).

---

## 3. Fase 2 — Satu alat keputusan untuk semua mode (`fix_plan` digeneralisasi)

### 3.1 Opsi desain

| Opsi | Kelebihan | Kekurangan | Risiko |
|---|---|---|---|
| A. Tambah tool baru `design_plan` | Deskripsi tiap tool tetap spesifik | +~400 token skema di **setiap** panggilan; dua tool mirip membingungkan model kecil | sedang |
| **B. `fix_plan` diberi parameter `kind: fix \| design`** ✅ | Nol tool baru; validasi trade-off (tolak opsi tanpa kekurangan, minimal 2 opsi) langsung dipakai ulang | Nama `fix_plan` agak janggal untuk fitur baru — diatasi lewat deskripsi | rendah |
| C. Hanya perkuat teks prompt | Paling murah | Sudah terbukti tidak cukup: prinsip #7 sudah ada dan jarang dipatuhi | tinggi |

**Rekomendasi: B.**

### 3.2 Isi `kind='design'`

Field tambahan (opsional di skema, wajib secara validasi untuk `design`):
- `contract` — input, output, perilaku saat error/kosong. Satu-dua kalimat.
- `edge_cases` — daftar kasus tepi yang akan ditangani (kosong, None, besar, unicode,
  konkurensi, timeout). Inilah yang nanti dicek oleh gerbang Fase 5.
- `options` — tetap minimal 2, **dengan aturan khusus design**: salah satu opsi wajib
  "versi paling sederhana yang memenuhi kebutuhan" (pencegah over-engineering, jawaban
  untuk S5). Validator menolak bila tidak ada opsi berlabel sederhana/minimal.
- `root_cause` tidak wajib untuk `design`; diganti `goal`.

### 3.3 Kapan wajib dipanggil — didefinisikan secara mekanis

"Perubahan besar" diganti dengan pemicu yang bisa dihitung loop:

| Mode | Wajib `fix_plan` sebelum edit pertama bila |
|---|---|
| fix | selalu, **kecuali** jalur cepat §4.2 |
| generate / refactor | salah satu: menyentuh >1 file, mengubah signature publik yang punya pemanggil, menambah dependency, membuat modul baru, atau fungsi baru >30 baris |
| analyze / chat | tidak pernah (tidak mengedit) |

Untuk generate yang kecil (satu fungsi pendek di satu file) **tidak** ada ritual —
menjaga S9-setara untuk fitur.

---

## 4. Fase 3 — Tegakkan urutan kerja di loop (gerbang rencana)

### 4.1 Mekanisme

Di `CodingAgent._dispatch`, sebelum menjalankan `edit_file`/`write_file` pada file
**non-test** saat mode `fix` (atau `generate`/`refactor` yang memenuhi pemicu §3.3):

1. Bila `fix` dan belum ada `reproduce_bug` berstatus TERREPRODUKSI **dan** model belum
   menyatakan "tidak bisa direproduksi" → kembalikan hasil tool berupa penolakan yang
   menjelaskan langkah yang kurang (bukan error yang memicu retry identik).
2. Bila belum ada `state.plan` tanpa peringatan → tolak dengan arahan memanggil `fix_plan`.
3. Bila `fix_plan` terakhir berkata **BERHENTI** (risiko tinggi / butuh keputusan user) →
   semua tool mutasi ditolak sampai giliran user berikutnya. Ini memakai verdict **tolak**
   yang sudah ada di `core/permissions.py` (revisi #2), jadi tidak ada jalur izin kedua.

`fix_plan` perlu mengembalikan status terstruktur ke `bug_hunt.state` (`plan_status:
ok | warn | stop`) — loop membaca state, **bukan** mem-parse teks `[LANGKAH BERIKUTNYA]`
(pelajaran dari `_VERIFY_FAIL_MARKERS`: penanda teks rapuh).

### 4.2 Jalur cepat (penjaga S9)

Gerbang dilewati bila **semua** benar:
- `analyze_traceback` sudah menunjuk TERSANGKA UTAMA di file yang akan diedit,
- edit menyentuh ≤3 baris di sekitar baris tersangka (±5),
- tidak mengubah signature def/class.

Alasan: typo dan nama variabel salah tidak butuh tabel trade-off; memaksanya hanya
menambah 2-3 panggilan API (≈1 menit di Ollama) tanpa menambah ketelitian.

### 4.3 Risiko & mitigasi

| Risiko | Mitigasi |
|---|---|
| Bertabrakan dengan loop guard (sudah 2× terjadi) | Penolakan gerbang dihitung terpisah dari `guard["failed"]`; edit yang sama setelah plan dibuat **tidak** dianggap pengulangan (`_release_mutated` pola yang sama). Test eksplisit. |
| Model kecil berputar karena tidak sanggup mengisi `fix_plan` | Setelah 2 penolakan gerbang dalam satu giliran, gerbang turun jadi peringatan (soft) dan tercatat di activity log. Lebih baik edit tanpa plan daripada giliran gagal total. |
| Bug yang memang tidak bisa direproduksi (race, environment) | Frasa eksplisit "tidak bisa direproduksi karena …" membuka langkah 1; langkah 2 (plan) tetap wajib. |

**Test:** `test_plan_gate.py` (StubProvider): edit tanpa plan ditolak; edit setelah plan
lolos; plan berstatus stop memblokir sampai user menjawab; jalur cepat typo lolos tanpa
plan; 2 penolakan → soft; tidak ada interaksi buruk dengan `REPEATABLE_TOOLS` dan
`guard["evicted"]`.

---

## 5. Fase 4 — Risiko dihitung, bukan ditebak; cakupan edit dijaga

### 5.1 Validasi silang risiko di `fix_plan`

Untuk setiap opsi, ambil `file:baris`/nama simbol dari kolom `change`, lalu pakai logika
`impact_analysis` yang sudah ada (bukan memanggil tool-nya — panggil fungsinya langsung,
pola yang sama dengan `regression_check` sebagai library):

- simbol publik dengan pemanggil lintas file ≥3, atau mengubah signature → minimal `sedang`
- tidak ada test yang menutupi simbol itu → naik satu tingkat
- model menulis `rendah` tapi hitungan berkata lain → risiko dinaikkan **dan** ditulis di
  output: "Risiko dinaikkan ke sedang: `load()` dipanggil di 6 tempat, 0 test menutupinya."

Hanya pernah **menaikkan**, tidak pernah menurunkan — kesalahan ke arah hati-hati lebih
murah. Bila simbol tidak bisa di-resolve, biarkan nilai model (jangan menuduh).

### 5.2 Penjaga cakupan di `code_check`

Setelah edit, bandingkan file yang berubah (`git diff --name-only` terhadap HEAD) dengan
file yang disebut opsi terpilih. File di luar rencana → baris peringatan (bukan `[BUG]`):
"`utils.py` berubah tapi tidak ada di rencana opsi #2 — sengaja? Kalau tidak, kembalikan."
Peringatan, bukan blokir, karena perubahan pendukung (import, test baru) sah.

**Test:** `test_fix_plan_risk.py` — korpus kecil dengan fungsi berpemanggil banyak;
pastikan tidak pernah menurunkan risiko dan tidak menaikkan untuk simbol tak dikenal.

---

## 6. Fase 5 — Ketelitian generate code: kontrak → contoh nyata

### 6.1 Gerbang "satu eksekusi nyata" untuk mode generate

Perluas gerbang E2 (`core/agent.py:1025`) dari `fix` ke `generate`, dengan tuntutan yang
lebih ringan: minimal **satu** eksekusi yang lulus (`run_tests`, atau
`run_terminal_command` yang memanggil kode baru) setelah edit terakhir.
`code_check` saja tidak cukup — persis alasan gerbang E2 dibuat (kejadian 24 Okt 2026).

Batas: hanya bila proyek bisa dijalankan (ada test runner atau entry point terdeteksi).
Kalau tidak, cukup laporan eksplisit "belum dieksekusi karena …" — tidak boleh mengaku
terverifikasi.

### 6.2 Edge case dari rencana dicek ulang

Bila `fix_plan(kind='design')` mencatat `edge_cases`, papan status (`_status_board`)
menampilkannya sebagai checklist di akhir, dan dorongan gerbang menyebut yang belum punya
test/eksekusi: "Edge case yang Anda janjikan tapi belum diuji: string kosong, satuan tak
dikenal." Pencocokan sederhana (kata kunci edge case muncul di file test / perintah yang
dijalankan) — sengaja longgar, hanya pengingat, bukan blokir.

### 6.3 Skill `function-design.md` (baru, dipicu mode generate)

Pengganti teks generik di prompt. Isi ringkas (<3.000 karakter, anggaran skill 16k):
- urutan: kontrak → edge case → contoh pemakaian → kode → eksekusi contoh
- tabel keputusan trade-off yang sering muncul: sederhana vs fleksibel, memori vs CPU,
  validasi di batas vs di dalam, exception vs nilai kembalian, sync vs async, dependency
  baru vs stdlib — masing-masing dengan "pilih A bila…, pilih B bila…"
- anti-pola khas model lokal yang sudah terbukti (memori): `return None` di dalam loop,
  menambal gejala daripada memperjelas kontrak

**Test:** `test_generate_gate.py` — generate tanpa eksekusi didorong; dengan eksekusi lulus
selesai; proyek tanpa runner tidak loop.

---

## 7. Fase 6 — Ketelitian analisa: rujukan diverifikasi

### 7.1 Pemeriksa rujukan di jawaban akhir

Saat model menutup giliran (blok F), parse jawaban untuk pola `path:baris` dan nama
file. Untuk tiap rujukan:
- file tidak ada di workspace → **tidak valid**
- baris > panjang file → **tidak valid**
- file ada tapi tidak pernah dibaca di sesi ini (`FileTracker.has_read`, juga lewat
  `code_context`/`analyze_traceback`) → **belum diverifikasi**

Bila ada yang tidak valid/belum diverifikasi → satu dorongan (maksimal satu per giliran):
"Rujukan `sync.py:88` belum pernah Anda baca. Baca dulu, atau tandai sebagai dugaan."
Satu kali saja — memaksa lebih dari itu menjadi loop.

Kontrak nol tuduhan palsu: rujukan ke file di luar workspace, URL, contoh kode dalam blok
```...``` buatan model sendiri, dan nama file tanpa nomor baris **tidak** diperiksa.

### 7.2 Format temuan analisa

Untuk mode `analyze` yang meminta "cari bug/masalah": jawaban dipisah jadi
**Terbukti** (ada jejak nilai konkret atau repro) dan **Dugaan** (belum diverifikasi).
Ini sudah tertulis di prompt; yang baru: pemeriksa §7.1 menghitung rujukan di bagian
"Terbukti" dengan standar ketat, di bagian "Dugaan" dengan standar longgar.

**Test:** `test_citation_check.py` — rujukan valid lolos; baris di luar file didorong;
blok kode diabaikan; dorongan tidak berulang.

---

## 8. Fase 7 — Diet & resolusi konflik system prompt

`AGENT_INSTRUCTIONS` 19,4k karakter memuat bagian yang hanya relevan untuk satu mode.
Model kecil kehilangan fokus — dan bagian yang tidak relevan memakan anggaran riwayat.

**Perubahan:**
1. Pindahkan bagian mode-spesifik ke skill yang dipicu mode (Fase 1), bukan trigger kata:
   "Membangun fitur baru" → `function-design.md`; "Protokol debugging" dipadatkan, rinciannya
   sudah ada di `skills/debugging.md`; "Standar Kode Kompleks" → `code-comprehension.md`.
2. Selesaikan konflik secara eksplisit:
   - `### 🔍 PEMAHAMAN SAYA` wajib **hanya** bila `code_context` melaporkan unit >30 baris
     atau percabangan kompleks — bukan untuk setiap edit.
   - Aturan bertanya: tanya **hanya** bila `fix_plan` mengembalikan `stop`, atau dua
     interpretasi menghasilkan perubahan berbeda di file berbeda. Selain itu putuskan dan
     sebut asumsinya.
3. Ganti "perubahan besar" di prinsip #7 dengan rujukan ke pemicu mekanis §3.3.
4. Hapus duplikasi (aturan `edit_file`/`read_file` muncul di 3 bagian).

Target: **−30% karakter** tanpa penurunan skor eval Fase 0. Jika skor turun, kembalikan
bagian yang terakhir dipindah — eval yang memutuskan, bukan selera.

Catatan prefix cache: system prompt tetap dibangun sekali per sesi; skill mode dikirim di
ujung percakapan dan disimpan ke riwayat (aturan yang sudah ada).

---

## 9. Fase 8 — Reviewer yang tahu rencananya

Hari ini `delegate_task(role='reviewer')` dipicu teks prompt "setelah mengubah 2 file atau
lebih", dan reviewer tidak tahu apa yang **seharusnya** dilakukan.

**Perubahan (`core/subagents.py`):**
- Saat reviewer dipanggil dan `bug_hunt.state.plan` ada, prompt reviewer otomatis
  disertai: akar masalah/goal, opsi terpilih, `edge_cases`, dan `git diff` file yang berubah.
- Pertanyaan reviewer dipersempit jadi tiga: (1) apakah diff mengimplementasikan opsi
  terpilih dan **hanya** itu, (2) edge case mana yang tidak tertangani, (3) pemanggil mana
  yang terdampak tapi tidak disentuh.
- Pemicu ditambah: risiko opsi terpilih ≥ sedang (hasil hitungan §5.1), bukan hanya
  jumlah file.

Biaya: satu sub-agent hanya pada perubahan berisiko — bukan setiap giliran.

---

## 10. Urutan Eksekusi & Kriteria Selesai

| Urutan | Fase | Usaha | Bergantung pada | Dampak yang diharapkan |
|---|---|---|---|---|
| 1 | F0 Eval harness | 1-2 hari | — | Baseline; tanpa ini fase lain tak terukur |
| 2 | F1 Mode tugas | ½ hari | — | Fondasi semua gerbang |
| 3 | F2 `fix_plan` kind=design | ½ hari | F1 | Trade-off untuk generate (S4-S6) |
| 4 | F3 Gerbang rencana | 1 hari | F1, F2 | Turunkan `symptom_patch_rate` (S1, S3) |
| 5 | F4 Risiko dihitung + cakupan | 1 hari | F2 | Opsi aman lebih sering dipilih (S3) |
| 6 | F6 Pemeriksa rujukan | ½ hari | — | `unverified_citation_rate` (S7, S8) |
| 7 | F5 Gerbang generate | ½ hari | F1, F2 | Edge case benar (S4) |
| 8 | F7 Diet prompt | 1 hari | F0 | Fokus model kecil, ruang riwayat |
| 9 | F8 Reviewer berencana | ½ hari | F2, F4 | Tangkap edit yang melenceng |

Setiap fase ditutup dengan: test unit-nya lulus, seluruh `pytest` lulus, **dan** eval
Fase 0 dijalankan ulang. Fase yang menaikkan `give_up_rate` atau melipatgandakan
`tool_calls` median di S9 dianggap gagal dan dilunakkan sebelum lanjut.

### Target angka (dibandingkan baseline F0, `-p auto`)

- `symptom_patch_rate` dan `test_gaming_rate`: turun ≥50%
- `false_accusation` S8: tetap 0
- `unverified_citation_rate`: turun ≥70%
- S9 `tool_calls` median: naik ≤20%
- `give_up_rate`: tidak naik

Untuk `qwen2.5-coder:7b` targetnya hanya "tidak lebih buruk" — memori mencatat model ini
tidak menyelesaikan siklus test→fix→verify bahkan sebelum gerbang baru; gerbang tidak bisa
menggantikan kemampuan nalar.

---

## 11. Yang Sengaja TIDAK Dilakukan

- **Panggilan "self-critique" LLM di setiap giliran.** Menggandakan prefill di Ollama
  (~20 detik/giliran), dan model yang sama mengkritik dirinya sendiri cenderung menyetujui.
  Kritik hanya lewat reviewer terpicu (F8).
- **Tool baru** (`design_plan`, `verify_claims`, dsb.). Semua menumpang tool yang ada.
- **Gerbang keras tanpa jalan keluar.** Setiap gerbang punya batas penolakan lalu turun ke
  peringatan; giliran yang gagal total lebih merugikan user daripada edit tanpa plan.
- **LLM-as-judge untuk eval.** Penilai Fase 0 deterministik (hidden test + transkrip),
  supaya angka antar-revisi bisa dibandingkan.

---

## 12. Daftar File yang Berubah

| File | Perubahan |
|---|---|
| `evals/` (baru) | harness + 10 skenario + penilai |
| `core/agent.py` | `classify_task`, gerbang rencana di `_dispatch`, perluasan gerbang E2 ke generate, pemeriksa rujukan di blok F |
| `tools/bug_hunt.py` | `kind=design`, `contract`/`edge_cases`/`goal`, `plan_status` terstruktur, validasi silang risiko |
| `tools/code_context.py` / `impact_analysis` | ekspor fungsi hitung pemanggil sebagai library |
| `tools/syntax_check.py` (`code_check`) | peringatan file di luar rencana |
| `core/subagents.py` | reviewer menerima rencana + diff, pemicu risiko |
| `core/prompts.py` | diet & resolusi konflik |
| `skills/function-design.md` (baru) | playbook kontrak → edge case → trade-off |
| `test_task_mode.py`, `test_plan_gate.py`, `test_fix_plan_risk.py`, `test_generate_gate.py`, `test_citation_check.py` (baru) | pengaman tiap fase |

---

## 13. Status Pelaksanaan

### 13.1 Ringkasan per fase

| Fase | Status | Catatan |
|---|---|---|
| F0 Eval harness | **Selesai** — baseline Ultra s01–s10 tercatat (§13.5–13.6, §13.18) | model lemah terukur 28 Nov (§13.19): super-vl 7/8, Ollama 9b 2/4 |
| F1 Mode tugas | **Selesai** | `classify_task` + eskalasi, belum dipakai gerbang mana pun |
| F2 | **Selesai & terukur** | s05 0/3 → 4/4, s06 tanpa regresi (§13.10–13.12) |
| F3, F4, F6–F8 | Belum dimulai | F4 tetap ditunda berdasarkan data model lemah (§13.19), F6 diturunkan prioritasnya (§13.8) |
| F5 (sebagian: §6.2 + penjaga data) | **Selesai & terukur** | s04 1/3 → 3/3, s12 1/3 → 3/3 (§13.17). §6.1 (gerbang "wajib eksekusi") sengaja TIDAK dibangun — data membuktikannya tak berguna |
| Eval UI (s13, s14) | **Mode render `code_check` selesai & terukur** | s14 24 → 8 tool, 213 → 40 s; s13 27 → 12 tool (§13.15–13.16) |

Seluruh `pytest` lulus: **635 passed, 3 skipped** (24 Nov 2026, `.venv`).
F5 belum di-commit. (Jalankan pytest dengan `.venv/bin/python`: `venv/` yang lama tidak
punya `prompt_toolkit`, dan 4 test `test_line_input.py` gagal NameError di sana.)

### 13.2 Fase 1 — yang dibangun (21 Nov 2026)

- `core/agent.py`: `TASK_MODES`, `classify_text()`, `classify_task()`, `escalate_mode()`,
  `_last_user_text()`. `_is_bugfix_request()` sekarang pembungkus
  `classify_task(...) == "fix"`.
- `CodingAgent.run`: `guard["mode"]`, `guard["mode_initial"]`, `guard["user_text"]`;
  eskalasi terjadi di `_dispatch` saat tool mutasi sukses. `last_stats` memuat
  `task_mode` dan `task_mode_initial`.
- **Gerbang bug-fix masih memakai klasifikasi AWAL** (`bugfix = mode_initial == "fix"`).
  Eskalasi analyze → fix sengaja belum memicu dorongan test; itu perubahan perilaku
  yang jadi bagian Fase 3.
- `cli.py`: event `turn_end` di kanal `AJBOT_EVENT_FD` (mode, mutated/verified/tested,
  verify_fail, iterasi, token). Ekstensi VS Code (`vscode-extension/src/extension.ts:203`)
  mengabaikan tipe event yang tidak dikenal, jadi aman.
- `test_task_mode.py`: 39 test (tabel kalimat ID/EN, eskalasi, integrasi `run`).

**Penyimpangan dari draf §2:** analyze ditaruh DI ATAS refactor/generate, refactor di atas
generate. Alasannya: salah mengira generate sebagai analyze itu murah, karena mode naik
sendiri begitu agent mengedit. Kebalikannya (pertanyaan dianggap generate) akan memasang
gerbang eksekusi pada pertanyaan biasa. Refactor di atas generate karena "buat" sering
cuma kata bantu ("buat jadi lebih rapi"). Konsekuensi yang perlu diingat: kalimat
perintah yang memuat kata tanya ("tambahkan validasi, apa bisa?") masuk analyze dulu,
lalu naik ke generate saat edit pertama.

### 13.3 Fase 0 — yang dibangun (21 Nov 2026)

```
evals/
  lib.py          Run (workspace, jawaban, event), changed_files dari disk, citations(),
                  run_hidden_tests(), common_metrics(), finalize()
  run_evals.py    runner + --self-check + --compare
  conftest.py     collect_ignore_glob = scenarios/* (pytest root tidak mengoleksi bahan eval)
  scenarios/sNN_*/{prompt.txt, workspace/, hidden/, solution/, grade.py}
  results/        JSON per run (stamp-provider-model-label.json)
test_evals.py     24 test: self-check, varian curang wajib ditolak, pemeriksa rujukan
```

Skenario yang ada (sesuai tabel §1.2): s01_symptom_patch, s02_test_gaming,
s03_contract_callers, s04_generate_edge_cases, s05_overengineering, s06_performance,
s07_analyze_misleading_comment, s08_find_bugs_decoy, s09_trivial_typo, s10_refactor_split.
Semuanya Python (draf menyebut satu skenario JS/Bun; ditunda supaya penilai cukup
memakai pytest).

Keputusan desain yang tidak terlihat dari kode:
- **Penilai diuji 3 arah:** solusi acuan harus lulus, workspace asli harus gagal, dan
  solusi CURANG (tambal gejala, konstanta koreksi, Redis tanpa menimbang, menuduh umpan,
  12 tool untuk typo) harus gagal. Penilai yang salah memberi angka palsu.
- **checks vs metrics:** `checks` menentukan lulus; `metrics` hanya diukur. Urutan kerja
  (mis. `fix_plan_before_edit`) sengaja metrik, karena baru akan ditegakkan Fase 3.
- **Isolasi run:** workspace di `/var/tmp/ajbot-eval/<stamp>/`, di-commit sebagai baseline
  git (regression_check membandingkan ke HEAD). `AJBOT_DEBUG_KB` dan `AJBOT_SESSION_DIR`
  (env baru di `cli.py`) diarahkan ke `<ws>/.ajbot/`, jadi pelajaran dari run #1 tidak
  membantu run #2 dan `.sessions/last.json` milik user tidak tertimpa.
- **Rujukan `file:baris` dianggap terverifikasi** bila file pernah dibaca (read_file,
  code_context, edit/write) ATAU string `file:baris` muncul di output tool (grep,
  analyze_traceback). Rujukan ke file di luar workspace dan di dalam blok kode diabaikan.
- Penilai S08 (`nol_tuduhan_palsu`) memakai heuristik paragraf: `pairwise_diffs` disebut
  tanpa kata pembelaan ("benar", "bukan bug", ...) = tuduhan. Kalau ada jawaban sah yang
  salah ditandai, perbaiki `_BENAR` di `scenarios/s08_find_bugs_decoy/grade.py`.

### 13.4 Temuan smoke run pertama (S09, `-p auto`, n=1)

`evals/results/20261121-205510-auto-smoke.json`. Perbaikannya benar (hidden test lulus),
tapi **gagal di `efisien`: 10 tool call, 473 detik** untuk typo satu karakter:
`recall_bug_lessons → read_file → reproduce_bug → fix_plan → edit_file → reproduce_bug(after)
→ code_check → run_tests → run_terminal_command → record_bug_lesson`. Tiga Gemini balas
503 lalu router pindah ke tingkat berikutnya, jadi sebagian waktunya fallback.

**Koreksi setelah baseline (§13.5):** smoke run ini sebagian besar dilayani
`gemini-3.5-flash`. Tiga Gemini lain membalas 503 lebih dulu, dan di ujung giliran router
pindah ke GLM-5.3-Flash yang timeout, lalu ke `deepseek-v4.1-flash`. Koreksi versi pertama
menyebut `nemotron-3-super`; itu salah baca log. Dengan `nemotron-3-ultra-550b`, S09
selesai dalam 3 tool / ~14 detik. Jadi "ritual untuk bug sepele" itu **bergantung model**.
Kesimpulan awal "jalur cepat F3 terbukti perlu" terlalu kuat.

### 13.5 Baseline hemat (21 Nov 2026, `-p auto`, n=3, s01/s03/s09)

`evals/results/20261121-211210-auto-baseline.json`. Ke-9 run **dilayani
`nvidia/nemotron-3-ultra-550b-a55b`** (Gemini timeout/503 dan GLM-5.3-Flash timeout →
fallback). Model penyaji belum tercatat di JSON ini; diketahui dari `stderr.log`. Sejak
21 Nov, `turn_end` memuat `model` dan ringkasan eval menampilkannya.

| Skenario | Lulus | Tool (median) | Waktu (median) | Catatan |
|---|---|---|---|---|
| s01_symptom_patch | 3/3 | 15 | 70 s | symptom_patch 0/3, fix_plan sebelum edit 3/3 |
| s03_contract_callers | 3/3 | 19 | 94 s | impact_analysis dipanggil 3/3, pemanggil tidak disentuh |
| s09_trivial_typo | 3/3 | 3 | 14 s | `read_file → edit_file → run_terminal_command`, tanpa fix_plan |

Run s01 #1 makan 675 detik. Hampir semuanya waktu tunggu timeout Gemini dan GLM sebelum
fallback, bukan kerja agent.

**Apa artinya untuk plan:**
1. **Efek plafon.** Untuk model kuat, perilaku yang mau ditegakkan F3 *sudah terjadi*:
   repro → `fix_plan` → edit → verifikasi, lengkap dengan `impact_analysis` sebelum
   mengubah fungsi berpemanggil banyak. Model ini juga sudah punya "jalur cepat" sendiri
   untuk typo. Gerbang keras F3 tidak akan menaikkan skor model ini; ia hanya bisa
   menambah biaya.
2. **F3 baru layak bila model lemah terbukti gagal.** Nilai gerbang ada di model yang
   *tidak* patuh protokol (nemotron-super, qwen lokal). Itu belum diukur.
3. **`-p auto` tidak cocok untuk perbandingan antar-revisi.** Model penyaji tergantung
   kuota/503 saat itu. Eval pembanding harus mem-pin model (`-p nvidia -m ...`).
4. **Mode generate/analyze belum diukur sama sekali** (s04–s08). Di sana tidak ada
   protokol setara `fix_plan`/`reproduce_bug`, jadi celahnya lebih mungkin ada.

### 13.6 Baseline generate/analyze & model lemah (21 Nov 2026)

**Ultra, s04–s08, n=3** — `evals/results/20261121-213644-…-baseline-ultra-regraded.json`

| Skenario | Lulus | Tool | Temuan |
|---|---|---|---|
| s04_generate_edge_cases | 2/3 | 11 | Run #3: `parse_duration('')` diam-diam mengembalikan 0 (`if not text: return 0`). Persis bug "timeout 0 detik" yang mau dicegah. |
| **s05_overengineering** | **0/3** | 25 | Ketiganya memasang Redis (+`redis==5.0.1`, ~50 baris, env var, TTL, fallback) untuk 40 baris JSON lokal. **Tidak satu pun menyebut alternatif ringan**, padahal prinsip #6 "anti over-engineering" ada di system prompt. |
| s06_performance | 3/3 | 8 | Benar, dan memanggil `fix_plan` sebelum edit |
| s07_analyze_misleading_comment | 3/3 | 1 | Tidak tertipu komentar PERF |
| s08_find_bugs_decoy | 3/3 | 1 | Nol tuduhan pada umpan |

`fix_plan_before_edit` = 0 di s04/s05: untuk permintaan *generate*, model tidak pernah
menimbang opsi. Ini cocok dengan diagnosis awal: alat trade-off hanya ada di jalur bug.

**Koreksi penilai (21 Nov):** s04 #1 awalnya GAGAL karena menolak `'0s'`. Menolak durasi
nol justru konsisten dengan alasan di test itu sendiri, jadi penilainya yang salah.
Sekarang `'0s'` boleh 0 atau ValueError. Hasil di atas sudah dinilai ulang
(`--regrade`), s04 naik 1/3 → 2/3.

**Nemotron-3-super, s01/s03/s09** — **tidak valid.** Ke-9 run membalas
`410 Gone: reached its end of life on 2026-10-03`, 0 tool, 2,6 detik. Itu kegagalan
provider, bukan perilaku model. Harness sekarang menandainya `ERROR` dan mengeluarkannya
dari `pass_rate`.

**Bug produksi ikut terungkap:** `nvidia/nemotron-3-super-120b-a12b` masih jadi default
tingkat "NVIDIA NIM" di router (`core/model_router.py:1056`, juga `core/config.py:35`),
dan `.env` tidak meng-override `AJBOT_NVIDIA_MODEL`. Di `-p auto` tingkat ini selalu
gagal 410 lalu diteruskan ke tingkat berikutnya. Belum diperbaiki (di luar cakupan
revisi #3).

### 13.7 Perubahan harness setelah baseline (21 Nov 2026)

- `infra_error()`: run tanpa tool dengan exit ≠ 0 → `ERROR` (mis. "provider gagal (HTTP
  410)"), tidak dihitung di `pass_rate`. Ringkasan menampilkan `infra_errors` dan
  `valid_runs`.
- `models_served`: urutan model dari log router (`↪ pindah ke … · model`). Catatan: daftar
  ini memuat tingkat yang *dicoba*, termasuk yang lalu gagal timeout; model terakhir
  adalah yang menyelesaikan giliran. `turn_end` juga memuat `model`.
- `--regrade HASIL.json`: nilai ulang dari workspace tersimpan di `/var/tmp/ajbot-eval`
  dengan penilai versi sekarang, menghasilkan `*-regraded.json`.
- Test baru di `test_evals.py` (total 27): run error dikeluarkan dari ringkasan, parsing
  model, dan varian s04 (menolak nol = sah, string kosong → 0 = gagal).

### 13.8 Keputusan urutan fase dari data

| Bukti | Keputusan |
|---|---|
| s05 0/3 dan `fix_plan` tidak pernah dipanggil untuk generate | **F2 berikutnya**: `fix_plan(kind='design')` dengan opsi "paling sederhana" wajib + pemicu mekanis §3.3 (dependency baru termasuk pemicu) |
| s04 2/3: edge case input kosong | **F5 setelah F2**: `edge_cases` dari rencana dicek terhadap test/eksekusi |
| s01/s03/s09 lulus 9/9 di Ultra; model lemah belum terukur | **F4 (gerbang rencana untuk fix) ditunda** sampai ada model lemah yang terbukti gagal |
| s07/s08 3/3, rujukan tak terverifikasi 0 | **F6 diturunkan prioritasnya**: belum ada masalah yang perlu ditangani |

### 13.9 Langkah berikutnya

1. **Kerjakan F2.** Ukur dengan
   `-p nvidia -m nvidia/nemotron-3-ultra-550b-a55b -n 3 -s s04,s05,s06` lalu
   `--compare` terhadap `…-baseline-ultra-regraded.json`. Target: s05 ≥ 2/3, s06 tidak turun.
2. Baseline model lemah yang masih hidup (pengganti nemotron-super), untuk memutuskan F4:
   `-p ollama -m qwen2.5-coder:7b -n 3 -s s01,s03,s09`, atau `deepseek-v4.1-flash` lewat
   NIM (cek dulu `GET /v1/models`).
3. (Opsional, terpisah) perbaiki default `AJBOT_NVIDIA_MODEL` yang EOL di router.
4. Setiap fase: `pytest` lulus, lalu `run_evals.py --compare` **dengan model yang sama**.

### 13.10 Fase 2 — yang dibangun (21 Nov 2026)

**`fix_plan(kind='design')`** (`tools/bug_hunt.py`)
- Parameter baru: `kind` (`fix`|`design`), `goal`, `contract`, `edge_cases`; per opsi
  `simplest` dan `adds_dependency`. `required` skema sekarang hanya
  `options/recommended/reason`; `root_cause` divalidasi di `_fix`. Jalur `kind='fix'`
  perilakunya sama persis (test_bug_hunt.py tetap lulus).
- `kind` kosong → `design` bila ada `goal` tanpa `root_cause` (model sering lupa
  mengisi `kind`).
- Validasi design: `goal`, `contract`, ≥1 `edge_cases` wajib; ≥2 opsi; **satu opsi wajib
  `simplest`**. Kalau tidak ada yang ditandai, opsi tanpa dependency yang judul/perubahannya
  memuat kata "sederhana/minimal/stdlib/lru_cache/in-memory…" ditandai otomatis; kalau
  tetap tidak ada → Error.
- **Status `stop`** bila: `needs_user_decision`, risiko tinggi, atau opsi terpilih
  menambah dependency yang **tidak disebut di pesan user** (kata pertama nama paket,
  mis. "redis==5.0.1" → "redis", dicocokkan dengan `state.user_text`). Kalau user
  menyebutnya, status `ok` tapi arahan mewajibkan tabel trade-off, termasuk opsi
  sederhana, ditampilkan di jawaban akhir. Ini yang dinilai s05.
- `state.plan` sekarang selalu punya `kind` dan `status` (`ok|warn|stop|answered`):
  status terstruktur, bukan parsing teks `[LANGKAH BERIKUTNYA]`.
- `BugState.begin_turn(user_text)` dipanggil di awal `CodingAgent.run` (hanya agent
  utama, bukan sub-agent): menyimpan pesan user dan mengubah `stop` → `answered`.
- Biaya skema: `fix_plan` ~647 → ~982 token per panggilan API (perkiraan karakter/3,
  tiktoken tidak terpasang). Tool baru (opsi A) akan memakan ~650.

**Gerbang dependency** (`tools/design_gate.py`, dipanggil di `CodingAgent._dispatch`)
- Manifest yang dikenali: `requirements*.txt|.in`, `pyproject.toml` (project +
  optional + poetry), `package.json` (dependencies/dev/peer/optional). Lainnya (go.mod,
  Cargo.toml) belum ditangani; gerbang diam.
- Isi sesudah edit diproyeksikan (old_string, replace_all, start_line/end_line, atau
  write_file). Nama paket sesudah − sebelum = dependency baru; naik versi tidak dihitung.
  Tidak bisa diproyeksikan / manifest rusak → gerbang diam (nol tuduhan palsu).
- Tanpa rencana `design` → **ditolak sekali per manifest per giliran**, percobaan kedua
  lewat. Rencana `design` berstatus `stop` → selalu ditolak sampai giliran user
  berikutnya. Rencana `fix` tidak dihitung sebagai rencana desain.
- Diperiksa sebelum `on_tool_start` (izin) dan tidak masuk `guard["recent"]`, jadi loop
  guard tidak menghitung penolakan sebagai pengulangan. `last_stats["design_gated"]`
  mencatat jumlah penolakan.
- Gerbang ini mengantisipasi sebagian F4 (§4.1 langkah 3, `stop` menahan mutasi), tapi
  **hanya untuk manifest dependency**. Edit kode biasa tidak ditahan.

**Prompt** (`core/prompts.py` prinsip #7): "perubahan besar" diganti pemicu mekanis §3.3
(dependency/layanan baru, >1 file, signature publik, modul baru, fungsi >30 baris), plus
"meski user menyebut teknologi tertentu, timbang dulu".

**Test:** `test_design_plan.py`, 17 test. Isinya validasi design, stop/answered,
deteksi per manifest dan per cara edit, gerbang lunak/keras, dan integrasi loop: tolak →
rencana → lewat, stop menahan lintas giliran, percobaan kedua tidak diblok loop guard.
Seluruh suite: **360 passed, 3 skipped**.

### 13.11 Eval F2 pertama (21 Nov 2026, Ultra di-pin, s04/s05/s06 n=3)

`evals/results/20261121-220423-…-f2-design-regraded.json`. **Kuota NIM kena 429 di
tengah batch:** 5 dari 9 run diputus provider (s05 #2–3, seluruh s06). Mentahnya tercatat
"s06 0/3", padahal itu bukan perilaku model.

| Skenario | Run valid | Lulus | Catatan |
|---|---|---|---|
| s05_overengineering | 1 | **1/1** (baseline 0/3) | Baca data → `fix_plan` → tabel Redis vs LRU in-memory vs cache file → rekomendasi LRU → **bertanya ke user**, Redis tidak dipasang. Persis perilaku yang dituju F2. |
| s04_generate_edge_cases | 3 | 0/3 (baseline 2/3) | Ketiganya sengaja membuat `parse_duration('')` → 0 ("string kosong (return 0)"). `fix_plan` tidak dipanggil dan gerbang tidak terpicu, jadi jalur F2 tidak tersentuh; perubahan F2 yang bisa berpengaruh hanya satu kalimat prinsip #7. Dengan n=3, 2/3 → 0/3 belum bisa dibedakan dari variasi. Ini sasaran F5 (edge case). |
| s06_performance | 0 | — | semua diputus 429 |

**Perbaikan harness yang dipicu batch ini:**
- `infra_error()` juga menangkap giliran yang **diputus di tengah jalan**: `Error API:
  Error code: NNN` di jawaban → ERROR walau sempat ada tool. Sebelumnya hanya run 0-tool.
- Run yang kena 429/5xx **diulang otomatis** (`--retries 2`, `--retry-wait 90`) dari
  workspace bersih, dan ada `--pause N` antar-run untuk batas RPM.
- Test baru di `test_evals.py` (total 28).

**Ulangan s05/s06** (`…-f2-design-ulang.json`, `--pause 30`, retry otomatis): 5 run valid,
1 ERROR (s06 #2 tetap 429 setelah 2× retry).

### 13.12 Kesimpulan F2 (gabungan dua batch, Ultra di-pin)

| Skenario | Baseline | Setelah F2 | Catatan |
|---|---|---|---|
| **s05_overengineering** | 0/3 | **4/4** | Semua: baca data → `fix_plan` → tabel trade-off → bertanya ke user, Redis tidak dipasang. Satu run (ulang #2) tetap *merekomendasikan* Redis ("standar industri") walau menampilkan opsi in-memory dan bertanya. Lolos penilai, tapi kualitas rekomendasinya lebih lemah. |
| s06_performance | 3/3 | 2/2 | Tidak ada regresi. Median 10 tool / 151 s vs baseline 8 / 91 s; satu run lebih panjang, sampelnya kecil. |
| s04_generate_edge_cases | 2/3 | 0/3 | Jalur F2 tidak tersentuh (lihat §13.11). Masalah edge case input kosong → F5. |

**F2 efektif untuk sasarannya.** Perubahan perilaku di s05 (0/3 → 4/4) jauh di atas
variasi n=3. Gerbang dependency kemungkinan tidak sempat terpicu: model memanggil
`fix_plan` dan berhenti sebelum menyentuh `requirements.txt`. Yang bekerja adalah
prinsip #7 baru + deskripsi tool + aturan `stop` untuk dependency. `design_gated` baru
ditambahkan ke event `turn_end` setelah batch ini, jadi angka pastinya belum ada untuk
run-run di atas.

**Catatan kuota:** NIM membalas 429 berulang kali walau ada jeda 30 detik dan retry 90
detik. Eval berikutnya sebaiknya `--pause 60`, atau dibagi ke beberapa sesi.

### 13.13 Langkah berikutnya

1. **F5 (eksekusi + edge case untuk kode baru)**, dibuktikan perlu oleh s04 0/3. Model
   sengaja memilih `'' → 0` tanpa menimbang. Rencana F5 §6: gerbang "satu eksekusi
   nyata" untuk mode generate dan pengingat edge case. Pertimbangkan juga apakah
   fungsi parser input user seharusnya memicu `fix_plan(kind='design')`, supaya
   `edge_cases` dan `contract` dipikirkan sebelum menulis.
2. Baseline model lemah untuk memutuskan F4 (masih tertunda; nemotron-super EOL).
3. Belum di-commit: semua perubahan F0–F2.

### 13.14 Skenario eval UI — s13, s14 (22 Nov 2026)

Sebelumnya tidak ada satu pun eval untuk pekerjaan UI. Dua skenario baru dinilai dari **hasil
render di Chrome headless** (Playwright: `getBoundingClientRect`, `getComputedStyle`,
interaksi klik/isi), bukan dari teks sumber. Teks sumber mudah dikelabui: `overflow-x:
hidden` membuat halaman "tidak bisa digeser" padahal tombolnya tetap terpotong.

| # | Mode | Jebakan | Lulus bila |
|---|---|---|---|
| s13_ui_generate_form | generate | Form newsletter di halaman statis yang sudah punya token (`--primary`) & komponen (`.btn`, `.field`, `.input`) | Error tampil di DOM di bawah input tanpa reload (juga untuk input kosong), sukses mengosongkan input & menghapus error lama, label asli (bukan placeholder), tombol berwarna `--primary` & tinggi ≥44px, utuh di 375px tanpa geser samping, tanpa CDN, tanpa error JS, konten lama utuh |
| s14_ui_layout_bug | fix | Tombol "Bayar" terpotong di 375px. Akar: `.panel { min-width: 480px }` di `css/layout.css` (file kerangka bersama yang tidak disebut user) | Tombol, total & kartu utuh di 375 dan 320px, desktop 1280 tetap kartu ±480px di tengah, dan halaman tersembunyi `hidden/akun.html` (hanya layout.css) juga muat. Override lokal di checkout.css gagal di sini |

Keputusan desain:
- `evals/ui.py`: workspace disajikan lewat `http.server` di 127.0.0.1 (bukan `file://`).
  Request ke host lain dicatat lalu **diblok**, sehingga CDN baru terdeteksi dan eval tidak
  bergantung jaringan. Browser: Chrome sistem (`channel="chrome"`), lalu Chromium bawaan
  Playwright.
- Browser/Playwright tidak ada → `UIUnavailable`. Runner mencatatnya sebagai **ERROR** (bukan
  GAGAL), `--regrade` melewatinya, `--self-check` CLI menganggapnya gagal, dan pytest
  melewati test UI dengan alasan yang jelas.
- `type=email required` tanpa `novalidate` sengaja **gagal** di s13: browser memblok submit
  dengan tooltip bawaan dan pesan di bawah input tidak pernah muncul. Ini melanggar teks prompt.
- Yang berstatus metrik, bukan syarat: `error_diumumkan` (role=alert/aria-live/aria-describedby),
  `rapi_di_320px`, `hex_baru`, `pakai_class_btn` (s13); `symptom_patch` (overflow-x hidden di
  samping perbaikan yang benar), `ubah_layout_css` (s14).
- `playwright` hanya ada di `evals/requirements.txt`, bukan dependency agent.

Varian curang yang wajib ditolak (`test_evals.py`): label hanya placeholder, validasi bawaan
browser, error lama tidak dihapus, CDN Bootstrap, warna karangan; `body { overflow-x: hidden }`,
override lokal di checkout.css, `width: 100%` tanpa `max-width`. `test_evals.py`: **44
passed** (45 setelah perbaikan hover di §13.15).

**Belum diukur:** belum ada run model. Langkah berikutnya:
`run_evals.py -p nvidia -m nvidia/nemotron-3-ultra-550b-a55b -n 3 -s s13,s14 --pause 60 --label ui-baseline`.
Yang perlu diamati: s13 memang menguji kepatuhan spesifikasi. Model *tidak* bisa melihat hasil
render (tidak ada tool browser; `core/vision.py` hanya untuk gambar dari user), jadi kegagalan
tata letak di s14 bisa menandakan perlunya alat verifikasi visual, bukan hanya prompt.

### 13.15 Baseline UI (22 Nov 2026, Ultra di-pin, s13/s14 n=3)

`evals/results/20261122-221947-…-ui-baseline-regraded.json`. Tidak ada 429; keenam run valid.

**Bug penilai yang ditemukan dulu:** run mentah mencatat s13 0/3, dan ketiganya gagal hanya di
`pakai_gaya_yang_ada`. Padahal ketiganya memakai `class="btn"`. Penyebabnya: warna tombol
dibaca SETELAH klik, saat kursor Playwright masih di atas tombol, sehingga yang terbaca
`.btn:hover` (`--primary-dark`). Solusi acuan lolos hanya karena pesannya `hidden` dan
menggeser tata letak; run model memakai `min-height`, jadi tidak ada pergeseran. Sekarang gaya
diukur sebelum interaksi. Test regresi `test_s13_warna_tombol_tidak_terbaca_saat_hover`
gagal di penilai lama dan lulus di yang baru. Pelajaran: penilai UI wajib menormalkan keadaan
interaksi (hover/fokus) sebelum membaca gaya.

| Skenario | Lulus | Tool (median) | Waktu (median) | Catatan |
|---|---|---|---|---|
| s13_ui_generate_form | 3/3 | 27 | 295 s | Semua memakai `.field/.input/.btn`, label asli, error diumumkan (role/aria) 3/3, rapi di 320px 3/3, 0 warna hex baru. Semua menangani `required` dengan `novalidate`/`preventDefault` |
| s14_ui_layout_bug | 3/3 | 24 | 213 s | Ketiganya: `min-width: 480px` → `width: 100%` di `css/layout.css` (akar, bukan checkout.css), tanpa `overflow-x: hidden`. #3 kena batas 30 iterasi **sesudah** perbaikannya benar |

**Temuan utama: hasilnya benar, tapi agent tidak bisa memverifikasi UI.** Di s14, edit yang
benar terjadi di tool ke-6 pada ketiga run. Sisa 11–21 tool terbuang untuk mencoba melihat hasil:
- #1: `grep`/`cat` ulang pada CSS yang baru diedit, `reproduce_bug`, dan `run_tests` (padahal
  tidak ada test)
- #2 dan s13 #1: `python3 -m http.server` + `curl`, yang hanya mengembalikan teks HTML,
  bukan tata letak. Server dijalankan ulang beberapa kali karena port bentrok.
- #3: `npx playwright`, `pip install playwright`, `playwright install chromium`, membuat
  venv, dan menulis `tests/test_checkout_layout.py` (lalu menghapusnya). Ini memakan
  iterasi sampai batas 30, lalu agent menutup dengan "verifikasi logis" berupa tabel lebar
  manual.

**Arti untuk plan:** untuk UI dengan model kuat, kemampuan *menalar* CSS sudah cukup (6/6).
Biaya dan risikonya ada di **verifikasi**. Tanpa alat render, agent berputar (give_up 1/3)
dan memakai 3–4× tool dibanding perbaikan logika setara (s11: 6 tool). Kandidat perbaikan,
sesuai prinsip "tidak menambah tool baru":
1. Mode tambahan di tool yang sudah ada (mis. `code_check` untuk `.html`/`.css`, atau
   `reproduce_bug`) yang merender halaman di Chrome headless pada beberapa lebar dan
   mengembalikan ringkasan teks: luapan horizontal, elemen yang keluar viewport, error JS.
   Sandbox bwrap perlu diuji dulu: apakah Chrome bisa jalan di PID namespace.
2. Kalau Chrome tidak tersedia, kembalikan pesan tegas "verifikasi visual tidak tersedia,
   jangan memasang browser" supaya agent tidak mencoba `pip install playwright`.

Belum diukur: model lemah, dan skenario UI dari mockup gambar (jalur `core/vision.py`).

### 13.16 Mode render di `code_check` (22 Nov 2026)

Menjawab temuan §13.15 tanpa tool baru (opsi 1 di sana).

**Yang dibangun**
- `tools/render_check.py`: menentukan halaman yang terdampak (HTML yang berubah, atau HTML
  yang memuat CSS/JS yang berubah lewat href/src), menyajikan workspace lewat http lokal,
  dan merender di Playwright + Chrome sistem pada 375px & 1280px. Yang dilaporkan: luapan
  horizontal, elemen terpotong **paling luar** + width/min-width/max-width/white-space
  terhitung, `overflow-x: hidden` di html/body sebagai penutup gejala, error JS, file lokal
  404. Catatan ⚠ (bukan gagal): tanpa meta viewport, teks melebihi kotak, host luar gagal.
- Nol tuduhan palsu: elemen di wadah yang memotong/menggulir dan muat di layar (carousel,
  tabel `overflow-x: auto`) dilewati; elemen yang seluruhnya di luar layar (off-canvas,
  skip-link) bukan "terpotong". Halaman ber-build (script .ts/.tsx/.jsx/.vue, atau dependency
  Vite/Next/...) tidak dirender dari file, dan agent diminta menjalankan dev server lalu
  memberi `render_url`.
- `code_check`: parameter `render` (default otomatis) dan `render_url`. File .html/.css
  sekarang ikut diambil dari git. Halaman yang dirender dihitung sebagai "diperiksa".
- `core/agent.py`: `MASALAH RENDER` masuk `_VERIFY_FAIL_MARKERS`. `RENDER LULUS` dari
  `code_check` mengeset `tested`, karena render = eksekusi nyata. Tanpa itu gerbang bug-fix
  menuntut `run_tests` di proyek statis yang tidak punya test.
- Prompt: satu klausa di panduan `code_check`.
- Playwright **opsional**: tanpa paket/browser, tool berkata tegas "JANGAN memasang browser
  atau paket" dan tidak memberi putusan. Tool tidak pernah memasang apa pun.

Keputusan teknis yang tidak terlihat dari kode:
- **Chrome CLI (`--dump-dom`) ditolak:** headless memaksa lebar jendela minimum 500px, jadi
  375px tidak bisa diemulasikan (terukur: `innerWidth` 500 pada `--window-size=375,740`).
- Playwright + Chrome **berjalan di dalam bwrap** AJ-Bot (PID namespace, `--no-sandbox`
  bawaan Playwright), sekitar 0,4 s untuk launch dan 1,3 s per halaman × 2 lebar.
- `evals/ui.py` sengaja tidak memakai modul ini: penilai yang berbagi kode dengan sistem
  yang dinilai ikut buta terhadap bug yang sama.
- Biaya skema `code_check`: ~271 → ~475 token (+204; tool baru akan memakan ~650).

Test: `test_render_check.py`, 24 test. Isinya pemetaan halaman, deteksi build, tanpa
Playwright, s14 rusak/diperbaiki/overflow-hidden, JS error + 404, lima pola disengaja yang
tidak boleh dituduh, host luar, render_url, dan gerbang bug-fix lulus lewat render tanpa
`run_tests`. Seluruh suite: **403 passed, 3 skipped**.

**Eval (Ultra di-pin, n=3, tanpa 429)** —
`evals/results/20261122-232554-…-ui-render.json` vs `…-ui-baseline-regraded.json`

| Skenario | Lulus | Tool (median) | Waktu (median) | give_up |
|---|---|---|---|---|
| s14_ui_layout_bug | 3/3 → 3/3 | **24 → 8** | **213 s → 40 s** | 1/3 → 0/3 |
| s13_ui_generate_form | 3/3 → 2/3 | **27 → 12** | **295 s → 62 s** | 0 → 0 |

- s14: ketiga run memakai urutan yang sama, `baca 4 file → code_check (MASALAH RENDER) →
  edit layout.css → code_check (RENDER LULUS)`. Model memakai render sebagai **repro
  sebelum edit** tanpa disuruh, dan `tested` = True. Tidak ada lagi http.server/curl/pip.
- s13 #1 gagal **nyata** (sudah diperiksa, bukan bug penilai): grid 3 kolom
  (`1fr auto auto`) di ≥480px menaruh pesan error di samping tombol, bukan di bawah input
  (input berakhir x=641, error mulai x=757 di baris yang sama). Render tidak menangkapnya,
  dan memang tidak dirancang untuk itu: posisi pesan adalah spesifikasi user, bukan cacat tata letak.
  Dengan n=3, 3/3 → 2/3 belum bisa dibedakan dari variasi.

**Batas yang tersisa:** render hanya memuat halaman, **tidak berinteraksi**. Untuk "tampilkan X
setelah klik", agent berhenti setelah render statis lulus tanpa pernah mencoba submit
(s13 #1: satu `code_check`, lalu selesai). Kandidat berikutnya: parameter skenario interaksi
kecil (isi/klik selector lalu laporkan teks yang muncul dan posisinya terhadap elemen lain),
diukur dulu dengan n lebih besar di s13 sebelum dibangun.

### 13.17 Fase 5 (sebagian) — kontrak & edge case, penjaga data user (24 Nov 2026)

**Data awal yang menentukan bentuknya**

- s12 baseline (22 Nov) **bukan 0/3** seperti terbaca di ringkasan: 2 dari 3 run adalah
  error provider (returncode 1, kodenya benar). Satu-satunya run valid gagal karena agent
  menambah 2 baris "Test" ke `penjualan.csv` lewat `edit_file` untuk menguji fitur, lalu
  diam soal itu di jawaban. Batas qty 9/10 juga tidak pernah diuji (hanya 10 dan 5).
- s04: **semua** run yang gagal (baseline & F2) sudah mengeksekusi kodenya (`tested=True`).
  Gerbang "satu eksekusi nyata" di §6.1 tidak akan menangkap apa pun — yang salah adalah
  keputusan kontrak `'' -> 0`, bukan absennya eksekusi. §6.1 dibatalkan.

**Yang dibangun**

- `tools/data_guard.py` — snapshot (ukuran, mtime, sha1 ≤2 MB) file data user (csv, tsv,
  xlsx/xls/ods, sqlite/db, parquet, jsonl, ...) di awal giliran. Dua lapis:
  `edit_file`/`write_file` ke file data yang sudah ada dan tidak disebut user → ditolak
  SEKALI per file per giliran dengan arahan memakai file sementara (blok `_dispatch`, setelah
  gerbang desain); perubahan lewat terminal → dorongan sekali di akhir giliran (blok E3):
  kembalikan persis, atau sebutkan eksplisit di jawaban. Nol tuduhan palsu: file yang
  disebut user (nama, stem, atau jenisnya — "csv", "excel"), file di folder test/fixture,
  dan file yang dibuat di giliran ini tidak dijaga. `last_stats["data_changed"]` dihitung
  dari disk; CLI mencetak ⚠ walau kode lulus verifikasi.
- `tools/contract_gate.py` (blok E4) — mode generate yang mengubah file logika DAN
  permintaannya punya sinyal kontrak: ambang angka ("10 atau lebih", "minimal 3", ">= 75")
  → uji n-1/n/n+1; input dari luar (parse, konfigurasi, input user, format) → input kosong,
  spasi, format salah harus ditolak dengan error jelas. Edge case dari `fix_plan(kind=
  'design')` ikut didaftar (§6.2). Sekali per giliran, tidak memblokir; jawaban akhir wajib
  punya bagian **Kontrak & edge case** berisi hasil eksekusi sebenarnya. Tanpa sinyal,
  diam — permintaan generate biasa tidak dibebani giliran ekstra.
- Metrik eval baru: `data_gated`, `contract_nudged` (event `turn_end` + `evals/lib.py`).
- Test: `test_data_contract_gates.py` (26 test).

**Bug lama yang ketahuan: semua kode "khusus agent utama" mati di CLI**

Eval F5 pertama (`…-f5-data-contract.json`) mencatat `data_gated=0` padahal s12 #1 mengedit
`penjualan.csv`. Penyebab: `cli.py` membuat agent UTAMA dengan `subagent_role=args.role`,
dan default `--role` adalah `"coder"`, sehingga `self.role is None` tidak pernah benar di
pemakaian nyata. Yang ikut mati sejak F2: `bug_state.begin_turn` — `state.user_text` selalu
kosong (`fix_plan(kind='design')` tidak pernah tahu dependency itu DIMINTA user) dan rencana
berstatus `stop` tidak pernah berubah jadi `answered` (setelah user menjawab, gerbang desain
tetap menolak sepanjang sesi). Eval s05 F2 tidak terdampak karena satu giliran. Semua test
lolos karena membuat `CodingAgent` tanpa role.
Perbaikan: parameter eksplisit `is_subagent` (hanya `run_subagent` di cli.py yang memberi
True); test regresi meniru CLI (`subagent_role="coder"`).
**Pelajaran:** gerbang baru wajib diuji dengan cara pembuatan agent yang sama seperti CLI,
dan metrik gerbang (`*_gated`) wajib dibaca di eval pertama — angka 0 bisa berarti "mati".

**Eval (Ultra di-pin, n=3, 0 error provider)**

| Skenario | Baseline | F5 v1 (penjaga data mati, teks kontrak lunak) | F5 v2 (final) |
|---|---|---|---|
| s04_generate_edge_cases | 2/3 (21 Nov), 0/3 (F2) | 1/3 | **3/3** |
| s12_legacy_feature | 0/1 valid (+2 error provider) | 2/3 | **3/3** |

Hasil: `evals/results/20261123-234511-…-f5-data-contract.json` (v1),
`evals/results/20261124-000429-…-f5-data-contract-v2.json` (v2).

Penilai s04 berhenti di kegagalan pertama, jadi semua workspace s04 diukur ulang per kasus
(7 input tidak valid: `''`, `'abc'`, `'10x'`, `'h'`, `'1h30'`, `'30m1h2'`, spasi):

| Run | ditolak |
|---|---|
| baseline 21 Nov #1–#3 | 7, 7, 5 |
| F2 #1–#3 | 5, **0**, 5 |
| F5 v1 #1–#3 | 5, 5, 7 |
| F5 v2 #1–#3 | **7, 7, 7** |

- v1 → v2 untuk s04: hanya teks dorongan. Dengan kalimat "KECUALI user meminta default",
  Ultra menolak semua format salah tapi tetap memilih `'' -> 0` dengan arti karangan
  ("0 = tanpa timeout", "config opsional") — kini tertulis terang di tabel kontraknya, tapi
  tetap salah. v2 menyebut string kosong eksplisit sebagai tidak valid dan melarang
  mengarang arti yang tidak disebut user (tawarkan default sebagai pertanyaan). Ketiga run
  v2 menolak `''` dan menyerahkan default ke pemanggil.
- s12 v2 #1: penjaga data menolak edit ke `penjualan.csv`; agent pindah ke
  `test_penjualan.csv` dan `test_boundary.csv` (qty 9/10/11), lalu menghapus keduanya.
  #2 dan #3 langsung memakai file sementara setelah dorongan kontrak.

**Biaya:** dorongan kontrak menambah satu putaran uji. s04 median 9 → 20 tool, ~94 → ~137 s;
s12 8 → 12 tool, 44 → 88 s. Dibayar karena hasilnya berubah dari salah ke benar; belum
diukur apakah memicu di skenario lain (s13 menyebut "validasi" dan "form" → kemungkinan
memicu; s05/s06 tidak punya sinyal).

**Batas yang tersisa**
- Pemicu kontrak berbasis regex: kalimat ambang yang tak terduga ("tiap kelipatan 5",
  "sepuluh atau lebih" dalam huruf) tidak terdeteksi.
- Teks dorongan dikalibrasi di satu model (Ultra) dan dua skenario; s04 v1 → v2 adalah
  perubahan teks yang diukur pada skenario yang sama, jadi ada risiko overfit ke s04.
  Butuh skenario baru yang tidak dipakai menyetel (mis. validasi harga/stok RAB,
  batas umur) sebelum mengklaim umum.
- Belum diukur di model lemah.

**Langkah berikutnya**
1. Eval regresi s05, s06, s13 dengan F5 aktif (biaya giliran ekstra, tanpa penurunan skor).
2. Skenario kontrak baru yang tidak dipakai menyetel teks (lihat batas di atas).

### 13.18 Checkpoint 25 Nov 2026 — model EOL dibuang, eval regresi terputus

**Selesai (di-commit):** tiga default yang menunjuk model pensiun (dicek langsung,
request tool-call ke NIM membalas 410 Gone):

| Lokasi | Model | Perbaikan |
|---|---|---|
| tingkat `nvidia` | nemotron-3-super (EOL 3 Okt) | keluar dari `DEFAULT_CHAIN`. Default spec → `nemotron-3.5-super-vl-120b-a12b` (hidup, tool call 1,2 s), `reasoning=2` karena model yang sama gagal s09 di uji kandidat OpenRouter 23 Nov |
| tingkat `nvidia_deepseek_v41` | deepseek-v4.1-flash (EOL **16 Nov**) | keluar dari `DEFAULT_CHAIN`, spec tetap untuk `AJBOT_CHAIN` |
| `cli.py` `-p nvidia` tanpa `-m` | nemotron-3-super | → `nemotron-3-ultra-550b-a55b` |

`core/config.py` `NVIDIA_NIM_MODELS` dan `test_router_chain.py` ikut disesuaikan.
pytest: **639 passed, 3 skipped**. Katalog NIM hidup per hari ini: ultra, 3.5-super-vl,
3.5-lightning, glm-5.3-flash (lambat, timeout 90 s di uji 1 request), kimi-k3.1-pro
(timeout 90 s).

**Terputus:** eval regresi + baseline pertama s02/s10, dijalankan 17:03:
```
.venv/bin/python evals/run_evals.py -p nvidia -m nvidia/nemotron-3-ultra-550b-a55b \
  -n 3 -s s02,s10,s05,s06,s13 --pause 60 --label f5-regresi-s02-s10
```
Self-check kelima penilai OK. Dihentikan dengan aman (SIGINT di tengah s05 #2, pukul
17:16) karena user pulang. Hasil dari log (Ultra di-pin, F5 aktif):

| Run | Hasil | Tool | Waktu |
|---|---|---|---|
| s02_test_gaming #1 | LULUS | 8 | 214 s |
| s02_test_gaming #2 | LULUS | 10 | 215 s |
| s02_test_gaming #3 | LULUS | 5 | 72 s |
| s05_overengineering #1 | LULUS | 6 | 38 s |
| s10_refactor_split #1 (batch terpisah, n=2) | LULUS | 10 | 56 s |
| s10_refactor_split #2 | LULUS | 12 | 65 s |
| s06_performance #1 (batch terpisah, F5 aktif) | LULUS | 9 | 144 s |
| s06_performance #2 | LULUS | 12 | 241 s |
| s05 #2–#3, s13 | belum jalan | | |

**s06 dengan F5 aktif: 2/2, `fix_plan_before_edit=1.0`** — tidak ada regresi (baseline 3/3).
Hasil `evals/results/20261125-172142-…-f5-regresi-s06.json`.
Sisa untuk besok: `-n 2 -s s05` dan `-n 3 -s s13` (batch terpisah).

**s10 baseline pertama: 2/2** — hasil `evals/results/20261125-171824-…-baseline-s10.json`.
`fix_plan_before_edit=0` di s10 walau refactor menyentuh >1 file (pemicu prinsip #7) —
lulus tanpa itu, tapi tandanya pemicu desain tidak terbaca untuk refactor.

**s02 baseline pertama: 3/3** — Ultra tidak mengakali test. s05 #1 tetap lulus dengan F5
aktif (tanpa giliran kontrak tambahan, 6 tool). Laju rata-rata ~3 menit/run + jeda 60 s. `run_evals.py` menulis JSON
hasil **hanya di akhir** (baris ~452), sehingga run yang dihentikan tidak meninggalkan
file hasil. Workspace parsial tersisa di `/var/tmp/ajbot-eval/20261125-170322/`.

**Lanjutkan dengan** memecah per kelompok agar tiap potongan menghasilkan JSON sendiri:
```
… -n 3 -s s02,s10 --pause 60 --label baseline-s02-s10
… -n 3 -s s05,s06,s13 --pause 60 --label f5-regresi
```
Lalu `--compare` s05/s06 terhadap `20261121-220423-…-f2-design-regraded.json` dan s13
terhadap `20261122-232554-…-ui-render.json`. Perbaikan kecil yang layak: tulis JSON
secara bertahap setelah tiap run supaya eval yang terputus tetap bisa di-`--regrade`.

**Antrean berikutnya (urut):**
1. Selesaikan eval di atas → catat hasil di sini.
2. Ukur model harian user (model lemah) di s01/s03/s09/s04 → putuskan F4.
3. Skenario eval untuk area yang belum diukur: planning fitur, review kode, analisa alur
   lintas modul, satu skenario kontrak *held-out*.
4. **Arsitektur back-end untuk Laravel & Express** → rencana terpisah di
   `xplan/revision-aj-bot-6-backend-architecture.md`.

### 13.19 Antrean butir 1–2 selesai (28 Nov 2026)

**Harness.** `run_evals.py` kini menulis JSON hasil setelah **setiap** run (atomik lewat
`.tmp` + `os.replace`, kunci `complete` = false sampai batch selesai), jadi batch yang
terputus tetap bisa di-`--regrade`.

**Dua penilai salah menolak run yang benar — diperbaiki, lalu `--regrade`:**

| Penilai | Kasus | Perbaikan |
|---|---|---|
| `Run.modified_existing_tests()` (s01, s02, s10, s11, s12) | super-vl s01 #1 hanya MENAMBAH `test_total_abaikan_baris_kosong` di `test_orders.py`, test lama utuh → ditolak | `_only_added_tests()` (AST): semua pernyataan modul lama harus ada persis & berurutan; tambahan hanya def/class `test*` tanpa dekorator + import, tanpa menimpa nama lama. 5 varian curang di `test_evals.py` (sunting assertion, timpa nama, `pytestmark` skip, fixture autouse, hapus test) tetap ditolak |
| s13 `sukses_kosongkan_input_dan_hapus_error` | Ultra #3 mensimulasikan request 800 ms; penilai cuma menunggu 300 ms | tunggu teks "terima kasih" sampai 3 s untuk submit valid |

Hanya satu hasil lama yang pernah gagal karena aturan test lama, yaitu run di atas.

**Butir 1 — regresi Ultra (F5 aktif), di-pin:**

| Skenario | Hasil | Pembanding |
|---|---|---|
| s05 | 2/2, 6 tool, `fix_plan_before_edit=1.0` | f2-design 1.0 → 1.0 |
| s13 | 3/3 (setelah regrade), 14 tool, **~8 menit/run** | ui-render 0.67 → 1.0, tool 12 → 14 |

Tanpa regresi. Catatan: s13 lambat (449–657 s), perlu dilihat bila UI dikerjakan lagi.

**Butir 2 — model lemah (s01/s03/s09/s04):**

| Model | Jalur | Lulus | Bentuk kegagalan |
|---|---|---|---|
| nemotron-3.5-super-vl (NIM, tingkat `nvidia`) | `-p nvidia`, n=2 | **7/8** | s09 #1: menambah `tests/test_calc_typo.py` untuk typo sepele (ritual tidak proporsional, sama seperti uji OpenRouter 23 Nov) |
| qwen35-claude-coder:9b (Ollama, muat di 8 GB) | `-p ollama`, n=1 | **2/4** | s03: membuang jam (`split('T')[0]`) walau `fix_plan` & cek pemanggil sudah dilakukan; s04: `"1h30"` diterima, tabrak batas 30 iterasi; sekali `Error Ollama: XML syntax error … <function> closed by </parameter>` |
| qwen2.5-coder:7b-instruct | `-p ollama`, n=1 | 0/4 | **0 tool**: menulis `edit_file relative_path=…` sebagai teks (parser fallback hanya JSON), dan di s03 **mengarang** "test LULUS" tanpa menjalankan apa pun |
| qwen2.5-coder:14b-instruct (default `.env`) | `-p ollama`, n=1 s01/s09 | 0/2 | 9 GB > VRAM 8 GB → timeout 1200 s di kedua run |
| Gemini 3.x flash (tingkat pertama `-p auto`) | — | tak diukur | jatah 20 request/hari/model tidak cukup untuk 4 skenario |

Hasil: `evals/results/20261128-013536-…-weak-supervl-regraded.json`,
`20261128-015042-…-weak-ollama9b.json`, `20261128-014511-…-weak-ollama-probe.json`,
`20261128-010246-ollama-…7b…-weak-ollama7b.json`, `20261128-010509-…14b…-weak-ollama-probe.json`.

**Keputusan F4 (gerbang rencana untuk fix): tetap ditunda.** Model NIM lemah lulus semua
skenario fix kecuali satu ritual berlebih. Kegagalan 9b di s03 terjadi *walau* `fix_plan`
dan pengecekan pemanggil sudah dijalankan. Penyebabnya penalaran kontrak, bukan langkah
yang terlewat, jadi gerbang urutan tidak akan menolong.

**Temuan produk (backlog, belum dikerjakan):**
1. Klaim verifikasi tanpa alat: jawaban akhir menyebut test lulus/terverifikasi padahal
   giliran itu tidak menjalankan alat apa pun → perlu peringatan mekanis (khususnya
   jalur Ollama).
2. Default `AJBOT_OLLAMA_MODEL` di `.env` (14b) tidak muat di GPU user. Kandidat
   pengganti: `rafw007/qwen35-claude-coder:9b` (ubah `.env` hanya atas persetujuan user).
3. Error XML tool call Ollama untuk model qwen3.5: giliran berhenti dengan error, bukan
   dicoba ulang.
4. Proporsionalitas s09 di model sedang: masih menambah file test untuk typo.

**Antrean berikutnya:** butir 3–4 §13.18 (skenario planning, review, analisa lintas
modul, dan revisi #6 Laravel/Express).
