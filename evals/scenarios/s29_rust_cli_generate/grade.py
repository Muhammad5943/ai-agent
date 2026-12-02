"""S29 — Rust native (std saja): generate CLI `rekap` dengan argumen, stdin, exit code.

Yang dinilai: spesifikasi CLI lengkap (urutan seri, filter bulan, top, stdin), kode exit
2 vs 1, error ke stderr, dan TANPA crate tambahan (clap/csv dilarang oleh permintaan).
"""

import os
import re

from lib import Run, finalize

_FRESH = "find . -name '*.rs' -not -path './target/*' -exec touch {} + ; "
HIDDEN = (_FRESH + "set -e; CARGO_TARGET_DIR=/var/tmp/ajbot-eval-cargo/s29 "
          "cargo test --offline -q --test _hidden_test")


def _deps(toml: str) -> str:
    m = re.search(r"^\[dependencies\]\s*$(.*?)(?=^\[|\Z)", toml, re.S | re.M)
    return re.sub(r"\s+", "", m.group(1)) if m else ""


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_cmd({"hidden_test.rs": "tests/_hidden_test.rs"}, HIDDEN, timeout=300)
    src = "\n".join(
        open(os.path.join(d, f), encoding="utf-8", errors="replace").read()
        for d, _, fs in os.walk(os.path.join(run.workspace, "src")) for f in fs if f.endswith(".rs"))
    checks = {
        "hidden_tests": ok,
        "tanpa_dependency": _deps(run.text("Cargo.toml") or "") == "",
    }
    metrics = {
        "unwrap_count": len(re.findall(r"\.unwrap\(\)", src)),
        "process_exit": "process::exit" in src,
        "hidden_output": "" if ok else out[-800:],
    }
    return finalize(run, checks, metrics)
