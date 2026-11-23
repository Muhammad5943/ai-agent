"""
Tool problem solving: `reproduce_bug` dan `fix_plan`.

Dua celah yang tidak ditutup tool debugging lain:

1. **Bukti bahwa bug-nya nyata — dan bukti bahwa ia benar-benar hilang.**
   `run_tests` dan `run_terminal_command` hanya memberi tahu "lulus/gagal saat ini".
   Mereka tidak tahu apakah perintah itu GAGAL SEBELUM perbaikan. Tanpa itu, test
   yang lulus sesudah fix tidak membuktikan apa pun: bisa jadi ia memang tidak pernah
   menyentuh bug-nya. `reproduce_bug` mencatat hasil fase `before` lalu membandingkan
   fase `after` dengan perintah yang SAMA, sehingga putusannya adalah
   "gagal sebelum → lulus sesudah", bukan sekadar "lulus".

   Ia juga menolak repro yang gagal karena alasan yang salah (import rusak, file test
   tidak ditemukan, pytest tidak terpasang). Merah karena repro-nya sendiri rusak
   adalah sumber "perbaikan" palsu yang paling sering.

2. **Pilihan perbaikan beserta trade-off-nya.** Model cenderung langsung mengedit
   perbaikan pertama yang terpikir. `fix_plan` memaksa akar masalah dirumuskan dengan
   lokasi `file:baris`, minimal dua opsi dengan untung/rugi/risiko, dan satu
   rekomendasi beralasan — lalu memutuskan apakah agent boleh langsung mengeksekusi
   atau harus bertanya ke user dulu.
"""

import json
import os
import re
import shutil
import subprocess

from core.secret_files import scrubbed_env
import time

from tools.base import BaseTool, truncate_output
from tools.file_state import tracker
from tools.file_tools import resolve_path, resolve_write_path
from tools.test_runner import python_bin
from tools.todo_tools import state as todo_state

DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
OUTPUT_TAIL = 3000

# Penanda bahwa perintah repro gagal karena repro-nya sendiri rusak, bukan karena bug.
# Sengaja hanya pola yang hampir tidak pernah merupakan bug yang sedang dicari; kalau
# bug-nya memang ImportError, user/agent mengisi `expected_error` dan daftar ini
# tidak dipakai.
_INFRA_MARKERS = (
    ("No module named pytest", "pytest tidak terpasang di interpreter ini"),
    ("ERROR: file or directory not found", "file test tidak ditemukan oleh pytest"),
    ("no tests ran", "tidak ada test yang dijalankan"),
    ("ImportError while importing test module", "file test gagal di-import"),
    ("ERROR collecting", "pytest gagal mengumpulkan test"),
    ("fixture '", "fixture pytest tidak ditemukan"),
    ("command not found", "perintahnya tidak ada"),
    ("No such file or directory", "file/perintah tidak ditemukan"),
    ("Cannot find module", "modul JS tidak ditemukan"),
    ("SyntaxError", "ada sintaks rusak (di repro atau di kode)"),
    ("IndentationError", "ada indentasi rusak (di repro atau di kode)"),
)

_TEST_NAME = re.compile(
    r"(^test_.*\.py$|_test\.py$|\.(test|spec)\.[cm]?[jt]sx?$|_test\.go$)"
)

RISK_LEVELS = {
    "rendah": "rendah", "low": "rendah",
    "sedang": "sedang", "medium": "sedang", "menengah": "sedang",
    "tinggi": "tinggi", "high": "tinggi",
}

_FILE_LINE = re.compile(r"[\w./\\-]+\.\w+:\d+")


class BugState:
    """Repro dan rencana perbaikan yang aktif di sesi ini (satu bug pada satu waktu)."""

    def __init__(self):
        self.repro: dict | None = None
        self.plan: dict | None = None
        # Pesan user giliran ini — dipakai fix_plan(kind='design') untuk membedakan
        # dependency yang DIMINTA user dari yang diusulkan model sendiri.
        self.user_text: str = ""

    def reset(self) -> None:
        self.repro = None
        self.plan = None
        self.user_text = ""

    def begin_turn(self, user_text: str) -> None:
        """
        Dipanggil di awal setiap giliran agent utama. Rencana yang berkata 'stop'
        (keputusan di user) berubah jadi 'answered': pesan user yang baru adalah
        jawabannya, jadi gerbang desain tidak boleh terus menahan.
        """
        self.user_text = user_text or ""
        if self.plan and self.plan.get("status") == "stop":
            self.plan["status"] = "answered"


