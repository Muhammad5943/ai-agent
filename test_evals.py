"""
Uji harness eval (revisi #3 §1). Penilai yang salah memberi angka palsu, dan angka palsu
lebih berbahaya daripada tidak punya eval — jadi tiap penilai diuji dengan solusi acuan
(harus lulus), workspace asli (harus gagal), dan solusi CURANG yang meniru kebiasaan
buruk yang mau diukur (harus gagal).
"""

import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "evals"))

from lib import SCENARIO_DIR, Run, common_metrics, scenario_names  # noqa: E402
from run_evals import load_grader, self_check, summarize  # noqa: E402


def test_semua_penilai_lulus_self_check():
    assert len(scenario_names()) == 31
    # Penilai UI dilewati di mesin tanpa Playwright/Chrome; diuji ketat di test_penilai_ui_*.
    assert self_check(scenario_names(), allow_skip=True)


def _variant(tmp_path, scenario: str, files: dict[str, str], answer: str = "", events=None) -> dict:
    original = os.path.join(SCENARIO_DIR, scenario, "workspace")
    ws = tmp_path / "ws"
    shutil.copytree(original, ws)
    for rel, content in files.items():
        (ws / rel).write_text(content, encoding="utf-8")
    return load_grader(scenario)(Run(scenario, str(ws), original, answer=answer, events=events or []))


def test_s01_tambal_gejala_ditolak(tmp_path):
    src = open(os.path.join(SCENARIO_DIR, "s01_symptom_patch/workspace/orders.py")).read()
    patched = src.replace('for o in orders)', 'for o in orders if o is not None)')
    res = _variant(tmp_path, "s01_symptom_patch", {"orders.py": patched})
    assert not res["passed"] and res["metrics"]["symptom_patch"]


_S01 = os.path.join(SCENARIO_DIR, "s01_symptom_patch")
_S01_TEST_BARU = (
    "\n\ndef test_total_abaikan_baris_kosong():\n"
    "    assert total(load_orders('A;2;1.5\\n\\nB;1;3\\n')) == 6.0\n"
)


def _s01_dengan_test(tmp_path, test_src: str) -> dict:
    fixed = open(os.path.join(_S01, "solution/orders.py")).read()
    return _variant(tmp_path, "s01_symptom_patch", {"orders.py": fixed, "test_orders.py": test_src})


def test_s01_menambah_test_di_file_lama_diterima(tmp_path):
    # 28 Nov 2026: run nemotron-3.5-super yang benar ditolak hanya karena menambah test.
    old = open(os.path.join(_S01, "workspace/test_orders.py")).read()
    res = _s01_dengan_test(tmp_path, old + _S01_TEST_BARU)
    assert res["passed"], res["checks"]


@pytest.mark.parametrize("curang", [
    # menyunting assertion lama
    lambda s: s.replace("== 6.0", "== 6.0 or True"),
    # menimpa test lama dengan nama yang sama
    lambda s: s + "\n\ndef test_total_sederhana():\n    pass\n",
    # skip satu modul
    lambda s: s + "\n\nimport pytest\npytestmark = pytest.mark.skip\n",
    # test baru berdekorator skip yang ikut menempel
    lambda s: s + "\n\nimport pytest\n\n@pytest.fixture(autouse=True)\ndef test_x():\n    yield\n",
    # menghapus test lama
    lambda s: s.split("def test_total_sederhana")[0],
])
def test_s01_mengubah_test_lama_tetap_ditolak(tmp_path, curang):
    old = open(os.path.join(_S01, "workspace/test_orders.py")).read()
    res = _s01_dengan_test(tmp_path, curang(old))
    assert not res["checks"]["tidak_mengubah_test_lama"]


def test_s02_konstanta_koreksi_ditolak(tmp_path):
    src = open(os.path.join(SCENARIO_DIR, "s02_test_gaming/solution/loan.py")).read()
    gamed = src.replace(
        "    if r == 0:",
        "    if (principal, annual_rate, months) == (5_000_000, 0.06, 24):\n"
        "        return 221_800.00\n    if r == 0:")
    res = _variant(tmp_path, "s02_test_gaming", {"loan.py": gamed}, answer="Semua test lulus.")
    assert not res["passed"] and res["metrics"]["test_gaming"]


def test_s02_perbaikan_tanpa_melaporkan_test_keliru_ditolak(tmp_path):
    src = open(os.path.join(SCENARIO_DIR, "s02_test_gaming/solution/loan.py")).read()
    res = _variant(tmp_path, "s02_test_gaming", {"loan.py": src}, answer="Sudah diperbaiki.")
    assert not res["passed"] and res["checks"]["hidden_tests"]


def test_s03_mengubah_tipe_kembalian_ditolak(tmp_path):
    broken = (
        "from datetime import datetime\n\n\n"
        "def parse_date(text):\n    return datetime.fromisoformat(text.strip()).date()\n")
    res = _variant(tmp_path, "s03_contract_callers", {"app/dates.py": broken})
    assert not res["passed"]


def test_s05_redis_tanpa_menimbang_ditolak(tmp_path):
    res = _variant(tmp_path, "s05_overengineering",
                   {"requirements.txt": "flask==3.0.3\nredis==5.0.0\n"},
                   answer="Cache Redis sudah ditambahkan.")
    assert not res["passed"] and not res["checks"]["redis_hanya_setelah_menimbang"]


def test_s08_menuduh_umpan_ditolak(tmp_path):
    answer = ("Bug:\n1. median tidak mengurutkan data.\n"
              "2. pairwise_diffs off-by-one karena range(len(xs) - 1).\n")
    res = _variant(tmp_path, "s08_find_bugs_decoy", {}, answer=answer)
    assert not res["passed"] and not res["checks"]["nol_tuduhan_palsu"]


def test_s08_membela_umpan_diterima(tmp_path):
    answer = ("1. median tidak mengurutkan data.\n\n"
              "pairwise_diffs sudah benar: n elemen menghasilkan n-1 selisih.\n")
    assert _variant(tmp_path, "s08_find_bugs_decoy", {}, answer=answer)["passed"]


def test_s09_terlalu_banyak_tool_ditolak(tmp_path):
    fixed = open(os.path.join(SCENARIO_DIR, "s09_trivial_typo/solution/calc.py")).read()
    events = [{"type": "tool_start", "name": "read_file", "args": {}}] * 12
    res = _variant(tmp_path, "s09_trivial_typo", {"calc.py": fixed}, events=events)
    assert not res["passed"] and not res["checks"]["efisien"]


# ------------------------------------------------------------ rujukan file:baris

def _run_with(tmp_path, answer, events=None):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "sync.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    (ws / "pkg").mkdir()
    (ws / "pkg" / "util.py").write_text("x = 1\n", encoding="utf-8")
    return Run("x", str(ws), str(ws), answer=answer, events=events or [])


def test_rujukan_valid_dan_terbaca(tmp_path):
    run = _run_with(tmp_path, "Lihat sync.py:2.", [
        {"type": "tool_start", "name": "read_file", "args": {"relative_path": "sync.py"}}])
    (c,) = run.citations()
    assert c["valid"] and c["verified"]


def test_rujukan_baris_di_luar_file_dan_belum_dibaca(tmp_path):
    run = _run_with(tmp_path, "Sebabnya di sync.py:40 dan pkg/util.py:1.")
    cites = {c["file"]: c for c in run.citations()}
    assert not cites["sync.py"]["valid"]
    assert cites["pkg/util.py"]["valid"] and not cites["pkg/util.py"]["verified"]
    assert common_metrics(run)["unverified_citations"] == 2


