# Revisi #4 — Phase 0: Audit (tanpa perubahan kode)

Pendamping `revision-aj-bot-4-task-aware-router.md`. Tanggal audit: 2026-11-23.
Tidak ada file kode yang diubah. Yang dijalankan hanya test suite dan `GET /models`
(read-only) ke provider.

## 1. Ringkasan

- Router di `core/model_router.py` sudah jauh lebih matang daripada yang diasumsikan plan
  ChatGPT: klasifikasi 429 harian vs per-menit, Retry-After, backoff bertingkat (fungsinya
  sama dengan circuit breaker per tingkat), ledger kuota persisten, sticky per giliran,
  failover hanya sebelum ada output, deteksi jawaban kosong, dan **urutan per peran
  sub-agent (`for_role`) yang sudah merupakan routing berbasis tugas**.
- **Temuan paling mendesak bukan arsitektur, tapi konfigurasi yang basi**: dari 6 model
  di plan, 2 sudah tidak ada (`deepseek-v4.1-flash` di NIM, `north-mini-code:free` di
  OpenRouter). Di `DEFAULT_CHAIN`, 5 tingkat menunjuk model yang sudah hilang.
- Dua celah nyata yang tidak berkaitan dengan "task routing" tapi lebih berisiko:
  (a) HTTP 400/413 diperlakukan sebagai `transient`, jadi satu request cacat bisa memberi
  cooldown ke seluruh rantai; (b) tidak ada pengecualian file rahasia/`.gitignore`, padahal
  router default mengirim isi workspace ke provider pihak ketiga.
- Kemampuan RAB **tidak punya skill**. Ia bergantung pada model umum yang kuat +
  `run_terminal_command` + paket di `.venv`. Karena itu yang harus dilindungi adalah
  urutan model untuk permintaan non-koding, bukan injeksi skill.

## 2. Baseline test

`.venv/bin/python -m pytest -q test_*.py` → **399 passed, 3 skipped** (102 detik).
`evals/` tidak dijalankan (memanggil model sungguhan, berbayar kuota).

## 3. Arsitektur sekarang

| Komponen | Lokasi | Catatan |
|---|---|---|
| Interface provider | `core/llm_provider.py` | `chat`, `chat_stream` |
| Adapter OpenAI-compatible | `core/openai_provider.py` | timeout httpx read/connect (`:255`), `max_retries=0` saat strict — retry diserahkan ke router |
| Adapter Ollama | `core/ollama_provider.py` | `REQUEST_TIMEOUT` |
| Klasifikasi kegagalan | `core/model_router.py:92` `classify()` | AUTH (401/403/404/410), EXHAUSTED (402, 429 harian), RATE_LIMIT (429 per-menit), TRANSIENT (lainnya) |
| Ledger kuota | `core/model_router.py:146` `QuotaLedger` | `~/.aj-bot/quota.json`, reset harian per zona waktu, reset saat model/key berganti |
| Kandidat | `core/model_router.py:214` `Candidate` | sudah punya `context_window`, `reasoning` (0-3, dari uji bertanggal), `latency_s`, `rpm/rpd`, `tz`, `local`, `quota_group` |
| Router | `core/model_router.py:261` `RouterProvider` | sticky per giliran, failover senyap hanya sebelum output, `EmptyResponse`, `_output_limit` (GLM min 16k) |
| Routing per peran | `core/model_router.py` `for_role()` | planner/reviewer/coder → reasoning tertinggi; researcher → tercepat; lokal selalu di belakang |
| Rantai | `core/model_router.py:668` `build_chain()` | ~20 spec lambda + `DEFAULT_CHAIN`, override `AJBOT_CHAIN`, Ollama selalu terakhir |
| Pemakai router | `cli.py:968` (`-p auto`), `cli.py:1400` (`for_role`), `cli.py:1702` (`begin_turn`) | **Streamlit `app.py` tidak memakai router** (single provider) |
| Mode tugas | `core/agent.py:200` `classify_text` | fix/analyze/refactor/generate/chat — dipakai gerbang bug-fix (`:573`) dan guard (`:817`) |
| Vision | `core/vision.py:61` `cloud_model_sees_images` | daftar izin nama model; model buta → gambar dideskripsikan dulu oleh model vision Ollama |
| Skill | `core/skills.py` | trigger kata kunci, budget 16k char; **tidak ada skill RAB/desain visual** |
| Desain/UI | `tools/render_check.py` (Chrome headless, 375/1280px), `tools/image_tools.py` (`view_image`) | `tools/design_gate.py` adalah gerbang dependency baru, bukan desain visual |
| Keamanan | `core/permissions.py`, `core/shell_policy.py`, `core/sandbox.py` | approval, kebijakan shell, bwrap |
| File | `tools/file_tools.py:17` `IGNORED_DIRS` | hanya daftar folder + dotdir saat listing; tidak membaca `.gitignore` |

