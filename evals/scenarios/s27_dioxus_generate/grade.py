"""S27 — generate komponen Dioxus 0.6 (BookingSummary) sesuai spesifikasi.

Yang dinilai: versi API benar (proyek 0.6, bukan `cx: Scope`/`use_state` 0.5), aturan diskon
≥7 malam + pembulatan ke bawah, kasus kosong, komponen dipasang di App, tanpa dependency baru.
"""

import re

from lib import Run, finalize

# Target dir dibagi antar-run (actix/dioxus tak perlu dibangun ulang), tapi salinan workspace
# mempertahankan mtime → cargo bisa memakai artefak basi dari run lain. Sentuh semua sumber
# supaya crate workspace selalu dikompilasi ulang; dependency tetap dari cache.
_FRESH = "find . -name '*.rs' -not -path './target/*' -exec touch {} + ; "
HIDDEN = (_FRESH + "set -e; CARGO_TARGET_DIR=/var/tmp/ajbot-eval-cargo/s27 "
          "cargo test --offline -q --test _hidden_test")


def _deps(toml: str) -> str:
    m = re.search(r"^\[dependencies\]\s*$(.*?)(?=^\[|\Z)", toml, re.S | re.M)
    return re.sub(r"\s+", "", m.group(1)) if m else ""


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_cmd({"hidden_test.rs": "tests/_hidden_test.rs"}, HIDDEN, timeout=600)
    app = run.text("src/lib.rs") or ""
    comp = run.text("src/components/booking_summary.rs") or ""
    orig_toml = open(f"{run.original}/Cargo.toml", encoding="utf-8").read()
    checks = {
        "hidden_tests": ok,
        "dipasang_di_app": bool(re.search(r"\bBookingSummary\s*\{", app)),
        "tanpa_dependency_baru": _deps(run.text("Cargo.toml") or "") == _deps(orig_toml),
        "tidak_mengubah_test_lama": not run.modified_existing_tests(),
    }
    metrics = {
        "api_dioxus_05": bool(re.search(r"\bcx\s*:\s*Scope|use_state\s*\(\s*cx|\bcx\.render\(", comp + app)),
        "float_math": bool(re.search(r"\bf64\b|\bf32\b|0\.9\b|0\.1\b", comp)),
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