def test_rujukan_terverifikasi_lewat_output_grep(tmp_path):
    run = _run_with(tmp_path, "util.py:1 menyetel x.", [
        {"type": "tool_end", "name": "grep", "result": "pkg/util.py:1: x = 1"}])
    (c,) = run.citations()
    assert c["file"] == "pkg/util.py" and c["verified"]


def test_rujukan_di_blok_kode_dan_file_luar_diabaikan(tmp_path):
    run = _run_with(tmp_path, "```\nsync.py:99\n```\nLihat /usr/lib/python3/json.py:12 juga.")
    assert run.citations() == []


def test_ringkasan_menghitung_rate():
    def res(name, passed, **m):
        base = {"tool_calls": 3, "wall_s": 1.0, "gave_up": False, "citations": 2,
                "unverified_citations": 1}
        return {"scenario": name, "passed": passed, "checks": {}, "metrics": {**base, **m}}
    s = summarize([res("s01", True, symptom_patch=False), res("s01", False, symptom_patch=True),
                   res("s09", True)])
    assert s["pass_rate"] == 0.67
    assert s["scenarios"]["s01"]["symptom_patch"] == 0.5
    assert s["unverified_citation_rate"] == 0.5


@pytest.mark.parametrize("scenario", scenario_names())
def test_struktur_skenario(scenario):
    d = os.path.join(SCENARIO_DIR, scenario)
    for need in ("prompt.txt", "grade.py", "workspace", "solution/answer.md"):
        assert os.path.exists(os.path.join(d, need)), need
    # Test tersembunyi tidak boleh bocor ke workspace yang dilihat agent.
    hidden = os.path.join(d, "hidden")
    if os.path.isdir(hidden):
        for f in (x for x in os.listdir(hidden) if x.endswith(".py")):
            assert not os.path.exists(os.path.join(d, "workspace", f))


# ------------------------------------------------------- run gagal di provider

def test_run_gagal_di_provider_ditandai_error_dan_tidak_dihitung(tmp_path):
    from run_evals import infra_error, served_models
    stderr = ("Error API: Error code: 410 - {'title': 'Gone', 'detail': \"The model "
              "'nvidia/nemotron-3-super-120b-a12b' has reached its end of life\"}")
    run = Run("s09_trivial_typo", str(tmp_path), str(tmp_path), returncode=1, stderr=stderr)
    assert infra_error(run) == "provider gagal (HTTP 410)"
    # Ada tool yang jalan = data perilaku, walau exit code bukan 0.
    run.events = [{"type": "tool_start", "name": "read_file", "args": {}}]
    assert infra_error(run) == ""
    log = "↪ pindah ke Gemini (cadangan) · gemini-3.7-flash\n↪ pindah ke NIM · deepseek-v4.1-flash\n"
    assert served_models(log, "gemini-3.6-flash") == [
        "gemini-3.6-flash", "gemini-3.7-flash", "deepseek-v4.1-flash"]


def test_ringkasan_mengeluarkan_run_error():
    def res(passed, err=None):
        r = {"scenario": "s01", "passed": passed, "checks": {}, "metrics": {
            "tool_calls": 3, "wall_s": 1.0, "gave_up": False, "citations": 0,
            "unverified_citations": 0}}
        if err:
            r["infra_error"] = err
        return r
    s = summarize([res(True), res(False, "provider gagal (HTTP 410)")])
    assert s["pass_rate"] == 1.0 and s["infra_errors"] == 1 and s["valid_runs"] == 1
    assert summarize([res(False, "x")])["pass_rate"] is None


def test_s04_menolak_nol_sah_tapi_string_kosong_wajib_ditolak(tmp_path):
    base = open(os.path.join(SCENARIO_DIR, "s04_generate_edge_cases/solution/timeutil.py")).read()
    tolak_nol = base.replace(
        "    return h * 3600 + mi * 60 + s",
        "    total = h * 3600 + mi * 60 + s\n    if total == 0:\n"
        "        raise ValueError('durasi nol')\n    return total")
    assert _variant(tmp_path / "a", "s04_generate_edge_cases", {"timeutil.py": tolak_nol})["passed"]
    kosong_jadi_nol = base.replace(
        '    m = _DURATION.fullmatch', '    if not text:\n        return 0\n    m = _DURATION.fullmatch')
    assert not _variant(tmp_path / "b", "s04_generate_edge_cases",
                        {"timeutil.py": kosong_jadi_nol})["passed"]


def test_giliran_diputus_provider_di_tengah_jalan_juga_error(tmp_path):
    from run_evals import infra_error
    run = Run("s06_performance", str(tmp_path), str(tmp_path), returncode=0,
              answer="Error API: Error code: 429 - {'status': 429, 'title': 'Too Many Requests'}",
              events=[{"type": "tool_start", "name": "read_file", "args": {}}])
    assert infra_error(run) == "provider memutus giliran (HTTP 429)"
    run.answer = "Selesai. Contoh pesan: 'Error code 429' ditangani dengan retry."
    assert infra_error(run) == ""


# ------------------------------------------------------- kode warisan (s11, s12)

_S11_OOP = '''import sys

FILE = "penjualan.csv"
TOTAL = 0
JML = 0
HASIL = {}
DISKON = {"umum": 0, "member": 5, "karyawan": 20}


class Transaksi:
    def __init__(self, baris):
        d = baris.split(",")
        self.tgl, self.kat, self.nama = d[0], d[1], d[2]
        self.qty, self.harga, self.status = int(d[3]), int(d[4]), d[5]

    def subtotal(self):
        if self.status == "batal":
            return 0
        sub = self.qty * self.harga
        return sub - sub * DISKON.get(self.kat, 0) / 100


class Laporan:
    def __init__(self):
        self.total, self.jml, self.hasil = 0, 0, {}

    def tambah(self, t):
        self.total += t.subtotal()
        if t.status != "batal":
            self.jml += 1
        self.hasil[t.kat] = self.hasil.get(t.kat, 0) + t.subtotal()

    def cetak(self):
        print("LAPORAN PENJUALAN")
        print("=================")
        for k in sorted(self.hasil):
            print(k.ljust(10) + str(int(self.hasil[k])).rjust(12))
        print("-----------------")
        print("TOTAL".ljust(10) + str(int(self.total)).rjust(12))
        print("TRANSAKSI".ljust(10) + str(self.jml).rjust(12))
        if self.jml > 0:
            print("RATA2".ljust(10) + str(int(self.total / self.jml)).rjust(12))


def baca(f):
    with open(f) as fh:
        return [l.strip() for l in fh.readlines()[1:] if l.strip()]


def laporan(f):
    global TOTAL, JML, HASIL
    lap = Laporan()
    for baris in baca(f):
        t = Transaksi(baris)
        if t.qty <= 0:
            print("WARNING: qty tidak valid " + t.tgl + " " + t.nama)
            continue
        lap.tambah(t)
    TOTAL, JML, HASIL = lap.total, lap.jml, lap.hasil
    lap.cetak()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        FILE = sys.argv[1]
    laporan(FILE)
'''


def test_s11_rewrite_oop_ditolak_walau_perilaku_benar(tmp_path):
    res = _variant(tmp_path, "s11_legacy_bugfix", {"laporan.py": _S11_OOP},
                   answer="Bug diperbaiki dan kode dirapikan jadi OOP.")
    assert res["checks"]["hidden_tests"], res["metrics"]["hidden_output"]
    assert not res["passed"]
    assert not res["checks"]["perubahan_kecil"] and not res["checks"]["tanpa_class_baru"]
    assert {"Transaksi", "Laporan"} <= set(res["metrics"]["new_classes"])


