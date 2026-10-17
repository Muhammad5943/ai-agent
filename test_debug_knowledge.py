"""Uji basis pengetahuan debugging: pelajaran tersimpan, ditemukan lagi, dan diperbarui."""

import pytest

from tools.debug_knowledge import RecallBugLessonsTool, RecordBugLessonTool, load_lessons

REACT = dict(
    title="Dua versi React di satu halaman",
    signature="Objects are not valid as a React child (found: object with keys {$$typeof, type, key, props, _owner, _store})",
    symptom="Layar putih, error di react-dom",
    root_cause="Elemen dibuat React 19 (bundle), dirender ReactDOM 18 (CDN)",
    detection="grep react.transitional.element di bundle sementara HTML memuat react@18 dari CDN",
    fix="Satu sumber React dari npm, hapus CDN, rebuild bundle",
    wrong_paths="Menulis ulang komponen JSX satu per satu",
    tags="react, frontend, versi, build, bundle",
)


@pytest.fixture(autouse=True)
def kb(tmp_path, monkeypatch):
    path = tmp_path / "debug-knowledge.md"
    monkeypatch.setenv("AJBOT_DEBUG_KB", str(path))
    return path


def test_basis_kosong_menyatakan_bug_baru():
    assert "BARU" in RecallBugLessonsTool().execute(".", query="React child")


def test_pelajaran_tersimpan_dan_ditemukan_dengan_potongan_error():
    RecordBugLessonTool().execute(".", **REACT)
    out = RecallBugLessonsTool().execute(".", query="Objects are not valid as a React child")
    assert "Dua versi React" in out
    assert "react.transitional.element" in out
    assert "Jalan buntu: Menulis ulang komponen" in out


def test_kueri_tidak_terkait_tidak_mengembalikan_pelajaran():
    RecordBugLessonTool().execute(".", **REACT)
    out = RecallBugLessonsTool().execute(".", query="ECONNREFUSED mysql 3306")
    assert "Tidak ada pelajaran" in out


def test_title_sama_memperbarui_dan_menghitung():
    RecordBugLessonTool().execute(".", **REACT)
    out = RecordBugLessonTool().execute(".", **{**REACT, "fix": "Pakai import dari npm lalu bun run build"})
    lessons = load_lessons()
    assert len(lessons) == 1
    assert lessons[0]["fix"] == "Pakai import dari npm lalu bun run build"
    assert lessons[0]["seen"].startswith("2x")
    assert "2x" in out


def test_field_wajib_kosong_ditolak(kb):
    out = RecordBugLessonTool().execute(".", **{**REACT, "detection": ""})
    assert out.startswith("Error")
    assert not kb.exists()


def test_skill_debug_learning_terpilih_untuk_laporan_error():
    from core.skills import load_skills, select_skills

    skills = load_skills(".")
    chosen = {s.name for s in select_skills(skills, "kenapa errornya nggak beres2, layar putih")}
    assert {"debugging", "debug-learning"} <= chosen