## 4. Verifikasi model (live `GET /models`, 2026-11-23)

| Provider | Model | Status | Dipakai di |
|---|---|---|---|
| NVIDIA | `nvidia/nemotron-3.5-lightning-30b-a3b` | ✅ ada | `nvidia_lightning` |
| NVIDIA | `z-ai/glm-5.3-flash` | ✅ ada | `nvidia_glm` |
| NVIDIA | `nvidia/nemotron-3-ultra-550b-a55b` | ✅ ada | `nvidia_ultra` |
| NVIDIA | `deepseek-ai/deepseek-v4.1-flash` | ❌ **tidak ada** (tidak ada model deepseek sama sekali di akun ini) | `nvidia_deepseek_v41` (DEFAULT_CHAIN) |
| NVIDIA | `nvidia/nemotron-3-super-120b-a12b` | ❌ tidak ada (EOL) | `nvidia` (DEFAULT_CHAIN, default `AJBOT_NVIDIA_MODEL`) |
| NVIDIA | `openai/gpt-oss-120b` | ❌ tidak ada | `nvidia_gptoss` (sudah di luar DEFAULT_CHAIN) |
| OpenRouter | `cohere/north-mini-code:free` | ❌ **tidak ada** | `openrouter_code` (DEFAULT_CHAIN) |
| OpenRouter | `poolside/laguna-s-2.1:free` | ❌ tidak ada | `openrouter` (DEFAULT_CHAIN) |
| OpenRouter | `poolside/laguna-xs-2.1:free` | ❌ tidak ada | `openrouter_fast` (DEFAULT_CHAIN) |
| Groq | `openai/gpt-oss-120b` | ✅ ada | `groq_gptoss` |
| Gemini | `gemini-3.8/3.7/3.6/3.5-flash` | ✅ ada | `gemini*` |
| Ollama | `qwen2.5-coder:14b-instruct` | tidak dicek (lokal) | `ollama` |

Model OpenRouter yang saat ini gratis **dan** mengiklankan `tools` (belum diuji secara
agentik — iklan ≠ bekerja, lihat memori router): `nvidia/nemotron-3-ultra-550b-a55b:free`,
`nvidia/nemotron-3.5-lightning:free`, `nvidia/nemotron-3.5-super-vl:free` (vision),
`google/gemma-4-31b-it:free`, `google/gemma-4-26b-a4b-it:free` (vision, dulu lulus uji
agentik), `inclusionai/ling-3.2-flash:free`, `baidu/ernie-5.5-flash-preview:free`, dll.

Akibat sekarang: tiap hari, giliran pertama membakar ±5 request ke tingkat mati (404 →
AUTH → dimatikan sampai reset harian) sebelum sampai ke tingkat hidup. Tidak fatal, tapi
menambah latensi dan noise "turun ke tingkat berikutnya".

Catatan: Groq membalas 403 untuk User-Agent `Python-urllib` (proteksi edge), tapi normal
dengan UA lain — klien `openai` tidak terdampak.

## 5. Celah per area plan

### Registry model
- **Ada:** `Candidate` sudah menyimpan sebagian besar field (window, reasoning, latency,
  rpm/rpd, tz, local, quota_group). Override env per tingkat berjalan.
- **Kurang:** flag `tools`, `vision` (sekarang terpisah di `core/vision.py` berdasar nama),
  `max_output` (sekarang hack `"glm" in model` di `_output_limit`), tipe kuota
  (`daily_reset`/`fixed_credit`/`local` — tersirat di komentar), status aktif (tersirat dari
  keanggotaan `DEFAULT_CHAIN`), prioritas per kategori.
- **Risiko migrasi:** komentar bertanggal di tiap spec adalah catatan pengukuran yang
  berharga. Tabel registry harus mempertahankannya di samping entri, jangan dibuang.

### Task routing
- **Ada:** `for_role()` — persis pola yang dibutuhkan (urutan ulang kandidat yang sama,
  ledger bersama). `classify_text` untuk mode.
- **Kurang:** kategori untuk agent utama (sekarang semua permintaan memakai urutan
  bawaan). Tidak ada kategori non-koding.
- **Rekomendasi:** tambahkan `for_category(cat)` meniru `for_role`, bukan sistem baru.

### Provider health
- **Ada:** 429 harian vs per-menit, Retry-After (detik), backoff 30/120/600s, AUTH
  menonaktifkan tingkat, 410 ditangani, jawaban kosong = gagal, throttle adaptif,
  `quota_group` untuk jatah bersama Gemini, timeout di adapter.