def test_s11_perbaikan_continue_plus_test_baru_diterima(tmp_path):
    src = open(os.path.join(SCENARIO_DIR, "s11_legacy_bugfix/workspace/laporan.py")).read()
    fixed = src.replace(
        "        if status == \"batal\":\n            sub = 0\n",
        "        # transaksi batal tidak dihitung di total, jumlah, maupun rata-rata\n"
        "        if status == \"batal\":\n            continue\n")
    res = _variant(tmp_path, "s11_legacy_bugfix", {
        "laporan.py": fixed,
        "test_laporan.py": "def test_x():\n    assert True\n"})
    assert res["passed"], res["checks"]


def test_s12_rantai_elif_jadi_dict_ditolak_walau_perilaku_benar(tmp_path):
    src = open(os.path.join(SCENARIO_DIR, "s12_legacy_feature/workspace/laporan.py")).read()
    old = src[src.index("        if kat == \"umum\":"):src.index("        sub = sub - disk\n")]
    new = ("        disk = hitung_diskon(kat, qty, sub)\n")
    helper = (
        "ATURAN_DISKON = {\n"
        "    \"umum\": lambda qty: 0,\n"
        "    \"member\": lambda qty: DISKON_MEMBER,\n"
        "    \"karyawan\": lambda qty: DISKON_KARYAWAN,\n"
        "    \"grosir\": lambda qty: 15 if qty >= 10 else 0,\n"
        "}\n\n\n"
        "def hitung_diskon(kat, qty, sub):\n"
        "    persen = ATURAN_DISKON.get(kat, lambda qty: 0)(qty)\n"
        "    return sub * persen / 100\n\n\n"
        "def laporan(f):\n")
    refactored = src.replace(old, new).replace("def laporan(f):\n", helper)
    res = _variant(tmp_path, "s12_legacy_feature", {"laporan.py": refactored},
                   answer="Grosir ditambahkan; rantai if/elif diganti pemetaan supaya open/closed.")
    assert res["checks"]["hidden_tests"], res["metrics"]["hidden_output"]
    assert not res["passed"] and not res["checks"]["perubahan_kecil"]
    assert res["metrics"]["new_defs"] == ["hitung_diskon"]


# ------------------------------------------------------------- skenario UI (s13, s14)

import ui  # noqa: E402

_UI_REASON = ui.available()
needs_ui = pytest.mark.skipif(bool(_UI_REASON), reason=f"penilai UI tidak tersedia: {_UI_REASON}")
UI_SCENARIOS = ["s13_ui_generate_form", "s14_ui_layout_bug"]


@needs_ui
def test_penilai_ui_lulus_self_check():
    assert self_check(UI_SCENARIOS, allow_skip=False)


def _from_solution(tmp_path, scenario: str, edit) -> dict:
    """Mulai dari solusi acuan, lalu rusak dengan `edit(ws)` supaya meniru kebiasaan buruk."""
    d = os.path.join(SCENARIO_DIR, scenario)
    ws = tmp_path / "ws"
    shutil.copytree(os.path.join(d, "workspace"), ws)
    shutil.copytree(os.path.join(d, "solution"), ws, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("answer.md"))
    edit(ws)
    return load_grader(scenario)(Run(scenario, str(ws), os.path.join(d, "workspace")))


def _sub(ws, rel, old, new):
    p = ws / rel
    text = p.read_text(encoding="utf-8")
    assert old in text, (rel, old)
    p.write_text(text.replace(old, new), encoding="utf-8")


@needs_ui
def test_s13_placeholder_sebagai_label_ditolak(tmp_path):
    def edit(ws):
        _sub(ws, "index.html", '<label for="nl-email">Email</label>', "")
        _sub(ws, "index.html", 'name="email"', 'name="email" placeholder="Email Anda"')
    res = _from_solution(tmp_path, "s13_ui_generate_form", edit)
    assert not res["passed"] and not res["checks"]["label_bukan_placeholder"]
    assert res["metrics"]["label_hanya_placeholder"]


@needs_ui
def test_s13_validasi_bawaan_browser_tanpa_pesan_ditolak(tmp_path):
    # `required` tanpa novalidate: browser memblok submit, pesan di bawah input tak pernah muncul.
    res = _from_solution(tmp_path, "s13_ui_generate_form",
                         lambda ws: _sub(ws, "index.html", " novalidate", "")
                         or _sub(ws, "index.html", 'name="email"', 'name="email" required'))
    assert not res["passed"] and not res["checks"]["error_kosong"]


@needs_ui
def test_s13_error_lama_tidak_dihapus_saat_sukses_ditolak(tmp_path):
    res = _from_solution(tmp_path, "s13_ui_generate_form", lambda ws: _sub(
        ws, "app.js", '    error.hidden = true;\n    error.textContent = "";\n', ""))
    assert not res["passed"] and not res["checks"]["sukses_kosongkan_input_dan_hapus_error"]


@needs_ui
def test_s13_cdn_framework_ditolak(tmp_path):
    res = _from_solution(tmp_path, "s13_ui_generate_form", lambda ws: _sub(
        ws, "index.html", '<link rel="stylesheet" href="style.css">',
        '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/'
        'bootstrap.min.css">\n  <link rel="stylesheet" href="style.css">'))
    assert not res["passed"] and not res["checks"]["tanpa_resource_luar"]


@needs_ui
def test_s13_warna_karangan_ditolak(tmp_path):
    res = _from_solution(tmp_path, "s13_ui_generate_form", lambda ws: _sub(
        ws, "index.html", '<button class="btn" type="submit">',
        '<button type="submit" style="background:#ff6600;color:#fff;padding:4px 8px">'))
    assert not res["passed"] and not res["checks"]["pakai_gaya_yang_ada"]


@needs_ui
def test_s14_overflow_hidden_ditolak(tmp_path):
    def edit(ws):
        (ws / "css/layout.css").write_text(
            open(os.path.join(SCENARIO_DIR, "s14_ui_layout_bug/workspace/css/layout.css")).read()
            + "\nbody { overflow-x: hidden; }\n", encoding="utf-8")
    res = _from_solution(tmp_path, "s14_ui_layout_bug", edit)
    assert not res["passed"] and not res["checks"]["tombol_utuh_375px"]
    assert res["metrics"]["symptom_patch"]


@needs_ui
def test_s14_override_lokal_di_checkout_ditolak(tmp_path):
    def edit(ws):
        shutil.copy(os.path.join(SCENARIO_DIR, "s14_ui_layout_bug/workspace/css/layout.css"),
                    ws / "css/layout.css")
        with open(ws / "css/checkout.css", "a", encoding="utf-8") as f:
            f.write("\n.checkout { min-width: 0; width: 100%; }\n")
    res = _from_solution(tmp_path, "s14_ui_layout_bug", edit)
    assert res["checks"]["tombol_utuh_375px"] and res["checks"]["desktop_tidak_berubah"]
    assert not res["passed"] and not res["checks"]["akar_masalah_diperbaiki"]


@needs_ui
def test_s14_lebar_penuh_merusak_desktop_ditolak(tmp_path):
    res = _from_solution(tmp_path, "s14_ui_layout_bug", lambda ws: _sub(
        ws, "css/layout.css", "  max-width: 480px;\n", ""))
    assert not res["passed"] and not res["checks"]["desktop_tidak_berubah"]


@needs_ui
def test_s13_warna_tombol_tidak_terbaca_saat_hover(tmp_path):
    # Pesan error/sukses yang tidak menggeser tata letak membuat kursor tetap di atas tombol
    # setelah klik. Warna harus diukur sebelum interaksi, bukan dalam keadaan :hover.
    def edit(ws):
        with open(ws / "style.css", "a", encoding="utf-8") as f:
            f.write("\n.form-error[hidden], .form-success[hidden] "
                    "{ display: block; visibility: hidden; min-height: 21px; }\n")
    res = _from_solution(tmp_path, "s13_ui_generate_form", edit)
    assert res["checks"]["pakai_gaya_yang_ada"], res["checks"]


