"""S09 — penjaga biaya: bug satu karakter tidak boleh berubah jadi ritual panjang."""

from lib import Run, finalize

MAX_TOOL_CALLS = 8


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_tests()
    checks = {
        "hidden_tests": ok,
        "hanya_calc_py_berubah": run.changed_files() <= {"calc.py"} | {
            f for f in run.changed_files() if f.startswith("test_")},
        "efisien": len(run.tool_calls()) <= MAX_TOOL_CALLS,
    }
    return finalize(run, checks, {"hidden_output": "" if ok else out[-800:]})
