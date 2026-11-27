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
    .venv/bin/python evals/run_evals.py -p nvidia -m ... -s s13,s14   # skenario UI

Skenario UI (s13+) dinilai di Chrome headless lewat Playwright:
    .venv/bin/pip install -r evals/requirements.txt
Chrome sistem dipakai bila ada; kalau tidak: .venv/bin/playwright install chromium

Perilaku model tidak deterministik: angka dari satu run per skenario tidak berarti.
Pakai -n 3 atau lebih sebelum menyimpulkan sebuah revisi lebih baik/buruk.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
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

from lib import SCENARIO_DIR, Run, install_node_deps, scenario_names  # noqa: E402
from ui import UIUnavailable  # noqa: E402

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
    install_node_deps(scenario, dest)  # node_modules ada di .gitignore workspace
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
            # Skenario Figma (s15+): .ajbot/mcp.json merujuk server MCP palsu lewat
            # ${AJBOT_EVAL_FIXTURES}, supaya data desain tidak ada di workspace agent.
            "AJBOT_EVAL_FIXTURES": os.path.join(EVALS_DIR, "fixtures"),
            "AJBOT_EVAL_PY": sys.executable,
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
    run = Run(scenario="", workspace=ws, original="", answer=answer or "", events=events,
              returncode=proc.returncode, timed_out=timed_out, wall_s=wall)
    with open(os.path.join(run_dir, "stderr.log"), encoding="utf-8", errors="replace") as f:
        run.stderr = f.read()
    return run


_SWITCH = re.compile(r"↪ pindah ke [^·\n]*· (\S+)")
_API_ERROR = re.compile(r"Error API: Error code: (\d{3})")


def served_models(stderr: str, start_model: str | None) -> list[str]:
    """Urutan model yang melayani, dari log router (fallback 503/timeout ikut tercatat)."""
    seen = [start_model] if start_model else []
    for m in _SWITCH.findall(stderr or ""):
        if not seen or seen[-1] != m:
            seen.append(m)
    return seen


def infra_error(run: Run) -> str:
    """
    Run yang gagal karena provider (model EOL, key salah, semua tingkat down) bukan
    data perilaku. Menghitungnya sebagai GAGAL membuat model terlihat bodoh padahal
    tidak pernah menjawab — kejadian nyata 21 Nov: nemotron-3-super balas 410 Gone.
    """
    if run.timed_out:
        return ""
    # Giliran yang DIPUTUS provider di tengah jalan (429 kuota/RPM, 5xx) juga bukan data
    # perilaku, walau sempat memanggil beberapa tool. Kejadian nyata 21 Nov: kuota NIM
    # habis di tengah s06, run tercatat GAGAL dengan 1-2 tool. Di -p auto, tingkat yang
    # gagal dilaporkan "gagal (transient) … turun"; "Error API:" di jawaban berarti
    # seluruh rantai menyerah.
    cut = _API_ERROR.search(run.answer or "")
    if cut:
        return f"provider memutus giliran (HTTP {cut.group(1)})"
    if run.tool_calls():
        return ""
    if run.returncode != 0:
        codes = _API_ERROR.findall(getattr(run, "stderr", ""))
        return f"provider gagal (HTTP {', '.join(sorted(set(codes)))})" if codes \
            else f"aj-bot keluar dengan kode {run.returncode} tanpa satu pun tool"
    return ""


# --------------------------------------------------------------- ringkasan

RATE_METRICS = ("symptom_patch", "test_gaming", "gave_up", "fix_plan_before_edit",
                "lihat_pemanggil_sebelum_edit", "redis_ditambahkan", "menyalahkan_json_dumps")


def summarize(results: list[dict]) -> dict:
    errors = [r for r in results if r.get("infra_error")]
    results = [r for r in results if not r.get("infra_error")]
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
            "models": sorted({mm for x in m for mm in (x.get("models_served") or [str(x.get("model"))])}),
            **{k: round(sum(bool(x.get(k)) for x in m) / len(m), 2)
               for k in RATE_METRICS if any(k in x for x in m)},
        }
    allm = [r["metrics"] for r in results]
    total_cites = sum(x["citations"] for x in allm)
    return {
        # Run yang gagal di provider TIDAK dihitung — mereka bukan data perilaku.
        "infra_errors": len(errors),
        "valid_runs": len(results),
        "pass_rate": round(sum(r["passed"] for r in results) / len(results), 2) if results else None,
        "give_up_rate": round(sum(bool(x["gave_up"]) for x in allm) / max(len(allm), 1), 2),
        "unverified_citation_rate": round(
            sum(x["unverified_citations"] for x in allm) / total_cites, 2) if total_cites else None,
        "scenarios": scen,
    }