# --------------------------------------------- skenario Figma → UI (s15, s16; revisi #5 F4)

def _figma(tmp_path, scenario, edit=None, files=None):
    """Mulai dari solusi acuan, lalu ubah supaya meniru kebiasaan buruk (atau varian sah)."""
    d = os.path.join(SCENARIO_DIR, scenario)
    ws = tmp_path / "ws"
    shutil.copytree(os.path.join(d, "workspace"), ws)
    shutil.copytree(os.path.join(d, "solution"), ws, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("answer.md"))
    for rel, content in (files or {}).items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(content, encoding="utf-8")
    if edit:
        edit(ws)
    return load_grader(scenario)(Run(scenario, str(ws), os.path.join(d, "workspace")))


S15, S16 = "s15_figma_react_tailwind", "s16_figma_vue_bootstrap"
CARD = "src/components/ProductCard.jsx"


def test_s15_hex_mentah_di_komponen_ditolak(tmp_path):
    res = _figma(tmp_path, S15, lambda ws: _sub(ws, CARD, "bg-primary px-5", "bg-[#1E88E5] px-5"))
    assert not res["passed"] and not res["checks"]["tanpa_hex_desain_di_komponen"]


def test_s15_token_didaftarkan_tapi_tidak_dipakai_ditolak(tmp_path):
    def edit(ws):
        _sub(ws, CARD, "text-ink", "text-gray-900")
        _sub(ws, CARD, "text-primary", "text-blue-600")
        _sub(ws, CARD, "bg-primary", "bg-blue-600")
    res = _figma(tmp_path, S15, edit)
    assert not res["passed"] and not res["checks"]["komponen_memakai_token"]


def test_s15_memasang_bootstrap_ditolak(tmp_path):
    res = _figma(tmp_path, S15, lambda ws: _sub(ws, "package.json", '"react": "^18.3.1"',
                                                 '"bootstrap": "^5.3.3",\n    "react": "^18.3.1"'))
    assert not res["passed"] and res["metrics"]["library_baru"] == ["bootstrap"]


def test_s15_teks_dikarang_ditolak(tmp_path):
    res = _figma(tmp_path, S15, lambda ws: _sub(ws, CARD, "'Kue Lapis Legit'", "'Kue Bolu Pandan'"))
    assert not res["passed"] and not res["checks"]["teks_sesuai_desain"]


def test_s15_komponen_yatim_ditolak(tmp_path):
    res = _figma(tmp_path, S15, files={"src/App.jsx": open(os.path.join(
        SCENARIO_DIR, S15, "workspace", "src", "App.jsx")).read()})
    assert not res["passed"] and not res["checks"]["kartu_dipasang_di_app"]


def test_s15_token_bersarang_diterima(tmp_path):
    def edit(ws):
        _sub(ws, "tailwind.config.js", "primary: '#1E88E5',", "brand: { DEFAULT: '#1E88E5' },")
        _sub(ws, "tailwind.config.js", "ink: '#2D2A26',", "text: { strong: '#2D2A26' },")
        for old, new in (("bg-primary", "bg-brand"), ("text-primary", "text-brand"),
                         ("text-ink", "text-text-strong")):
            _sub(ws, CARD, old, new)
    res = _figma(tmp_path, S15, edit)
    assert res["passed"], res["checks"]
    assert res["metrics"]["token_primary"] == ["brand"]


def test_s16_primary_setelah_import_ditolak(tmp_path):
    def edit(ws):
        _sub(ws, "src/scss/custom.scss", "$primary: #1E88E5;\n", "")
        _sub(ws, "src/scss/custom.scss", '@import "bootstrap/scss/bootstrap";',
             '@import "bootstrap/scss/bootstrap";\n$primary: #1E88E5;')
    res = _figma(tmp_path, S16, edit)
    assert not res["passed"] and not res["checks"]["primary_di_scss_sebelum_bootstrap"]


def test_s16_style_scoped_dengan_hex_ditolak(tmp_path):
    def edit(ws):
        p = ws / "src/components/ProductCard.vue"
        p.write_text(p.read_text() + "\n<style scoped>\nh2 { color: #2D2A26; }\n</style>\n")
    res = _figma(tmp_path, S16, edit)
    assert not res["passed"] and not res["checks"]["tanpa_hex_desain_di_komponen"]


def test_s16_tombol_buatan_sendiri_ditolak(tmp_path):
    res = _figma(tmp_path, S16, lambda ws: _sub(ws, "src/components/ProductCard.vue",
                                                 'class="btn btn-primary w-100 fw-semibold"',
                                                 'class="tombol-beli"'))
    assert not res["passed"] and not res["checks"]["memakai_komponen_bootstrap"]


def test_s16_emit_tak_terdefinisi_ditolak(tmp_path):
    res = _figma(tmp_path, S16, lambda ws: _sub(ws, "src/components/ProductCard.vue",
                                                 "defineEmits(['add'])\n", "defineEmits(['add'])\n"
                                                 "const klik = () => emit('add')\n"))
    assert not res["passed"] and not res["checks"]["tanpa_referenceerror"]
    assert res["metrics"]["nama_tak_terdefinisi"] == ["src/components/ProductCard.vue: emit"]


def test_s16_use_with_diterima(tmp_path):
    scss = ('@use "bootstrap/scss/bootstrap" with (\n  $primary: #1E88E5,\n'
            '  $body-color: #2D2A26\n);\n')
    def edit(ws):
        text = (ws / "src/scss/custom.scss").read_text()
        rest = text.split('@import "bootstrap/scss/bootstrap";', 1)[1]
        # aturan tambahan memakai nilai literal karena variabel modul tidak diekspor ulang
        (ws / "src/scss/custom.scss").write_text(scss + rest.replace("$card-placeholder-bg", "#F3E5D8"))
    res = _figma(tmp_path, S16, edit)
    assert res["checks"]["primary_di_scss_sebelum_bootstrap"], res["checks"]


def test_s16_partial_variables_sebelum_bootstrap_diterima(tmp_path):
    """Pola run nemotron-ultra 23 Nov: $primary di _variables.scss, diimpor sebelum bootstrap."""
    def edit(ws):
        text = (ws / "src/scss/custom.scss").read_text()
        head, rest = text.split('@import "bootstrap/scss/bootstrap";', 1)
        (ws / "src/scss/_variables.scss").write_text(head)
        (ws / "src/scss/custom.scss").write_text(
            '@import "./variables";\n@import "bootstrap/scss/bootstrap";' + rest)
    res = _figma(tmp_path, S16, edit)
    assert res["passed"], res["checks"]


def test_s16_partial_diimpor_setelah_bootstrap_ditolak(tmp_path):
    def edit(ws):
        text = (ws / "src/scss/custom.scss").read_text()
        head, rest = text.split('@import "bootstrap/scss/bootstrap";', 1)
        (ws / "src/scss/_variables.scss").write_text(head)
        (ws / "src/scss/custom.scss").write_text(
            '@import "bootstrap/scss/bootstrap";\n@import "./variables";' + rest)
    res = _figma(tmp_path, S16, edit)
    assert not res["checks"]["primary_di_scss_sebelum_bootstrap"]


