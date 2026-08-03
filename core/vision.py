"""
Dukungan gambar untuk AJ-Bot.

Dua kebutuhan yang dilayani:

1. Model utama belum tentu bisa melihat gambar. Model coding yang paling sering
   dipakai di sini (qwen2.5-coder) buta gambar, sementara gemma4 bisa melihat.
   Karena itu kemampuan model diperiksa lewat /api/show, dan kalau model utama
   tidak punya kapabilitas 'vision', gambar dideskripsikan lebih dulu oleh model
   vision terpisah lalu hasilnya dimasukkan ke percakapan sebagai teks.
2. Agent perlu bisa melihat gambar dari dalam loop tool (screenshot error, mockup
   UI). Hasil tool hanya bisa berupa teks, jadi jalur yang sama dipakai:
   gambar -> model vision -> teks.
"""

import base64
import os

import requests

from core.config import OLLAMA_BASE_URL
from core.ollama_provider import model_capabilities

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}

# Urutan preferensi saat memilih model vision otomatis (prefix nama model).
VISION_PREFERENCE = (
    "qwen3-vl", "qwen2.5-vl", "llama3.2-vision", "llava", "gemma4", "gemma3",
    "minicpm-v", "moondream", "granite3.2-vision",
)

MAX_IMAGE_BYTES = 12 * 1024 * 1024

_vision_model_cache: dict[str, str | None] = {}


def is_image_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in IMAGE_EXT


def supports_vision(model: str, base_url: str = OLLAMA_BASE_URL) -> bool:
    return "vision" in model_capabilities(model, base_url)


def pick_vision_model(base_url: str = OLLAMA_BASE_URL) -> str | None:
    """Model vision terbaik yang benar-benar terpasang di Ollama, atau None."""
    if base_url in _vision_model_cache:
        return _vision_model_cache[base_url]

    installed: list[tuple[str, int]] = []
    try:
        resp = requests.get(f"{base_url.rstrip('/')}/api/tags", timeout=5)
        resp.raise_for_status()
        installed = [(m.get("name", ""), int(m.get("size") or 0))
                     for m in resp.json().get("models", [])]
    except Exception:
        installed = []

    def rank(item) -> tuple[int, int]:
        name, size = item
        for i, prefix in enumerate(VISION_PREFERENCE):
            if name.startswith(prefix):
                # Dalam satu keluarga, model yang lebih besar jauh lebih teliti
                # membaca teks di screenshot — itu kegunaan utama fitur ini.
                return i, -size
        return len(VISION_PREFERENCE), -size

    chosen = None
    for name, _ in sorted(installed, key=rank):
        if name and supports_vision(name, base_url):
            chosen = name
            break
    _vision_model_cache[base_url] = chosen
    return chosen


def load_image(path: str) -> tuple[str, int]:
    """Membaca file gambar menjadi (base64, ukuran byte)."""
    size = os.path.getsize(path)
    if size > MAX_IMAGE_BYTES:
        raise ValueError(f"Gambar terlalu besar ({size / 1024 / 1024:.1f} MB, maksimal 12 MB).")
    with open(path, "rb") as f:
        raw = f.read()
    return base64.b64encode(raw).decode("ascii"), size


DEFAULT_QUESTION = (
    "Jelaskan isi gambar ini selengkap mungkin untuk keperluan debugging: teks/pesan error "
    "(kutip persis), nama file dan nomor baris, isi terminal atau stack trace, elemen UI, "
    "dan hal yang tampak salah."
)

_VISION_SYSTEM = (
    "Anda adalah mata dari sebuah coding agent. Deskripsikan gambar secara faktual dan padat.\n"
    "Aturan mutlak:\n"
    "1. Kutip teks PERSIS seperti yang tertulis di gambar — pesan error, path file, nomor baris, "
    "perintah terminal, potongan kode. Salin apa adanya, huruf per huruf.\n"
    "2. JANGAN mengarang. Kalau sebuah kata buram atau terpotong, tulis '[tidak terbaca]'. Jangan "
    "menyebut jenis error yang tidak benar-benar tertulis di gambar.\n"
    "3. Laporkan apa yang terlihat saja — jangan menyimpulkan penyebab dan jangan menawarkan solusi."
)


def describe_images(
    images_b64: list[str],
    question: str = "",
    model: str | None = None,
    base_url: str = OLLAMA_BASE_URL,
    timeout: int = 300,
) -> str:
    """
    Meminta model vision mendeskripsikan gambar, lalu mengembalikan teksnya.

    Dipakai baik oleh tool view_image maupun oleh CLI saat model utama buta gambar.
    """
    if not images_b64:
        return "Error: tidak ada gambar untuk dianalisis."

    vision_model = model or os.getenv("AJBOT_VISION_MODEL") or pick_vision_model(base_url)
    if not vision_model:
        return (
            "Error: tidak ada model vision yang terpasang di Ollama. Pasang salah satu, misalnya:\n"
            "  ollama pull qwen2.5-vl:7b     (atau gemma4:12b / llava:7b)\n"
            "lalu jalankan ulang dengan --vision-model <nama-model>."
        )

    payload = {
        "model": vision_model,
        "stream": False,
        "messages": [
            {"role": "system", "content": _VISION_SYSTEM},
            {"role": "user", "content": question or DEFAULT_QUESTION, "images": images_b64},
        ],
        # Screenshot resolusi penuh memakan banyak token; 16k memberi ruang aman
        # untuk gambar + deskripsi panjang.
        "options": {"temperature": 0.2, "num_ctx": 16384},
    }
    # Untuk transkripsi gambar, mode berpikir hanya menghabiskan waktu dan sering
    # membuat jawaban akhirnya keluar kosong.
    if "thinking" in model_capabilities(vision_model, base_url):
        payload["think"] = False
    try:
        resp = requests.post(f"{base_url.rstrip('/')}/api/chat", json=payload,
                             timeout=(10, timeout))
        resp.raise_for_status()
        message = resp.json().get("message", {}) or {}
        text = (message.get("content") or "").strip()
        if not text:
            text = (message.get("thinking") or "").strip()
        if not text:
            return f"Error: model vision '{vision_model}' tidak mengembalikan deskripsi apa pun."
        return f"[Deskripsi gambar oleh model vision '{vision_model}']\n{text}"
    except requests.exceptions.ConnectionError:
        return f"Error: tidak dapat terhubung ke Ollama di {base_url}. Jalankan `ollama serve`."
    except requests.exceptions.ReadTimeout:
        return f"Error: model vision '{vision_model}' timeout saat menganalisis gambar."
    except Exception as e:
        return f"Error saat menganalisis gambar dengan '{vision_model}': {e}"
