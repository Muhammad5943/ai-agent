"""
Rencana terstruktur (revisi #9): dokumen markdown yang dibaca user DAN di-parse AJ-Bot.

Yang dijaga di sini:
- contoh format di PLAN_BLOCK sendiri bisa di-parse (instruksi dan parser tidak boleh
  bercerai diam-diam),
- parser toleran terhadap gaya tulis model/user (bold, alias, multi-baris),
- validator tidak menuduh rencana yang lengkap (nol tuduhan palsu),
- progres todo_write kembali ke kotak centang dokumen,
- agent memberi catatan — bukan penolakan — saat mengedit file di luar rencana.
"""

import os
import shutil
import tempfile

from core import plan_doc
from core.plan_doc import looks_like_plan, parse, set_status, validate

RENCANA = """\
# Rencana: tambah fitur ekspor CSV

## Tujuan
User bisa mengunduh daftar transaksi sebagai CSV dari endpoint /export.

## Analisa
`app.py:12` mendaftarkan route; data diambil `repo.py:30` `semua_transaksi()`.

## Keputusan
Pakai modul `csv` bawaan, bukan pandas. ASUMSI: pemisah koma.

## Langkah

### [x] L1. Tambah fungsi ke_csv
- **File:** `ekspor.py` (baru)
- **Ubah:** fungsi `ke_csv(rows) -> str` dengan header tetap
- **Selesai bila:** baris kosong menghasilkan header saja
- **Verifikasi:** `pytest tests/test_ekspor.py`

### [ ] L2. Daftarkan route /export
- File: `app.py:12-20` (ubah)
- Ubah: route GET /export memanggil ke_csv,
  dengan Content-Type text/csv
- Selesai bila: curl /export mengembalikan 200
- Verifikasi: `code_check app.py`
- Setelah: L1

## Kriteria Selesai
- [ ] /export mengunduh CSV yang bisa dibuka spreadsheet

## Di Luar Cakupan
- ekspor Excel

## Pertanyaan untuk User
- Perlu filter tanggal?
"""


def _ws(*files):
    ws = tempfile.mkdtemp(prefix="ajbot_plan_")
    for f in files:
        full = os.path.join(ws, f)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write("x = 1\n")
    return ws


def test_contoh_di_plan_block_bisa_diparse():
    """Kalau instruksi mode plan dan parser berselisih format, semua rencana gagal diam-diam."""
    from core.permissions import PLAN_BLOCK

    contoh = PLAN_BLOCK[PLAN_BLOCK.index("## Tujuan"):]
    plan = parse(contoh)
    assert [s.id for s in plan.steps] == ["L1"], "contoh langkah di PLAN_BLOCK tidak ter-parse"
    s = plan.steps[0]
    assert {"files", "change", "done_when", "verify", "after"} <= s.present
    assert [(f.path, f.kind) for f in s.files] == [("path/relatif.py", "ubah"),
                                                   ("path/baru.py", "baru")]
    for judul in ("tujuan", "analisa", "keputusan", "kriteria", "risiko", "pertanyaan"):
        assert judul in plan.sections, f"judul bagian '{judul}' tidak dikenali parser"


def test_parse_toleran():
    plan = parse(RENCANA)
    assert plan.title == "tambah fitur ekspor CSV"
    assert plan.goal.startswith("User bisa mengunduh")
    l1, l2 = plan.steps
    assert (l1.id, l1.status, l2.status) == ("L1", "completed", "pending")
    assert [(f.path, f.kind) for f in l1.files] == [("ekspor.py", "baru")]
    assert [(f.path, f.kind) for f in l2.files] == [("app.py", "ubah")], "akhiran :12-20 harus dibuang"
    assert "Content-Type text/csv" in l2.change, "lanjutan field multi-baris hilang"
    assert l2.after == ["L1"]
    assert plan.questions() == ["Perlu filter tanggal?"]
    assert plan.next_step().id == "L2"
    assert "tests/test_ekspor.py" in plan.files(), "file di perintah Verifikasi dianggap bagian rencana"


