# Aj Bot Agent 🤖

Asisten AI coding dengan dukungan:
- ✅ **Rantai multi-provider** - Model cloud gratis dulu, Ollama lokal saat kuota habis
- ✅ **Ollama Local** - Model 100% lokal tanpa API key
- ✅ **Groq** - `openai/gpt-oss-120b` dengan free tier API
- ✅ **OpenRouter** - Akses model premium & gratis
- ✅ **NVIDIA NIM** - Model enterprise-grade
- ✅ **File Attachment** - Upload gambar & file teks
- ✅ **Tool Calling** - Eksekusi command, baca/tulis file otomatis

---

## 🔀 Rantai Multi-Provider (mode `auto`, default CLI)

`aj-bot` memakai model cloud gratis selama kuotanya masih ada, lalu turun ke Ollama
lokal yang tidak terbatas — dan naik lagi sendiri setelah kuota harian direset.

```
Gemini → NVIDIA NIM DeepSeek V4.1 Flash → Groq gpt-oss-120b → NVIDIA NIM → OpenRouter → Ollama (lokal)
```

Urutannya bukan selera, melainkan dua aturan:

1. **Kuota gratis yang terisi ulang lebih dulu.** Gemini, Groq, dan OpenRouter dipakai
   sebelum tingkat NVIDIA NIM biasa. DeepSeek V4.1 Flash NIM diprioritaskan setelah Gemini
   sesuai urutan yang diminta; gpt-oss-120b NIM menjadi cadangan setelah Groq.
2. **Yang cepat lebih dulu.** Diukur pada prompt uji yang sama:

   | Tingkat | Model | Waktu |
   |---|---|---|
   | NVIDIA NIM | `nvidia/nemotron-3-super-120b-a12b` | **2,7 detik** |
   | DeepSeek (via NIM) | `deepseek-ai/deepseek-v4-flash` | 145 detik |
   | DeepSeek (via NIM) | `deepseek-ai/deepseek-v4-pro` | 250 detik |

   Keduanya benar hasilnya, tapi satu giliran agent memanggil API 5–8 kali. Itulah
   sebabnya DeepSeek ada di bawah NIM. Naikkan `deepseek` di `AJBOT_CHAIN` bila Anda
   memang ingin DeepSeek yang mengerjakan dan tidak keberatan menunggu.

```bash
aj-bot --quota      # sisa kuota tiap tingkat & kapan reset
aj-bot -p ollama    # paksa lokal saja (mis. untuk kode klien yang tidak boleh keluar)
aj-bot -p groq      # paksa Groq gpt-oss-120b
```

Tingkat tanpa API key otomatis dilewati; isi key-nya di `.env` untuk mengaktifkan.
Untuk Groq, tambahkan `GROQ_API_KEY=...`. Endpoint langsungnya
`https://api.groq.com/openai/v1`, model bawaan `openai/gpt-oss-120b`.
Free Plan Groq saat ini membatasi model ini ke 30 RPM, 1.000 permintaan/hari,
8.000 token/menit, dan 200.000 token/hari; respons 429 akan membuat router turun
ke kandidat berikutnya.

Dua catatan tentang isi rantai:

- **DeepSeek tidak punya free tier di API resminya**, dan per Agustus 2026 tidak ada
  varian `:free` di OpenRouter. Tingkat `deepseek` karena itu dilayani lewat kredit
  gratis NVIDIA NIM — atau lewat API resmi berbayar bila `DEEPSEEK_API_KEY` diisi.
- **GitHub Models sedang dipensiunkan** dan saat ini membalas `410
  github_models_retirement_brownout`. Tingkatnya tetap ada supaya langsung jalan bila
  layanannya kembali; router menutupnya sendiri setelah satu percobaan per hari.

Cara kerjanya:

| Kejadian | Tindakan router |
|---|---|
| `429` kuota harian | Tingkat itu ditutup **sampai tengah malam** di zona waktu providernya |
| `429` limit per-menit | Jeda ~60 detik; setelah itu jarak antar-request dijaga untuk sisa hari |
| `401` / `404` / `410` | Dimatikan sampai key/model di `.env` diganti atau ganti hari |
| `5xx` / timeout | Backoff bertingkat 30 detik → 2 menit → 10 menit |
| Jawaban kosong | Dianggap gagal — jatah token habis di penalaran, tingkat berikutnya yang menjawab |

