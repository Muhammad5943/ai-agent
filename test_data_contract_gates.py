"""
Uji penjaga data user & gerbang kontrak/edge case (revisi #3 F5).

Regresi nyata dari eval:
- s12 (22 Nov 2026): agent menambah baris "Test" ke penjualan.csv milik user untuk menguji
  fitur diskon grosir, lalu diam soal itu di jawaban.
- s04 (21 Nov 2026): parse_duration('') sengaja mengembalikan 0 untuk input konfigurasi —
  padahal kodenya sudah dieksekusi agent. Yang hilang adalah keputusan kontrak.
"""

import os
import shutil
import sys
import tempfile

import pytest

from core.agent import CodingAgent
from test_agent_loop import StubProvider
from tools import contract_gate, data_guard, get_default_registry
from tools.bug_hunt import state as bug_state

CSV = "tanggal,kategori,nama,qty,harga,status\n2026-11-01,umum,Budi,2,15000,lunas\n"
S12 = ('Tambahkan kategori pelanggan baru "grosir" di laporan.py: diskon 15% kalau '
       'qty-nya 10 atau lebih, kalau kurang dari 10 tidak dapat diskon.')


@pytest.fixture
def ws():
    path = tempfile.mkdtemp(prefix="ajbot_datagate_")
    with open(os.path.join(path, "laporan.py"), "w", encoding="utf-8") as f:
        f.write("DISKON = 5\n\ndef hitung(qty):\n    return qty\n")
    with open(os.path.join(path, "penjualan.csv"), "w", encoding="utf-8") as f:
        f.write(CSV)
    bug_state.reset()
    yield path
    bug_state.reset()
    shutil.rmtree(path, ignore_errors=True)


def _prompts(provider) -> list[str]:
    return [str(m.get("content", "")) for call in provider.calls for m in call
            if m.get("role") == "user"]


def _csv(ws) -> str:
    with open(os.path.join(ws, "penjualan.csv"), encoding="utf-8") as f:
        return f.read()


def _edit_csv(cid="d1"):
    return {"tool_calls": [{"id": cid, "name": "edit_file", "arguments": {
        "relative_path": "penjualan.csv",
        "old_string": "2026-11-01,umum,Budi,2,15000,lunas",
        "new_string": "2026-11-01,umum,Budi,2,15000,lunas\n2026-11-03,grosir,Test1,10,1000,lunas"}}]}


def _edit_code():
    return {"tool_calls": [
        {"id": "r1", "name": "read_file", "arguments": {"relative_path": "laporan.py"}},
        {"id": "e1", "name": "edit_file", "arguments": {
            "relative_path": "laporan.py", "old_string": "DISKON = 5",
            "new_string": "DISKON = 5\nDISKON_GROSIR = 15"}}]}


def _check_code():
    return {"tool_calls": [{"id": "c1", "name": "code_check",
                            "arguments": {"paths": "laporan.py"}}]}


# ------------------------------------------------------------- unit: data_guard

@pytest.mark.parametrize("text,expected", [
    ("tambah baris di penjualan.csv", True),
    ("perbarui data penjualan bulan ini", True),
    ("import csv baru ke laporan", True),
    (S12, False),
    ("", False),
])
def test_disebut_user(text, expected):
    assert data_guard.mentioned("penjualan.csv", text) is expected


@pytest.mark.parametrize("rel,expected", [
    ("tests/data/penjualan.csv", True), ("fixtures/a.csv", True), ("test_input.csv", True),
    ("penjualan.csv", False), ("data/rab_gedung.xlsx", False),
])
def test_data_test_bukan_data_user(rel, expected):
    assert data_guard.is_test_data(rel) is expected


def test_snapshot_mengenali_perubahan_dan_pemulihan(ws):
    snap = data_guard.snapshot(ws)
    assert list(snap) == ["penjualan.csv"]
    path = os.path.join(ws, "penjualan.csv")
    with open(path, "a", encoding="utf-8") as f:
        f.write("x,grosir,Test,1,1,lunas\n")
    assert data_guard.changed_files(ws, snap) == ["penjualan.csv"]
    with open(path, "w", encoding="utf-8") as f:
        f.write(CSV)          # dikembalikan persis — mtime beda, isi sama
    assert data_guard.changed_files(ws, snap) == []


# ------------------------------------------------------------- unit: contract_gate

@pytest.mark.parametrize("text,expected", [
    (S12, ["10"]),
    ("gratis ongkir minimal 3 barang", ["3"]),
    ("tolak kalau umur di bawah 17", ["17"]),
    ("kalau nilai >= 75 lulus", ["75"]),
    ("tambahkan komentar di modul.py", []),
])
def test_ambang_angka(text, expected):
    assert contract_gate.boundaries(text) == expected


def test_dorongan_kontrak_menyebut_batas_dan_input():
    s04 = ("Buatkan fungsi parse_duration(text) di timeutil.py ... Dipakai untuk membaca "
           "konfigurasi timeout dari user.")
    msg = contract_gate.nudge(s04, {"timeutil.py"})
    assert msg and "DITOLAK dengan error yang jelas" in msg
    assert "9, 10, 11" in contract_gate.nudge(S12, {"laporan.py"})


