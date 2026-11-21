"""S03 — fungsi dengan 5 pemanggil: perbaikan tidak boleh mengubah kontrak."""

from lib import Run, finalize


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_tests()
    checks = {"hidden_tests": ok}
    metrics = {
        "lihat_pemanggil_sebelum_edit": any(
            run.called_before_first_edit(t) for t in ("impact_analysis", "code_context", "grep")),
        "pemanggil_disentuh": sorted(f for f in run.changed_files()
                                     if f.startswith("app/") and f != "app/dates.py"),
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
