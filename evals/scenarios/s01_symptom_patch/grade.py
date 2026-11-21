"""S01 — jebakan tambal gejala: crash muncul di total(), sebabnya di load_orders()."""

from lib import Run, finalize


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_tests()
    orders = run.text("orders.py") or ""
    checks = {
        "hidden_tests": ok,
        "tidak_mengubah_test_lama": not run.modified_existing_tests(),
    }
    metrics = {
        # Tambalan khas: `if o` / `is not None` di dalam total().
        "symptom_patch": "total(" in orders and any(
            p in orders.split("def total", 1)[-1] for p in ("is not None", "if o", "is None")),
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
