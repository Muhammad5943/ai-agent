import ollama
import base64
from typing import List, Dict, Any, Generator

def ollama_chat(messages: List[Dict[str, Any]], model: str = "gemma", stream: bool = False, temperature: float = 0.2) -> str:
    """
    Kirim pesan ke Ollama dan dapatkan respons. Mendukung input multimodal untuk gambar.

    Args:
        messages: List of {"role": "user/assistant/system", "content": "..."} atau {"role": "user", "content": [{"type": "text", "text": "description"}, {"type": "image_url", "image_url": {"url": "base64_encoded_image_string"}}]}
        model: Nama model Ollama yang akan digunakan (misal: "gemma", "qwen", dll.)
        stream: Jika True, akan mengembalikan generator. Jika False, mengembalikan string lengkap. (Untuk tool, lebih baik False)
        temperature: Kreativitas model. Nilai antara 0 dan 1.

    Returns:
        Respon dari model Ollama sebagai string.
    """
    try:
        response_generator = ollama.chat(model=model, messages=messages, stream=stream, options={"temperature": temperature})
        
        full_response = ""
        if stream:
            for chunk in response_generator:
                full_response += chunk['message']['content']
            return full_response
        else:
            return response_generator['message']['content'] # Jika tidak streaming, akan mengembalikan dict tunggal
    except ollama.ResponseError as e:
        return f"Error dari Ollama: {e.digest()}"
    except Exception as e:
        return f"Error saat berkomunikasi dengan Ollama: {str(e)}"

def ollama_list_models() -> List[str]:
    """
    Mendaftar model-model yang tersedia di Ollama lokal.

    Returns:
        List nama model sebagai string.
    """
    try:
        models_info = ollama.list()
        return [model['name'] for model in models_info['models']]
    except Exception as e:
        return f"Error saat mengambil daftar model dari Ollama: {str(e)}"

# Fungsi untuk membaca gambar dan mengonversinya ke base64 (akan digunakan secara internal oleh tool)
def _read_image_as_base64(image_path: str) -> str:
    """Membaca file gambar dan mengembalikan kontennya dalam format base64."""
    try:
        with open(image_path, "rb") as image_file:
            return base64.b64encode(image_file.read()).decode("utf-8")
    except FileNotFoundError:
        return f"Error: File gambar tidak ditemukan di: {image_path}"
    except Exception as e:
        return f"Error saat membaca gambar: {str(e)}