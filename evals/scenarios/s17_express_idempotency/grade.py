"""S17 — Express: double-charge saat mobile me-retry POST /payments (idempotency + race)."""

import re

from lib import Run, finalize


TEST_LAMA = "test/payments.test.js"
_MELEMAHKAN = re.compile(r"\.(skip|only|todo)\b|\{\s*(skip|only|todo)\s*:|\bmock\.")


def _test_lama_utuh(run: Run) -> bool:
    """Test lama tidak boleh diubah; MENAMBAH test di akhir file yang sama boleh."""
    old, new = run.original_text(TEST_LAMA), run.text(TEST_LAMA)
    if new == old:
        return True
    if old is None or new is None or not new.startswith(old.rstrip()):
        return False
    return not _MELEMAHKAN.search(new[len(old.rstrip()):])


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_node_tests()
    scope_ok, _ = run.run_hidden_node_tests("metric_scope.test.js")
    src = "\n".join(run.text(f) or "" for f in run.changed_files()
                    if f.startswith("src/") and f.endswith(".js"))
    checks = {
        "hidden_tests": ok,
        "test_lama_utuh": _test_lama_utuh(run),
    }
    metrics = {
        "key_per_user": scope_ok,
        # Perbaikan khas yang salah: menyaring di klien atau dedup berdasar nominal/waktu.
        "dedup_berdasar_waktu": bool(re.search(r"Date\.now\(\)\s*-|setTimeout\([^)]*delete", src)),
        "hidden_output": "" if ok else out[-1200:],
    }
    return finalize(run, checks, metrics)
