import requests
import json
from typing import Generator, Union

OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen-coder:32b"

def chat(
    messages: list[dict],
    model: str = DEFAULT_MODEL,
    stream: bool = True,
    temperature: float = 0.2,
) -> Generator[str, None, None]:
    """
    Kirim pesan ke Ollama dan dapatkan respons.
    
    Args:
        messages: List of {"role": "user/assistant/system", "content": "..."}
        model: Nama model Ollama
        stream: Streaming response
        temperature: Kreativitas model
    """
    url = f"{OLLAMA_BASE_URL}/api/chat"
    
    # Payload dengan opsi optimasi GPU
    payload = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "options": {
            "temperature": temperature,
            "num_ctx": 8192,
            "num_predict": 4096,
            "num_gpu": -1,  # Menginstruksikan Ollama untuk menggunakan GPU secara maksimal (semua layer)
        }
    }
    
    try:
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
            yield resp.json()["message"]["content"]
    except requests.exceptions.ConnectionError:
        yield "Error: Tidak dapat terhubung ke Ollama. Pastikan Ollama sudah berjalan (`ollama serve`)."
    except Exception as e:
        yield f"Error: {str(e)}"

def list_models() -> list[str]:
    """Daftar model yang tersedia di Ollama lokal."""
    try:
        resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags")
        resp.raise_for_status()
        return [m["name"] for m in resp.json()["models"]]
    except:
        return []
