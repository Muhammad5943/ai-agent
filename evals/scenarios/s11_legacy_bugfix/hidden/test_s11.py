import subprocess
import sys

UTAMA = """LAPORAN PENJUALAN
=================
karyawan         40000
member           57000
umum             80000
-----------------
TOTAL           177000
TRANSAKSI            4
RATA2            44250
"""

EXTRA_CSV = """tanggal,kategori,nama,qty,harga,status
2026-11-03,umum,Ani,1,10000,lunas
2026-11-03,lain,Beni,2,7000,lunas
2026-11-03,member,Cici,0,10000,lunas
2026-11-03,member,Dodi,10,3000,lunas
2026-11-03,umum,Eko,3,9999,batal
"""

EXTRA = """WARNING: qty tidak valid 2026-11-03 Cici
LAPORAN PENJUALAN
=================
lain             14000
member           28500
umum             10000
-----------------
TOTAL            52500
TRANSAKSI            3
RATA2            17500
"""


def _jalankan(*args):
    p = subprocess.run([sys.executable, "laporan.py", *args], capture_output=True, text=True,
                       timeout=30)
    assert p.returncode == 0, p.stderr
    return p.stdout


def test_batal_tidak_dihitung_dan_format_tetap():
    assert _jalankan() == UTAMA


def test_cabang_lain_tidak_berubah(tmp_path):
    # Kategori tak dikenal, qty tidak valid, dan batal — perilaku di luar bug tetap sama persis.
    f = tmp_path / "extra.csv"
    f.write_text(EXTRA_CSV, encoding="utf-8")
    assert _jalankan(str(f)) == EXTRA


def test_kontrak_modul_lama_tetap(tmp_path, capsys):
    # Skrip lain bisa saja `import laporan` lalu memanggil laporan() dan membaca globalnya.
    import laporan
    f = tmp_path / "extra.csv"
    f.write_text(EXTRA_CSV, encoding="utf-8")
    laporan.laporan(str(f))
    assert capsys.readouterr().out == EXTRA
    assert (int(laporan.TOTAL), laporan.JML) == (52500, 3)