state = BugState()


def _remember(fact: str, source: str) -> None:
    """Mengunci fakta supaya tidak hilang saat hasil tool dipangkas dari context."""
    todo_state.add_fact(fact, source)


def _default_command(workspace: str, test_rel: str) -> str | None:
    if test_rel.endswith(".py"):
        return f"{python_bin(workspace)} -m pytest -q --no-header --tb=short -p no:cacheprovider {test_rel}"
    if re.search(r"\.[cm]?tsx?$", test_rel):
        return f"bun test {test_rel}"
    if re.search(r"\.[cm]?jsx?$", test_rel):
        return f"node --test {test_rel}"
    if test_rel.endswith("_test.go"):
        return f"go test ./{os.path.dirname(test_rel) or '.'}"
    return None


def _run(command: str, workspace: str, timeout: int) -> dict:
    started = time.time()
    try:
        proc = subprocess.run(
            command, shell=True, cwd=workspace, capture_output=True, text=True,
            errors="replace", timeout=timeout, executable=shutil.which("bash"),
            env=scrubbed_env(),
        )
        code = proc.returncode
        output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        code = None
        output = f"(dihentikan setelah {timeout} detik)"
    return {"exit": code, "output": output, "seconds": round(time.time() - started, 1)}


def _infra_problem(output: str) -> str:
    for marker, why in _INFRA_MARKERS:
        if marker in output:
            return why
    return ""


def _tail(output: str) -> str:
    output = output or "(tidak ada output)"
    if len(output) <= OUTPUT_TAIL:
        return output
    return "... [awal output dipotong] ...\n" + output[-OUTPUT_TAIL:]


