"""
Uji loop guard setelah file berubah, dan laporan edit_file saat old_string tidak cocok.

Regresi nyata (18 Okt 2026, todo_rust): setelah beberapa edit pada repository.rs,
edit_file gagal dengan pesan "baca ulang file", tetapi read_file diblokir karena sudah
dipanggil 2 kali di giliran itu — padahal isi yang dibaca sebelumnya sudah basi.
"""

import os
import shutil
import tempfile

import pytest

from core.agent import CodingAgent
from test_agent_loop import StubProvider
from tools import get_default_registry
from tools.file_tools import EditFileTool


def _guard():
    return {"recent": [], "failed": {}, "streak": {}, "sig_by_id": {}, "evicted": set()}


def _sig(tool: str, **args) -> str:
    import json
    return f"{tool}:{json.dumps(args, sort_keys=True)}"


@pytest.fixture
def ws():
    path = tempfile.mkdtemp(prefix="ajbot_guard_")
    with open(os.path.join(path, "modul.py"), "w", encoding="utf-8") as f:
        f.write("def tambah(a, b):\n    return a + b\n")
    yield path
    shutil.rmtree(path, ignore_errors=True)


# ------------------------------------------------------------ 1. reset setelah edit

def test_edit_membuka_lagi_izin_baca_file_itu():
    guard = _guard()
    baca = _sig("read_file", relative_path="modul.py")
    baca_lain = _sig("read_file", relative_path="lain.py")
    guard["recent"] = [baca, baca, baca_lain, baca_lain]
    assert CodingAgent._loop_block("read_file", {"relative_path": "modul.py"}, baca, guard)

    edit = _sig("edit_file", relative_path="./modul.py", old_string="a", new_string="b")
    guard["recent"].append(edit)
    CodingAgent._release_mutated(guard, "./modul.py", edit)

    assert CodingAgent._loop_block("read_file", {"relative_path": "modul.py"}, baca, guard) is None
    # File lain tidak berubah, jadi pembatasannya tetap berlaku.
    assert CodingAgent._loop_block("read_file", {"relative_path": "lain.py"}, baca_lain, guard)
    assert edit in guard["recent"]


def test_edit_gagal_di_versi_lama_boleh_dicoba_lagi_setelah_file_berubah():
    guard = _guard()
    gagal = _sig("edit_file", relative_path="modul.py", old_string="x", new_string="y")
    guard["failed"][gagal] = 2
    assert CodingAgent._loop_block("edit_file", {"relative_path": "modul.py"}, gagal, guard)

    CodingAgent._release_mutated(guard, "modul.py", "edit_file:lain")
    assert CodingAgent._loop_block("edit_file", {"relative_path": "modul.py"}, gagal, guard) is None


def test_skenario_screenshot_read_file_tidak_diblokir_setelah_edit(ws):
    """baca ×2 → edit sukses → edit basi gagal → baca lagi HARUS jalan → edit per baris."""
    baca = {"relative_path": "modul.py"}
    provider = StubProvider([
        {"tool_calls": [{"id": "c1", "name": "read_file", "arguments": baca}]},
        {"tool_calls": [{"id": "c2", "name": "read_file", "arguments": baca}]},
        {"tool_calls": [{"id": "c3", "name": "edit_file", "arguments": {
            "relative_path": "modul.py", "old_string": "return a + b",
            "new_string": "return a - b"}}]},
        {"tool_calls": [{"id": "c4", "name": "edit_file", "arguments": {
            "relative_path": "modul.py", "old_string": "return a + b",
            "new_string": "return a * b"}}]},
        {"tool_calls": [{"id": "c5", "name": "read_file", "arguments": baca}]},
        {"tool_calls": [{"id": "c6", "name": "edit_file", "arguments": {
            "relative_path": "modul.py", "start_line": 2, "end_line": 2,
            "new_string": "    return a * b"}}]},
        {"content": "Selesai."},
    ])
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    history = agent.run(messages=[{"role": "user", "content": "ubah operator"}],
                        model="stub", workspace_path=ws, max_iterations=12)

    results = {m.get("tool_call_id"): str(m.get("content", ""))
               for m in history if m.get("role") == "tool"}
    assert "sudah dipanggil 2 kali" not in results["c5"], results["c5"]
    assert "return a - b" in results["c5"], "read_file harus mengembalikan isi terkini"
    with open(os.path.join(ws, "modul.py"), encoding="utf-8") as f:
        assert "return a * b" in f.read()
    assert not any("menghentikan giliran" in str(m.get("content", "")) for m in history)


# ------------------------------------------------------------ 3. pesan blokir

def test_pesan_blokir_menawarkan_jalan_yang_masih_terbuka():
    guard = _guard()
    baca = _sig("read_file", relative_path="modul.py")
    guard["recent"] = [baca, baca]
    pesan = CodingAgent._loop_block("read_file", {"relative_path": "modul.py"}, baca, guard)
    assert "start_line" in pesan and "TIDAK berubah" in pesan
    assert "baca ulang" not in pesan.lower()


