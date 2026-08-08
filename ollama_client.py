import requests
import json
from typing import Generator

from core.ollama_provider import model_capabilities

OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5-coder:7b"
REQUEST_TIMEOUT = (10, 600)  # (connect, read) — read panjang karena model lokal bisa lambat


def _to_ollama_messages(messages: list[dict]) -> list[dict]:
    """
    Ubah pesan gaya OpenAI ke gaya Ollama.

    Bedanya: gambar pada format OpenAI ikut di dalam 'content' (list berisi text +
    image_url data URL), sedangkan Ollama menaruhnya di field 'images' berupa
    base64 telanjang.
    """
    converted: list[dict] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue

        out = {"role": msg.get("role", "user")}
        content = msg.get("content", "")
        images = list(msg.get("images") or [])

        if isinstance(content, list):
            texts = []
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    texts.append(part.get("text", ""))
                elif part.get("type") == "image_url":
                    url = part.get("image_url")
                    url = url.get("url", "") if isinstance(url, dict) else str(url or "")
                    # 'data:image/png;base64,XXXX' -> 'XXXX'
                    images.append(
                        url.split(",", 1)[1] if url.startswith("data:") and "," in url else url
                    )
            out["content"] = "\n".join(t for t in texts if t)
        else:
            out["content"] = str(content or "")

        if images:
            out["images"] = images
        converted.append(out)
    return converted


def _error_detail(resp: requests.Response) -> str:
    """Pesan error dari body respons Ollama, dengan fallback ke status HTTP."""
    try:
        detail = resp.json().get("error", "")
    except ValueError:
        detail = ""
    return str(detail or resp.text or f"HTTP {resp.status_code}").strip()


def chat(
    messages: list[dict],
    model: str = DEFAULT_MODEL,
    stream: bool = True,
    temperature: float = 0.2,
) -> Generator[str, None, None]:
    """
    Kirim pesan ke Ollama dan dapatkan respons.
    Menangani transformasi format OpenAI-style (content list) ke Ollama-style (images array).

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
        "messages": _to_ollama_messages(messages),
        "stream": stream,
        "options": {
            "temperature": temperature,
            "num_ctx": 8192,
            "num_predict": 4096,
            "num_gpu": -1,  # Menginstruksikan Ollama untuk menggunakan GPU secara maksimal (semua layer)
        }
    }

    # Mode berpikir dimatikan: pada model thinking, reasoning panjang menghabiskan
    # 'num_predict' sampai jawaban akhirnya keluar kosong. Opsi ini hanya boleh
    # dikirim bila model mendukungnya — kalau tidak, Ollama menolak dengan HTTP 400.
    if "thinking" in model_capabilities(model, OLLAMA_BASE_URL):
        payload["think"] = False

    try:
        if stream:
            with requests.post(url, json=payload, stream=True, timeout=REQUEST_TIMEOUT) as resp:
                if resp.status_code >= 400:
                    # Body error harus dibaca di dalam blok 'with': setelah blok ini
                    # ditutup, koneksi streaming tertutup dan resp.text jadi kosong.
                    yield f"Error Ollama: {_error_detail(resp)}"
                    return
                for line in resp.iter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        yield f"\nError Ollama: {chunk['error']}"
                        return
                    # Potongan terakhir (done=true) kadang masih membawa teks, jadi
                    # isinya diambil dulu sebelum loop dihentikan.
                    piece = (chunk.get("message") or {}).get("content", "")
                    if piece:
                        yield piece
                    if chunk.get("done"):
                        break
        else:
            resp = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT)
            if resp.status_code >= 400:
                yield f"Error Ollama: {_error_detail(resp)}"
                return
            data = resp.json()
            if data.get("error"):
                yield f"Error Ollama: {data['error']}"
                return
            yield (data.get("message") or {}).get("content", "")
    except requests.exceptions.ConnectionError:
        yield "Error: Tidak dapat terhubung ke Ollama. Pastikan Ollama sudah berjalan (`ollama serve`)."
    except requests.exceptions.ReadTimeout:
        yield "Error: Ollama tidak merespons (timeout). Coba model yang lebih kecil."
    except requests.exceptions.HTTPError as e:
        detail = ""
        if e.response is not None:
            try:
                detail = e.response.json().get("error", e.response.text)
            except ValueError:
                detail = e.response.text
        yield f"Error Ollama: {detail or e}"
    except Exception as e:
        yield f"Error: {str(e)}"


def list_models() -> list[str]:
    """Daftar model yang tersedia di Ollama lokal."""
    try:
        resp = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=10)
        resp.raise_for_status()
        return [m["name"] for m in resp.json()["models"]]
    except (requests.RequestException, KeyError, ValueError):
        return []
