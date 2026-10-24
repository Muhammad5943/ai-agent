"""
Uji Ctrl+V di baris input (core/line_input.py) dan pemilihan jalur gambar.

Permintaan user 24 Okt 2026: screenshot cukup ditempel dengan Ctrl+V. Gambar diambil saat
tombol ditekan, sehingga dua screenshot berbeda dalam satu pesan tetap dua gambar.
"""

import os

from core import vision
from core.line_input import READLINE_PLACEHOLDER, ImageLineInput


def _reader(images, texts=(), use_ptk=True):
    """Clipboard tiruan: tiap tempelan mengambil item berikutnya dari daftar."""
    images, texts = list(images), list(texts)
    saved, notes = [], []

    def grab_image():
        item = images.pop(0) if images else b""
        if not item:
            raise RuntimeError("Tidak ada gambar di clipboard")
        return item

    def save_image(data):
        path = f"/tmp/paste-{len(saved)}.png"
        saved.append((path, data))
        return path

    reader = ImageLineInput(grab_image=grab_image, save_image=save_image,
                            grab_text=lambda: texts.pop(0) if texts else "",
                            notify=notes.append, use_ptk=use_ptk)
    return reader, saved, notes


def test_dua_tempelan_dua_gambar_berurutan():
    reader, saved, _ = _reader([b"png-1", b"png-2"])
    line = reader.paste() + reader.paste() + "bandingkan dua error ini"
    assert line == "[Gambar #1] [Gambar #2] bandingkan dua error ini"
    assert reader.take_images(line) == ["/tmp/paste-0.png", "/tmp/paste-1.png"]
    assert [d for _, d in saved] == [b"png-1", b"png-2"]  # diambil saat tombol, bukan saat Enter


def test_penanda_yang_dihapus_membatalkan_gambarnya():
    reader, _, _ = _reader([b"a", b"b"])
    reader.paste(), reader.paste()
    assert reader.take_images("[Gambar #2] hanya yang kedua") == ["/tmp/paste-1.png"]
    assert reader.pending == {}  # pesan berikutnya mulai lagi dari #1


def test_clipboard_teks_ditempel_sebagai_teks():
    reader, saved, _ = _reader([], texts=["TypeError: x is undefined"])
    assert reader.paste() == "TypeError: x is undefined"
    assert saved == []


def test_clipboard_kosong_memberi_tahu_user():
    reader, _, notes = _reader([])
    assert reader.paste() == ""
    assert notes and "Clipboard kosong" in notes[0]


def test_jalur_readline_mengambil_gambar_saat_enter():
    reader, saved, notes = _reader([b"satu"], use_ptk=False)
    assert reader.take_images(f"{READLINE_PLACEHOLDER} kenapa?") == ["/tmp/paste-0.png"]
    assert reader.take_images("tanpa penanda") == []


def test_model_cloud_teks_tidak_dikirimi_gambar_mentah(monkeypatch):
    # Regresi: semua model cloud dulu dianggap bisa melihat gambar; NIM (nemotron)
    # menjawab gambar mentah dengan HTTP 500.
    for blind in ("nvidia/nemotron-3-ultra-550b-a55b", "openai/gpt-oss-120b",
                  "cohere/north-mini-code:free", "z-ai/glm-5.2", "deepseek-chat"):
        assert not vision.cloud_model_sees_images(blind), blind
    for sees in ("gemini-3.8-flash", "gpt-4o", "qwen/qwen2.5-vl-72b"):
        assert vision.cloud_model_sees_images(sees), sees
    monkeypatch.setenv("AJBOT_CLOUD_VISION_MODELS", "minimax-m3")
    assert vision.cloud_model_sees_images("minimaxai/minimax-m3")


def test_describe_b64_images_mengembalikan_teks(monkeypatch):
    # Regresi: CLI & view_image memanggil describe_images (path → dict) dengan base64;
    # hasilnya "Bukan file gambar" dan CLI crash di `.startswith`.
    sent = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"response": "Terlihat TypeError di baris 12"}

    def fake_post(url, json=None, timeout=None):
        sent.update(json)
        return Resp()

    monkeypatch.setattr(vision.requests, "post", fake_post)
    out = vision.describe_b64_images(["AAA", "BBB"], question="apa errornya?", model="llava:7b")
    assert out == "Terlihat TypeError di baris 12"
    assert sent["images"] == ["AAA", "BBB"] and sent["model"] == "llava:7b"
    monkeypatch.setattr(vision, "pick_vision_model", lambda base_url=None: None)
    assert vision.describe_b64_images(["AAA"]).startswith("Error: tidak ada model vision")


def test_nama_file_tempelan_tidak_saling_timpa(tmp_path, monkeypatch):
    import cli
    monkeypatch.setattr(cli, "IMAGE_DIR", str(tmp_path))
    a = cli.save_pasted_image(b"\x89PNG satu")
    b = cli.save_pasted_image(b"\x89PNG dua")
    assert a != b and os.path.exists(a) and os.path.exists(b)


def test_model_vision_lokal_terkecil_dalam_keluarga_terbaik(monkeypatch):
    # Terukur di GPU 8 GB: gemma4:e4b 32 dtk, gemma4:12b 206 dtk, gemma4:26b jauh lebih lama;
    # llava:7b cepat tapi tidak bisa membaca teks screenshot.
    gib = 1024 ** 3
    tags = {"models": [{"name": "gemma4:26b", "size": 17 * gib}, {"name": "gemma4:12b", "size": 7.6 * gib},
                       {"name": "gemma4:e4b", "size": 9.6 * gib}, {"name": "llava:7b", "size": 4.7 * gib},
                       {"name": "qwen2.5-coder:7b", "size": 4.7 * gib}]}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return tags

    monkeypatch.setattr(vision.requests, "get", lambda url, timeout=None: Resp())
    monkeypatch.setattr(vision, "supports_vision", lambda name, base_url=None: not name.startswith("qwen2.5-coder"))
    assert vision.pick_vision_model() == "gemma4:e4b"
