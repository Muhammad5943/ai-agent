"""
Test sebutan @path dan completer '/' / '@' (core/mentions.py).

Yang paling penting dijaga: path di luar workspace TIDAK PERNAH dilampirkan. Fitur ini
juga dipakai dari HP lewat Hermes, dan isi lampiran dikirim ke provider cloud.
"""

import os

from core.mentions import complete_path, expand_mentions, make_completer, slash_menu


def _ws(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('halo')\n")
    (tmp_path / "nama spasi.md").write_text("isi spasi")
    (tmp_path / "shot.png").write_bytes(b"\x89PNG\r\n")
    return str(tmp_path)


def test_file_mention_attaches_content(tmp_path):
    ws = _ws(tmp_path)
    text, attached, missing = expand_mentions("jelaskan @src/app.py dong", ws)
    assert attached == ["src/app.py"]
    assert not missing
    assert "jelaskan src/app.py dong" in text
    assert "print('halo')" in text


def test_dir_mention_lists_entries(tmp_path):
    ws = _ws(tmp_path)
    text, attached, _ = expand_mentions("lihat @src/", ws)
    assert attached == ["src"]
    assert "app.py" in text


def test_quoted_mention_with_spaces(tmp_path):
    ws = _ws(tmp_path)
    text, attached, _ = expand_mentions('baca @"nama spasi.md"', ws)
    assert attached == ["nama spasi.md"]
    assert "isi spasi" in text


def test_outside_workspace_is_refused(tmp_path):
    ws = _ws(tmp_path)
    secret = tmp_path.parent / "rahasia.txt"
    secret.write_text("TOKEN=abc")
    text, attached, missing = expand_mentions("baca @../rahasia.txt dan @/etc/passwd", ws)
    assert attached == []
    assert "TOKEN=abc" not in text
    assert set(missing) == {"../rahasia.txt", "/etc/passwd"}


def test_email_and_decorator_untouched(tmp_path):
    ws = _ws(tmp_path)
    text, attached, missing = expand_mentions("kirim ke a@b.com, pakai @staticmethod", ws)
    assert attached == []
    assert text == "kirim ke a@b.com, pakai @staticmethod"
    assert missing == ["staticmethod"]  # email tidak dianggap sebutan


def test_image_mention_becomes_plain_path(tmp_path):
    ws = _ws(tmp_path)
    text, attached, _ = expand_mentions("kenapa error @shot.png", ws)
    assert attached == []
    assert os.path.join(ws, "shot.png") in text
    assert "@" not in text


def test_same_file_attached_once(tmp_path):
    ws = _ws(tmp_path)
    text, attached, _ = expand_mentions("@src/app.py vs @src/app.py", ws)
    assert attached == ["src/app.py"]
    assert text.count("print('halo')") == 1


def test_complete_path(tmp_path):
    ws = _ws(tmp_path)
    assert complete_path("sr", ws) == ["src/"]
    assert complete_path("src/a", ws) == ["src/app.py"]


def test_completer_slash_and_at(tmp_path):
    ws = _ws(tmp_path)
    comp = make_completer(ws, ["/yolo"])
    assert comp("/he", 0) == "/help"
    assert comp("/yo", 0) == "/yolo"
    assert comp("@src/", 0) == "@src/app.py"
    assert comp("@src/", 1) is None
    assert comp("biasa", 0) is None


def test_slash_menu_mentions_at():
    menu = slash_menu()
    assert "/help" in menu and "@path" in menu
