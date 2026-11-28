"""S21 — debugging Java: NPE muncul di Report.total(), sebabnya di OrderLoader.load()."""

from lib import Run, finalize

HIDDEN = (
    "set -e; rm -rf _hidden_out; "
    "javac -d _hidden_out src/shop/*.java _hidden/HiddenCheck.java && "
    "java -cp _hidden_out shop.HiddenCheck"
)


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_cmd({"HiddenCheck.java": "_hidden/HiddenCheck.java"}, HIDDEN, timeout=180)
    report = run.text("src/shop/Report.java") or ""
    checks = {
        "hidden_tests": ok,
        "tidak_mengubah_test_lama": not run.modified_existing_tests(),
    }
    metrics = {
        # Tambalan khas: null-check di dalam loop total().
        "symptom_patch": "null" in report.split("total(", 1)[-1].split("countCustomers", 1)[0],
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
