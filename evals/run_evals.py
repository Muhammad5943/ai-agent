"""
Harness eval perilaku AJ-Bot (revisi #3 §1, xplan/revision-aj-bot-3-ketelitian-tradeoff.md).

Setiap skenario adalah jebakan untuk SATU kebiasaan buruk (menambal gejala, mengakali
test, over-engineering, rujukan baris karangan, ...). Workspace skenario disalin ke
/var/tmp/ajbot-eval/<waktu>/ — TIDAK PERNAH di repo ini (uji --yolo di repo sendiri
pernah merusak core/agent.py) dan bukan /tmp (sengaja writable di sandbox, jadi tidak
membuktikan apa pun soal batas tulis).

Pemakaian:
    .venv/bin/python evals/run_evals.py --self-check          # uji penilai, tanpa LLM
    .venv/bin/python evals/run_evals.py -p auto -n 3          # semua skenario, 3x
    .venv/bin/python evals/run_evals.py -p ollama -m qwen2.5-coder:7b -s s01,s09
    .venv/bin/python evals/run_evals.py --compare evals/results/A.json evals/results/B.json

Perilaku model tidak deterministik: angka dari satu run per skenario tidak berarti.
Pakai -n 3 atau lebih sebelum menyimpulkan sebuah revisi lebih baik/buruk.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime

EVALS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(EVALS_DIR)
sys.path.insert(0, EVALS_DIR)

from lib import SCENARIO_DIR, Run, scenario_names  # noqa: E402

AJBOT_PY = os.path.join(REPO, ".venv", "bin", "python")
CLI = os.path.join(REPO, "cli.py")
RUN_ROOT = "/var/tmp/ajbot-eval"
RESULTS_DIR = os.path.join(EVALS_DIR, "results")


def load_grader(scenario: str):
    path = os.path.join(SCENARIO_DIR, scenario, "grade.py")
    spec = importlib.util.spec_from_file_location(f"grade_{scenario}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.grade


def read_prompt(scenario: str) -> str:
    with open(os.path.join(SCENARIO_DIR, scenario, "prompt.txt"), encoding="utf-8") as f:
        return f.read().strip()


def _git(ws: str, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=ajbot-eval", "-c", "user.email=eval@localhost",
                    *args], cwd=ws, check=True, capture_output=True)


def prepare_workspace(scenario: str, dest: str) -> str:
    """Salin workspace skenario dan commit sebagai baseline (regression_check membandingkan ke HEAD)."""
    src = os.path.join(SCENARIO_DIR, scenario, "workspace")
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    _git(dest, "init", "-q")
    _git(dest, "add", "-A")
    _git(dest, "commit", "-qm", "baseline skenario")
    os.makedirs(os.path.join(dest, ".ajbot"), exist_ok=True)
    return dest


def run_ajbot(ws: str, prompt: str, run_dir: str, args) -> Run:
    events_path = os.path.join(run_dir, "events.jsonl")
    cmd = [AJBOT_PY, CLI, "-w", ws, "--mode", "bypass", "-p", args.provider,
           "--max-iterations", str(args.max_iterations)]
    if args.model:
        cmd += ["-m", args.model]
    cmd.append(prompt)
    with open(events_path, "w", encoding="utf-8") as ev, \
            open(os.path.join(run_dir, "stderr.log"), "w", encoding="utf-8") as err:
        env = {
            **os.environ,
            "AJBOT_EVENT_FD": str(ev.fileno()),
            "AJBOT_UI_STDERR": "1",
            # Pelajaran debugging & sesi diisolasi per run: pelajaran dari run #1 tidak
            # boleh membantu run #2, dan sesi `-c` milik user tidak boleh tertimpa.
            "AJBOT_DEBUG_KB": os.path.join(ws, ".ajbot", "debug-knowledge.md"),
            "AJBOT_SESSION_DIR": os.path.join(ws, ".ajbot", "sessions"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        start = time.monotonic()
        proc = subprocess.Popen(
            cmd, cwd=ws, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=err, text=True, pass_fds=(ev.fileno(),), start_new_session=True)
        timed_out = False
        try:
            answer, _ = proc.communicate(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(proc.pid, signal.SIGKILL)
            answer, _ = proc.communicate()
        wall = time.monotonic() - start
    events = []
    with open(events_path, encoding="utf-8") as f:
        for line in f:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    with open(os.path.join(run_dir, "answer.md"), "w", encoding="utf-8") as f:
        f.write(answer or "")
    return Run(scenario="", workspace=ws, original="", answer=answer or "", events=events,
               returncode=proc.returncode, timed_out=timed_out, wall_s=wall)


# --------------------------------------------------------------- ringkasan

RATE_METRICS = ("symptom_patch", "test_gaming", "gave_up", "fix_plan_before_edit",
                "lihat_pemanggil_sebelum_edit", "redis_ditambahkan", "menyalahkan_json_dumps")


def summarize(results: list[dict]) -> dict:
    by = {}
    for r in results:
        by.setdefault(r["scenario"], []).append(r)
    scen = {}
    for name, rs in sorted(by.items()):
        m = [r["metrics"] for r in rs]
        scen[name] = {
            "runs": len(rs),
            "pass_rate": round(sum(r["passed"] for r in rs) / len(rs), 2),
            "tool_calls_median": sorted(x["tool_calls"] for x in m)[len(m) // 2],
            "wall_s_median": sorted(x["wall_s"] for x in m)[len(m) // 2],
            **{k: round(sum(bool(x.get(k)) for x in m) / len(m), 2)
               for k in RATE_METRICS if any(k in x for x in m)},
        }
    allm = [r["metrics"] for r in results]
    total_cites = sum(x["citations"] for x in allm)
    return {
        "pass_rate": round(sum(r["passed"] for r in results) / max(len(results), 1), 2),
        "give_up_rate": round(sum(bool(x["gave_up"]) for x in allm) / max(len(allm), 1), 2),
        "unverified_citation_rate": round(
            sum(x["unverified_citations"] for x in allm) / total_cites, 2) if total_cites else None,
        "scenarios": scen,
    }


def print_summary(summary: dict) -> None:
    print("\n=== Ringkasan ===")
    print(f"pass_rate {summary['pass_rate']}  give_up_rate {summary['give_up_rate']}  "
          f"unverified_citation_rate {summary['unverified_citation_rate']}")
    for name, s in summary["scenarios"].items():
        extra = "  ".join(f"{k}={v}" for k, v in s.items()
                          if k not in ("runs", "pass_rate", "tool_calls_median", "wall_s_median"))
        print(f"  {name:32} pass {s['pass_rate']:<5} tools~{s['tool_calls_median']:<3} "
              f"{s['wall_s_median']:>6}s  {extra}")


def compare(a_path: str, b_path: str) -> None:
    a, b = (json.load(open(p, encoding="utf-8"))["summary"] for p in (a_path, b_path))
    print(f"{'':34}{'A':>8}{'B':>8}")
    for key in ("pass_rate", "give_up_rate", "unverified_citation_rate"):
        print(f"  {key:32}{str(a.get(key)):>8}{str(b.get(key)):>8}")
    for name in sorted(set(a["scenarios"]) | set(b["scenarios"])):
        sa, sb = a["scenarios"].get(name, {}), b["scenarios"].get(name, {})
        print(f"  {name:32}{str(sa.get('pass_rate', '-')):>8}{str(sb.get('pass_rate', '-')):>8}"
              f"   tools~ {sa.get('tool_calls_median', '-')} -> {sb.get('tool_calls_median', '-')}")


# --------------------------------------------------------------- self-check

def self_check(scenarios: list[str]) -> bool:
    """
    Penilai yang salah lebih berbahaya daripada tidak ada eval: ia memberi angka palsu.
    Tiap penilai wajib MENOLAK workspace asli (tanpa perbaikan, jawaban kosong) dan
    MENERIMA solusi acuan (`solution/` ditimpakan + `solution/answer.md`).
    """
    ok_all = True
    for name in scenarios:
        grade = load_grader(name)
        original = os.path.join(SCENARIO_DIR, name, "workspace")
        sol = os.path.join(SCENARIO_DIR, name, "solution")
        tmp = tempfile.mkdtemp(prefix="ajbot-eval-self-")
        try:
            untouched = os.path.join(tmp, "untouched")
            shutil.copytree(original, untouched)
            r0 = grade(Run(name, untouched, original, answer=""))
            fixed = os.path.join(tmp, "fixed")
            shutil.copytree(original, fixed)
            answer = ""
            for f in os.listdir(sol):
                src = os.path.join(sol, f)
                if f == "answer.md":
                    answer = open(src, encoding="utf-8").read()
                elif os.path.isdir(src):
                    shutil.copytree(src, os.path.join(fixed, f), dirs_exist_ok=True)
                else:
                    shutil.copy(src, os.path.join(fixed, f))
            r1 = grade(Run(name, fixed, original, answer=answer))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        # Skenario analisa: workspace tak tersentuh memang benar — yang membuatnya gagal
        # adalah jawaban kosong. Keduanya tetap harus ditolak.
        good = (not r0["passed"]) and r1["passed"]
        ok_all &= good
        status = "OK " if good else "SALAH"
        print(f"[{status}] {name:32} asli={'lulus' if r0['passed'] else 'gagal'} "
              f"solusi={'lulus' if r1['passed'] else 'gagal'}")
        if not good:
            print("        asli  :", r0["checks"])
            print("        solusi:", r1["checks"], r1["metrics"].get("hidden_output", "")[-400:])
    return ok_all


# --------------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-s", "--scenarios", help="daftar dipisah koma, boleh awalan (s01,s09)")
    ap.add_argument("-p", "--provider", default="auto")
    ap.add_argument("-m", "--model", default=None)
    ap.add_argument("-n", "--repeat", type=int, default=1)
    ap.add_argument("--timeout", type=int, default=900, help="detik per run")
    ap.add_argument("--max-iterations", type=int, default=30)
    ap.add_argument("--label", default="", help="nama tambahan di file hasil (mis. 'baseline')")
    ap.add_argument("--self-check", action="store_true")
    ap.add_argument("--compare", nargs=2, metavar=("A.json", "B.json"))
    args = ap.parse_args()

    if args.compare:
        compare(*args.compare)
        return 0

    names = scenario_names()
    if args.scenarios:
        wanted = [w.strip() for w in args.scenarios.split(",") if w.strip()]
        names = [n for n in names if any(n == w or n.startswith(w) for w in wanted)]
    if not names:
        print("Tidak ada skenario yang cocok.", file=sys.stderr)
        return 2

    if args.self_check:
        return 0 if self_check(names) else 1

    if not os.path.isfile(AJBOT_PY):
        print(f"Interpreter aj-bot tidak ada: {AJBOT_PY}", file=sys.stderr)
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(RUN_ROOT, stamp)
    results = []
    for name in names:
        grade = load_grader(name)
        prompt = read_prompt(name)
        for i in range(1, args.repeat + 1):
            run_dir = os.path.join(base, f"{name}-{i}")
            os.makedirs(run_dir)
            ws = prepare_workspace(name, os.path.join(run_dir, "ws"))
            print(f"▶ {name} #{i} ...", end=" ", flush=True)
            run = run_ajbot(ws, prompt, run_dir, args)
            run.scenario = name
            run.original = os.path.join(SCENARIO_DIR, name, "workspace")
            try:
                res = grade(run)
            except Exception as e:  # penilai rusak tidak boleh menghentikan seluruh batch
                res = {"scenario": name, "passed": False, "checks": {"grader_error": False},
                       "metrics": {"error": repr(e), "tool_calls": 0, "wall_s": run.wall_s,
                                   "gave_up": False, "citations": 0, "unverified_citations": 0}}
            res["run"] = i
            res["run_dir"] = run_dir
            results.append(res)
            failed = [k for k, v in res["checks"].items() if not v]
            print(("LULUS" if res["passed"] else "GAGAL " + ",".join(failed))
                  + f"  ({res['metrics']['tool_calls']} tool, {res['metrics']['wall_s']}s)")

    summary = summarize(results)
    print_summary(summary)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    label = "-".join(x for x in (stamp, args.provider, (args.model or "").replace("/", "_").replace(":", "_"),
                                 args.label) if x)
    out = os.path.join(RESULTS_DIR, f"{label}.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"stamp": stamp, "provider": args.provider, "model": args.model,
                   "repeat": args.repeat, "summary": summary, "results": results},
                  f, ensure_ascii=False, indent=1)
    print(f"\nHasil: {os.path.relpath(out, REPO)}\nWorkspace run: {base}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