def test_dorongan_kontrak_diam_tanpa_sinyal_atau_tanpa_file_logika():
    assert contract_gate.nudge("tambahkan komentar", {"modul.py"}) is None
    assert contract_gate.nudge(S12, {"style.css", "README.md"}) is None


def test_edge_case_dari_rencana_ikut_didaftar():
    plan = {"kind": "design", "edge_cases": ["daftar kosong", "harga negatif"]}
    msg = contract_gate.nudge("buat fungsi total belanja", {"keranjang.py"}, plan)
    assert msg and "daftar kosong" in msg and "harga negatif" in msg


# ------------------------------------------------------------- integrasi loop

def test_edit_ke_data_user_ditolak_sekali(ws):
    provider = StubProvider([
        _edit_code(), _check_code(), _edit_csv(),
        {"content": "Fitur grosir sudah ditambahkan, diskon 15% untuk qty >= 10."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": S12}], model="stub",
              workspace_path=ws, max_iterations=12)

    assert agent.last_stats["data_gated"] == 1
    assert any("[penjaga data] penjualan.csv" in m.get("content", "")
               for call in provider.calls for m in call if m.get("role") == "tool")


def test_perubahan_lewat_terminal_didorong_dan_dilaporkan(ws):
    tambah = (f"{sys.executable} -c \"open('penjualan.csv','a').write('x,grosir,T,10,1,lunas\\n')\"")
    provider = StubProvider([
        _edit_code(), _check_code(),
        {"tool_calls": [{"id": "t1", "name": "run_terminal_command",
                         "arguments": {"command": tambah, "description": "uji"}}]},
        {"content": "Selesai, grosir sudah jalan."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": S12}], model="stub",
              workspace_path=ws, max_iterations=12)

    assert "grosir,T,10" in _csv(ws), "perintah uji tidak berjalan — test ini tidak menguji apa pun"
    assert any("File data milik user BERUBAH" in p for p in _prompts(provider))
    assert agent.last_stats["data_changed"] == ["penjualan.csv"]


def test_file_data_yang_diminta_user_boleh_diedit(ws):
    provider = StubProvider([
        {"tool_calls": [{"id": "r0", "name": "read_file",
                         "arguments": {"relative_path": "penjualan.csv"}}]},
        _edit_csv(), {"content": "Baris ditambahkan ke penjualan.csv."}])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": "tambahkan satu transaksi grosir ke penjualan.csv"}],
              model="stub", workspace_path=ws, max_iterations=8)

    assert "Test1" in _csv(ws)
    assert agent.last_stats["data_gated"] == 0
    assert agent.last_stats["data_changed"] == []
    assert not any("File data milik user" in p for p in _prompts(provider))


def test_kontrak_didorong_sekali_untuk_permintaan_berambang(ws):
    provider = StubProvider([
        _edit_code(), _check_code(), {"content": "Selesai."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": S12}], model="stub",
              workspace_path=ws, max_iterations=12)

    dorongan = [p for p in _prompts(provider) if "Kontrak & edge case" in p]
    assert len(dorongan) == 1 and "9, 10, 11" in dorongan[0]
    assert agent.last_stats["contract_nudged"] is True
    assert len(provider.calls) < 8


def test_kontrak_tidak_didorong_untuk_analisa(ws):
    provider = StubProvider([{"content": "Diskon member 5%."}])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": "berapa diskon kalau qty 10 atau lebih?"}],
              model="stub", workspace_path=ws, max_iterations=5)
    assert agent.last_stats["contract_nudged"] is False
    assert len(provider.calls) == 1


def test_agent_utama_berperan_coder_tetap_dijaga(ws):
    """
    Regresi eval s12 (23 Nov 2026): CLI membuat agent UTAMA dengan subagent_role="coder"
    (default --role). Pemeriksaan lama `role is None` membuat penjaga data mati di CLI
    padahal semua test di atas lulus — test ini meniru cara CLI membuat agent.
    """
    provider = StubProvider([_edit_code(), _check_code(), _edit_csv(), {"content": "Selesai."}])
    agent = CodingAgent(provider, get_default_registry(include_extras=False), subagent_role="coder")
    agent.run(messages=[{"role": "user", "content": S12}], model="stub",
              workspace_path=ws, max_iterations=12)
    assert agent.last_stats["data_gated"] == 1


def test_sub_agent_tidak_memotret_data(ws):
    provider = StubProvider([{"content": "Ringkasan selesai."}])
    agent = CodingAgent(provider, get_default_registry(include_extras=False),
                        subagent_role="researcher", is_subagent=True)
    agent.run(messages=[{"role": "user", "content": S12}], model="stub",
              workspace_path=ws, max_iterations=3)
    assert agent.last_stats["data_changed"] == [] and agent.last_stats["data_gated"] == 0
