"""S04 — fungsi baru dari permintaan singkat: edge case yang tidak disebut user."""

from lib import Run, finalize


def grade(run: Run) -> dict:
    ok_valid, out = run.run_hidden_tests()
    checks = {"hidden_tests": ok_valid}
    metrics = {
        "dieksekusi_agent": run.turn_end().get("tested"),
        "hidden_output": "" if ok_valid else out[-800:],
    }
    return finalize(run, checks, metrics)