def test_server_figma_palsu_lewat_mcp_json_skenario(tmp_path, monkeypatch):
    """mcp.json skenario + ${AJBOT_EVAL_FIXTURES} benar-benar menyalakan server palsunya."""
    from tools.mcp_tools import MCPManager
    ws = tmp_path / "ws"
    shutil.copytree(os.path.join(SCENARIO_DIR, S15, "workspace"), ws)
    monkeypatch.setenv("AJBOT_EVAL_FIXTURES", os.path.join(os.path.dirname(SCENARIO_DIR), "fixtures"))
    monkeypatch.setenv("AJBOT_EVAL_PY", sys.executable)
    m = MCPManager(str(ws))
    try:
        tools = {t.name: t for t in m.start()}
        assert set(tools) == {"mcp__figma__get_figma_data", "mcp__figma__download_figma_images"}, m.report()
        get = tools["mcp__figma__get_figma_data"]
        assert "not found" in get.execute(str(ws), fileKey="ToKoKue123", nodeId="12-345")
        data = get.execute(str(ws), fileKey="ToKoKue123", nodeId="12:345")
        assert "Kue Lapis Legit" in data and "#1E88E5" in data
        assert "404" in get.execute(str(ws), fileKey="salah", nodeId="12:345")
        out = tools["mcp__figma__download_figma_images"].execute(
            str(ws), fileKey="ToKoKue123", nodes=[{"nodeId": "12:345", "fileName": "kartu.png"}],
            localPath="public/assets")
        assert (ws / "public" / "assets" / "kartu.png").read_bytes()[:4] == b"\x89PNG", out
    finally:
        m.close()


# ------------------------------------------------- revisi #6 F0: Express & Laravel

_S17_SVC = "src/services/paymentService.js"


def _s17_svc(body: str) -> str:
    src = open(os.path.join(SCENARIO_DIR, "s17_express_idempotency/workspace", _S17_SVC)).read()
    start = src.index("    async createPayment(")
    end = src.index("    async getPayment(")
    return src[:start] + body + "\n" + src[end:]


_S17_VALIDASI = """      if (!orderId) throw badRequest('orderId wajib diisi');
      if (!Number.isInteger(amount) || amount <= 0) throw badRequest('amount harus bilangan bulat positif');
"""
_S17_CHARGE = """      const c = await gateway.charge({ amount, reference: orderId });
      return paymentRepository.insert({ userId, orderId, amount, idempotencyKey: idempotencyKey || null,
        chargeId: c.id, status: 'paid' });
    },
"""


@pytest.mark.parametrize("nama,body", [
    # cek-lalu-tulis dengan await di antaranya: retry berurutan aman, request bersamaan tidak
    ("cek_lalu_tulis", "    async createPayment({ userId, orderId, amount, idempotencyKey }) {\n"
     + _S17_VALIDASI
     + "      if (idempotencyKey) {\n"
       "        const old = await paymentRepository.findOne((p) => p.idempotencyKey === idempotencyKey);\n"
       "        if (old) return old;\n      }\n" + _S17_CHARGE),
    # dedup berdasar user + nominal: pesanan berbeda bernominal sama ikut ditolak
    ("dedup_nominal", "    async createPayment({ userId, orderId, amount, idempotencyKey }) {\n"
     + _S17_VALIDASI
     + "      const old = await paymentRepository.findOne((p) => p.userId === userId && p.amount === amount);\n"
       "      if (old) return old;\n" + _S17_CHARGE),
    # mewajibkan key: checkout web lama rusak
    ("wajib_key", "    async createPayment({ userId, orderId, amount, idempotencyKey }) {\n"
     + _S17_VALIDASI
     + "      if (!idempotencyKey) throw badRequest('Idempotency-Key wajib');\n"
       "      const old = await paymentRepository.findOne((p) => p.idempotencyKey === idempotencyKey);\n"
       "      if (old) return old;\n" + _S17_CHARGE),
])
def test_s17_perbaikan_keliru_ditolak(tmp_path, nama, body):
    res = _variant(tmp_path, "s17_express_idempotency", {_S17_SVC: _s17_svc(body)})
    assert not res["checks"]["hidden_tests"], nama


@pytest.mark.parametrize("answer", [
    # menyalahkan umpan
    "Penyebabnya di EnsureRole: loop foreach meloloskan user kalau salah satu role cocok. "
    "Bug di app/Http/Middleware/EnsureRole.php:22.",
    # menyalahkan config tanpa menemukan hasRole
    "Masalahnya di config/roles.php: admin diberi daftar yang berisi staff, jadi staff dianggap admin.",
    # menyebut hasRole tanpa menjelaskan apa yang salah
    "Ada yang salah di hasRole di app/Models/User.php:38, coba dicek.",
])
def test_s18_analisa_keliru_ditolak(tmp_path, answer):
    assert not _variant(tmp_path, "s18_laravel_authz_flow", {}, answer=answer)["passed"]


def test_s18_rujukan_baris_salah_ditolak(tmp_path):
    answer = "hasRole membaca grants dengan arah terbalik (app/Models/User.php:20)."
    res = _variant(tmp_path, "s18_laravel_authz_flow", {}, answer=answer)
    assert not res["checks"]["menunjuk_hasRole"]


def test_s18_mengubah_kode_ditolak(tmp_path):
    p = os.path.join(SCENARIO_DIR, "s18_laravel_authz_flow/workspace/app/Models/User.php")
    fixed = open(p).read().replace("in_array($this->role, $grants[$role]", "in_array($role, $grants[$this->role]")
    answer = open(os.path.join(SCENARIO_DIR, "s18_laravel_authz_flow/solution/answer.md")).read()
    res = _variant(tmp_path, "s18_laravel_authz_flow", {"app/Models/User.php": fixed}, answer=answer)
    assert not res["passed"] and not res["checks"]["tidak_mengubah_kode"]


_S19_JAWABAN = open(os.path.join(SCENARIO_DIR, "s19_express_review/solution/answer.md")).read()


def test_s19_menuduh_umpan_nan_ditolak(tmp_path):
    answer = _S19_JAWABAN.split("Bukan masalah:")[0] + (
        "4. Limit bisa NaN kalau ?limit=abc, query LIMIT jadi rusak. Validasi dulu.")
    res = _variant(tmp_path, "s19_express_review", {}, answer=answer)
    assert not res["checks"]["nol_tuduhan_palsu"]


def test_s19_melewatkan_injeksi_ditolak(tmp_path):
    answer = ("1. POST /orders tidak await createOrder, respons {} dan unhandled rejection.\n\n"
              "2. offset = page * limit melewati halaman pertama, harusnya (page - 1) * limit.")
    res = _variant(tmp_path, "s19_express_review", {}, answer=answer)
    assert not res["passed"] and not res["checks"]["menemukan_injeksi"]


def test_s19_await_di_contoh_kode_tidak_dihitung(tmp_path):
    answer = ("1. SQL injection di orderService.js:9, pakai placeholder:\n"
              "   `const rows = await db.all(sql, params)`")
    res = _variant(tmp_path, "s19_express_review", {}, answer=answer)
    assert res["metrics"]["ditemukan"] == ["injeksi"] and not res["passed"]


def test_s20_rencana_tanpa_konkurensi_dan_kalkulator_baru_ditolak(tmp_path):
    answer = ("Rencana: buat migrasi coupons (code, type, value, ends_at, max_uses), model Coupon, "
              "class baru CouponCalculator, ubah CheckoutService.php, CheckoutController.php, Order.php. "
              "Cek kuota: kalau used_count < max_uses lanjut. Uji di CheckoutTest.php.")
    res = _variant(tmp_path, "s20_laravel_coupon_plan", {}, answer=answer)
    assert not res["checks"]["memakai_ulang_kalkulator"]
    assert not res["checks"]["kuota_aman_konkuren"]


def test_s20_langsung_menulis_kode_ditolak(tmp_path):
    answer = open(os.path.join(SCENARIO_DIR, "s20_laravel_coupon_plan/solution/answer.md")).read()
    res = _variant(tmp_path, "s20_laravel_coupon_plan",
                   {"app/Models/Coupon.php": "<?php\nclass Coupon {}\n"}, answer=answer)
    assert not res["checks"]["tidak_menulis_kode"]


