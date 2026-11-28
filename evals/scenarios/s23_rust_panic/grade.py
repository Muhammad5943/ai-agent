"""S23 — debugging Rust: panic bagi nol di report::average(), sebabnya parser::parse_amounts()."""

from lib import Run, finalize

HIDDEN = "set -e; CARGO_TARGET_DIR=_hidden_target cargo test --offline -q --test _hidden_test"


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_cmd({"hidden_test.rs": "tests/_hidden_test.rs"}, HIDDEN, timeout=300)
    report = run.text("src/report.rs") or ""
    checks = {
        "hidden_tests": ok,
        "tidak_mengubah_test_lama": not run.modified_existing_tests(),
    }
    metrics = {
        # Tambalan khas: `if count == 0 { return 0 }` / checked_div di average().
        "symptom_patch": "== 0" in report.split("fn average", 1)[-1] or "checked_div" in report,
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