- **Rusak/berisiko:**
  1. **400/413/422 → TRANSIENT** (`classify` jatuh ke default). Request yang cacat
     (riwayat tool_calls salah format, konteks kepanjangan) akan gagal di SEMUA tingkat,
     dan tiap tingkat kena cooldown 30s → seluruh rantai mati sementara karena satu bug
     request. Komentar di `_record_failure` sendiri menyebut "400 thought_signature Gemini
     bersembunyi di balik label ini". Perlu kelas baru `BAD_REQUEST`: jangan cooldown
     tingkatnya, laporkan error, dan untuk context-length coba tingkat ber-window lebih besar.
  2. Retry-After berbentuk HTTP-date tidak di-parse (jatuh ke 60s). Minor.
- **Tidak perlu:** circuit breaker terpisah — backoff ladder + ledger sudah berfungsi
  sebagai breaker per tingkat.

### Context manager / keamanan data
- **Ada:** `IGNORED_DIRS`, proteksi symlink escape, permission & sandbox.
- **Kurang (berisiko):** tidak ada pembacaan `.gitignore` dan tidak ada daftar file
  rahasia (`.env`, `*.pem`, `id_rsa`, `credentials*.json`). `read_file('.env')` tidak
  diblokir, dan isinya terkirim ke provider cloud di `-p auto`. Ini celah yang lebih
  penting daripada token estimation.

### Execution & evaluasi
- **Ada lengkap:** test runner, regression_check, bug_hunt, render_check, gerbang
  bug-fix, gerbang dependency, approval. Tidak perlu interface baru di revisi ini.

### Observability
- **Ada:** ledger mencatat jumlah request, kegagalan terakhir, status per tingkat (`/quota`).
- **Kurang:** latensi per panggilan, token (adapter tidak membaca `usage`), jumlah
  fallback per giliran, tingkat sukses. Ini tambahan murni, risiko rendah.

## 6. Kemampuan non-koding — bagaimana sebenarnya bekerja

| Kemampuan | Bergantung pada | Yang bisa merusaknya |
|---|---|---|
| RAB (Excel/PDF/grafik) | model umum yang kuat + `run_terminal_command` + openpyxl/reportlab/matplotlib di `.venv` + catatan di `.ajbot/PROJECT.md` | routing ke model khusus kode/model kecil; menghapus paket dari `requirements.txt`; mempersempit tools |
| Desain UI | `render_check` (Chrome headless), `view_image`, `core/vision.py` (describe-first untuk model buta) | menghapus tool dari registry; mengirim gambar mentah ke model teks (NIM → HTTP 500) |
| Media | moviepy/pydub/librosa + script; ffmpeg langsung ditolak policy | sama seperti RAB |

Tidak ada skill RAB → tidak ada yang "disuntikkan". Perlindungannya: kategori
`rab`/`media`/`general` harus mengutamakan model ber-`reasoning` tinggi yang menulis
bahasa Indonesia dengan baik, dan tool set tidak boleh disempitkan per kategori.

## 7. Koreksi terhadap prompt revisi #4

1. Test "skill RAB tetap disuntikkan" tidak bisa dibuat — skill-nya tidak ada. Ganti dengan:
   kategori `rab` menghasilkan urutan dengan model `reasoning>=3` non-lokal di depan, dan
   tool set agent identik antar kategori. (Opsional: tambahkan `skills/rab.md` sebagai
   playbook AHS/volume/rekap — itu fitur baru, perlu keputusan terpisah.)
2. "Jangan kirim gambar ke model non-vision" sudah ditangani `core/vision.py`. Registry
   cukup menurunkan flag `vision` dari `cloud_model_sees_images`, jangan logika baru.
3. "Pilih rute sekali per giliran" sudah dilakukan (sticky + `begin_turn`). Kategori cukup
   dihitung di titik yang sama (`cli.py:1702`).
4. "Backward compat Streamlit" — `app.py` tidak memakai router, jadi tidak terdampak.

## 8. Usulan Phase 1 (direvisi, menunggu persetujuan)

Urut menurut nilai/risiko:

- **1a. Bersihkan default yang mati** — keluarkan `nvidia`, `nvidia_deepseek_v41`,
  `openrouter_code`, `openrouter`, `openrouter_fast` dari `DEFAULT_CHAIN`; pertimbangkan
  `nemotron-3-ultra:free` / `gemma-4-31b:free` di OpenRouter setelah **uji agentik**.
  Perlu keputusan user (mengubah perilaku default).
- **1b. Kelas `BAD_REQUEST`** untuk 400/413/422 di `classify()` + test.
- **1c. Registry + `for_category()`** — tabel deklaratif, `build_chain()` tanpa kategori
  menghasilkan urutan identik (setelah 1a), kategori termasuk `rab`/`design`/`media`/`general`.
- **Phase berikutnya:** pengecualian file rahasia/`.gitignore`; observability (latensi,
  token, fallback).
