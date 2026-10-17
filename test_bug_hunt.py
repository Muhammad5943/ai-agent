"""
Uji `reproduce_bug` dan `fix_plan` pada workspace sementara berisi bug sungguhan.

Yang dijaga di sini adalah putusannya, karena itulah yang dibaca agent dan gerbang
verifikasi: repro yang lulus tidak boleh dianggap bukti bug, repro yang merah karena
import rusak tidak boleh dianggap bukti bug, dan fase 'after' hanya TERVERIFIKASI bila
fase 'before' benar-benar gagal karena bug-nya.
"""

import os
import shutil
import tempfile

import pytest

from core.agent import verification_outcome
from core import permissions
from tools import get_default_registry
from tools.bug_hunt import FixPlanTool, ReproduceBugTool, state
from tools.todo_tools import state as todo_state

BUGGY = "def total(items):\n    return sum(items[1:])\n"
FIXED = "def total(items):\n    return sum(items)\n"
REPRO = "from calc import total\n\ndef test_total():\n    assert total([1, 2, 3]) == 6\n"


@pytest.fixture
def ws():
    path = tempfile.mkdtemp(prefix="ajbot_bughunt_")
    with open(os.path.join(path, "calc.py"), "w") as fh:
        fh.write(BUGGY)
    state.reset()
    todo_state.reset()
    yield path
    shutil.rmtree(path, ignore_errors=True)
    state.reset()
    todo_state.reset()


def _before(ws, **kw):
    args = {"phase": "before", "test_path": "test_repro_total.py", "test_code": REPRO}
    args.update(kw)
    return ReproduceBugTool().execute(ws, **args)


def _fix(ws):
    with open(os.path.join(ws, "calc.py"), "w") as fh:
        fh.write(FIXED)


def test_bug_terreproduksi_lalu_terverifikasi(ws):
    out = _before(ws, expected_error="assert 5 == 6")
    assert "STATUS: BUG TERREPRODUKSI" in out
    assert os.path.isfile(os.path.join(ws, "test_repro_total.py"))
    assert any("GAGAL sebelum fix" in f["fact"] for f in todo_state.facts)

    still = ReproduceBugTool().execute(ws, phase="after")
    assert "STATUS: BELUM TERPERBAIKI" in still
    assert "error bug yang sama" in still
    assert verification_outcome("reproduce_bug", still) == "fail"

    _fix(ws)
    done = ReproduceBugTool().execute(ws, phase="after")
    assert "STATUS: TERVERIFIKASI" in done
    assert verification_outcome("reproduce_bug", done) == "pass"


def test_repro_yang_lulus_bukan_bukti_bug(ws):
    _fix(ws)
    out = _before(ws)
    assert "BUG TIDAK TERREPRODUKSI" in out
    after = ReproduceBugTool().execute(ws, phase="after")
    assert after.startswith("Error")
    assert verification_outcome("reproduce_bug", after) is None


def test_repro_merah_karena_import_rusak_ditolak(ws):
    broken = REPRO.replace("from calc", "from kalkulator")
    out = _before(ws, test_code=broken)
    assert "STATUS: REPRO RUSAK" in out
    assert not state.repro["reproduced"]


def test_expected_error_yang_tidak_muncul_ditolak(ws):
    out = _before(ws, expected_error="KeyError")
    assert "GAGAL KARENA ALASAN LAIN" in out


def test_after_tanpa_before_ditolak(ws):
    out = ReproduceBugTool().execute(ws, phase="after")
    assert out.startswith("Error")


def test_tidak_menulis_file_non_test_atau_menimpa_test_proyek(ws):
    out = _before(ws, test_path="calc.py")
    assert out.startswith("Error") and "bukan nama file test" in out
    with open(os.path.join(ws, "calc.py")) as fh:
        assert fh.read() == BUGGY

    with open(os.path.join(ws, "test_lama.py"), "w") as fh:
        fh.write("def test_x():\n    assert True\n")
    out = _before(ws, test_path="test_lama.py")
    assert out.startswith("Error") and "sudah ada" in out

    out = _before(ws, test_path="../luar_test.py")
    assert out.startswith("Error")


def test_repro_boleh_ditulis_ulang_di_path_yang_sama(ws):
    _before(ws, test_code=REPRO.replace("from calc", "from kalkulator"))
    out = _before(ws)
    assert "STATUS: BUG TERREPRODUKSI" in out