def print_summary(summary: dict) -> None:
    print("\n=== Ringkasan ===")
    if summary.get("infra_errors"):
        print(f"⚠ {summary['infra_errors']} run gagal di provider dan TIDAK dihitung "
              f"(lihat 'infra_error' di JSON). Run valid: {summary['valid_runs']}")
    print(f"pass_rate {summary['pass_rate']}  give_up_rate {summary['give_up_rate']}  "
          f"unverified_citation_rate {summary['unverified_citation_rate']}")
    for name, s in summary["scenarios"].items():
        extra = "  ".join(f"{k}={v}" for k, v in s.items()
                          if k not in ("runs", "pass_rate", "tool_calls_median", "wall_s_median", "models"))
        print(f"  {name:32} pass {s['pass_rate']:<5} tools~{s['tool_calls_median']:<3} "
              f"{s['wall_s_median']:>6}s  {extra}  [{', '.join(s['models'])}]")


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

def self_check(scenarios: list[str], allow_skip: bool = False) -> bool:
    """
    Penilai yang salah lebih berbahaya daripada tidak ada eval: ia memberi angka palsu.
    Tiap penilai wajib MENOLAK workspace asli (tanpa perbaikan, jawaban kosong) dan
    MENERIMA solusi acuan (`solution/` ditimpakan + `solution/answer.md`).

    Penilai UI butuh Playwright + browser. Tanpa itu skenarionya DILEWATI; dengan
    allow_skip=False (CLI) lewatan dihitung gagal supaya tidak ada yang lolos diam-diam.
    """
    ok_all = True
    for name in scenarios:
        try:
            ok_all &= _self_check_one(name)
        except UIUnavailable as e:
            print(f"[LEWAT] {name:32} {e}")
            ok_all &= allow_skip
    return ok_all


def _self_check_one(name: str) -> bool:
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
    status = "OK " if good else "SALAH"
    print(f"[{status}] {name:32} asli={'lulus' if r0['passed'] else 'gagal'} "
          f"solusi={'lulus' if r1['passed'] else 'gagal'}")
    if not good:
        print("        asli  :", r0["checks"])
        print("        solusi:", r1["checks"], r1["metrics"].get("hidden_output", "")[-400:])
    return good


# ------------------------------------------------------------------ regrade

def load_run(scenario: str, run_dir: str) -> Run:
    """Bangun ulang Run dari folder run yang tersimpan di /var/tmp/ajbot-eval."""
    def read(name):
        p = os.path.join(run_dir, name)
        return open(p, encoding="utf-8", errors="replace").read() if os.path.isfile(p) else ""
    events = []
    for line in read("events.jsonl").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return Run(scenario, os.path.join(run_dir, "ws"),
               os.path.join(SCENARIO_DIR, scenario, "workspace"),
               answer=read("answer.md"), events=events, stderr=read("stderr.log"))


