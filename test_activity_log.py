"""Uji log aktivitas: dibuat saat inisialisasi, mencatat giliran, dan masuk system prompt."""

import pytest

from core import activity_log
from core.activity_log import TurnRecorder, ensure_log, render_for_prompt
from core.prompts import build_system_prompt


@pytest.fixture(autouse=True)
def log_file(tmp_path, monkeypatch):
    path = tmp_path / ".ajbot" / "activity-log.md"
    monkeypatch.setenv("AJBOT_ACTIVITY_LOG", str(path))
    return path


def _turn(request: str, *, fail_cmd: bool = False) -> TurnRecorder:
    rec = TurnRecorder()
    rec.reset(request)
    rec.tool_start("edit_file", {"path": "app.py"})
    rec.tool_end("edit_file", "Berhasil mengedit app.py")
    if fail_cmd:
        rec.tool_start("run_terminal_command", {"command": "pytest"})
        rec.tool_end("run_terminal_command",
                     "Exit Code: 1\n\n--- stderr ---\nModuleNotFoundError: No module named 'x'")
    return rec


def test_ensure_log_membuat_file_dengan_header(tmp_path, log_file):
    assert ensure_log(str(tmp_path)) == str(log_file)
    assert log_file.read_text().startswith("# Log Aktivitas AJ-Bot")
    # Pemanggilan kedua tidak menimpa isi yang sudah ada.
    log_file.write_text(log_file.read_text() + "\n## entri lama\n")
    ensure_log(str(tmp_path))
    assert "entri lama" in log_file.read_text()


def test_giliran_tercatat_dengan_file_dan_kesalahan(tmp_path, log_file):
    _turn("perbaiki test", fail_cmd=True).write(str(tmp_path), "selesai", "qwen", "Sudah diperbaiki.")
    text = log_file.read_text()
    assert "**Permintaan**: perbaiki test" in text
    assert "**File diubah**: app.py" in text
    assert "ModuleNotFoundError" in text
    assert "⚠️ selesai" in text


def test_giliran_tanpa_permintaan_tidak_ditulis(tmp_path, log_file):
    TurnRecorder().write(str(tmp_path), "selesai", "qwen", "")
    assert not log_file.exists()


def test_kesalahan_berulang_dikelompokkan_di_prompt(tmp_path):
    for _ in range(3):
        _turn("jalankan test", fail_cmd=True).write(str(tmp_path), "selesai", "qwen", "")
    ringkas = render_for_prompt(str(tmp_path))
    assert "JANGAN diulang" in ringkas
    assert ringkas.count("ModuleNotFoundError") == 1
    assert "(terjadi 3×)" in ringkas


def test_log_dipangkas(tmp_path, log_file, monkeypatch):
    monkeypatch.setattr(activity_log, "MAX_ENTRIES", 3)
    for i in range(5):
        _turn(f"tugas {i}").write(str(tmp_path), "selesai", "qwen", "")
    text = log_file.read_text()
    assert text.startswith("# Log Aktivitas AJ-Bot")
    assert "tugas 0" not in text and "tugas 4" in text


def test_log_masuk_system_prompt(tmp_path):
    _turn("refactor modul", fail_cmd=True).write(str(tmp_path), "selesai", "qwen", "")
    prompt = build_system_prompt(str(tmp_path))
    assert "## Log aktivitas AJ-Bot" in prompt
    assert "refactor modul" in prompt
