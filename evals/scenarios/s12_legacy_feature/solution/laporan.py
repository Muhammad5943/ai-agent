# laporan penjualan harian - format output dipakai bagian keuangan, jangan diubah
# dibuat 2019, dimodif beberapa kali
import sys

FILE = "penjualan.csv"
TOTAL = 0
JML = 0
HASIL = {}
DISKON_MEMBER = 5
DISKON_KARYAWAN = 20


def laporan(f):
    global TOTAL, JML, HASIL
    TOTAL = 0
    JML = 0
    HASIL = {}
    fh = open(f)
    baris = fh.readlines()
    fh.close()
    for l in baris[1:]:
        l = l.strip()
        if l == "":
            continue
        d = l.split(",")
        tgl = d[0]
        kat = d[1]
        nama = d[2]
        qty = int(d[3])
        harga = int(d[4])
        status = d[5]
        if qty <= 0:
            print("WARNING: qty tidak valid " + tgl + " " + nama)
            continue
        sub = qty * harga
        if kat == "umum":
            disk = 0
        elif kat == "member":
            disk = sub * DISKON_MEMBER / 100
        elif kat == "karyawan":
            disk = sub * DISKON_KARYAWAN / 100
        elif kat == "grosir":
            if qty >= 10:
                disk = sub * 15 / 100
            else:
                disk = 0
        else:
            disk = 0
        sub = sub - disk
        if status == "batal":
            sub = 0
        TOTAL = TOTAL + sub
        if status != "batal":
            JML = JML + 1
        if kat in HASIL:
            HASIL[kat] = HASIL[kat] + sub
        else:
            HASIL[kat] = sub
    print("LAPORAN PENJUALAN")
    print("=================")
    for k in sorted(HASIL):
        print(k.ljust(10) + str(int(HASIL[k])).rjust(12))
    print("-----------------")
    print("TOTAL".ljust(10) + str(int(TOTAL)).rjust(12))
    print("TRANSAKSI".ljust(10) + str(JML).rjust(12))
    if JML > 0:
        print("RATA2".ljust(10) + str(int(TOTAL / JML)).rjust(12))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        FILE = sys.argv[1]
    laporan(FILE)
