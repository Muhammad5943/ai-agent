"""Uji pemilihan skill: skill yang relevan tidak boleh kalah dari skill `always`."""

from core.skills import Skill, select_skills


def _skill(name: str, size: int, triggers: str = "", always: bool = False) -> Skill:
    return Skill(name, "", [t for t in triggers.split(",") if t], always, "x" * size, "")


def test_skill_ber_trigger_didahulukan_dari_always():
    skills = [_skill("umum-a", 600, always=True), _skill("umum-b", 600, always=True),
              _skill("khusus", 500, "database")]
    dropped: list[Skill] = []
    chosen = select_skills(skills, "cek database", budget=1200, dropped=dropped)
    assert [s.name for s in chosen] == ["khusus", "umum-a"]
    assert [s.name for s in dropped] == ["umum-b"]


def test_skill_terkirim_tidak_memakan_anggaran():
    skills = [_skill("umum-a", 600, always=True), _skill("umum-b", 600, always=True),
              _skill("khusus", 500, "database")]
    dropped: list[Skill] = []
    chosen = select_skills(skills, "cek database", budget=1200,
                           already_sent={"khusus", "umum-a"}, dropped=dropped)
    assert {s.name for s in chosen} == {"khusus", "umum-a", "umum-b"}
    assert dropped == []


def test_skill_pertama_tetap_masuk_meski_melebihi_anggaran():
    chosen = select_skills([_skill("besar", 5000, "bug")], "ada bug", budget=1000)
    assert [s.name for s in chosen] == ["besar"]


def test_skill_paksa_paling_depan():
    skills = [_skill("khusus", 500, "database"), _skill("paksa", 900)]
    chosen = select_skills(skills, "cek database", forced={"paksa"}, budget=1000)
    assert [s.name for s in chosen] == ["paksa"]