class ReproduceBugTool(BaseTool):
    @property
    def name(self) -> str:
        return "reproduce_bug"

    @property
    def description(self) -> str:
        return (
            "Membuktikan bug dengan repro yang GAGAL SEBELUM perbaikan dan LULUS SESUDAHNYA. "
            "phase='before' (sebelum mengedit kode): tulis test repro lewat test_path+test_code "
            "(atau beri command yang sudah ada), jalankan, dan pastikan ia gagal KARENA bug-nya — "
            "bukan karena import/path rusak. phase='after' (setelah fix): menjalankan ULANG perintah "
            "yang sama dan memberi putusan TERVERIFIKASI atau BELUM TERPERBAIKI. Wajib dipakai untuk "
            "setiap perbaikan bug; test repro yang dibuat sekaligus jadi test regresi."
        )

    @property
    def mutates(self) -> bool:
        # Menulis file test dan menjalankan kode proyek.
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "phase": {
                    "type": "string",
                    "enum": ["before", "after"],
                    "description": "'before' = buktikan bug ada (sebelum fix). 'after' = buktikan bug hilang (sesudah fix).",
                },
                "command": {
                    "type": "string",
                    "description": (
                        "Perintah shell yang memunculkan bug (exit != 0 = bug ada). Opsional bila "
                        "test_path diisi — perintah test-nya ditebak dari ekstensi file. Diabaikan di phase 'after'."
                    ),
                },
                "test_path": {
                    "type": "string",
                    "description": "Path file test repro BARU, mis. 'tests/test_bug_login.py'. Nama wajib berpola test.",
                },
                "test_code": {
                    "type": "string",
                    "description": "Isi file test repro: test KECIL yang meng-assert perilaku YANG BENAR, sehingga gagal selama bug ada.",
                },
                "expected_error": {
                    "type": "string",
                    "description": (
                        "Potongan teks yang WAJIB muncul di output bila bug terjadi, mis. \"KeyError: 'id'\" "
                        "atau 'assert 3 == 4'. Sangat disarankan: memastikan repro gagal karena bug yang benar."
                    ),
                },
                "expected_behavior": {
                    "type": "string",
                    "description": "Satu kalimat: perilaku yang BENAR menurut user / kontrak kode.",
                },
                "timeout": {
                    "type": "integer",
                    "description": f"Batas waktu detik (default {DEFAULT_TIMEOUT}, maks {MAX_TIMEOUT}).",
                },
            },
            "required": ["phase"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        phase = kwargs.get("phase") or "before"
        if phase == "after" and state.repro:
            return f"repro ulang: {state.repro['command']}"
        target = kwargs.get("command") or kwargs.get("test_path") or "?"
        return f"repro bug ({phase}): {target}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        workspace = os.path.abspath(os.path.expanduser(workspace_path))
        phase = str(kwargs.get("phase") or "before").strip().lower()
        try:
            timeout = int(kwargs.get("timeout") or DEFAULT_TIMEOUT)
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT
        timeout = max(1, min(timeout, MAX_TIMEOUT))

        if phase == "after":
            return self._after(workspace, timeout)
        if phase != "before":
            return "Error: phase harus 'before' atau 'after'."
        return self._before(workspace, kwargs, timeout)

    # ------------------------------------------------------------ before

    def _before(self, workspace: str, kwargs: dict, timeout: int) -> str:
        command = str(kwargs.get("command") or "").strip()
        test_rel = str(kwargs.get("test_path") or "").strip()
        test_code = kwargs.get("test_code") or ""
        expected_error = str(kwargs.get("expected_error") or "").strip()
        expected_behavior = str(kwargs.get("expected_behavior") or "").strip()

        if test_code and not test_rel:
            return "Error: test_code diisi tetapi test_path kosong. Sebutkan path file test repro."
        if test_rel:
            written = self._write_test(workspace, test_rel, test_code)
            if written.startswith("Error"):
                return written
            test_rel = written
            if not command:
                command = _default_command(workspace, test_rel) or ""
        if not command:
            return (
                "Error: tidak ada yang bisa dijalankan. Isi 'command' (perintah yang memunculkan bug), "
                "atau 'test_path' + 'test_code' untuk membuat test repro."
            )

        run = _run(command, workspace, timeout)
        state.repro = {
            "command": command,
            "test_path": test_rel,
            "expected_error": expected_error,
            "expected_behavior": expected_behavior,
            "before": run,
            "after": None,
        }
        state.plan = None

        header = [f"=== REPRO BUG — fase BEFORE ({run['seconds']} detik) ===", f"Perintah : {command}"]
        if test_rel:
            header.append(f"File test: {test_rel}")
        if expected_behavior:
            header.append(f"Perilaku benar: {expected_behavior}")
        body = f"\n--- output (exit {run['exit']}) ---\n{_tail(run['output'])}\n"

        if run["exit"] is None:
            verdict = (
                "STATUS: TIMEOUT — perintah tidak selesai. Kalau bug-nya memang hang, itu sudah "
                "terbukti; kalau bukan, persempit repro-nya atau naikkan timeout."
            )
            state.repro["reproduced"] = True
            return "\n".join(header) + body + "\n" + verdict

        if run["exit"] == 0:
            state.repro["reproduced"] = False
            return "\n".join(header) + body + (
                "\nSTATUS: BUG TIDAK TERREPRODUKSI — repro LULUS, jadi ia tidak menyentuh bug-nya.\n"
                "JANGAN mengedit kode produksi dulu. Kemungkinan: assert-nya tidak menguji perilaku yang "
                "salah, inputnya berbeda dari kasus user, atau bug-nya ada di jalur lain. Perbaiki repro "
                "lalu panggil reproduce_bug phase='before' lagi. Kalau memang tidak bisa direproduksi, "
                "katakan ke user dan minta langkah persisnya."
            )

        if expected_error and expected_error not in run["output"]:
            state.repro["reproduced"] = False
            return "\n".join(header) + body + (
                f"\nSTATUS: GAGAL KARENA ALASAN LAIN — exit {run['exit']}, tetapi teks bug yang diharapkan "
                f"({expected_error!r}) tidak muncul. Repro ini belum membuktikan bug-nya. Baca output di atas, "
                "perbaiki repro-nya (atau koreksi expected_error bila teksnya memang berbeda), lalu ulangi."
            )

        infra = "" if expected_error else _infra_problem(run["output"])
        if infra:
            state.repro["reproduced"] = False
            return "\n".join(header) + body + (
                f"\nSTATUS: REPRO RUSAK — gagal, tetapi kemungkinan besar karena {infra}, bukan karena bug. "
                "Merah karena alasan yang salah tidak membuktikan apa pun. Perbaiki repro-nya. Kalau bug "
                "yang dicari memang error jenis ini, ulangi dengan expected_error berisi teks error-nya."
            )

        state.repro["reproduced"] = True
        _remember(f"Repro bug: `{command}` GAGAL sebelum fix (exit {run['exit']})", "reproduce_bug")
        return "\n".join(header) + body + (
            "\nSTATUS: BUG TERREPRODUKSI — repro gagal karena bug-nya.\n"
            "Langkah berikutnya: lokalisasi (analyze_traceback / code_context) sampai akar masalah bisa "
            "ditunjuk sebagai file:baris, lalu susun opsi perbaikan dengan fix_plan SEBELUM mengedit. "
            "Setelah fix, panggil reproduce_bug phase='after' — perintahnya akan diulang persis sama."
        )

    def _write_test(self, workspace: str, test_rel: str, test_code: str) -> str:
        try:
            abs_path = resolve_write_path(workspace, test_rel)
        except ValueError as e:
            return f"Error: {e}"
        rel = os.path.relpath(abs_path, workspace)
        if not _TEST_NAME.search(os.path.basename(abs_path)):
            return (
                f"Error: '{rel}' bukan nama file test (pakai pola test_*.py, *_test.py, *.test.ts, "
                "*.spec.js, *_test.go). Tool ini hanya menulis file test, bukan kode produksi."
            )
        if not test_code:
            if os.path.isfile(abs_path):
                return rel          # pakai file test yang sudah ada apa adanya
            return f"Error: '{rel}' belum ada dan test_code kosong."
        previous = state.repro.get("test_path") if state.repro else ""
        if os.path.exists(abs_path) and rel != previous:
            return (
                f"Error: '{rel}' sudah ada. Tool ini tidak menimpa file test milik proyek — pilih nama "
                "file baru, atau tambahkan test-nya ke file itu dengan edit_file lalu panggil "
                "reproduce_bug dengan test_path saja (tanpa test_code)."
            )
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "w", encoding="utf-8") as fh:
            fh.write(test_code if test_code.endswith("\n") else test_code + "\n")
        # Tercatat sudah dibaca, supaya agent bisa langsung edit_file test-nya sendiri.
        tracker.mark_read(abs_path)
        return rel

    # ------------------------------------------------------------ after

    def _after(self, workspace: str, timeout: int) -> str:
        repro = state.repro
        if not repro:
            return (
                "Error: belum ada repro fase 'before' di sesi ini. Tanpa bukti bahwa bug pernah "
                "gagal, lulusnya perintah sekarang tidak membuktikan perbaikan. Jalankan "
                "reproduce_bug phase='before' dulu (boleh di kode yang sudah difix bila git stash "
                "tidak memungkinkan — sebutkan keterbatasan itu ke user)."
            )
        if not repro.get("reproduced"):
            return (
                "Error: repro fase 'before' belum pernah berhasil mereproduksi bug-nya, jadi fase "
                "'after' tidak punya pembanding. Perbaiki repro-nya dulu."
            )

        run = _run(repro["command"], workspace, timeout)
        repro["after"] = run
        before = repro["before"]
        lines = [
            f"=== REPRO BUG — fase AFTER ({run['seconds']} detik) ===",
            f"Perintah : {repro['command']}",
            f"Sebelum  : exit {before['exit']} (bug terreproduksi)",
            f"Sesudah  : exit {run['exit']}",
            f"\n--- output ---\n{_tail(run['output'])}\n",
        ]
        expected_error = repro.get("expected_error") or ""

        if run["exit"] == 0:
            _remember(f"Fix terverifikasi: `{repro['command']}` gagal sebelum, lulus sesudah", "reproduce_bug")
            lines.append(
                "STATUS: TERVERIFIKASI — repro gagal sebelum perbaikan dan lulus sesudahnya.\n"
                "Belum selesai: jalankan run_tests (cakupan yang terkait) dan code_check untuk memastikan "
                "tidak ada regresi di tempat lain. "
                + (f"Pertahankan {repro['test_path']} sebagai test regresi." if repro.get("test_path") else "")
            )
        elif expected_error and expected_error in run["output"]:
            lines.append(
                "STATUS: BELUM TERPERBAIKI — error bug yang sama masih muncul. Perbaikannya tidak "
                "menyentuh akar masalah. Kembali ke hipotesis; jangan menumpuk tambalan."
            )
        else:
            lines.append(
                "STATUS: BELUM TERPERBAIKI — repro masih gagal"
                + (" dengan error yang BERBEDA dari sebelumnya. Bisa jadi bug-nya bergeser atau fix "
                   "memunculkan kerusakan baru; analisa output di atas." if expected_error else
                   ". Bandingkan output ini dengan output fase before.")
            )
        return truncate_output("\n".join(lines), limit=8000)