Dua hal yang perlu diketahui:

- **Provider dikunci per giliran.** Sekali satu tingkat dipakai di awal giliran, ia
  dipertahankan sampai giliran selesai. Satu tugas yang dikerjakan bergantian oleh
  beberapa model menghasilkan langkah yang saling bertentangan.
- **Kode Anda dikirim ke pihak ketiga** di mode `auto`. Pakai `-p ollama` untuk
  workspace yang isinya tidak boleh meninggalkan laptop.

Status kuota tersimpan di `~/.aj-bot/quota.json` supaya provider yang sudah habis
tidak ditembak ulang setiap kali `aj-bot` dijalankan.

---

## 🚀 Cara Menjalankan

### 1. Mode Ollama Local (Gratis, Private)

**Prasyarat:**
```bash
# Install Ollama (jika belum)
curl -fsSL https://ollama.com/install.sh | sh

# Jalankan Ollama server
ollama serve

# Install model (pilih salah satu)
ollama pull qwen2.5-coder:32b     # Best for coding
ollama pull llama3.2:latest       # Lightweight
ollama pull llava:latest          # Vision/multimodal
```

**Jalankan Agent:**
```bash
cd ~/apps/ai-agent
./.venv/bin/streamlit run app.py
```

**Test Ollama:**
```bash
./.venv/bin/python test_ollama.py
```

---

### 2. Mode OpenRouter / NVIDIA NIM

1. Dapatkan API key dari [OpenRouter](https://openrouter.ai) atau [NVIDIA NIM](https://build.nvidia.com)
2. Masukkan API key di sidebar aplikasi
3. Pilih model yang tersedia

---

## 📎 File Attachment / Multimodal

Agen sekarang mendukung **upload file**:

| Tipe File | Deskripsi |
|-----------|-----------|
| 🖼️ Gambar (PNG/JPG/WEBP/GIF) | Analisis vision - deskripsikan gambar, baca diagram, OCR |
| 📄 File Teks (TXT/PY/JS/MD/JSON) | AI akan membaca isi file sebagai konteks |

**Contoh penggunaan multimodal:**
- Upload screenshot error → AI akan debug
- Upload diagram arsitektur → AI akan jelaskan
- Upload mockup UI → AI akan buat kode HTML/CSS

> **Note:** Untuk vision, gunakan model yang support seperti `llava`, `bakllava`, `moondream`, atau model vision di OpenRouter.

---

## 🛠️ Tools yang Tersedia

| Tool | Fungsi |
|------|--------|
| `list_directory` | List file & folder di workspace |
| `read_file` | Baca isi file |
| `write_file` | Tulis/buat file baru |
| `search_code` | Cari kode di semua file (grep) |
| `run_terminal_command` | Jalankan bash/command |

---

## 💡 Contoh Prompt

### Analisis Proyek
```
"Tolong daftarkan semua file di folder ini, baca file utama, dan jelaskan arsitektur aplikasinya."
```

### Debug dengan Screenshot
```
[Upload screenshot error]
"Saya mendapat error ini. Tolong analisis dan berikan solusinya."
```

### Generate Kode dari Gambar
```
[Upload mockup UI]
"Buatkan kode HTML/CSS yang mirip dengan mockup ini."
```

### Auto-generate Unit Test
```
"Baca file utils/math.py, lalu buatkan unit test lengkap untuk semua fungsinya."
```

---

## 🔧 Troubleshooting

### Ollama tidak terhubung
```bash
# Cek Ollama berjalan
curl http://localhost:11434/api/tags

# Jalankan Ollama service
ollama serve
```

### Model vision tidak bisa analisis gambar
Pastikan menggunakan model vision:
```bash
ollama pull llava:latest
# atau
ollama pull bakllava:latest
```

---

## 📁 Struktur Project

```
ai-agent/
├── app.py              # Aplikasi Streamlit utama
├── ai_agent.py         # Versi CLI
├── ollama_client.py    # Client Ollama API
├── ollama_tools.py     # Helper tools Ollama
├── test_ollama.py      # Test script Ollama ⭐ NEW
├── PLAN.md             # Dokumentasi lengkap
└── README.md           # Ini
```

---

## 🎨 UI Preview

Antarmuka dark mode premium dengan:
- Sidebar konfigurasi provider
- File uploader untuk attachment
- Chat history persisten
- Status tool execution real-time

---

**Selamat coding! 🚀**