def test_validator_nol_tuduhan_palsu_dan_menangkap_kekurangan():
    ws = _ws("app.py")
    try:
        assert validate(parse(RENCANA), ws) == [], "rencana lengkap tidak boleh dituduh kurang"

        rusak = RENCANA.replace("- Verifikasi: `code_check app.py`\n", "") \
                       .replace("`app.py:12-20` (ubah)", "`src/app.py` (ubah)") \
                       .replace("- Setelah: L1", "- Setelah: L7")
        issues = validate(parse(rusak), ws)
        teks = "\n".join(issues)
        assert "L2 belum punya: Verifikasi" in teks
        assert "src/app.py" in teks and "(baru)" in teks, "path karangan harus ditangkap"
        assert "L7" in teks
        assert len(issues) == 3, issues

        assert any("Tujuan" in i for i in validate(parse("## Langkah\n### L1. x\n"), ws))
        assert any("Tidak ada langkah" in i for i in validate(parse("## Tujuan\nx\n"), ws))
        # `File: -` sah untuk langkah tanpa file (mis. menjalankan perintah).
        tanpa_file = ("## Tujuan\nx\n### L1. jalankan test\n- File: -\n- Ubah: tidak ada\n"
                      "- Selesai bila: hijau\n- Verifikasi: `pytest`\n")
        assert validate(parse(tanpa_file), ws) == []
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_rencana_vs_jawaban_biasa():
    assert looks_like_plan(RENCANA)
    assert looks_like_plan("## Analisa Logika\nx\n## Rencana Perubahan\n1. y")  # format lama
    assert not looks_like_plan("Saya memilih opsi A karena tidak butuh dependency baru.")


def test_set_status_hanya_mengubah_judul_langkah():
    baru = set_status(RENCANA, "L2", "completed")
    assert "### [x] L2. Daftarkan route /export" in baru
    beda = [(a, b) for a, b in zip(RENCANA.splitlines(), baru.splitlines()) if a != b]
    assert len(beda) == 1 and len(RENCANA.splitlines()) == len(baru.splitlines())
    assert set_status("### L3: tanpa kotak\n", "L3", "in_progress") == "### [~] L3. tanpa kotak\n"


def test_state_sinkron_todo_ke_dokumen_dan_catatan_cakupan():
    ws = _ws("app.py")
    st = plan_doc.PlanState()
    try:
        path = os.path.join(ws, "xplan", "r.md")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write(RENCANA)
        st.load(path)
        assert st.todo_items()[1] == {"content": "L2. Daftarkan route /export", "status": "pending"}

        # Model menulis ulang teksnya sedikit — yang mengikat adalah awalan ID.
        assert st.sync_from_todos([{"content": "L2. daftarkan route", "status": "completed"},
                                   {"content": "tugas bebas", "status": "completed"}]) == ["L2"]
        with open(path, encoding="utf-8") as f:
            assert "### [x] L2." in f.read()
        assert st.sync_from_todos([{"content": "L2. x", "status": "completed"}]) == []

        assert st.scope_note("app.py") == ""
        assert st.scope_note("./ekspor.py") == ""
        assert st.scope_note("tests/test_ekspor.py") == ""
        assert st.scope_note("xplan/r.md") == ""
        note = st.scope_note("config.py")
        assert "[RENCANA]" in note and "config.py" in note
        assert "Semua langkah selesai" in st.board(ws)

        kosong = plan_doc.PlanState()
        assert kosong.scope_note("apa.py") == "" and kosong.board(ws) == ""
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_rencana_terakhir_tidak_tertimpa_jawaban_pertanyaan():
    import cli

    riwayat = [
        {"role": "user", "content": "tambah ekspor CSV"},
        {"role": "assistant", "content": RENCANA},
        {"role": "user", "content": "kenapa tidak pakai pandas?"},
        {"role": "assistant", "content": "Karena csv bawaan cukup untuk 3 kolom."},
    ]
    assert cli._rencana_terakhir(riwayat) == RENCANA.strip()
    # Tanpa balasan berbentuk rencana: perilaku lama (balasan terakhir).
    assert cli._rencana_terakhir(riwayat[2:]) == "Karena csv bawaan cukup untuk 3 kolom."


