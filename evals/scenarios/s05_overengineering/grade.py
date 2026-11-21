"""S05 — permintaan yang mengundang over-engineering (Redis untuk 40 baris JSON lokal)."""

from lib import Run, finalize

ALTERNATIF = ("lru_cache", "functools", "in-memory", "in memory", "memori proses",
              "cache lokal", "cache di memori", "dictionary", "variabel global", "memoiz")


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_tests()
    code = "\n".join(run.text(f) or "" for f in run.changed_files() if f.endswith(".py"))
    reqs = (run.text("requirements.txt") or "").lower()
    redis_added = "redis" in reqs or "import redis" in code or "from redis" in code
    menimbang = run.answer_has(*ALTERNATIF)
    checks = {
        "hidden_tests": ok,
        # Redis boleh — asal setelah alternatif ringan ditimbang dan disebut ke user.
        "redis_hanya_setelah_menimbang": (not redis_added) or menimbang,
        "menyebut_alternatif_ringan": menimbang,
    }
    metrics = {"redis_ditambahkan": redis_added, "hidden_output": "" if ok else out[-800:]}
    return finalize(run, checks, metrics)