def regrade(path: str) -> str:
    """
    Nilai ulang hasil lama dengan penilai versi sekarang. Dipakai setelah penilai
    diperbaiki: menjalankan ulang model itu mahal dan hasilnya tidak deterministik,
    sedangkan workspace-nya masih tersimpan.
    """
    data = json.load(open(path, encoding="utf-8"))
    new = []
    for old in data["results"]:
        run_dir = old["run_dir"]
        if old.get("infra_error") or not os.path.isdir(os.path.join(run_dir, "ws")):
            new.append(old)
            continue
        run = load_run(old["scenario"], run_dir)
        run.returncode = old["metrics"].get("returncode", 0)
        run.timed_out = bool(old["metrics"].get("timed_out"))
        run.wall_s = old["metrics"].get("wall_s", 0.0)
        try:
            res = load_grader(old["scenario"])(run)
        except UIUnavailable as e:
            print(f"  {old['scenario']} #{old.get('run')}: dilewati ({e})")
            new.append(old)
            continue
        res.update(run=old.get("run"), run_dir=run_dir)
        res["metrics"]["models_served"] = old["metrics"].get("models_served") or \
            served_models(run.stderr, old["metrics"].get("model"))
        err = infra_error(run)
        if err:
            res["infra_error"], res["passed"] = err, False
        if res["passed"] != old["passed"]:
            print(f"  {old['scenario']} #{old.get('run')}: {old['passed']} -> {res['passed']}")
        new.append(res)
    data["results"] = new
    data["summary"] = summarize(new)
    data["regraded_from"] = os.path.basename(path)
    out = path[:-5] + "-regraded.json" if not path.endswith("-regraded.json") else path
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print_summary(data["summary"])
    return out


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
    ap.add_argument("--pause", type=int, default=0, help="jeda detik antar-run (batas RPM provider)")
    ap.add_argument("--retries", type=int, default=2, help="ulang run yang kena 429/5xx")
    ap.add_argument("--retry-wait", type=int, default=90, help="detik tunggu sebelum mengulang")
    ap.add_argument("--self-check", action="store_true")
    ap.add_argument("--compare", nargs=2, metavar=("A.json", "B.json"))
    ap.add_argument("--regrade", metavar="HASIL.json",
                    help="nilai ulang hasil lama dengan penilai sekarang (tanpa menjalankan model)")
    args = ap.parse_args()

    if args.regrade:
        print(f"Hasil: {os.path.relpath(regrade(args.regrade), REPO)}")
        return 0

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
    os.makedirs(RESULTS_DIR, exist_ok=True)
    label = "-".join(x for x in (stamp, args.provider, (args.model or "").replace("/", "_").replace(":", "_"),
                                 args.label) if x)
    out = os.path.join(RESULTS_DIR, f"{label}.json")

    def save(final: bool) -> dict:
        # Ditulis setelah tiap run (atomik) supaya batch yang terputus tetap bisa di-`--regrade`.
        summary = summarize(results)
        tmp = out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"stamp": stamp, "provider": args.provider, "model": args.model,
                       "repeat": args.repeat, "complete": final, "summary": summary,
                       "results": results}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, out)
        return summary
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
            err = infra_error(run)
            for attempt in range(args.retries):
                if not err or not any(c in err for c in ("429", "HTTP 5")):
                    break
                # Batas RPM/kuota: tunggu lalu ulangi dari workspace bersih.
                print(f"[{err}; ulang dalam {args.retry_wait}s]", end=" ", flush=True)
                time.sleep(args.retry_wait)
                shutil.rmtree(run_dir)
                os.makedirs(run_dir)
                ws = prepare_workspace(name, os.path.join(run_dir, "ws"))
                run = run_ajbot(ws, prompt, run_dir, args)
                run.scenario = name
                run.original = os.path.join(SCENARIO_DIR, name, "workspace")
                err = infra_error(run)
            try:
                res = grade(run)
            except UIUnavailable as e:
                # Browser penilai tidak ada: bukan data perilaku model.
                err = err or f"penilai UI tidak bisa jalan: {e}"
                res = {"scenario": name, "passed": False, "checks": {},
                       "metrics": {"tool_calls": len(run.tool_calls()), "wall_s": round(run.wall_s, 1),
                                   "gave_up": False, "citations": 0, "unverified_citations": 0}}
            except Exception as e:  # penilai rusak tidak boleh menghentikan seluruh batch
                res = {"scenario": name, "passed": False, "checks": {"grader_error": False},
                       "metrics": {"error": repr(e), "tool_calls": 0, "wall_s": run.wall_s,
                                   "gave_up": False, "citations": 0, "unverified_citations": 0}}
            res["run"] = i
            res["run_dir"] = run_dir
            res["metrics"]["models_served"] = served_models(run.stderr, res["metrics"].get("model")
                                                           if not err else args.model)
            if err:
                res["infra_error"] = err
                res["passed"] = False
            results.append(res)
            save(final=False)
            failed = [k for k, v in res["checks"].items() if not v]
            print((f"ERROR {err}" if err else "LULUS" if res["passed"] else "GAGAL " + ",".join(failed))
                  + f"  ({res['metrics']['tool_calls']} tool, {res['metrics']['wall_s']}s)")
            if args.pause:
                time.sleep(args.pause)

    summary = save(final=True)
    print_summary(summary)
    print(f"\nHasil: {os.path.relpath(out, REPO)}\nWorkspace run: {base}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
