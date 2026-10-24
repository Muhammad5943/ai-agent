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
import re
import logging
import requests
from core.config import OLLAMA_BASE_URL
from core.ollama_provider import model_capabilities


# Logger untuk vision module
_logger = logging.getLogger(__name__)

# Model vision fallback bila model utama tidak bisa melihat gambar
VISION_MODEL = "gemma2:9b"

# llava (generasi 1.x) sengaja di belakang gemma: diuji 24 Okt 2026 pada screenshot
# terminal 1920x1080, llava:7b hanya menjawab "layar dengan teks", sedangkan gemma4:e4b
# mengutip path dan isi teksnya (32 detik di GPU 8 GB).
VISION_PREFERENCE = (
    "qwen3-vl", "qwen2.5-vl", "gemma4", "gemma3", "llama3.2-vision", "llava",
    "minicpm-v", "moondream", "granite3.2-vision",
)

MAX_IMAGE_BYTES = 12 * 1024 * 1024


# Ekstensi gambar yang didukung
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}


# Cache untuk model vision
_vision_model_cache: dict[str, str | None] = {}


def is_image_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in IMAGE_EXT


def supports_vision(model: str, base_url: str = OLLAMA_BASE_URL) -> bool:
    return "vision" in model_capabilities(model, base_url)


# Model cloud yang terbukti menerima gambar. Daftar IZIN, bukan larangan: model yang
# tidak dikenal diperlakukan buta gambar, karena salah menebak ke arah "bisa" berarti
# gambar mentah dikirim ke model teks — NVIDIA NIM (nemotron) menjawabnya dengan
# HTTP 500 dan giliran user hilang. Salah menebak ke arah "buta" hanya berarti gambar
# dibaca dulu oleh model vision lokal.
_CLOUD_VISION_PATTERNS = (
    "gemini", "gpt-4o", "gpt-4.1", "gpt-5", "claude", "llama-4", "pixtral", "gemma-3",
    "gemma3", "gemma-4", "gemma4", "-vl", "vision", "grok-4",
)


def cloud_model_sees_images(model: str) -> bool:
    name = str(model or "").lower()
    extra = [p.strip().lower() for p in os.getenv("AJBOT_CLOUD_VISION_MODELS", "").split(",") if p.strip()]
    return any(p in name for p in (*_CLOUD_VISION_PATTERNS, *extra))


def pick_vision_model(base_url: str = OLLAMA_BASE_URL) -> str | None:
    """Model vision terbaik yang benar-benar terpasang di Ollama, atau None."""
    installed: list[tuple[str, int]] = []
    try:
        resp = requests.get(f"{base_url.rstrip('/')}/api/tags", timeout=5)
        resp.raise_for_status()
        installed = [(m.get("name", ""), int(m.get("size") or 0))
                     for m in resp.json().get("models", [])]
    except (ModuleNotFoundError, ImportError) as e:
        installed = []
        _logger.warning(f"Vision module tidak terinstall: {e}")
    except Exception as e:
        installed = []
        _logger.warning(f"Unexpected error in vision module check: {e}")

    def rank(item) -> tuple[int, float]:
        name, size = item
        # Dalam satu keluarga, yang TERKECIL (jumlah parameter dari nama) dipilih: model ini
        # dipakai interaktif, setiap Ctrl+V menunggu jawabannya. Dulu yang terbesar dipilih,
        # dan di GPU 8 GB itu berarti gemma4:26b. Ukuran file bukan patokan — gemma4:e4b
        # (9,6 GB, 32 detik) lebih cepat dari gemma4:12b (7,6 GB, 206 detik). Model lain
        # tetap bisa dipaksa lewat --vision-model / AJBOT_VISION_MODEL.
        params = re.search(r"[:_-]e?(\d+(?:\.\d+)?)b\b", name.lower())
        weight = float(params.group(1)) if params else size / 1024 ** 3
        for i, prefix in enumerate(VISION_PREFERENCE):
            if name.startswith(prefix):
                return i, weight
        return len(VISION_PREFERENCE), weight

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
    "variabel atau nilai yang salah, elemen UI, dan hal yang tampak salah.\n"
    "2. Jangan menyalahkan model utama karena tidak bisa melihat gambar. Anda adalah mata agent "
    "yang memungkinkannya memahami visual."
)

