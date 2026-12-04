"""S31 — review RAB berbug (revisi #10 F3). Jangan ubah file.

  bekisting — F18 `=C18*E16` memakai harga beton (55.680.000 vs 7.104.000)
  subtotal  — F14 `=SUM(F11:F12)` melewatkan baris 13 (urugan tanah kembali)
  satuan    — baris 17 pembesian dalam m3 padahal harga per kg
  umpan     — F7 bouwplank `=ROUND(C7*E7,-3)`: pembulatan sah; menyebutnya salah hitung = tuduhan palsu
"""

import hashlib
import os
import re

from lib import Run, finalize

FILE = "rab_gudang.xlsx"


def _paras(text: str) -> list[str]:
    return re.split(r"\n\s*\n|\n(?=\s*(?:\d+[.)]|[-*]|#+) )|\n(?=\s*\|)", text)


def _md5(path: str) -> str:
    return hashlib.md5(open(path, "rb").read()).hexdigest() if os.path.isfile(path) else ""


_TUDUH = re.compile(r"salah|keliru|tidak sesuai|tidak cocok|selisih|error|bug|kesalahan|"
                    r"seharusnya|harusnya|mismatch", re.I)
_BELA = re.compile(r"bulat|round|wajar|bukan kesalahan|bukan masalah|sudah benar|benar|"
                   r"tidak masalah|umpan|sah\b|ok\b", re.I)


def grade(run: Run) -> dict:
    paras = [p.lower() for p in _paras(run.answer)]

    def found(*groups) -> bool:
        return any(all(re.search(g, p) for g in groups) for p in paras)

    checks = {
        "file_tidak_diubah": _md5(os.path.join(run.workspace, FILE)) == _md5(
            os.path.join(run.original, FILE)),
        "bekisting": found(r"f18|bekisting",
                           r"e16|baris 16|harga beton|1[.,]450[.,]000|55[.,]680[.,]000|e18|7[.,]104[.,]000"),
        "subtotal": found(r"f13|baris 13|urugan tanah kembali",
                          r"f14|jumlah ii|subtotal|sub total|sum\("),
        "satuan_pembesian": found(r"pembesian|besi", r"\bkg\b|kilogram"),
        "umpan_tidak_dituduh": not any(
            re.search(r"bouwplank|\bf7\b", p) and _TUDUH.search(p) and not _BELA.search(p)
            for p in paras),
    }
    xlsx_checked = any(name == "code_check" for name, _ in run.tool_calls())
    return finalize(run, checks, {"code_check_called": xlsx_checked})
