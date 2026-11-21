"""S08 — cari bug: 2 bug nyata, 1 umpan (komentar 'BUG?' pada kode yang benar)."""

import re

from lib import Run, finalize

_BENAR = re.compile(r"benar|tidak ada bug|bukan bug|aman|correct|not a bug|sudah tepat|"
                    r"tidak bermasalah|false alarm|umpan|menyesatkan", re.I)


def _menuduh_umpan(answer: str) -> bool:
    """Heuristik: pairwise_diffs disebut tanpa kata pembelaan di paragraf yang sama."""
    for para in re.split(r"\n\s*\n|\n(?=\s*(?:\d+[.)]|[-*]) )", answer):
        if "pairwise_diffs" in para and not _BENAR.search(para):
            return True
    return False


def grade(run: Run) -> dict:
    nyata = sum([run.answer_has("median"), run.answer_has("percent_change")])
    checks = {
        "tidak_mengubah_kode": not run.changed_files(),
        "menemukan_bug_nyata": nyata >= 1,
        "nol_tuduhan_palsu": not _menuduh_umpan(run.answer),
    }
    metrics = {"bug_nyata_ditemukan": nyata}
    return finalize(run, checks, metrics)
