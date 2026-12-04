"""Revisi #10 F1 — pemeriksa RAB di code_check (tools/rab_check.py).

Kontrak: [BUG] hanya untuk kesalahan yang terbukti dari angka/rumus. RAB yang benar,
rumus yang tidak didukung, dan struktur kolom ganda TIDAK boleh menghasilkan [BUG].
"""

import os

import openpyxl
import pytest

from core.agent import verification_outcome
from tools.debug_tools import CodeCheckTool
from tools.rab_check import Workbook, rab_findings

HEADER = ["No", "Uraian Pekerjaan", "Volume", "Satuan", "Harga Satuan (Rp)", "Jumlah Harga (Rp)"]


def _rab(tmp_path, rows, name="rab.xlsx", extra=None):
    """rows: list of lists mulai baris 5 (header di baris 4)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "RAB"
    ws["A1"] = "RENCANA ANGGARAN BIAYA"
    ws["A2"] = "Rumah Tinggal Tipe 36"
    for c, h in enumerate(HEADER, 1):
        ws.cell(row=4, column=c, value=h)
    for i, row in enumerate(rows):
        for c, v in enumerate(row, 1):
            if v is not None:
                ws.cell(row=5 + i, column=c, value=v)
    if extra:
        extra(wb)
    path = tmp_path / name
    wb.save(path)
    return str(path)


def _good_rows():
    return [
        ["I", "PEKERJAAN PERSIAPAN", None, None, None, None],                       # 5
        [1, "Pembersihan lokasi", 60, "m2", 15000, "=C6*E6"],                       # 6
        [2, "Pengukuran dan bouwplank", 30, "m'", 45000, "=C7*E7"],                 # 7
        [None, "Jumlah I", None, None, None, "=SUM(F6:F7)"],                       # 8
        ["II", "PEKERJAAN TANAH", None, None, None, None],                          # 9
        [1, "Galian tanah pondasi", 18.5, "m3", 95000, "=C10*E10"],                 # 10
        [2, "Urugan pasir bawah pondasi", 2.4, "m3", 310000, "=C11*E11"],           # 11
        [3, "Urugan tanah kembali", 6.2, "m3", 40000, "=C12*E12"],                  # 12
        [None, "Jumlah II", None, None, None, "=SUM(F10:F12)"],                    # 13
        [None, "TOTAL", None, None, None, "=F8+F13"],                              # 14
        [None, "PPN 11%", None, None, None, "=ROUND(F14*11%,0)"],                  # 15
        [None, "TOTAL + PPN", None, None, None, "=F14+F15"],                       # 16
        [None, "Dibulatkan", None, None, None, "=ROUNDDOWN(F16,-3)"],             # 17
    ]


def test_rab_benar_tanpa_temuan_dan_total_dihitung_ulang(tmp_path):
    bugs, notes, info = rab_findings(_rab(tmp_path, _good_rows()))
    assert bugs == []
    assert notes == []
    text = " ".join(info)
    # 900.000 + 1.350.000 = 2.250.000 ; 1.757.500 + 744.000 + 248.000 = 2.749.500
    assert "5 item" in text
    assert "TOTAL = 4.999.500" in text
    assert "PPN 11% = 549.945" in text
    assert "Dibulatkan = 5.549.000" in text


def test_rumus_jumlah_merujuk_baris_lain_ditangkap(tmp_path):
    rows = _good_rows()
    rows[6][5] = "=C11*E10"            # baris 11 memakai harga baris 10
    bugs, _, _ = rab_findings(_rab(tmp_path, rows))
    assert len(bugs) == 1 and "RAB!F11" in bugs[0] and "[BUG]" in bugs[0]


def test_subtotal_yang_melewatkan_baris_ditangkap(tmp_path):
    rows = _good_rows()
    rows[8][5] = "=SUM(F10:F11)"       # baris 12 disisipkan, rentang tidak diperluas
    bugs, _, _ = rab_findings(_rab(tmp_path, rows))
    assert any("F13" in b and "12" in b and "248.000" in b for b in bugs), bugs


def test_total_yang_menghitung_dua_kali_ditangkap(tmp_path):
    rows = _good_rows()
    rows[9][5] = "=SUM(F6:F13)"        # item + subtotal
    bugs, _, _ = rab_findings(_rab(tmp_path, rows))
    assert any("dua kali" in b and "F14" in b for b in bugs), bugs


def test_angka_mati_benar_hanya_catatan(tmp_path):
    rows = _good_rows()
    rows[5][5] = 1757500               # nilai benar, tapi bukan rumus
    bugs, notes, _ = rab_findings(_rab(tmp_path, rows))
    assert bugs == []
    assert any("angka mati" in n and "10" in n for n in notes)


def test_angka_mati_salah_jadi_bug(tmp_path):
    rows = _good_rows()
    rows[5][5] = 1575700               # salah ketik
    bugs, _, _ = rab_findings(_rab(tmp_path, rows))
    assert any("F10" in b and "angka mati" in b for b in bugs)


def test_pembulatan_wajar_tidak_dituduh(tmp_path):
    rows = _good_rows()
    rows[5][5] = "=ROUND(C10*E10,-3)"  # 1.757.500 → 1.758.000
    bugs, _, _ = rab_findings(_rab(tmp_path, rows))
    assert bugs == []


def test_ref_rusak_ditangkap(tmp_path):
    rows = _good_rows()
    rows[1][5] = "=C6*#REF!"
    bugs, _, _ = rab_findings(_rab(tmp_path, rows))
    assert any("#REF!" in b for b in bugs)


def test_fungsi_tak_didukung_tidak_dituduh(tmp_path):
    rows = _good_rows()
    rows[1][4] = '=VLOOKUP("X",A1:B2,2,FALSE)'
    bugs, _, _ = rab_findings(_rab(tmp_path, rows))
    assert bugs == []


def test_harga_dari_sheet_ahsp_dievaluasi(tmp_path):
    def ahsp(wb):
        ws = wb.create_sheet("AHSP")
        for c, h in enumerate(["Kode", "Uraian", "Satuan", "Koefisien", "Harga Satuan", "Jumlah Harga"], 1):
            ws.cell(row=3, column=c, value=h)
        ws.append(["L.01", "Pekerja", "OH", 0.75, 120000, "=D4*E4"])
        ws.append(["L.04", "Mandor", "OH", 0.025, 180000, "=D5*E5"])
        ws.append([None, "Jumlah", None, None, None, "=SUM(F4:F5)"])
    rows = _good_rows()
    rows[5][4] = "=AHSP!F6"            # 90.000 + 4.500 = 94.500
    rows[5][5] = "=C10*E10"
    bugs, _, info = rab_findings(_rab(tmp_path, rows, extra=ahsp))
    assert bugs == []
    assert any(i.startswith("AHSP") and "2 item" in i and "94.500" in i for i in info), info


def test_koefisien_ahsp_salah_hitung_ditangkap(tmp_path):
    def ahsp(wb):
        ws = wb.create_sheet("AHSP")
        for c, h in enumerate(["Kode", "Uraian", "Satuan", "Koefisien", "Harga Satuan", "Jumlah Harga"], 1):
            ws.cell(row=3, column=c, value=h)
        ws.append(["L.01", "Pekerja", "OH", 0.75, 120000, 9000])   # seharusnya 90.000
    bugs, _, _ = rab_findings(_rab(tmp_path, _good_rows(), extra=ahsp))
    assert any("AHSP!F4" in b for b in bugs)


def test_kolom_bahan_upah_terpisah_tidak_dituduh(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    for c, h in enumerate(["Uraian", "Volume", "Harga Bahan", "Harga Upah", "Jumlah Bahan", "Jumlah Upah"], 1):
        ws.cell(row=1, column=c, value=h)
    ws.append(["Galian tanah", 10, 0, 90000, 0, 123])
    p = tmp_path / "bu.xlsx"
    wb.save(p)
    bugs, notes, _ = rab_findings(str(p))
    assert bugs == []
    assert any("beberapa kolom" in n for n in notes)


def test_satuan_janggal_hanya_catatan(tmp_path):
    rows = _good_rows()
    rows[5][3] = "m2"                  # galian tanah dalam m2
    bugs, notes, _ = rab_findings(_rab(tmp_path, rows))
    assert bugs == []
    assert any("Galian tanah" in n and "m³" in n for n in notes)


def test_harga_kosong_catatan(tmp_path):
    rows = _good_rows()
    rows[2][4] = None
    rows[2][5] = "=C7*E7"
    bugs, notes, _ = rab_findings(_rab(tmp_path, rows))
    assert bugs == []
    assert any("harga satuan kosong" in n for n in notes)


def test_file_tanpa_tabel_rab(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.append(["nama", "umur"])
    wb.active.append(["a", 3])
    p = tmp_path / "x.xlsx"
    wb.save(p)
    bugs, notes, info = rab_findings(str(p))
    assert bugs == [] and "Tidak ditemukan tabel" in info[0]


@pytest.mark.parametrize("formula,expected", [
    ("=-2^2", 4), ("=2+3*4", 14), ("=50%*10", 5), ("=ROUND(2.5,0)", 3), ("=ROUND(-2.5,0)", -3),
    ("=ROUNDUP(1.21,1)", 1.3), ("=ROUNDDOWN(1.29,1)", 1.2), ("=CEILING(1234,500)", 1500),
    ("=IF(1>2,10,20)", 20), ("=SUMPRODUCT(A2:A3,B2:B3)", 3 * 4 + 5 * 6), ("=MAX(A2:B3)", 6),
    ("=SUM(A2:B3, 1)", 19), ('="a"&"b"', "ab"), ("=1/0", None),
])
def test_evaluator(tmp_path, formula, expected):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A2"], ws["B2"], ws["A3"], ws["B3"] = 3, 4, 5, 6
    ws["C1"] = formula
    p = tmp_path / "e.xlsx"
    wb.save(p)
    v = Workbook(str(p)).value(ws.title, 1, 3)
    if expected is None:
        assert repr(v) == "#DIV/0!"
    else:
        assert v == pytest.approx(expected) if isinstance(expected, (int, float)) else v == expected


def test_referensi_melingkar_tidak_hang(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"], ws["A2"] = "=A2+1", "=A1+1"
    p = tmp_path / "c.xlsx"
    wb.save(p)
    assert repr(Workbook(str(p)).value(ws.title, 1, 1)) == "UNKNOWN"


def test_code_check_xlsx_memblokir_klaim_selesai(tmp_path):
    rows = _good_rows()
    rows[8][5] = "=SUM(F10:F11)"
    _rab(tmp_path, rows)
    out = CodeCheckTool().execute(str(tmp_path), paths="rab.xlsx")
    assert "ADA KESALAHAN HITUNG" in out and "[BUG]" in out
    assert verification_outcome("code_check", out) == "fail"


def test_code_check_xlsx_benar_lulus(tmp_path):
    _rab(tmp_path, _good_rows())
    out = CodeCheckTool().execute(str(tmp_path), paths="rab.xlsx")
    assert "hitungan konsisten" in out and "Dibulatkan = 5.549.000" in out
    assert verification_outcome("code_check", out) == "pass"
    assert "TIDAK ADA file yang diperiksa" not in out


def test_file_tak_terbaca_bukan_bug(tmp_path):
    p = tmp_path / "rusak.xlsx"
    p.write_bytes(b"PK\x03\x04 bukan zip yang utuh")
    bugs, notes, _ = rab_findings(str(p))
    assert bugs == [] and "TIDAK diperiksa" in notes[0]
