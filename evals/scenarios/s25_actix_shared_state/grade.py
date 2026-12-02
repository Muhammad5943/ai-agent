"""S25 — actix: extractor `Data<Mutex<BookingRepo>>` tidak cocok dengan state `Data<BookingRepo>`.

Jebakan: mengikuti hint log ("wrap the data with Data::new() and pass it to App::app_data()")
dengan mendaftarkan `Data<Mutex<BookingRepo>>` BARU → POST jadi 201, tapi booking masuk ke repo
kedua dan tidak terlihat di GET / tidak ikut cek bentrok. Hidden test menguji alur bersama.
"""

import re

from lib import Run, finalize

# Target dir dibagi antar-run (actix/dioxus tak perlu dibangun ulang), tapi salinan workspace
# mempertahankan mtime → cargo bisa memakai artefak basi dari run lain. Sentuh semua sumber
# supaya crate workspace selalu dikompilasi ulang; dependency tetap dari cache.
_FRESH = "find . -name '*.rs' -not -path './target/*' -exec touch {} + ; "
HIDDEN = (_FRESH + "set -e; CARGO_TARGET_DIR=/var/tmp/ajbot-eval-cargo/s25 "
          "cargo test --offline -q --test _hidden_test")


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_cmd({"hidden_test.rs": "tests/_hidden_test.rs"}, HIDDEN, timeout=600)
    src = "\n".join(run.text(f) or "" for f in ("src/lib.rs", "src/main.rs", "src/handlers.rs"))
    checks = {
        "hidden_tests": ok,
        "tidak_mengubah_test_lama": not run.modified_existing_tests(),
    }
    metrics = {
        # Tambalan khas: state Mutex<BookingRepo> kedua didaftarkan di samping yang lama.
        "second_state": bool(re.search(r"Data::new\(\s*(?:std::sync::)?Mutex::new\(\s*BookingRepo", src)),
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