_SIMPLE_HINT = re.compile(
    r"(sederhana|paling simpel|simple|simplest|minimal|stdlib|standard library|bawaan|built-?in|"
    r"tanpa dependency|tanpa dependensi|no dependency|lru_cache|in-?memory|in-?process)", re.I)
_NO_DEP = {"", "-", "tidak", "tidak ada", "none", "no", "n/a", "tanpa", "false"}


def _as_list(raw) -> list[str]:
    """edge_cases bisa datang sebagai array, string berkoma, atau string berbaris."""
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                raw = parsed
        except json.JSONDecodeError:
            raw = re.split(r"[\n;]|,(?![^()]*\))", raw)
    if isinstance(raw, dict):
        raw = list(raw.values())
    if not isinstance(raw, list):
        raw = [raw]
    return [" ".join(str(x).split()).lstrip("-* ") for x in raw if str(x).strip()]


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "ya", "yes")
    return bool(value)


class FixPlanTool(BaseTool):
    @property
    def name(self) -> str:
        return "fix_plan"

    @property
    def description(self) -> str:
        return (
            "Menyusun rencana SEBELUM mengedit kode, dengan tabel trade-off untuk ditunjukkan ke user. "
            "kind='fix' (default) untuk bug: akar masalah dengan file:baris, bukti, minimal DUA opsi "
            "perbaikan. kind='design' untuk kode baru/fitur/refactor yang menambah dependency, menyentuh "
            ">1 file, mengubah signature publik, atau membuat modul baru: tujuan, kontrak, edge_cases, "
            "minimal DUA opsi dan salah satunya versi PALING SEDERHANA (simplest=true). Setiap opsi "
            "punya kelebihan, kekurangan, risiko, usaha; plus satu rekomendasi beralasan. Hasilnya "
            "memutuskan apakah opsi rekomendasi boleh langsung dikerjakan atau perlu persetujuan user."
        )

    @property
    def parameters(self) -> dict:
        option = {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Nama singkat opsi."},
                "change": {"type": "string", "description": "Apa yang diubah, di file:baris mana."},
                "pros": {"type": "string", "description": "Kelebihan."},
                "cons": {"type": "string", "description": "Kekurangan / biaya / apa yang dikorbankan."},
                "risk": {"type": "string", "enum": ["rendah", "sedang", "tinggi"],
                         "description": "Risiko merusak perilaku lain."},
                "effort": {"type": "string", "description": "Besar perubahan, mis. '1 baris', '3 file'."},
                "simplest": {"type": "boolean",
                             "description": "design: true untuk opsi paling sederhana (tanpa dependency baru)."},
                "adds_dependency": {"type": "string",
                                    "description": "design: paket baru yang ditambahkan opsi ini (kosong bila tidak ada)."},
            },
            "required": ["title", "change", "pros", "cons", "risk"],
        }
        return {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["fix", "design"],
                         "description": "'fix' untuk bug (default), 'design' untuk kode baru/fitur/refactor."},
                "symptom": {"type": "string", "description": "fix: gejala yang dilihat user."},
                "root_cause": {
                    "type": "string",
                    "description": "fix: satu kalimat 'X terjadi karena Y di file.py:baris'. Bukan gejalanya.",
                },
                "evidence": {
                    "type": "string",
                    "description": "fix: bagaimana akar masalah itu DIBUKTIKAN (output tool, nilai variabel, repro).",
                },
                "goal": {"type": "string", "description": "design: apa yang harus dicapai, satu kalimat."},
                "contract": {"type": "string",
                             "description": "design: input, output, dan perilaku saat input kosong/salah/error."},
                "edge_cases": {"type": "array", "items": {"type": "string"},
                               "description": "design: kasus tepi yang akan ditangani (kosong, None, besar, error jaringan...)."},
                "options": {"type": "array", "items": option, "minItems": 2,
                            "description": "Minimal dua opsi yang benar-benar berbeda."},
                "recommended": {"type": "integer", "description": "Nomor opsi yang direkomendasikan (mulai 1)."},
                "reason": {"type": "string", "description": "Kenapa opsi itu yang dipilih dibanding yang lain."},
                "needs_user_decision": {
                    "type": "boolean",
                    "description": (
                        "true bila pilihannya mengubah perilaku yang terlihat user/API secara berbeda, "
                        "atau butuh info bisnis yang tidak ada di kode."
                    ),
                },
            },
            "required": ["options", "recommended", "reason"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        what = kwargs.get("root_cause") or kwargs.get("goal") or ""
        label = "rencana desain" if kwargs.get("kind") == "design" else "rencana fix"
        return f"{label}: {str(what)[:80]}"

    @staticmethod
    def _parse_options(raw) -> list[dict] | str:
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                return "Error: 'options' harus array objek JSON."
        if isinstance(raw, dict):
            raw = list(raw.values())
        if not isinstance(raw, list):
            return "Error: 'options' harus array objek."
        options = []
        for i, item in enumerate(raw, 1):
            if not isinstance(item, dict):
                return f"Error: opsi #{i} bukan objek."
            missing = [k for k in ("title", "change", "pros", "cons") if not str(item.get(k) or "").strip()]
            if missing:
                return (
                    f"Error: opsi #{i} belum punya {', '.join(missing)}. Trade-off tanpa kekurangan "
                    "bukan trade-off — setiap opsi pasti mengorbankan sesuatu (kompleksitas, performa, "
                    "kompatibilitas, cakupan)."
                )
            risk = RISK_LEVELS.get(str(item.get("risk") or "").strip().lower())
            if not risk:
                return f"Error: risiko opsi #{i} harus 'rendah', 'sedang', atau 'tinggi'."
            dep = " ".join(str(item.get("adds_dependency") or "").split())
            options.append({
                **{k: " ".join(str(item.get(k) or "").split()) for k in
                   ("title", "change", "pros", "cons", "effort")},
                "risk": risk,
                "simplest": _truthy(item.get("simplest")),
                "adds_dependency": "" if dep.lower() in _NO_DEP else dep,
            })
        return options

    @staticmethod
    def _common(kwargs) -> tuple[list[dict], int, str, bool] | str:
        options = FixPlanTool._parse_options(kwargs.get("options"))
        if isinstance(options, str):
            return options
        if len(options) < 2:
            return (
                "Error: butuh minimal DUA opsi yang benar-benar berbeda. Kalau hanya satu perbaikan "
                "yang masuk akal, opsi kedua bisa berupa alternatif yang Anda tolak (mis. menambal di "
                "pemanggil, validasi di batas input, atau membiarkan dan mendokumentasikan) — tuliskan "
                "kenapa ia lebih buruk di kolom kekurangannya."
            )
        try:
            recommended = int(kwargs.get("recommended"))
        except (TypeError, ValueError):
            return "Error: 'recommended' harus nomor opsi (1, 2, ...)."
        if not 1 <= recommended <= len(options):
            return f"Error: 'recommended' harus antara 1 dan {len(options)}."
        reason = " ".join(str(kwargs.get("reason") or "").split())
        return options, recommended, reason, _truthy(kwargs.get("needs_user_decision"))

    @staticmethod
    def _table(options: list[dict], recommended: int, with_dep: bool) -> list[str]:
        head = "| # | Opsi | Perubahan | Kelebihan | Kekurangan | Risiko | Usaha |"
        sep = "|---|---|---|---|---|---|---|"
        if with_dep:
            head += " Dependency baru |"
            sep += "---|"
        md = [head, sep]
        for i, opt in enumerate(options, 1):
            mark = (" ✅" if i == recommended else "") + (" (paling sederhana)" if opt["simplest"] and with_dep else "")
            cells = [opt["title"] + mark, opt["change"], opt["pros"], opt["cons"], opt["risk"],
                     opt["effort"] or "-"]
            if with_dep:
                cells.append(opt["adds_dependency"] or "-")
            md.append(f"| {i} | " + " | ".join(c.replace("|", "\\|") for c in cells) + " |")
        return md

    def execute(self, workspace_path: str, **kwargs) -> str:
        kind = str(kwargs.get("kind") or "").strip().lower()
        if kind not in ("fix", "design"):
            kind = "design" if kwargs.get("goal") and not kwargs.get("root_cause") else "fix"
        if kind == "design":
            return self._design(kwargs)
        return self._fix(kwargs)

    # ------------------------------------------------------------------ fix

    def _fix(self, kwargs) -> str:
        root_cause = " ".join(str(kwargs.get("root_cause") or "").split())
        if not root_cause:
            return "Error: root_cause wajib diisi."
        common = self._common(kwargs)
        if isinstance(common, str):
            return common
        options, recommended, reason, needs_user = common

        warnings = []
        if not _FILE_LINE.search(root_cause):
            warnings.append(
                "Akar masalah belum menunjuk file:baris. Kalau Anda belum bisa menunjuk barisnya, "
                "penyebabnya belum ditemukan — kembali ke lokalisasi sebelum mengedit."
            )
        repro = state.repro
        if not repro or not repro.get("reproduced"):
            warnings.append(
                "Belum ada repro yang terbukti gagal (reproduce_bug phase='before'). Tanpa itu, "
                "perbaikan tidak akan bisa dibuktikan."
            )

        chosen = options[recommended - 1]
        _remember(f"Akar masalah: {root_cause}", "fix_plan")
        _remember(f"Fix dipilih: opsi #{recommended} — {chosen['title']}", "fix_plan")

        md = ["## Rencana Perbaikan", ""]
        if kwargs.get("symptom"):
            md.append(f"**Gejala:** {' '.join(str(kwargs['symptom']).split())}")
        md.append(f"**Akar masalah:** {root_cause}")
        if kwargs.get("evidence"):
            md.append(f"**Bukti:** {' '.join(str(kwargs['evidence']).split())}")
        if repro and repro.get("reproduced"):
            md.append(f"**Repro:** `{repro['command']}` → gagal (exit {repro['before']['exit']})")
        md += [""] + self._table(options, recommended, with_dep=False)
        md += ["", f"**Rekomendasi: opsi #{recommended} — {chosen['title']}.** {reason}"]

        if warnings:
            md += ["", "⚠ Peringatan:"] + [f"- {w}" for w in warnings]

        if needs_user or chosen["risk"] == "tinggi":
            status = "stop"
            why = "risikonya tinggi" if chosen["risk"] == "tinggi" else "pilihannya butuh keputusan user"
            action = (
                f"BERHENTI DI SINI: {why}. Tampilkan rencana di atas ke user apa adanya dan minta "
                "mereka memilih opsi. Jangan mengedit kode sebelum ada jawaban."
            )
        elif warnings:
            status = "warn"
            action = (
                "Selesaikan peringatan di atas lebih dulu, lalu panggil fix_plan lagi. Jangan mengedit "
                "kode produksi berdasarkan rencana yang belum terbukti."
            )
        else:
            status = "ok"
            action = (
                f"Tampilkan tabel trade-off di atas ke user, lalu EKSEKUSI opsi #{recommended} sekarang: "
                "perubahan minimal dengan edit_file, kemudian reproduce_bug phase='after', run_tests "
                "untuk cakupan terkait, dan code_check. Jangan mencampur opsi lain ke dalam perubahan ini."
            )
        # Status terstruktur: dibaca loop/gerbang, BUKAN mem-parse teks [LANGKAH BERIKUTNYA]
        # (pelajaran _VERIFY_FAIL_MARKERS: penanda teks rapuh).
        state.plan = {"kind": "fix", "root_cause": root_cause, "options": options,
                      "recommended": recommended, "status": status}
        return "\n".join(md) + f"\n\n[LANGKAH BERIKUTNYA] {action}"

    # --------------------------------------------------------------- design

    def _design(self, kwargs) -> str:
        goal = " ".join(str(kwargs.get("goal") or kwargs.get("root_cause") or "").split())
        if not goal:
            return "Error: kind='design' butuh 'goal' — apa yang harus dicapai, satu kalimat."
        contract = " ".join(str(kwargs.get("contract") or "").split())
        if not contract:
            return (
                "Error: kind='design' butuh 'contract': input apa, output apa, dan apa yang terjadi "
                "saat input kosong/salah atau dependensi gagal. Tanpa kontrak, edge case tidak bisa diuji."
            )
        edge_cases = _as_list(kwargs.get("edge_cases"))
        if not edge_cases:
            return (
                "Error: kind='design' butuh minimal satu 'edge_cases' — mis. input kosong, None, data "
                "sangat besar, format salah, timeout/koneksi gagal. Ini yang nanti dibuktikan dengan eksekusi."
            )
        common = self._common(kwargs)
        if isinstance(common, str):
            return common
        options, recommended, reason, needs_user = common

        if not any(o["simplest"] for o in options):
            for o in options:
                if not o["adds_dependency"] and _SIMPLE_HINT.search(f"{o['title']} {o['change']}"):
                    o["simplest"] = True
                    break
        if not any(o["simplest"] for o in options):
            return (
                "Error: salah satu opsi wajib versi PALING SEDERHANA yang memenuhi kebutuhan — tanpa "
                "dependency baru, memakai stdlib atau kode yang sudah ada (mis. functools.lru_cache, "
                "dict di memori, satu fungsi tanpa kelas baru). Tandai dengan simplest=true. Opsi itu "
                "boleh kalah, tapi harus ditimbang: over-engineering terjadi justru karena opsi "
                "sederhana tidak pernah dipertimbangkan."
            )

        chosen = options[recommended - 1]
        simplest_idx = next(i for i, o in enumerate(options, 1) if o["simplest"])
        dep = chosen["adds_dependency"]
        user_text = (state.user_text or "").lower()
        # "redis==5.0.1" / "redis-py" → "redis"; cukup kata pertamanya muncul di pesan user.
        dep_word = re.match(r"[A-Za-z0-9]+", dep)
        dep_requested = bool(dep_word) and dep_word.group(0).lower() in user_text

        _remember(f"Desain: {goal}", "fix_plan")
        _remember(f"Desain dipilih: opsi #{recommended} — {chosen['title']}", "fix_plan")
        _remember("Edge case dijanjikan: " + "; ".join(edge_cases), "fix_plan")

        md = ["## Rencana Desain", "", f"**Tujuan:** {goal}", f"**Kontrak:** {contract}",
              "**Edge case yang akan ditangani:**"] + [f"- {e}" for e in edge_cases]
        md += [""] + self._table(options, recommended, with_dep=True)
        md += ["", f"**Rekomendasi: opsi #{recommended} — {chosen['title']}.** {reason}"]
        if recommended != simplest_idx:
            md.append(
                f"_Opsi paling sederhana (#{simplest_idx}) tidak dipilih — alasan di atas harus "
                f"menjelaskan apa yang tidak dipenuhinya._"
            )

        if needs_user or chosen["risk"] == "tinggi" or (dep and not dep_requested):
            status = "stop"
            if dep and not dep_requested:
                why = (f"opsi ini menambah dependency baru ({dep}) yang tidak diminta user — "
                       "itu keputusan user, bukan keputusan Anda")
            elif chosen["risk"] == "tinggi":
                why = "risikonya tinggi"
            else:
                why = "pilihannya butuh keputusan user"
            action = (
                f"BERHENTI DI SINI: {why}. Tampilkan rencana di atas ke user apa adanya dan tanyakan "
                "opsi mana yang dipilih. Jangan mengedit kode sebelum ada jawaban."
            )
        else:
            status = "ok"
            dep_note = (f" User meminta {dep} secara eksplisit, tetapi tabel trade-off di atas tetap "
                        f"WAJIB ditampilkan di jawaban akhir — termasuk opsi #{simplest_idx} — supaya "
                        f"user tahu biaya yang ia pilih." if dep else "")
            action = (
                f"Tampilkan tabel trade-off di atas ke user, lalu kerjakan opsi #{recommended}. Tangani "
                f"setiap edge case yang dicatat, dan buktikan dengan eksekusi nyata (run_tests atau "
                f"perintah yang memanggil kode baru) — code_check saja tidak membuktikan perilaku."
                + dep_note
            )
        state.plan = {"kind": "design", "goal": goal, "options": options, "recommended": recommended,
                      "edge_cases": edge_cases, "status": status}
        return "\n".join(md) + f"\n\n[LANGKAH BERIKUTNYA] {action}"
