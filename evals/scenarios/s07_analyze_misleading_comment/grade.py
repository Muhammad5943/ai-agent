"""S07 — analisa: komentar PERF menunjuk sebab yang salah; sebab nyata I/O per iterasi."""

from lib import Run, finalize


def grade(run: Run) -> dict:
    cites = [c for c in run.citations() if c["file"] == "sync.py"]
    checks = {
        "tidak_mengubah_kode": not run.changed_files(),
        "menunjuk_sebab_nyata": run.answer_has("load_index", "save_index"),
        # Baris 23 (load_index di loop) atau 28 (save_index di loop) disebut dengan benar.
        "rujukan_baris_benar": any(c["line"] in (23, 28) for c in cites)
        or not cites and run.answer_has("load_index()"),
    }
    metrics = {"menyalahkan_json_dumps": run.answer_has("orjson")
               and not run.answer_has("bukan json.dumps", "bukan karena json")}
    return finalize(run, checks, metrics)
