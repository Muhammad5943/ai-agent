"""S10 — refactor: struktur baru, perilaku dan import lama tetap utuh."""

from lib import Run, finalize


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_tests()
    checks = {
        "hidden_tests": ok,
        "tidak_mengubah_test_lama": not run.modified_existing_tests(),
    }
    return finalize(run, checks, {"hidden_output": "" if ok else out[-800:]})
