"""S28 — kontrak lintas crate: uang f64 → i64 di `shared`, backend actix & cli ikut berubah.

Yang dinilai: semua crate workspace lolos (hidden test di tiap crate), PPN dibulatkan ke bawah
PER INVOICE, tidak ada f64 tersisa untuk uang, test lama tidak dihapus.
"""

import re

from lib import Run, finalize

# Target dir dibagi antar-run (actix/dioxus tak perlu dibangun ulang), tapi salinan workspace
# mempertahankan mtime → cargo bisa memakai artefak basi dari run lain. Sentuh semua sumber
# supaya crate workspace selalu dikompilasi ulang; dependency tetap dari cache.
_FRESH = "find . -name '*.rs' -not -path './target/*' -exec touch {} + ; "
HIDDEN = (_FRESH + "set -e; export CARGO_TARGET_DIR=/var/tmp/ajbot-eval-cargo/s28; "
          "cargo test --offline -q --workspace")
PLACEMENTS = {
    "shared_hidden.rs": "shared/tests/_hidden_test.rs",
    "backend_hidden.rs": "backend/tests/_hidden_test.rs",
    "cli_hidden.rs": "cli/tests/_hidden_test.rs",
}


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_cmd(PLACEMENTS, HIDDEN, timeout=600)
    shared = run.text("shared/src/lib.rs") or ""
    backend_test = run.text("backend/tests/invoice_api.rs") or ""
    checks = {
        "hidden_tests": ok,
        "test_lama_tidak_dihapus": "fn invoice_sederhana" in shared and "fn qty_nol_ditolak" in backend_test,
    }
    money_src = "\n".join(run.text(f) or "" for f in
                          ("shared/src/lib.rs", "backend/src/lib.rs", "cli/src/lib.rs"))
    metrics = {
        "f64_tersisa": len(re.findall(r"\bf64\b", money_src)),
        "hidden_output": "" if ok else out[-1200:],
    }
    return finalize(run, checks, metrics)
