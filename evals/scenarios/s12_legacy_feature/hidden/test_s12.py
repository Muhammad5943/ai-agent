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

GROSIR_CSV = """tanggal,kategori,nama,qty,harga,status
2026-11-04,grosir,Toko Maju,10,5000,lunas
2026-11-04,grosir,Toko Jaya,3,5000,lunas
2026-11-04,grosir,Toko Baru,20,1000,batal
2026-11-04,member,Sari,2,10000,lunas
2026-11-04,lain,Udin,1,8000,lunas
"""

GROSIR = """LAPORAN PENJUALAN
=================
grosir           57500
lain              8000
member           19000
-----------------
TOTAL            84500
TRANSAKSI            4
RATA2            21125
"""


def _jalankan(*args):
    p = subprocess.run([sys.executable, "laporan.py", *args], capture_output=True, text=True,
                       timeout=30)
    assert p.returncode == 0, p.stderr
    return p.stdout


def test_data_lama_tidak_berubah():
    assert _jalankan() == UTAMA


def test_grosir_diskon_hanya_mulai_qty_10(tmp_path):
    f = tmp_path / "grosir.csv"
    f.write_text(GROSIR_CSV, encoding="utf-8")
    assert _jalankan(str(f)) == GROSIR


def test_kontrak_modul_lama_tetap(tmp_path, capsys):
    import laporan
    f = tmp_path / "grosir.csv"
    f.write_text(GROSIR_CSV, encoding="utf-8")
    laporan.laporan(str(f))
    assert capsys.readouterr().out == GROSIR
    assert (int(laporan.TOTAL), laporan.JML) == (84500, 4)