def test_blokir_edit_berulang_tidak_hanya_menyuruh_read_file():
    guard = _guard()
    gagal = _sig("edit_file", relative_path="modul.py", old_string="x", new_string="y")
    guard["failed"][gagal] = 2
    pesan = CodingAgent._loop_block("edit_file", {"relative_path": "modul.py"}, gagal, guard)
    assert "start_line" in pesan and "sudah ada di percakapan" in pesan


# ------------------------------------------------------------ 2. laporan edit gagal

def test_file_kecil_dikirim_utuh_saat_tidak_ada_yang_mirip():
    lines = [f"baris_{i} = {i}" for i in range(40)]
    laporan = EditFileTool._mismatch_report("\n".join(lines), "zzz qqq tidak ada sama sekali")
    assert "ISI FILE TERKINI (seluruh file (40 baris))" in laporan
    assert "baris_39 = 39" in laporan and "start_line" in laporan
    assert "Baca ulang" not in laporan


def test_file_besar_menampilkan_jendela_di_sekitar_identifier():
    lines = [f"    nilai_{i} = hitung({i})" for i in range(400)]
    lines[250] = "fn ambil_todo_dari_repo(id: i64) -> Option<Todo> {"
    stale = (
        "pub fn ambil_todo_dari_repo(&self, conn: &Connection, id: u32) -> Result<Todo, Error> {\n"
        "    let mut stmt = conn.prepare(SQL_SELECT_SATU)?;\n"
        "    let rows = stmt.query_map(params![id], Self::map_row)?;\n"
        "    rows.next().unwrap()\n"
        "}"
    )
    laporan = EditFileTool._mismatch_report("\n".join(lines), stale)
    assert "ambil_todo_dari_repo(id: i64)" in laporan
    assert "nilai_0 =" not in laporan and "nilai_399 =" not in laporan
    assert "baris 236-" in laporan


def test_file_besar_tanpa_identifier_yang_cocok_menyarankan_grep():
    lines = [f"    nilai_{i} = hitung({i})" for i in range(400)]
    laporan = EditFileTool._mismatch_report("\n".join(lines), "fungsi_khayalan_sekali()")
    assert "grep" in laporan and "ISI FILE TERKINI" not in laporan


# ------------------------------------------------- entity HTML di-decode provider

def test_edit_identik_karena_entity_html_memberi_jalan_keluar(ws):
    # Terukur di NVIDIA NIM: `&quot;` tiba sebagai `"`, old_string == new_string.
    hasil = EditFileTool().execute(
        ws, relative_path="modul.py",
        old_string='<p>Klik "Tambah"</p>', new_string='<p>Klik "Tambah"</p>',
    )
    assert "identik" in hasil
    assert "di-decode oleh provider" in hasil and "{'\"'}" in hasil


def test_edit_identik_biasa_tanpa_petunjuk_entity(ws):
    hasil = EditFileTool().execute(ws, relative_path="modul.py", old_string="a + b", new_string="a + b")
    assert "identik" in hasil and "entity" not in hasil


# ------------------------------------------------ anggaran riset web & pesan berhenti

def test_pencarian_web_berbeda_beda_dibatasi_per_giliran():
    # Kueri yang terus diganti sedikit tidak pernah identik, jadi penjaga pengulangan
    # biasa tidak menangkapnya.
    from core.agent import MAX_WEB_SEARCHES
    guard = _guard()
    for i in range(MAX_WEB_SEARCHES):
        sig = _sig("google_search", query=f"error varian {i}")
        assert CodingAgent._loop_block("google_search", {"query": f"error varian {i}"}, sig, guard) is None
        guard["recent"].append(sig)
    pesan = CodingAgent._loop_block("google_search", {"query": "lagi"}, _sig("google_search", query="lagi"), guard)
    assert pesan and "anggaran riset web" in pesan
    # fetch_url punya anggaran sendiri
    assert CodingAgent._loop_block("fetch_url", {"url": "https://a"}, _sig("fetch_url", url="https://a"), guard) is None


def test_pengulangan_yang_diblokir_tidak_memakan_anggaran_web():
    guard = _guard()
    sig = _sig("google_search", query="sama")
    for _ in range(2):
        assert CodingAgent._loop_block("google_search", {"query": "sama"}, sig, guard) is None
        guard["recent"].append(sig)
    assert CodingAgent._loop_block("google_search", {"query": "sama"}, sig, guard)  # diblokir
    assert guard["web_calls"]["search"] == 2


def test_pesan_berhenti_sesuai_tool_yang_berputar():
    def berhenti(last):
        guard = {**_guard(), "blocked": 3, "last_blocked": last}
        history = []
        assert CodingAgent._give_up(guard, history, None)
        return history[-1]["content"]
    assert "old_string" in berhenti("edit_file")
    web_msg = berhenti("google_search")
    assert "riset web" in web_msg and "old_string" not in web_msg
    grep_msg = berhenti("grep")
    assert "`grep`" in grep_msg and "old_string" not in grep_msg
