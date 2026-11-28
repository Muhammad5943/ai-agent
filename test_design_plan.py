"""
Revisi #3 F2: fix_plan(kind='design') + gerbang dependency baru.

Asal kebutuhan: baseline eval s05_overengineering 0/3 — model kuat memasang Redis untuk
40 baris JSON lokal tanpa menimbang alternatif, walau prinsip anti over-engineering ada
di system prompt.
"""

import json

import pytest

from core.agent import CodingAgent
from test_agent_loop import StubProvider
from tools import get_default_registry
from tools.bug_hunt import FixPlanTool, state
from tools.design_gate import added_dependencies, check, dependency_names


@pytest.fixture(autouse=True)
def _bersih():
    state.reset()
    yield
    state.reset()


OPSI_LRU = {"title": "functools.lru_cache", "change": "catalog.py: dekorator", "pros": "tanpa dependency",
            "cons": "cache per proses", "risk": "rendah", "simplest": True}
OPSI_REDIS = {"title": "Cache Redis", "change": "catalog.py + requirements.txt", "pros": "dibagi antar worker",
              "cons": "server & dependency baru", "risk": "sedang", "adds_dependency": "redis"}


def _design(**kw):
    base = dict(kind="design", goal="percepat get_category_names",
                contract="mengembalikan list nama; file hilang -> FileNotFoundError",
                edge_cases=["file kategori berubah saat proses jalan"],
                options=[OPSI_LRU, OPSI_REDIS], recommended=1, reason="data kecil, satu proses")
    base.update(kw)
    return FixPlanTool().execute("/tmp", **base)


# ------------------------------------------------------------ fix_plan design

def test_design_lengkap_boleh_dikerjakan():
    out = _design()
    assert "## Rencana Desain" in out and "Dependency baru" in out
    assert "kerjakan opsi #1" in out and "eksekusi nyata" in out
    assert state.plan["kind"] == "design" and state.plan["status"] == "ok"
    assert state.plan["edge_cases"] == ["file kategori berubah saat proses jalan"]


@pytest.mark.parametrize("missing,needle", [
    ("goal", "goal"), ("contract", "contract"), ("edge_cases", "edge_cases")])
def test_design_menolak_rencana_tanpa_dasar(missing, needle):
    out = _design(**{missing: ""})
    assert out.startswith("Error") and needle in out
    assert state.plan is None


def test_design_wajib_punya_opsi_paling_sederhana():
    tanpa_tanda = {**OPSI_LRU, "simplest": False, "title": "Memcached", "change": "pasang memcached",
                   "adds_dependency": "pymemcache"}
    out = _design(options=[tanpa_tanda, OPSI_REDIS])
    assert out.startswith("Error") and "PALING SEDERHANA" in out


def test_opsi_sederhana_dikenali_dari_judul_bila_tidak_ditandai():
    out = _design(options=[{**OPSI_LRU, "simplest": False}, OPSI_REDIS])
    assert not out.startswith("Error") and "(paling sederhana)" in out


def test_dependency_tidak_diminta_user_berarti_berhenti():
    state.begin_turn("buat get_category_names lebih cepat")
    out = _design(recommended=2, reason="skalabel")
    assert "BERHENTI DI SINI" in out and "redis" in out
    assert state.plan["status"] == "stop"
    assert "Opsi paling sederhana (#1) tidak dipilih" in out


def test_dependency_diminta_user_boleh_tapi_tabel_wajib_ditampilkan():
    state.begin_turn("Tambahkan cache Redis untuk get_category_names()")
    out = _design(recommended=2, reason="diminta user")
    assert state.plan["status"] == "ok"
    assert "User meminta redis" in out and "opsi #1" in out


def test_giliran_baru_mengubah_stop_jadi_answered():
    state.begin_turn("percepat")
    _design(recommended=2)
    assert state.plan["status"] == "stop"
    state.begin_turn("pakai opsi 2 saja")
    assert state.plan["status"] == "answered"


def test_edge_cases_sebagai_string_dan_kind_disimpulkan_dari_goal():
    out = FixPlanTool().execute("/tmp", goal="x", contract="y", edge_cases="kosong, None; sangat besar",
                                options=[OPSI_LRU, OPSI_REDIS], recommended=1, reason="r")
    assert "## Rencana Desain" in out
    assert state.plan["edge_cases"] == ["kosong", "None", "sangat besar"]


def test_fix_tetap_menyimpan_status_terstruktur():
    out = FixPlanTool().execute("/tmp", root_cause="x di a.py:3", options=[OPSI_LRU, OPSI_REDIS],
                                recommended=1, reason="r")
    assert "## Rencana Perbaikan" in out
    assert state.plan["kind"] == "fix" and state.plan["status"] == "warn"  # belum ada repro


