"""
Tool agar agent bisa "melihat" gambar dari dalam ReAct loop.

Hasil tool hanya boleh berupa teks, jadi gambar dialihkan ke model vision dan
yang masuk ke percakapan adalah deskripsinya. Dengan begitu tool ini tetap
berfungsi walau model utama tidak punya kapabilitas vision (mis. qwen2.5-coder).
"""

import os

from core import vision
from core.config import OLLAMA_BASE_URL
from tools.base import BaseTool, truncate_output
from tools.file_tools import resolve_path

# Diisi oleh CLI saat startup supaya tool memakai endpoint & model vision yang sama.
_settings = {"base_url": OLLAMA_BASE_URL, "model": None}

# Gambar yang dilampirkan user (clipboard atau path di luar workspace). Boleh dibaca
# walau berada di luar workspace, karena user sendiri yang menunjukkannya.
_allowed_files: set[str] = set()


def configure(base_url: str | None = None, model: str | None = None) -> None:
    if base_url:
        _settings["base_url"] = base_url
    if model:
        _settings["model"] = model


def allow_path(path: str) -> None:
    """Mengizinkan satu file gambar dibaca meski di luar workspace."""
    _allowed_files.add(os.path.abspath(os.path.expanduser(path)))


def _resolve_image(workspace_path: str, relative_path: str) -> tuple[str | None, str]:
    """Mencari file gambar di workspace, atau di antara gambar yang dilampirkan user."""
    try:
        target = resolve_path(workspace_path, relative_path)
    except ValueError as ve:
        target = os.path.abspath(os.path.expanduser(relative_path))
        if target not in _allowed_files:
            return None, f"Error: {ve}"

    if os.path.isfile(target):
        return target, ""

    # Model sering menyusun ulang path gambar lampiran; cocokkan lewat nama filenya.
    base = os.path.basename(relative_path)
    for candidate in _allowed_files:
        if os.path.basename(candidate) == base and os.path.isfile(candidate):
            return candidate, ""
    return None, f"Error: File gambar '{relative_path}' tidak ditemukan."


class ViewImageTool(BaseTool):
    @property
    def name(self) -> str:
        return "view_image"

    @property
    def description(self) -> str:
        return (
            "Melihat isi sebuah file gambar (screenshot error, mockup UI, diagram) dan "
            "mengembalikan deskripsi teks beserta semua tulisan yang terbaca di dalamnya. "
            "Gunakan saat user menunjuk file gambar, atau saat ada screenshot error di repo. "
            "Sertakan 'question' agar analisisnya terarah, mis. 'pesan error apa yang terlihat?'."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string",
                    "description": "Path file gambar (.png/.jpg/.jpeg/.gif/.bmp/.webp) relatif terhadap workspace.",
                },
                "question": {
                    "type": "string",
                    "description": "Yang ingin diketahui dari gambar. Opsional.",
                },
            },
            "required": ["relative_path"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"view {kwargs.get('relative_path', '?')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("image_path") or kwargs.get("file")
        )
        if not relative_path:
            return "Error: parameter 'relative_path' wajib diisi."
        question = str(kwargs.get("question") or "").strip()

        target, error = _resolve_image(workspace_path, relative_path)
        if error:
            return error

        if not vision.is_image_path(target):
            return (
                f"Error: '{relative_path}' bukan file gambar yang didukung "
                f"({', '.join(sorted(vision.IMAGE_EXT))}). Untuk file teks gunakan read_file."
            )

        try:
            b64, size = vision.load_image(target)
        except ValueError as ve:
            return f"Error: {ve}"
        except OSError as e:
            return f"Error: gagal membaca gambar: {e}"

        description = vision.describe_b64_images(
            [b64], question=question,
            model=_settings["model"], base_url=_settings["base_url"],
        )
        header = f"Gambar '{relative_path}' ({size / 1024:.0f} KB)"
        return truncate_output(f"{header}\n{description}", limit=12000)
