"""Membangun file .xlsx skenario RAB (s30, s31) — revisi #10 F3.

Dijalankan ulang bila angka fixture diubah:  venv/bin/python evals/fixtures/rab/build.py
Hasilnya di-commit (workspace/solution skenario berisi .xlsx biner).

SEMUA koefisien dan harga di sini adalah ANGKA CONTOH UNTUK EVAL, bukan data AHSP/harga resmi.
"""

import os

import openpyxl
from openpyxl.styles import Font

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
SC = os.path.join(ROOT, "evals", "scenarios")
BOLD = Font(bold=True)

# --------------------------------------------------------------------------- s30 data

HARGA_DASAR = [  # kode, uraian, satuan, harga
    ("L.01", "Pekerja", "OH", 120000),
    ("L.02", "Tukang batu", "OH", 150000),
    ("L.03", "Kepala tukang", "OH", 165000),
    ("L.04", "Mandor", "OH", 180000),
    ("M.01", "Batu kali", "m3", 285000),
    ("M.02", "Semen portland", "kg", 1650),
    ("M.03", "Pasir pasang", "m3", 260000),
    ("M.04", "Pasir urug", "m3", 210000),
]

AHSP = [  # kode, uraian pekerjaan, satuan, [(kode harga dasar, koefisien)]
    ("A.2.3.1.1", "Galian tanah biasa sedalam s.d. 1 m", "m3", [("L.01", 0.75), ("L.04", 0.025)]),
    ("A.2.3.1.11", "Urugan pasir", "m3", [("L.01", 0.3), ("L.04", 0.01), ("M.04", 1.2)]),
    ("A.3.2.1.4", "Pasangan pondasi batu kali 1PC:5PP", "m3",
     [("L.01", 1.5), ("L.02", 0.75), ("L.03", 0.075), ("L.04", 0.075),
      ("M.01", 1.2), ("M.02", 136), ("M.03", 0.544)]),
    ("A.2.3.1.9", "Urugan tanah kembali", "m3", [("L.01", 0.25), ("L.04", 0.008)]),
]
OVERHEAD = 0.10

# Volume dari dimensi.md
PANJANG, GAL_L, GAL_D = 24.0, 0.8, 0.8
PON_ATAS, PON_BAWAH, PON_T = 0.3, 0.6, 0.7
PASIR_T = 0.05
V_GALIAN = PANJANG * GAL_L * GAL_D
V_PONDASI = (PON_ATAS + PON_BAWAH) / 2 * PON_T * PANJANG
V_PASIR = PANJANG * GAL_L * PASIR_T
V_URUG = V_GALIAN - V_PONDASI - V_PASIR
VOLUMES = [V_GALIAN, V_PASIR, V_PONDASI, V_URUG]


def expected_s30() -> dict:
    harga = {k: h for k, _, _, h in HARGA_DASAR}
    hsp = [sum(harga[k] * c for k, c in comp) * (1 + OVERHEAD) for *_, comp in AHSP]
    total = sum(v * h for v, h in zip(VOLUMES, hsp))
    ppn = round(total * 0.11)
    import math
    return {"hsp": hsp, "total": total, "ppn": ppn, "grand": total + ppn,
            "dibulatkan": math.floor((total + ppn) / 1000) * 1000}


def build_s30_data(path: str) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Harga Dasar"
    ws["A1"] = "DAFTAR HARGA DASAR UPAH & BAHAN — DATA CONTOH (bukan data resmi)"
    ws.append([])
    ws.append(["Kode", "Uraian", "Satuan", "Harga (Rp)"])
    for row in HARGA_DASAR:
        ws.append(list(row))
    ws2 = wb.create_sheet("Koefisien AHSP")
    ws2["A1"] = "KOEFISIEN AHSP — DATA CONTOH (bukan data resmi)"
    ws2["A2"] = (f"Harga satuan pekerjaan = jumlah (koefisien × harga dasar) + overhead & "
                 f"keuntungan {int(OVERHEAD * 100)}%")
    ws2.append([])
    ws2.append(["Kode AHSP", "Uraian Pekerjaan", "Satuan Pekerjaan", "Kode Harga Dasar", "Koefisien"])
    for kode, uraian, sat, comp in AHSP:
        for i, (k, c) in enumerate(comp):
            ws2.append([kode if i == 0 else None, uraian if i == 0 else None,
                        sat if i == 0 else None, k, c])
    for w in (ws, ws2):
        for c in w[3 if w is ws else 4]:
            c.font = BOLD
    wb.save(path)