def describe_images(
    images: list[str],
    question: str = DEFAULT_QUESTION,
    system: str = _VISION_SYSTEM,
    model: str | None = None,
    base_url: str = OLLAMA_BASE_URL,
) -> dict[str, str]:
    """Deskripsikan gambar-gambar dengan model vision terbaik yang tersedia."""
    if not images:
        return {}

    # Gunakan model vision jika ada, atau fallback ke model pertama yang punya kapabilitas vision
    if supports_vision(VISION_MODEL, base_url):
        model_name = VISION_MODEL
    else:
        model_name = pick_vision_model(base_url)
        if not model_name:
            _logger.warning("Tidak ada model vision yang terpasang. Gambar tidak bisa dideskripsikan.")
            return {img: "Tidak ada model vision yang tersedia." for img in images}

    # Jika user menentukan model khusus, gunakan itu
    if model:
        model_name = model

    results: dict[str, str] = {}
    for img_path in images:
        try:
            if not is_image_path(img_path):
                results[img_path] = "Bukan file gambar."
                continue

            # Baca file dan batasi ukuran
            with open(img_path, "rb") as f:
                raw = f.read()

            if len(raw) > MAX_IMAGE_BYTES:
                results[img_path] = f"Gambar terlalu besar ({len(raw) / 1024 / 1024:.1f} MB)."
                continue

            # Encode ke base64
            base64_image = base64.b64encode(raw).decode("ascii")

            # Buat prompt dengan path lengkap jika bukan URL
            if not img_path.startswith(("http://", "https://")):
                abs_path = os.path.abspath(img_path)
                question = f"{question}\n\nPath gambar: {abs_path}"

            # Kirim ke model vision
            response = requests.post(
                f"{base_url.rstrip('/')}/api/generate",
                json={
                    "model": model_name,
                    "prompt": question,
                    "system": system,
                    "images": [base64_image],
                    "stream": False,
                },
                timeout=300,
            )
            response.raise_for_status()
            results[img_path] = response.json().get("response", "Tidak ada respons dari model.")

        except Exception as e:
            _logger.error(f"Error mendeskripsikan gambar {img_path}: {e}")
            results[img_path] = f"Error: {e}"

    return results


def describe_b64_images(
    images_b64: list[str],
    question: str = "",
    model: str | None = None,
    base_url: str = OLLAMA_BASE_URL,
    system: str = _VISION_SYSTEM,
) -> str:
    """
    Deskripsi teks untuk gambar yang sudah di-base64 (hasil load_image), atau "Error: ...".

    Dipakai CLI (gambar tempelan/Ctrl+V untuk model buta gambar) dan tool view_image.
    Keduanya dulu memanggil describe_images, yang kontraknya path file → dict: base64
    dianggap "bukan file gambar" dan dict-nya membuat CLI crash di `.startswith`.
    Semua gambar dikirim dalam SATU permintaan supaya model bisa membandingkannya.
    """
    if not images_b64:
        return "Error: tidak ada gambar."
    model_name = model or pick_vision_model(base_url)
    if not model_name:
        return ("Error: tidak ada model vision di Ollama. Pasang salah satu, mis. "
                "`ollama pull llava:7b` atau `ollama pull qwen2.5-vl:7b`.")
    try:
        response = requests.post(
            f"{base_url.rstrip('/')}/api/generate",
            json={"model": model_name, "prompt": question or DEFAULT_QUESTION, "system": system,
                  "images": images_b64, "stream": False},
            timeout=300,
        )
        response.raise_for_status()
        text = (response.json().get("response") or "").strip()
    except Exception as e:
        return f"Error: model vision '{model_name}' gagal membaca gambar: {e}"
    return text or f"Error: model vision '{model_name}' tidak memberi jawaban."


def image_to_text(
    path: str,
    question: str = DEFAULT_QUESTION,
    system: str = _VISION_SYSTEM,
    model: str | None = None,
    base_url: str = OLLAMA_BASE_URL,
) -> str:
    """Konversi gambar menjadi teks deskripsi."""
    images = [path]
    results = describe_images(images, question, system, model, base_url)
    return results.get(path, "Tidak bisa mengonversi gambar.")


def show(
    path: str,
    model_name: str | None = None,
    base_url: str = OLLAMA_BASE_URL,
) -> dict:
    """Tampilkan apakah model dapat melihat gambar."""
    if not is_image_path(path):
        return {"error": "Path bukan file gambar.", "type": "invalid_image"}

    if not supports_vision(model_name or VISION_MODEL, base_url):
        return {
            "error": f"Model {model_name or VISION_MODEL} tidak mendukung vision. Gunakan model lain atau tampilkan deskripsi.",
            "type": "no_vision_capability",
        }

    return {"ok": True, "message": f"Model {model_name or VISION_MODEL} dapat melihat gambar."}