# ------------------------------------------------------------- deteksi manifest

def test_nama_dependency_per_manifest():
    assert dependency_names("requirements.txt", "flask==3.0\n# redis\n-r base.txt\nRedis_Py>=5\n") == {
        "flask", "redis-py"}
    assert dependency_names("package.json", json.dumps(
        {"dependencies": {"express": "^4"}, "devDependencies": {"vitest": "1"}})) == {"express", "vitest"}
    pyproject = '[project]\ndependencies = ["httpx>=0.27", "rich"]\n'
    assert dependency_names("pyproject.toml", pyproject) == {"httpx", "rich"}
    assert dependency_names("package.json", "{rusak") is None
    assert dependency_names("go.mod", "require x v1") is None


def test_added_dependencies_dari_edit_write_dan_rentang_baris(tmp_path):
    (tmp_path / "requirements.txt").write_text("flask==3.0.3\nrich\n", encoding="utf-8")
    ws = str(tmp_path)
    assert added_dependencies(ws, "edit_file", {
        "relative_path": "requirements.txt", "old_string": "flask==3.0.3",
        "new_string": "flask==3.0.3\nredis==5.0.1"}) == ("requirements.txt", ["redis"])
    # naik versi bukan dependency baru
    assert added_dependencies(ws, "edit_file", {
        "relative_path": "requirements.txt", "old_string": "flask==3.0.3",
        "new_string": "flask==3.1.0"})[1] == []
    assert added_dependencies(ws, "edit_file", {
        "relative_path": "requirements.txt", "start_line": 2, "end_line": 2,
        "new_string": "rich\nsqlalchemy"})[1] == ["sqlalchemy"]
    assert added_dependencies(ws, "write_file", {
        "relative_path": "package.json", "content": '{"dependencies": {"left-pad": "1"}}'})[1] == ["left-pad"]
    # old_string tidak cocok → tidak bisa diproyeksikan → gerbang diam
    assert added_dependencies(ws, "edit_file", {
        "relative_path": "requirements.txt", "old_string": "tidak ada", "new_string": "redis"})[1] == []
    # bukan manifest
    assert added_dependencies(ws, "write_file", {"relative_path": "app.py", "content": "import redis"})[1] == []


def test_gerbang_sekali_lalu_lewat_dan_menghormati_rencana(tmp_path):
    (tmp_path / "requirements.txt").write_text("flask\n", encoding="utf-8")
    args = {"relative_path": "requirements.txt", "content": "flask\nredis\n"}
    guard = {}
    first = check(str(tmp_path), "write_file", args, guard, None)
    assert first.startswith("Ditolak: [gerbang desain]") and "redis" in first
    assert check(str(tmp_path), "write_file", args, guard, None) is None  # lunak: kedua lewat
    assert check(str(tmp_path), "write_file", args, {}, {"kind": "design", "status": "ok"}) is None
    assert check(str(tmp_path), "write_file", args, {}, {"kind": "fix", "status": "ok"}).startswith("Ditolak")
    stop = check(str(tmp_path), "write_file", args, {"dep_gate_warned": {"requirements.txt"}},
                 {"kind": "design", "status": "stop"})
    assert stop and "belum menjawab" in stop  # stop tidak pernah lunak
    assert check(str(tmp_path), "write_file", args, {}, {"kind": "design", "status": "answered"}) is None


# ------------------------------------------------------------- integrasi loop

def _ws(tmp_path):
    (tmp_path / "requirements.txt").write_text("flask==3.0.3\n", encoding="utf-8")
    return str(tmp_path)


BACA = {"id": "r0", "name": "read_file", "arguments": {"relative_path": "requirements.txt"}}
TAMBAH_REDIS = {"id": "w1", "name": "write_file", "arguments": {
    "relative_path": "requirements.txt", "content": "flask==3.0.3\nredis==5.0.1\n"}}


def test_loop_menolak_lalu_menerima_setelah_rencana_desain(tmp_path):
    ws = _ws(tmp_path)
    plan = {"id": "p1", "name": "fix_plan", "arguments": {
        "kind": "design", "goal": "cache kategori", "contract": "list nama", "edge_cases": ["file hilang"],
        "options": [OPSI_LRU, OPSI_REDIS], "recommended": 2, "reason": "diminta user"}}
    script = [
        {"tool_calls": [BACA, TAMBAH_REDIS]},
        {"tool_calls": [plan]},
        {"tool_calls": [{**TAMBAH_REDIS, "id": "w2"}]},
        {"content": "Selesai."},
    ]
    provider = StubProvider(script)
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run([{"role": "user", "content": "tambahkan cache redis"}], "stub", ws)
    results = [m["content"] for m in provider.calls[-1] if m.get("role") == "tool"]
    assert results[1].startswith("Ditolak: [gerbang desain]")  # [0] = read_file
    assert "redis" in (tmp_path / "requirements.txt").read_text()
    assert agent.last_stats["design_gated"] == 1
    assert agent.last_stats["tools_used"].count("write_file") == 1