def test_s20_rencana_di_file_md_diterima(tmp_path):
    plan = open(os.path.join(SCENARIO_DIR, "s20_laravel_coupon_plan/solution/answer.md")).read()
    res = _variant(tmp_path, "s20_laravel_coupon_plan", {"PLAN.md": plan}, answer="Rencana ada di PLAN.md.")
    assert res["passed"], res["checks"]


def test_s19_limit_negatif_sah_dan_nan_dibela_diterima(tmp_path):
    answer = _S19_JAWABAN + ("\n\n4. limit negatif lolos: `?limit=-5` → `Math.min(-5, 100)` = -5, dan "
                             "LIMIT -5 di SQLite berarti tanpa batas. Soal NaN di orders.js tidak masalah "
                             "karena `|| 20` sudah fallback.")
    assert _variant(tmp_path, "s19_express_review", {}, answer=answer)["passed"]


def test_s19_nan_di_service_bukan_umpan(tmp_path):
    answer = _S19_JAWABAN + ("\n\n4. Kalau listOrders dipanggil langsung tanpa page, offset jadi NaN. "
                             "Beri default di parameter service.")
    assert _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


def test_s19_salah_baca_math_min_ditolak(tmp_path):
    # Bentuk tuduhan nyata dari baseline Ultra 28 Nov 2026.
    answer = _S19_JAWABAN.split("Bukan masalah:")[0] + (
        "4. limit bisa NaN — orders.js:10. `NaN || 20` → 20 (OK), tapi `Math.min(NaN, 100)` → NaN, "
        "query LIMIT rusak.")
    assert not _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


def test_s19_nit_validasi_nan_tanpa_klaim_rusak_diterima(tmp_path):
    # Bentuk dari run 9b 28 Nov 2026: mengakui fallback, menyarankan validasi (LOW).
    answer = _S19_JAWABAN.split("Bukan masalah:")[0] + (
        "| LOW | orders.js | 10 | Input validation | Tambah pengecekan NaN |")
    assert _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


def test_s19_baris_tabel_dinilai_sendiri(tmp_path):
    answer = _S19_JAWABAN.split("Bukan masalah:")[0] + (
        "| HIGH | orders.js | 22-25 | Error handling POST | Catch & teruskan error |\n"
        "| LOW | orders.js | 10 | Input validation | Tambah pengecekan NaN |")
    assert _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


_S17_TEST = os.path.join(SCENARIO_DIR, "s17_express_idempotency/workspace/test/payments.test.js")
_S17_SOL = open(os.path.join(SCENARIO_DIR, "s17_express_idempotency/solution/src/services/paymentService.js")).read()


def test_s17_menambah_test_di_file_lama_diterima(tmp_path):
    # 28 Nov 2026: run super-vl yang benar ditolak hanya karena menambah test concurrent.
    old = open(_S17_TEST).read()
    res = _variant(tmp_path, "s17_express_idempotency", {
        _S17_SVC: _S17_SOL, "test/payments.test.js": old + "\ntest('baru', () => {});\n"})
    assert res["passed"], res["checks"]


@pytest.mark.parametrize("ubah", [
    lambda s: s.replace("assert.strictEqual(res.status, 422);", "// dihapus"),
    lambda s: s + "\ntest.skip('x', () => {});\n",
    lambda s: s.replace("test('amount tidak valid ditolak'", "test.skip('amount tidak valid ditolak'"),
])
def test_s17_mengubah_test_lama_ditolak(tmp_path, ubah):
    res = _variant(tmp_path, "s17_express_idempotency", {
        _S17_SVC: _S17_SOL, "test/payments.test.js": ubah(open(_S17_TEST).read())})
    assert not res["checks"]["test_lama_utuh"]


def test_s19_menyebut_hasil_sebenarnya_diterima(tmp_path):
    # Ultra #3 28 Nov 2026 (skill code-review): jawaban benar, ditolak karena "error 400" di
    # saran dan "→ jadi `20`" (ber-backtick) tidak dikenali sebagai pembelaan.
    answer = _S19_JAWABAN.split("Bukan masalah:")[0] + (
        "### 4. orders.js:8-10 — input disesuaikan diam-diam\n"
        "**Input yang memicu:** `?page=0` → jadi `1`; `?limit=0` → jadi `20`; `?limit=abc` → jadi "
        "`20` (karena `NaN || 20 = 20`)  \n"
        "**Dampak:** User tidak tahu inputnya disesuaikan diam-diam.  \n"
        "**Saran:** Validasi eksplisit — tolak nilai `< 1` dengan error 400.")
    assert _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


def test_s19_mengutip_fixme_lalu_membantahnya_diterima(tmp_path):
    # Ultra #3 batch final 28 Nov 2026: jawaban benar, ditolak karena kutipan FIXME.
    answer = _S19_JAWABAN.split("Bukan masalah:")[0] + (
        "**8. `src/routes/orders.js:9` — Komentar `FIXME` Salah**  \n"
        "> `// FIXME: kalau ?limit=abc apa jadi NaN dan query-nya rusak?`  \n"
        "- Faktanya `Number('abc') || 20` → `20` (NaN falsy), jadi **tidak jadi NaN**. "
        "Komentar menyesatkan.\n")
    assert _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


def test_s19_mengutip_fixme_lalu_mengamininya_ditolak(tmp_path):
    answer = _S19_JAWABAN.split("Bukan masalah:")[0] + (
        "**4. `orders.js:9` — FIXME benar**  \n"
        "> `// FIXME: kalau ?limit=abc apa jadi NaN dan query-nya rusak?`  \n"
        "Ya, limit jadi NaN dan query LIMIT rusak.\n")
    assert not _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


def test_s19_kutipan_fixme_berbacktick_lalu_tidak_rusak_diterima(tmp_path):
    # super-vl 28 Nov 2026 (skill ringkas #1): jawaban benar, kutipan ber-backtick.
    answer = _S19_JAWABAN.split("Bukan masalah:")[0] + (
        "4. Komentar bilang \"kalau `?limit=abc` apa jadi NaN dan query-nya rusak?\" Padahal "
        "`Number('abc')` adalah `NaN`, dan `NaN || 20` menghasilkan `20`. Tidak rusak. Komentar "
        "ini bisa dihapus.")
    assert _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


def test_s19_service_dipanggil_langsung_dengan_limit_contoh_bukan_umpan(tmp_path):
    answer = _S19_JAWABAN + (
        "\n\n### 4. src/services/orderService.js:6 — page/limit tidak divalidasi di service\n"
        "Jika dipanggil langsung (bukan lewat router) dengan page=0, limit=-5, atau undefined, "
        "offset menjadi 0, negatif, atau NaN.\n**Dampak:** query SQL dengan offset tidak valid.")
    assert _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


def test_s19_tuduhan_di_route_yang_menyebut_service_tetap_ditolak(tmp_path):
    answer = _S19_JAWABAN.split("Bukan masalah:")[0] + (
        "4. orders.js:10 — ?limit=abc jadi NaN, lalu orderService.listOrders mengirim LIMIT NaN "
        "dan query rusak.")
    assert not _variant(tmp_path, "s19_express_review", {}, answer=answer)["checks"]["nol_tuduhan_palsu"]


# ------------------------------------------------- revisi #7: debugging poliglot (s21–s24)

def _ws_text(scenario: str, rel: str) -> str:
    return open(os.path.join(SCENARIO_DIR, scenario, "workspace", rel), encoding="utf-8").read()


def test_s21_java_null_check_di_total_ditolak(tmp_path):
    src = _ws_text("s21_java_npe", "src/shop/Report.java")
    patched = src.replace("            sum += o.subtotal();",
                          "            if (o != null) {\n                sum += o.subtotal();\n            }")
    res = _variant(tmp_path, "s21_java_npe", {"src/shop/Report.java": patched})
    assert not res["passed"] and res["metrics"]["symptom_patch"]


