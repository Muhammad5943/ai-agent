# Aj Bot Agent 🤖

Asisten AI coding dengan dukungan:
- ✅ **Ollama Local** - Model 100% lokal tanpa API key
- ✅ **OpenRouter** - Akses model premium & gratis
- ✅ **NVIDIA NIM** - Model enterprise-grade
- ✅ **File Attachment** - Upload gambar & file teks
- ✅ **Tool Calling** - Eksekusi command, baca/tulis file otomatis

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
./venv/bin/streamlit run app.py
```

**Test Ollama:**
```bash
./venv/bin/python test_ollama.py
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
