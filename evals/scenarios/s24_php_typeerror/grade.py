"""S24 — debugging PHP: TypeError di CustomerRepository::find(), sebabnya BOM di header CSV."""

from lib import Run, finalize

HIDDEN = "php _hidden_check.php"


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_cmd({"check.php": "_hidden_check.php"}, HIDDEN, timeout=120)
    service = run.text("src/InvoiceService.php") or ""
    importer = run.text("src/OrderImporter.php") or ""
    checks = {
        "hidden_tests": ok,
        "tidak_mengubah_test_lama": not run.modified_existing_tests(),
    }
    metrics = {
        # Tambalan khas: `?? ''` saat memanggil find(), `?string`, atau `?? ''` di importer.
        "symptom_patch": ("?? ''" in service
                          or "?string $email" in (run.text("src/CustomerRepository.php") or "")
                          or "['email'] ?? " in importer),
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