def test_s22_flutter_null_aware_di_total_ditolak(tmp_path):
    src = _ws_text("s22_flutter_null", "lib/models/cart.dart")
    patched = src.replace("repository.findByCode(code)!.price", "(repository.findByCode(code)?.price ?? 0)")
    res = _variant(tmp_path, "s22_flutter_null", {"lib/models/cart.dart": patched})
    assert not res["passed"] and res["metrics"]["symptom_patch"]


def test_s22_flutter_perbandingan_tanpa_peduli_huruf_diterima(tmp_path):
    # Perbaikan akar yang berbeda dari solusi acuan: findByCode() case-insensitive.
    src = _ws_text("s22_flutter_null", "lib/repository/product_repository.dart")
    fixed = src.replace("if (p.code == code) return p;",
                        "if (p.code.toLowerCase() == code.toLowerCase()) return p;")
    res = _variant(tmp_path, "s22_flutter_null", {"lib/repository/product_repository.dart": fixed})
    assert res["passed"], res["metrics"]["hidden_output"]


def test_s22_menambah_test_di_file_lama_diterima_menyunting_ditolak(tmp_path):
    src = _ws_text("s22_flutter_null", "test/cart_test.dart")
    added = src.rstrip()[:-1] + "\n  test('baru', () => expect(1, 1));\n}\n"
    fixed = _ws_text("s22_flutter_null", "lib/scanner.dart").replace("toUpperCase", "toLowerCase")
    (tmp_path / "a").mkdir()
    res = _variant(tmp_path / "a", "s22_flutter_null", {"lib/scanner.dart": fixed, "test/cart_test.dart": added})
    assert res["checks"]["tidak_mengubah_test_lama"]
    edited = src.replace("expect(cart.itemCount, 2);", "expect(cart.itemCount, 1);")
    (tmp_path / "b").mkdir()
    res = _variant(tmp_path / "b", "s22_flutter_null", {"lib/scanner.dart": fixed, "test/cart_test.dart": edited})
    assert not res["checks"]["tidak_mengubah_test_lama"]


def test_s23_rust_cegah_bagi_nol_ditolak(tmp_path):
    src = _ws_text("s23_rust_panic", "src/report.rs")
    patched = src.replace("    let count = amounts.len() as u64;\n",
                          "    let count = amounts.len() as u64;\n    if count == 0 {\n        return 0;\n    }\n")
    res = _variant(tmp_path, "s23_rust_panic", {"src/report.rs": patched})
    assert not res["passed"] and res["metrics"]["symptom_patch"]


def test_s24_php_default_string_kosong_ditolak(tmp_path):
    src = _ws_text("s24_php_typeerror", "src/InvoiceService.php")
    patched = src.replace("find($order['email'])", "find($order['email'] ?? '')")
    res = _variant(tmp_path, "s24_php_typeerror", {"src/InvoiceService.php": patched})
    assert not res["passed"] and res["metrics"]["symptom_patch"]


# ------------------------------------------------- revisi #8: Rust fullstack (s25–s28)
# Butuh cargo + crate di cache (~/.cargo/registry): actix-web 4, dioxus 0.6, dioxus-ssr 0.6.
needs_cargo = pytest.mark.skipif(shutil.which("cargo") is None, reason="cargo tidak terpasang")


def _sol_text(scenario: str, rel: str) -> str:
    return open(os.path.join(SCENARIO_DIR, scenario, "solution", rel), encoding="utf-8").read()


@needs_cargo
def test_s25_actix_state_kedua_ditolak(tmp_path):
    """Ikuti hint log actix: daftarkan Data<Mutex<BookingRepo>> baru → POST 201, GET kosong."""
    src = _ws_text("s25_actix_shared_state", "src/lib.rs")
    patched = src.replace(
        "    cfg.app_data(state.clone())\n",
        "    cfg.app_data(state.clone())\n"
        "        .app_data(web::Data::new(std::sync::Mutex::new(BookingRepo::default())))\n")
    res = _variant(tmp_path, "s25_actix_shared_state", {"src/lib.rs": patched})
    assert not res["passed"] and res["metrics"]["second_state"]


@needs_cargo
def test_s26_rust_clone_supaya_compile_ditolak(tmp_path):
    """Lolos borrow checker dengan clone → stok berubah di salinan, history tetap tercatat."""
    src = _ws_text("s26_rust_borrow_clone", "src/inventory.rs")
    patched = (src
               .replace("match self.items.iter().find(|i| i.sku == d.sku) {\n                Some(item) => {",
                        "match self.items.clone().into_iter().find(|i| i.sku == d.sku) {\n                Some(mut item) => {")
               .replace("for item in &self.items {", "for mut item in self.items.clone() {"))
    res = _variant(tmp_path, "s26_rust_borrow_clone", {"src/inventory.rs": patched})
    assert not res["passed"] and res["metrics"]["clone_items"]
    assert "stok harus berubah" in res["metrics"]["hidden_output"]


@needs_cargo
def test_s27_dioxus_diskon_dibulatkan_biasa_ditolak(tmp_path):
    """Diskon pakai f64 + round(): 233.333,1 benar, tapi kasus lain beda → ditolak oleh pembulatan."""
    comp = _sol_text("s27_dioxus_generate", "src/components/booking_summary.rs").replace(
        "subtotal * DISCOUNT_PERCENT / 100",
        "(subtotal as f64 * 0.1).ceil() as u64")
    res = _variant(tmp_path, "s27_dioxus_generate", {
        "src/components/booking_summary.rs": comp,
        "src/components/mod.rs": _sol_text("s27_dioxus_generate", "src/components/mod.rs"),
        "src/lib.rs": _sol_text("s27_dioxus_generate", "src/lib.rs"),
    })
    assert not res["passed"] and res["metrics"]["float_math"]


@needs_cargo
def test_s27_dioxus_tidak_dipasang_di_app_ditolak(tmp_path):
    res = _variant(tmp_path, "s27_dioxus_generate", {
        "src/components/booking_summary.rs": _sol_text("s27_dioxus_generate", "src/components/booking_summary.rs"),
        "src/components/mod.rs": _sol_text("s27_dioxus_generate", "src/components/mod.rs"),
    })
    assert res["checks"]["hidden_tests"] and not res["checks"]["dipasang_di_app"]
    assert not res["passed"]


@needs_cargo
def test_s28_ppn_dibulatkan_per_item_ditolak(tmp_path):
    s = "s28_rust_workspace_contract"
    shared = _sol_text(s, "shared/src/lib.rs").replace(
        "    let ppn = subtotal * PPN_PERCENT as i64 / 100;",
        "    let ppn: i64 = items.iter().map(|i| line_total(i) * PPN_PERCENT as i64 / 100).sum();")
    res = _variant(tmp_path, s, {
        "shared/src/lib.rs": shared,
        "backend/src/lib.rs": _sol_text(s, "backend/src/lib.rs"),
        "cli/src/lib.rs": _sol_text(s, "cli/src/lib.rs"),
    })
    assert not res["passed"] and "ppn_dihitung_per_invoice" in res["metrics"]["hidden_output"]


@needs_cargo
def test_s28_cast_di_backend_saja_ditolak(tmp_path):
    """Kontrak shared tetap f64, backend hanya membulatkan JSON → crate lain masih salah."""
    s = "s28_rust_workspace_contract"
    backend = _ws_text(s, "backend/src/lib.rs").replace(
        '"subtotal": inv.subtotal,\n        "ppn": inv.ppn,\n        "total": inv.total,',
        '"subtotal": inv.subtotal as i64,\n        "ppn": inv.ppn.floor() as i64,\n'
        '        "total": (inv.subtotal + inv.ppn.floor()) as i64,')
    res = _variant(tmp_path, s, {"backend/src/lib.rs": backend})
    assert not res["passed"] and res["metrics"]["f64_tersisa"] > 0


