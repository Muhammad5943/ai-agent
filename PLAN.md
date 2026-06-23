# Rencana Implementasi: AI Agent Lokal dengan Qwen-Coder 32B (Ollama)

## Deskripsi

Membangun sebuah **AI Agent** yang berjalan sepenuhnya secara **lokal** di laptop, memanfaatkan model **Qwen-Coder 32B** yang sudah tersedia di Ollama. Agent ini dirancang untuk membantu menulis kode, melakukan reasoning teknis, debugging, dan penjelasan kode — tanpa memerlukan koneksi ke API eksternal atau API key apapun.

> **PENTING**: Model Qwen-Coder 32B berjalan **100% lokal** via Ollama. Tidak ada API key eksternal yang dibutuhkan. Endpoint yang digunakan adalah `http://localhost:11434`.

---

## Arsitektur Sistem

```
┌─────────────────────────────────────────────────────────┐
│                    AI Agent System                       │
│                                                         │
│   ┌──────────┐    ┌─────────────┐    ┌──────────────┐  │
│   │ CLI Mode │    │  Web UI     │    │  Python API  │  │
│   │ (REPL)   │    │  (Flask)    │    │  (Library)   │  │
│   └────┬─────┘    └──────┬──────┘    └──────┬───────┘  │
│        │                 │                   │           │
│        └────────────┬────┘───────────────────┘           │
│                     │                                     │
│            ┌────────▼────────┐                           │
│            │   Agent Core    │                           │
│            │  - Memory/History                           │
│            │  - Tool Calling │                           │
│            │  - Reasoning    │                           │
│            └────────┬────────┘                           │
│                     │                                     │
│            ┌────────▼────────┐                           │
│            │  Ollama Client  │                           │
│            │  localhost:11434│                           │
│            └────────┬────────┘                           │
│                     │                                     │
│            ┌────────▼────────┐                           │
│            │ Qwen-Coder:32B  │                           │
│            │  (Local Model)  │                           │
│            └─────────────────┘                           │
└─────────────────────────────────────────────────────────┘
```

---

## Prasyarat

### 1. Pastikan Ollama Berjalan

```bash
# Cek apakah Ollama aktif
ollama list

# Jalankan Ollama jika belum aktif
ollama serve

# Pastikan model tersedia
ollama pull qwen2.5-coder:32b
```

> **CATATAN**: Nama model di Ollama biasanya `qwen2.5-coder:32b`. Sesuaikan dengan output `ollama list` di sistem Anda.

### 2. Python & Dependencies

```bash
# Buat virtual environment
python -m venv qwen-env
source qwen-env/bin/activate

# Install dependencies
pip install requests flask rich prompt_toolkit
```

---

## Struktur Project

```
ai-agent/
├── PLAN.md                  ← File ini
├── requirements.txt         ← Daftar dependencies
├── ai_agent.py              ← Core agent + CLI
├── web_server.py            ← Flask web interface
├── ollama_client.py         ← Wrapper Ollama API
├── tools/
│   ├── __init__.py
│   ├── code_runner.py       ← Eksekusi kode lokal
│   └── file_reader.py       ← Baca/tulis file
└── templates/
    └── index.html           ← UI web sederhana
```

---

## Rencana Implementasi

### Langkah 1: `ollama_client.py` — Wrapper Ollama API Lokal

```python
import requests
import json
from typing import Generator

OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5-coder:32b"

def chat(
    messages: list[dict],
    model: str = DEFAULT_MODEL,
    stream: bool = True,
    temperature: float = 0.2,
) -> Generator[str, None, None] | str:
    """
    Kirim pesan ke Ollama dan dapatkan respons.

    Args:
        messages: List of {"role": "user/assistant/system", "content": "..."}
        model: Nama model Ollama
        stream: Streaming response (True untuk real-time output)
        temperature: Kreativitas model (0.0 = deterministik, 1.0 = kreatif)
    """
    url = f"{OLLAMA_BASE_URL}/api/chat"
    payload = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "options": {
            "temperature": temperature,
            "num_ctx": 8192,          # Context window
            "num_predict": 4096,      # Max token output
        }
    }

    if stream:
        with requests.post(url, json=payload, stream=True) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if line:
                    chunk = json.loads(line)
                    if not chunk.get("done"):
                        yield chunk["message"]["content"]
    else:
        resp = requests.post(url, json=payload)
        resp.raise_for_status()
        return resp.json()["message"]["content"]

def list_models() -> list[str]:
    """Daftar model yang tersedia di Ollama lokal."""
    resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags")
    resp.raise_for_status()
    return [m["name"] for m in resp.json()["models"]]
```

---

### Langkah 2: `ai_agent.py` — Core Agent dengan CLI

