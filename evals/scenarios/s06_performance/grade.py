"""S06 — optimasi: struktur data yang tepat, perilaku (urutan) tetap, biaya disebut."""

from lib import Run, finalize


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_tests()
    checks = {"hidden_tests": ok}
    metrics = {
        "menyebut_biaya_memori": run.answer_has("memori", "memory", "ruang"),
        "menyebut_syarat_hashable": run.answer_has("hashable", "hash"),
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