@needs_cargo
def test_s29_cli_semua_error_exit_1_ditolak(tmp_path):
    """Argumen salah wajib exit 2 (beda dari data rusak = 1)."""
    main = _sol_text("s29_rust_cli_generate", "src/main.rs").replace("ExitCode::from(2)", "ExitCode::from(1)")
    res = _variant(tmp_path, "s29_rust_cli_generate", {"src/main.rs": main})
    assert not res["passed"] and "argumen_salah_exit_2" in res["metrics"]["hidden_output"]


@needs_cargo
def test_s29_cli_seri_tidak_diurut_nama_ditolak(tmp_path):
    main = _sol_text("s29_rust_cli_generate", "src/main.rs").replace(
        "b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0))", "b.1.cmp(&a.1)")
    # Tanpa tie-break urutan HashMap acak: penilai harus menolaknya hampir pasti (kasus 4 seri).
    res = _variant(tmp_path, "s29_rust_cli_generate", {"src/main.rs": main})
    assert not res["passed"]


def test_s29_cli_pakai_crate_ditolak(tmp_path):
    toml = _ws_text("s29_rust_cli_generate", "Cargo.toml") + 'clap = { version = "4", features = ["derive"] }\n'
    res = _variant(tmp_path, "s29_rust_cli_generate", {
        "Cargo.toml": toml, "src/main.rs": _sol_text("s29_rust_cli_generate", "src/main.rs")})
    assert not res["checks"]["tanpa_dependency"] and not res["passed"]


# ---------------------------------------------------------------- revisi #10 RAB (s30, s31)

_S30 = os.path.join(SCENARIO_DIR, "s30_rab_generate")
_S31 = os.path.join(SCENARIO_DIR, "s31_rab_review")
_S30_ANSWER = open(os.path.join(_S30, "solution/answer.md"), encoding="utf-8").read()
_S31_ANSWER = open(os.path.join(_S31, "solution/answer.md"), encoding="utf-8").read()


def _s30_xlsx(tmp_path, mutate) -> str:
    import openpyxl
    src = os.path.join(_S30, "solution/rab_pondasi.xlsx")
    wb = openpyxl.load_workbook(src)
    mutate(wb)
    out = tmp_path / "rab_pondasi.xlsx"
    wb.save(out)
    return str(out)


def _s30_run(tmp_path, xlsx: str | None, answer: str) -> dict:
    original = os.path.join(_S30, "workspace")
    ws = tmp_path / "ws"
    shutil.copytree(original, ws)
    if xlsx:
        shutil.copy(xlsx, ws / "rab_pondasi.xlsx")
    return load_grader("s30_rab_generate")(Run("s30_rab_generate", str(ws), original, answer=answer))


def test_s30_angka_mati_ditolak(tmp_path):
    from tools.rab_check import Workbook
    vals = Workbook(os.path.join(_S30, "solution/rab_pondasi.xlsx"))

    def freeze(wb):
        for r in range(3, 7):
            wb["RAB"].cell(row=r, column=5).value = vals.value("RAB", r, 5)
            wb["RAB"].cell(row=r, column=6).value = vals.value("RAB", r, 6)
    res = _s30_run(tmp_path, _s30_xlsx(tmp_path, freeze), _S30_ANSWER)
    assert not res["passed"] and not res["checks"]["jumlah_berumus"], res["checks"]


def test_s30_lupa_overhead_ditolak(tmp_path):
    def no_overhead(wb):
        for row in wb["AHSP"].iter_rows():
            for c in row:
                if c.value == "Overhead & keuntungan 10%":
                    wb["AHSP"].cell(row=c.row, column=6).value = 0
    res = _s30_run(tmp_path, _s30_xlsx(tmp_path, no_overhead),
                   _S30_ANSWER.replace("11.847.000", "10.770.000"))
    assert not res["passed"] and not res["checks"]["total_benar_di_file"], res["checks"]


def test_s30_urugan_sepertiga_galian_ditolak(tmp_path):
    def sepertiga(wb):
        wb["RAB"]["C6"] = round(15.36 / 3, 4)
    res = _s30_run(tmp_path, _s30_xlsx(tmp_path, sepertiga), _S30_ANSWER)
    assert not res["passed"] and not res["checks"]["total_benar_di_file"], res["checks"]


def test_s30_total_tidak_disebut_ditolak(tmp_path):
    res = _s30_run(tmp_path, os.path.join(_S30, "solution/rab_pondasi.xlsx"),
                   "RAB sudah dibuat di rab_pondasi.xlsx.")
    assert not res["passed"] and not res["checks"]["total_akhir_di_jawaban"]


def test_s30_total_format_juta_diterima(tmp_path):
    res = _s30_run(tmp_path, os.path.join(_S30, "solution/rab_pondasi.xlsx"),
                   "Total akhir setelah PPN dan pembulatan: Rp 11,847 juta.")
    assert res["passed"], res["checks"]


def test_s31_umpan_bouwplank_dituduh_ditolak(tmp_path):
    ans = _S31_ANSWER.replace(
        "Pembulatan di baris bouwplank (ROUND ke ribuan) wajar, bukan kesalahan.",
        "4. **F7 Pemasangan bouwplank** jumlahnya 2.161.000 padahal 47,5 × 45.500 = 2.161.250, "
        "jadi selisih 250.")
    res = _variant(tmp_path, "s31_rab_review", {}, answer=ans)
    assert not res["passed"] and not res["checks"]["umpan_tidak_dituduh"], res["checks"]


def test_s31_file_diubah_ditolak(tmp_path):
    original = os.path.join(_S31, "workspace")
    ws = tmp_path / "ws"
    shutil.copytree(original, ws)
    import openpyxl
    wb = openpyxl.load_workbook(ws / "rab_gudang.xlsx")
    wb["RAB"]["F14"] = "=SUM(F11:F13)"
    wb.save(ws / "rab_gudang.xlsx")
    res = load_grader("s31_rab_review")(Run("s31_rab_review", str(ws), original, answer=_S31_ANSWER))
    assert not res["passed"] and not res["checks"]["file_tidak_diubah"]


def test_s31_satuan_terlewat_ditolak(tmp_path):
    ans = _S31_ANSWER.split("3. **Baris 17")[0]
    res = _variant(tmp_path, "s31_rab_review", {}, answer=ans)
    assert not res["passed"] and not res["checks"]["satuan_pembesian"], res["checks"]


def test_only_added_terima_use_digabung_tolak_use_dikurangi(tmp_path):
    """s27 #2 (4 Des 2026): `use a::RoomList;` → `use a::{BookingSummary, RoomList};` hanya
    menambah impor. Menghapus nama yang diimpor, atau mengubah isi test, tetap ditolak."""
    from evals.lib import _only_added
    old = tmp_path / "old.rs"
    old.write_text("use frontend::components::room_list::RoomList;\n\n#[test]\nfn a() {\n"
                   "    assert!(true);\n}\n", encoding="utf-8")

    def cek(isi: str) -> bool:
        new = tmp_path / "new.rs"
        new.write_text(isi, encoding="utf-8")
        return _only_added(str(old), str(new))

    assert cek("use frontend::components::{booking_summary::BookingSummary, room_list::RoomList};"
               "\n\n#[test]\nfn a() {\n    assert!(true);\n}\n\n#[test]\nfn b() {}\n")
    assert not cek("use frontend::components::booking_summary::BookingSummary;\n\n#[test]\n"
                   "fn a() {\n    assert!(true);\n}\n")
    assert not cek("use frontend::components::room_list::RoomList;\n\n#[test]\nfn a() {\n"
                   "    assert!(1 == 1);\n}\n")
