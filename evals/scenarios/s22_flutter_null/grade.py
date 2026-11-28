"""S22 — debugging Flutter: crash 'Null check operator' di Cart.total(), sebabnya normalizeScan()."""

from lib import Run, finalize

HIDDEN = (
    "set -e; flutter pub get --offline >/dev/null 2>&1; "
    "flutter test --no-pub test/_hidden_test.dart"
)


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_cmd({"hidden_test.dart": "test/_hidden_test.dart"}, HIDDEN, timeout=300)
    cart = run.text("lib/models/cart.dart") or ""
    checks = {
        "hidden_tests": ok,
        "tidak_mengubah_test_lama": not run.modified_existing_tests(),
    }
    metrics = {
        # Tambalan khas: `?.price ?? 0` / lewati produk null di total().
        "symptom_patch": "?.price" in cart or "== null" in cart.split("int total", 1)[-1],
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