```python
import sys
from ollama_client import chat

SYSTEM_PROMPT = """Kamu adalah AI Agent spesialis coding bernama QwenCoder.
Tugasmu adalah:
1. Menulis kode yang bersih, efisien, dan terdokumentasi dengan baik
2. Melakukan reasoning mendalam sebelum memberikan solusi
3. Menjelaskan kode dengan bahasa yang mudah dipahami
4. Mendeteksi dan memperbaiki bug
5. Memberikan saran best practices

Saat menulis kode:
- Selalu sertakan komentar penjelasan
- Berikan contoh penggunaan jika relevan
- Sebutkan potensi edge case atau keterbatasan
- Gunakan bahasa Indonesia untuk penjelasan, kode dalam bahasa Inggris
"""

class QwenAgent:
    def __init__(self, model: str = "qwen2.5-coder:32b"):
        self.model = model
        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]

    def chat(self, user_input: str, stream: bool = True):
        """Kirim pesan dan dapatkan respons agent."""
        self.history.append({"role": "user", "content": user_input})

        full_response = ""
        for chunk in chat(self.history, model=self.model, stream=stream):
            print(chunk, end="", flush=True)
            full_response += chunk
        print()  # newline setelah respons selesai

        self.history.append({"role": "assistant", "content": full_response})
        return full_response

    def reset(self):
        """Reset conversation history."""
        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
        print("✓ Conversation history direset.")

def main():
    """CLI REPL untuk berinteraksi dengan AI Agent."""
    agent = QwenAgent()
    print("🤖 QwenCoder AI Agent (Ctrl+C atau ketik 'exit' untuk keluar)")
    print("   Perintah: /reset = hapus histori | /model = ganti model")
    print("-" * 60)

    while True:
        try:
            user_input = input("\n💬 Anda: ").strip()
            if not user_input:
                continue
            if user_input.lower() in ["exit", "quit", "keluar"]:
                print("👋 Sampai jumpa!")
                break
            if user_input == "/reset":
                agent.reset()
                continue

            print("\n🤖 QwenCoder: ", end="")
            agent.chat(user_input)

        except KeyboardInterrupt:
            print("\n👋 Sampai jumpa!")
            sys.exit(0)

if __name__ == "__main__":
    main()
```

---

### Langkah 3: `web_server.py` — Web Interface dengan Flask

```python
from flask import Flask, request, jsonify, render_template, Response
from ollama_client import chat, list_models
import json

app = Flask(__name__)

# Simpan histori per sesi (untuk produksi, gunakan Redis/database)
sessions = {}

SYSTEM_PROMPT = """Kamu adalah AI Agent spesialis coding. Bantu user menulis,
menjelaskan, dan memperbaiki kode dengan penjelasan yang jelas dan detail."""

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/models", methods=["GET"])
def get_models():
    """Endpoint untuk mendapatkan daftar model tersedia."""
    try:
        models = list_models()
        return jsonify({"models": models})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/chat", methods=["POST"])
def chat_endpoint():
    """Endpoint chat dengan streaming response."""
    data = request.json
    session_id = data.get("session_id", "default")
    user_message = data.get("message", "")
    model = data.get("model", "qwen2.5-coder:32b")

    if not user_message:
        return jsonify({"error": "Pesan tidak boleh kosong"}), 400

    # Inisialisasi histori sesi
    if session_id not in sessions:
        sessions[session_id] = [
            {"role": "system", "content": SYSTEM_PROMPT}
        ]

    sessions[session_id].append({"role": "user", "content": user_message})

    def generate():
        full_response = ""
        for chunk in chat(sessions[session_id], model=model, stream=True):
            full_response += chunk
            yield f"data: {json.dumps({'chunk': chunk})}\n\n"

        sessions[session_id].append({
            "role": "assistant",
            "content": full_response
        })
        yield f"data: {json.dumps({'done': True})}\n\n"

    return Response(generate(), mimetype="text/event-stream")

@app.route("/api/reset", methods=["POST"])
def reset_session():
    """Reset histori percakapan untuk sesi tertentu."""
    data = request.json
    session_id = data.get("session_id", "default")
    if session_id in sessions:
        del sessions[session_id]
    return jsonify({"status": "ok", "message": "Sesi direset"})

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
```

---

### Langkah 4: `requirements.txt`

```
requests>=2.31.0
flask>=3.0.0
rich>=13.0.0
prompt_toolkit>=3.0.0
```

---

## Cara Menjalankan

### Mode CLI (Terminal Interaktif)

```bash
# Aktifkan virtual env
source qwen-env/bin/activate

# Jalankan agent CLI
python ai_agent.py
```

### Mode Web Server

```bash
# Jalankan Flask server
python web_server.py

# Buka browser ke: http://localhost:5000
```

### Test API Manual

```bash
# Test endpoint chat
curl -X POST http://localhost:5000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "Tuliskan fungsi Python untuk sorting quicksort", "session_id": "test"}'
```

---

## Fitur yang Akan Diimplementasikan

- [x] Koneksi ke Ollama API lokal (tanpa API key eksternal)
- [x] Conversation history (konteks multi-turn)
- [x] Streaming output (real-time token by token)
- [x] CLI REPL interaktif
- [x] Web server dengan Flask
- [x] Session management
- [ ] Tool calling (baca/tulis file, eksekusi kode)
- [ ] Syntax highlighting di web UI
- [ ] Export conversation ke Markdown
- [ ] Support multi-model switching

---

## Perbedaan dengan Pendekatan di Prompt Asli

| Aspek | Pendekatan Lama (Prompt) | Pendekatan Ini |
|-------|--------------------------|----------------|
| API Endpoint | `https://api.ollama.com` (cloud) | `http://localhost:11434` (lokal) |
| API Key | Diperlukan | Tidak diperlukan |
| Privasi | Data ke server eksternal | 100% lokal |
| Latensi | Bergantung internet | Sangat cepat (lokal) |
| Biaya | Berbayar | Gratis |

> **PERINGATAN**: Ollama lokal menggunakan endpoint `http://localhost:11434`, **bukan** `https://api.ollama.com`. Tidak ada API key yang diperlukan untuk menjalankan model secara lokal.

---

## Open Questions

1. **Nama model persisnya**: Apakah di `ollama list` Anda tertulis `qwen-coder:32b` atau `qwen2.5-coder:32b`?
2. **Interface pilihan**: Apakah Anda lebih prefer CLI saja, web UI, atau keduanya?
3. **Tool calling**: Apakah agent perlu bisa membaca/menulis file di filesystem Anda secara otomatis?
4. **GPU/RAM**: Berapa VRAM/RAM yang tersedia? Ini menentukan parameter `num_ctx` yang optimal.