def test_perintah_tanpa_file_test(ws):
    out = ReproduceBugTool().execute(
        ws, phase="before",
        command="python3 -c 'from calc import total; assert total([1,2,3]) == 6, total([1,2,3])'",
        expected_error="AssertionError: 5",
    )
    assert "STATUS: BUG TERREPRODUKSI" in out


# ------------------------------------------------------------------ fix_plan

OPTIONS = [
    {"title": "Perbaiki slice", "change": "calc.py:2 sum(items[1:]) -> sum(items)",
     "pros": "Satu baris, tepat di sumber", "cons": "Pemanggil yang bergantung pada perilaku lama ikut berubah",
     "risk": "rendah", "effort": "1 baris"},
    {"title": "Kompensasi di pemanggil", "change": "tambah items[0] di pemanggil",
     "pros": "Tidak mengubah calc.py", "cons": "Menyembunyikan sebab, bug tetap ada bagi pemanggil lain",
     "risk": "sedang", "effort": "tiap pemanggil"},
]


def test_fix_plan_lengkap_menyuruh_eksekusi(ws):
    _before(ws)
    out = FixPlanTool().execute(
        ws, root_cause="total() membuang elemen pertama karena slice [1:] di calc.py:2",
        evidence="repro: total([1,2,3]) == 5", options=OPTIONS, recommended=1,
        reason="Memperbaiki di sumber dengan perubahan terkecil.",
    )
    assert "| 1 | Perbaiki slice ✅" in out
    assert "EKSEKUSI opsi #1" in out
    assert "Peringatan" not in out
    assert any(f["fact"].startswith("Akar masalah:") for f in todo_state.facts)


def test_fix_plan_risiko_tinggi_atau_keputusan_user_berhenti(ws):
    _before(ws)
    risky = [dict(OPTIONS[0], risk="high"), OPTIONS[1]]
    out = FixPlanTool().execute(ws, root_cause="x di calc.py:2", options=risky,
                                recommended=1, reason="r")
    assert "BERHENTI DI SINI" in out
    out = FixPlanTool().execute(ws, root_cause="x di calc.py:2", options=OPTIONS,
                                recommended=2, reason="r", needs_user_decision="true")
    assert "BERHENTI DI SINI" in out


def test_fix_plan_menolak_rencana_lemah(ws):
    tool = FixPlanTool()
    assert tool.execute(ws, root_cause="x", options=OPTIONS[:1], recommended=1).startswith("Error")
    no_cons = [dict(OPTIONS[0], cons=""), OPTIONS[1]]
    assert "Trade-off tanpa kekurangan" in tool.execute(ws, root_cause="x", options=no_cons, recommended=1)
    assert tool.execute(ws, root_cause="x", options=OPTIONS, recommended=3).startswith("Error")
    # opsi sebagai string JSON (model kecil sering begini) tetap diterima
    import json
    out = tool.execute(ws, root_cause="x", options=json.dumps(OPTIONS), recommended=1, reason="r")
    assert not out.startswith("Error")
    # tanpa file:baris dan tanpa repro: peringatan, bukan perintah eksekusi
    assert "Selesaikan peringatan" in out and "file:baris" in out


def test_terdaftar_dan_tunduk_pada_izin_shell():
    names = get_default_registry(include_extras=False).names()
    assert {"reproduce_bug", "fix_plan"} <= set(names)
    assert "reproduce_bug" in permissions.SHELL_TOOLS
    registry = get_default_registry(include_extras=False)
    assert registry.get("reproduce_bug").mutates
    assert not registry.get("fix_plan").mutates


# ------------------------------------------------------------------ interpreter

def test_python3_tanpa_pytest_diganti_interpreter_ajbot(ws, monkeypatch):
    import sys
    from tools import test_runner

    monkeypatch.setattr(test_runner.shutil, "which", lambda name: "/venv-lama/bin/python3")
    monkeypatch.setattr(test_runner, "_has_pytest", lambda interpreter: False)
    assert test_runner.python_bin(ws) == sys.executable

    monkeypatch.setattr(test_runner, "_has_pytest", lambda interpreter: True)
    assert test_runner.python_bin(ws) == "python3"

    os.makedirs(os.path.join(ws, ".venv", "bin"))
    open(os.path.join(ws, ".venv", "bin", "python"), "w").close()
    assert test_runner.python_bin(ws) == os.path.join(ws, ".venv/bin/python")