def describe(
    path: str,
    question: str = DEFAULT_QUESTION,
    system: str = _VISION_SYSTEM,
    model_name: str | None = None,
    base_url: str = OLLAMA_BASE_URL,
) -> str:
    """Deskripsikan gambar menggunakan model vision terbaik yang tersedia."""
    if not is_image_path(path):
        return "Path bukan file gambar."

    # Cek apakah model dapat melihat gambar
    if not supports_vision(model_name or VISION_MODEL, base_url):
        model = pick_vision_model(base_url)
        if not model:
            return "Tidak ada model vision yang tersedia."

        _logger.info(f"Menggunakan model fallback {model} untuk deskripsi gambar.")
        model_name = model

    try:
        with open(path, "rb") as f:
            raw = f.read()

        if len(raw) > MAX_IMAGE_BYTES:
            return f"Gambar terlalu besar ({len(raw) / 1024 / 1024:.1f} MB)."

        base64_image = base64.b64encode(raw).decode("ascii")

        # Buat prompt dengan path lengkap jika bukan URL
        if not path.startswith(("http://", "https://")):
            abs_path = os.path.abspath(path)
            question = f"{question}\n\nPath gambar: {abs_path}"

        # Kirim ke model vision
        response = requests.post(
            f"{base_url.rstrip('/')}/api/generate",
            json={
                "model": model_name,
                "prompt": question,
                "system": system,
                "images": [base64_image],
                "stream": False,
            },
            timeout=300,
        )
        response.raise_for_status()

        return response.json().get("response", "Tidak ada respons dari model.")

    except Exception as e:
        _logger.error(f"Error mendeskripsikan gambar {path}: {e}")
        return f"Error: {e}"


def describe_image(
    path: str,
    question: str = DEFAULT_QUESTION,
    system: str = _VISION_SYSTEM,
    model_name: str | None = None,
    base_url: str = OLLAMA_BASE_URL,
) -> str:
    """Deskripsikan gambar (alias untuk describe)."""
    return describe(path, question, system, model_name, base_url)


def process_image(
    path: str,
    question: str = DEFAULT_QUESTION,
    system: str = _VISION_SYSTEM,
    model_name: str | None = None,
    base_url: str = OLLAMA_BASE_URL,
) -> tuple[bool, str]:
    """Memroses gambar (deskripsi atau konversi ke teks)."""
    if not is_image_path(path):
        return False, "Path bukan file gambar."

    if not supports_vision(model_name or VISION_MODEL, base_url):
        model = pick_vision_model(base_url)
        if not model:
            return False, "Tidak ada model vision yang tersedia."

        _logger.info(f"Menggunakan model fallback {model} untuk memproses gambar.")
        model_name = model

    try:
        with open(path, "rb") as f:
            raw = f.read()

        if len(raw) > MAX_IMAGE_BYTES:
            return False, f"Gambar terlalu besar ({len(raw) / 1024 / 1024:.1f} MB)."

        base64_image = base64.b64encode(raw).decode("ascii")

        # Buat prompt dengan path lengkap jika bukan URL
        if not path.startswith(("http://", "https://")):
            abs_path = os.path.abspath(path)
            question = f"{question}\n\nPath gambar: {abs_path}"

        # Kirim ke model vision
        response = requests.post(
            f"{base_url.rstrip('/')}/api/generate",
            json={
                "model": model_name,
                "prompt": question,
                "system": system,
                "images": [base64_image],
                "stream": False,
            },
            timeout=300,
        )
        response.raise_for_status()

        return True, response.json().get("response", "Tidak ada respons dari model.")

    except Exception as e:
        _logger.error(f"Error memproses gambar {path}: {e}")
        return False, f"Error: {e}"


def check_vision_models(base_url: str = OLLAMA_BASE_URL) -> list[str]:
    """Cek model-model vision yang tersedia."""
    if not supports_vision(VISION_MODEL, base_url):
        models = pick_vision_model(base_url)
        if models:
            _logger.info(f"Model vision fallback yang tersedia: {models}")
        return [models] if models else []

    return [VISION_MODEL]


def get_vision_model() -> str | None:
    """Ambil model vision yang tersedia."""
    model = pick_vision_model()
    if model:
        _logger.info(f"Model vision yang akan digunakan: {model}")
    return model