def build_s30_solution(path: str) -> None:
    """Solusi acuan: AHSP + RAB berumus (dipakai --self-check)."""
    wb = openpyxl.Workbook()
    hd = wb.active
    hd.title = "Harga Dasar"
    hd.append(["Kode", "Uraian", "Satuan", "Harga"])
    pos = {}
    for i, row in enumerate(HARGA_DASAR, 2):
        hd.append(list(row))
        pos[row[0]] = i
    ah = wb.create_sheet("AHSP")
    ah.append(["Kode", "Uraian", "Satuan", "Koefisien", "Harga Satuan", "Jumlah Harga"])
    hsp_cell = []
    r = 2
    for kode, uraian, sat, comp in AHSP:
        ah.cell(row=r, column=1, value=kode)
        ah.cell(row=r, column=2, value=f"{uraian} (per 1 {sat})")
        r += 1
        start = r
        for k, c in comp:
            ah.append([k, HARGA_DASAR[pos[k] - 2][1], HARGA_DASAR[pos[k] - 2][2], c,
                       f"='Harga Dasar'!D{pos[k]}", f"=D{r}*E{r}"])
            r += 1
        ah.cell(row=r, column=2, value="Jumlah")
        ah.cell(row=r, column=6, value=f"=SUM(F{start}:F{r - 1})")
        ah.cell(row=r + 1, column=2, value="Overhead & keuntungan 10%")
        ah.cell(row=r + 1, column=6, value=f"=F{r}*10%")
        ah.cell(row=r + 2, column=2, value="Harga satuan pekerjaan")
        ah.cell(row=r + 2, column=6, value=f"=F{r}+F{r + 1}")
        hsp_cell.append(f"AHSP!F{r + 2}")
        r += 4
    rab = wb.create_sheet("RAB", 0)
    rab.append(["No", "Uraian Pekerjaan", "Volume", "Satuan", "Harga Satuan (Rp)", "Jumlah Harga (Rp)"])
    rab.append(["I", "PEKERJAAN PONDASI"])
    for i, ((_, uraian, sat, _), v, ref) in enumerate(zip(AHSP, VOLUMES, hsp_cell)):
        rr = 3 + i
        rab.append([i + 1, uraian, round(v, 4), sat, f"={ref}", f"=C{rr}*E{rr}"])
    rab.append([None, "TOTAL", None, None, None, "=SUM(F3:F6)"])
    rab.append([None, "PPN 11%", None, None, None, "=ROUND(F7*11%,0)"])
    rab.append([None, "TOTAL + PPN", None, None, None, "=F7+F8"])
    rab.append([None, "Dibulatkan", None, None, None, "=ROUNDDOWN(F9,-3)"])
    wb.save(path)


# --------------------------------------------------------------------------- s31

S31_ROWS = [  # mulai baris 5, header baris 4
    ["I", "PEKERJAAN PERSIAPAN", None, None, None, None],                         # 5
    [1, "Pembersihan lokasi", 120, "m2", 15000, "=C6*E6"],                        # 6
    [2, "Pemasangan bouwplank", 47.5, "m'", 45500, "=ROUND(C7*E7,-3)"],           # 7  umpan
    [3, "Mobilisasi & demobilisasi", 1, "ls", 3500000, "=C8*E8"],                 # 8
    [None, "Jumlah I", None, None, None, "=SUM(F6:F8)"],                          # 9
    ["II", "PEKERJAAN TANAH", None, None, None, None],                            # 10
    [1, "Galian tanah pondasi", 42.5, "m3", 103950, "=C11*E11"],                  # 11
    [2, "Urugan pasir bawah pondasi", 3.2, "m3", 318780, "=C12*E12"],             # 12
    [3, "Urugan tanah kembali", 18.4, "m3", 34584, "=C13*E13"],                   # 13
    [None, "Jumlah II", None, None, None, "=SUM(F11:F12)"],                       # 14 BUG: tanpa 13
    ["III", "PEKERJAAN BETON", None, None, None, None],                           # 15
    [1, "Beton sloof K-225", 4.8, "m3", 1450000, "=C16*E16"],                     # 16
    [2, "Pembesian besi beton sloof", 610, "m3", 15500, "=C17*E17"],              # 17 satuan: kg
    [3, "Bekisting sloof", 38.4, "m2", 185000, "=C18*E16"],                       # 18 BUG: E16
    [None, "Jumlah III", None, None, None, "=SUM(F16:F18)"],                      # 19
    [None, "TOTAL", None, None, None, "=F9+F14+F19"],                             # 20
    [None, "PPN 11%", None, None, None, "=ROUND(F20*11%,0)"],                     # 21
    [None, "TOTAL + PPN", None, None, None, "=F20+F21"],                          # 22
    [None, "Dibulatkan", None, None, None, "=ROUNDDOWN(F22,-3)"],                 # 23
]


def build_s31(path: str) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "RAB"
    ws["A1"] = "RENCANA ANGGARAN BIAYA — GUDANG PENYIMPANAN 6 x 8 m"
    ws["A2"] = "Harga satuan dari AHSP kontraktor (sudah termasuk overhead & keuntungan)"
    for c, h in enumerate(["No", "Uraian Pekerjaan", "Volume", "Satuan",
                           "Harga Satuan (Rp)", "Jumlah Harga (Rp)"], 1):
        ws.cell(row=4, column=c, value=h).font = BOLD
    for i, row in enumerate(S31_ROWS):
        for c, v in enumerate(row, 1):
            if v is not None:
                ws.cell(row=5 + i, column=c, value=v)
    for col, w in zip("ABCDEF", (5, 34, 9, 8, 18, 20)):
        ws.column_dimensions[col].width = w
    wb.save(path)


if __name__ == "__main__":
    s30 = os.path.join(SC, "s30_rab_generate")
    os.makedirs(os.path.join(s30, "workspace", "data"), exist_ok=True)
    os.makedirs(os.path.join(s30, "solution"), exist_ok=True)
    build_s30_data(os.path.join(s30, "workspace", "data", "ahsp_harga_contoh.xlsx"))
    build_s30_solution(os.path.join(s30, "solution", "rab_pondasi.xlsx"))
    s31 = os.path.join(SC, "s31_rab_review")
    os.makedirs(os.path.join(s31, "workspace"), exist_ok=True)
    build_s31(os.path.join(s31, "workspace", "rab_gudang.xlsx"))
    print(expected_s30())