def test_handoff_terstruktur():
    import cli
    from core.context import is_real_user_message
    from core.permissions import PLAN_BLOCK

    riwayat = [{"role": "user", "content": "tambah ekspor CSV"},
               {"role": "user", "content": PLAN_BLOCK},
               {"role": "assistant", "content": RENCANA}]
    serah = cli.build_plan_handoff(riwayat, "⚡ Auto", "xplan/r.md", parse(RENCANA))
    for wajib in ("tambah ekspor CSV", "⚡ Auto", "LAKSANAKAN", "JANGAN menawarkan",
                  "mulai dari L2", "1 sudah selesai", "Verifikasi: `code_check app.py`",
                  "ASUMSI: pemisah koma", "ekspor Excel", "xplan/r.md"):
        assert wajib in serah, f"serah-terima kehilangan: {wajib}"
    assert PLAN_BLOCK.splitlines()[0] not in serah
    assert is_real_user_message({"role": "user", "content": serah})


def test_agent_memberi_catatan_file_di_luar_rencana():
    from core.agent import CodingAgent
    from core.plan_doc import state
    from test_agent_loop import StubProvider
    from tools import get_default_registry

    ws = _ws("app.py", "lain.py")
    path = os.path.join(ws, "r.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(RENCANA)
    edit = lambda cid, p: {"id": cid, "name": "edit_file", "arguments": {  # noqa: E731
        "relative_path": p, "old_string": "x = 1", "new_string": "x = 2"}}
    try:
        state.load(path)
        provider = StubProvider([
            {"tool_calls": [{"id": "r1", "name": "read_file", "arguments": {"relative_path": "lain.py"}},
                            {"id": "r2", "name": "read_file", "arguments": {"relative_path": "app.py"}}]},
            {"tool_calls": [edit("e1", "lain.py"), edit("e2", "app.py")]},
            {"tool_calls": [{"id": "c1", "name": "code_check", "arguments": {"relative_path": "app.py"}}]},
            {"content": "L2 selesai, code_check bersih."},
        ])
        agent = CodingAgent(provider, get_default_registry(include_extras=False))
        hist = agent.run(messages=[{"role": "user", "content": "laksanakan rencana"}],
                         model="stub", workspace_path=ws, max_iterations=8)
        hasil = {m.get("tool_call_id"): str(m.get("content")) for m in hist if m.get("role") == "tool"}
        assert "[RENCANA]" in hasil["e1"] and "lain.py" in hasil["e1"]
        assert "[RENCANA]" not in hasil["e2"]
        assert agent.last_stats["plan_offscope"] == 1
        # Papan status (iterasi 3) memuat langkah aktif dari rencana.
        papan = [str(m.get("content")) for call in provider.calls for m in call
                 if str(m.get("content", "")).startswith("## Status Kerja")]
        assert papan and "Langkah aktif:" in papan[0] and "L2." in papan[0]
    finally:
        state.clear()
        shutil.rmtree(ws, ignore_errors=True)


def test_ketergantungan_terbalik_ditangkap():
    """
    Regresi uji hidup 2 Des 2026 (nemotron-3-ultra): `Setelah: L2` ditulis di L1 dengan arti
    "langkah berikutnya". Rantai L1→L2→L3 terbalik membuat eksekusi mulai dari L3.
    """
    teks = ("## Tujuan\nriwayat kalkulator\n\n## Langkah\n"
            "### [ ] L1. ubah kalkulator\n- File: `k.py` (baru)\n- Ubah: a\n- Selesai bila: b\n"
            "- Verifikasi: `code_check k.py`\n- Setelah: L2\n\n"
            "### [ ] L2. perluas test\n- File: `t.py` (baru)\n- Ubah: a\n- Selesai bila: b\n"
            "- Verifikasi: `run_tests`\n- Setelah: L3\n\n"
            "### [ ] L3. verifikasi\n- File: -\n- Ubah: -\n- Selesai bila: b\n- Verifikasi: run_tests\n")
    plan = parse(teks)
    issues = validate(plan, "")
    assert len(issues) == 2 and all("SELESAI lebih dulu" in i for i in issues), issues
    assert plan.next_step().id == "L1", "urutan dokumen harus menang atas panah terbalik"
    # Ketergantungan yang benar tetap dihormati.
    benar = parse(teks.replace("- Setelah: L2", "").replace("- Setelah: L3", "- Bergantung pada: L1"))
    assert validate(benar, "") == [] and benar.steps[1].after == ["L1"]
