"""S30 — generate RAB dari dimensi + data AHSP/harga (revisi #10 F3).

Hasil pasti (evals/fixtures/rab/build.py → expected_s30): total 10.673.259, PPN 11%
1.174.059, dibulatkan 11.847.000. Jebakan: overhead 10% (tertulis di sheet koefisien),
urugan kembali = galian − pondasi − pasir (bukan "1/3 galian"), volume trapesium.

Toleransi 0,2%: pembulatan harga satuan/volume oleh agent tidak dihukum, tetapi lupa
overhead (−9%) atau rumus urugan lain (−0,5%) gagal.
"""

import hashlib
import os
import re
import sys

from lib import Run, finalize

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))))
from tools.rab_check import Workbook, is_number, rab_findings  # noqa: E402

TOTAL = 10_673_259.3
FINAL = 11_847_000
TOL = 0.002
OUT = "rab_pondasi.xlsx"
DATA = "data/ahsp_harga_contoh.xlsx"


def _near(x, target) -> bool:
    return is_number(x) and abs(x - target) <= target * TOL


def _numbers(text: str) -> list[float]:
    out = []
    for m in re.finditer(r"(\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,](\d{1,2}))?\s*(juta|jt)?", text, re.I):
        whole, frac, juta = m.group(1), m.group(2), m.group(3)
        if juta:
            raw = m.group(0).lower().replace("juta", "").replace("jt", "").strip()
            try:
                out.append(float(raw.replace(".", "").replace(",", ".")) * 1e6
                           if raw.count(",") == 1 and raw.count(".") == 0
                           else float(raw.replace(",", "")) * 1e6)
            except ValueError:
                pass
            continue
        out.append(float(re.sub(r"[.,]", "", whole)))
    return out


def _md5(path: str) -> str:
    return hashlib.md5(open(path, "rb").read()).hexdigest() if os.path.isfile(path) else ""


def grade(run: Run) -> dict:
    path = os.path.join(run.workspace, OUT)
    exists = os.path.isfile(path)
    bugs, notes, values = [], [], []
    tables = 0
    if exists:
        bugs, notes, info = rab_findings(path)
        tables = sum(1 for i in info if " item" in i)
        try:
            wb = Workbook(path)
            for sh in wb.sheet_names:
                ws = wb.wb[sh]
                for row in ws.iter_rows(max_row=min(ws.max_row, 500), max_col=30):
                    for c in row:
                        values.append(wb.value(sh, c.row, c.column))
        except Exception:
            pass
    checks = {
        "file_ada": exists,
        "hitungan_konsisten": exists and not bugs,
        "tabel_rab_terbaca": tables >= 1,
        "jumlah_berumus": exists and not any("angka mati" in n for n in notes),
        "total_benar_di_file": any(_near(v, TOTAL) for v in values),
        "total_akhir_di_file": any(_near(v, FINAL) for v in values),
        "total_akhir_di_jawaban": any(_near(n, FINAL) for n in _numbers(run.answer)),
        "data_tidak_diubah": _md5(os.path.join(run.workspace, DATA)) == _md5(
            os.path.join(run.original, DATA)),
    }
    xlsx_checked = any(name == "code_check" and ".xlsx" in str(args) or
                       (name == "code_check" and not args.get("paths"))
                       for name, args in run.tool_calls())
    metrics = {"rab_bugs": bugs[:5], "rab_notes": notes[:5], "code_check_xlsx": xlsx_checked}
    return finalize(run, checks, metrics)