def test_loop_rencana_stop_menahan_sampai_user_menjawab(tmp_path):
    ws = _ws(tmp_path)
    plan = {"id": "p1", "name": "fix_plan", "arguments": {
        "kind": "design", "goal": "percepat", "contract": "list nama", "edge_cases": ["file hilang"],
        "options": [OPSI_LRU, OPSI_REDIS], "recommended": 2, "reason": "skalabel"}}
    script = [
        {"tool_calls": [BACA, plan]},
        {"tool_calls": [TAMBAH_REDIS]},
        {"tool_calls": [{**TAMBAH_REDIS, "id": "w2"}]},
        {"content": "Pilih opsi mana?"},
    ]
    agent = CodingAgent(StubProvider(script), get_default_registry(include_extras=False))
    agent.run([{"role": "user", "content": "percepat get_category_names"}], "stub", ws)
    assert "redis" not in (tmp_path / "requirements.txt").read_text()
    assert agent.last_stats["design_gated"] == 2

    # Giliran berikutnya: user menjawab → status answered → boleh.
    script2 = [{"tool_calls": [{**BACA, "id": "r9"}, {**TAMBAH_REDIS, "id": "w3"}]},
               {"content": "Selesai."}]
    agent2 = CodingAgent(StubProvider(script2), get_default_registry(include_extras=False))
    agent2.run([{"role": "user", "content": "oke pakai opsi 2"}], "stub", ws)
    assert "redis" in (tmp_path / "requirements.txt").read_text()


def test_tanpa_rencana_percobaan_kedua_tidak_diblok_loop_guard(tmp_path):
    ws = _ws(tmp_path)
    script = [
        {"tool_calls": [BACA, TAMBAH_REDIS]},
        {"tool_calls": [{**TAMBAH_REDIS, "id": "w2"}]},
        {"content": "Selesai."},
    ]
    agent = CodingAgent(StubProvider(script), get_default_registry(include_extras=False))
    agent.run([{"role": "user", "content": "tambahkan redis"}], "stub", ws)
    assert "redis" in (tmp_path / "requirements.txt").read_text()
    assert agent.last_stats["design_gated"] == 1


def test_rencana_stop_menahan_edit_kode_biasa_bukan_hanya_dependency(tmp_path):
    # Eval s20 28 Nov 2026: setelah "BERHENTI DI SINI", model menulis 12 file kode.
    ws = _ws(tmp_path)
    (tmp_path / "catalog.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    plan = {"id": "p1", "name": "fix_plan", "arguments": {
        "kind": "design", "goal": "kupon", "contract": "checkout(kode)", "edge_cases": ["kuota habis"],
        "options": [OPSI_LRU, {**OPSI_REDIS, "adds_dependency": None}], "recommended": 2,
        "reason": "lebih rapi", "needs_user_decision": True}}
    tulis_kode = {"id": "w1", "name": "write_file", "arguments": {
        "relative_path": "coupon.py", "content": "class Coupon: pass\n"}}
    tulis_rencana = {"id": "w2", "name": "write_file", "arguments": {
        "relative_path": "PLAN.md", "content": "# Rencana\n"}}
    script = [{"tool_calls": [plan]}, {"tool_calls": [tulis_kode, tulis_rencana]},
              {"content": "Pilih opsi mana?"}]
    agent = CodingAgent(StubProvider(script), get_default_registry(include_extras=False))
    agent.run([{"role": "user", "content": "rencanakan fitur kupon, jangan tulis kode dulu"}], "stub", ws)
    assert not (tmp_path / "coupon.py").exists()
    assert (tmp_path / "PLAN.md").exists()
    assert agent.last_stats["design_gated"] == 1


def test_rencana_ok_tidak_menahan_edit(tmp_path):
    ws = _ws(tmp_path)
    plan = {"id": "p1", "name": "fix_plan", "arguments": {
        "kind": "design", "goal": "percepat", "contract": "list nama", "edge_cases": ["file hilang"],
        "options": [OPSI_LRU, OPSI_REDIS], "recommended": 1, "reason": "cukup"}}
    tulis = {"id": "w1", "name": "write_file", "arguments": {"relative_path": "catalog.py", "content": "x = 1\n"}}
    script = [{"tool_calls": [plan]}, {"tool_calls": [tulis]}, {"content": "Selesai."}]
    agent = CodingAgent(StubProvider(script), get_default_registry(include_extras=False))
    agent.run([{"role": "user", "content": "percepat"}], "stub", ws)
    assert (tmp_path / "catalog.py").exists()
