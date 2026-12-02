import json
import os
import re

from core.config import parse_text_tool_call
from core.context import ContextManager, count_tokens
from core.prompts import build_system_prompt
from core.llm_provider import LLMProvider, DEFAULT_CONTEXT_WINDOW
from tools.terminal_tools import ToolRegistry
from tools.render_check import RENDER_FAIL_MARK, RENDER_PASS_MARK

# Berapa bagian dari context window yang boleh dipakai riwayat percakapan. Sisanya
# untuk token keluaran, skema tool yang ikut dikirim tiap panggilan, dan hasil tool
# berikutnya yang belum ada saat anggaran dihitung.
HISTORY_BUDGET_RATIO = 0.60

# Ambang minimum agar percakapan tetap bisa berjalan pada model ber-window sangat kecil.
MIN_HISTORY_BUDGET_TOKENS = 3_000

# Ruang minimum untuk hasil tool setelah system prompt. Di bawah ini setiap hasil tool
# langsung dibuang oleh pemangkasan, dan agent hanya bisa membaca ulang tanpa akhir.
MIN_FREE_HISTORY_TOKENS = 2_000

# Berapa kali satu pemanggilan identik boleh diulang karena hasilnya terbuang dari
# context. Izin ulang itu perlu (lihat _release_evicted), tetapi tanpa batas ia menjadi
# loop: window sempit → hasil dibuang → izin dibuka → dibaca lagi → dibuang lagi.
MAX_EVICTED_REPEATS = 2

# Tool yang mengubah kode, dan tool yang membuktikan perubahan itu tidak merusak apa pun.
MUTATING_TOOLS = {"edit_file", "write_file"}
VERIFYING_TOOLS = {"code_check", "run_tests"}

# Perintah terminal yang hanya MELIHAT keadaan. Menjalankannya dengan sukses tidak
# membuktikan apa pun tentang kode yang baru diubah, jadi tidak boleh dihitung sebagai
# verifikasi — kalau dihitung, `ls` sudah cukup untuk melewati gerbang di blok E.
_INSPECTION_CMD = re.compile(
    r"^\s*(?:sudo\s+)?(ls|ll|cat|pwd|echo|head|tail|wc|which|whoami|env|printenv|"
    r"find|grep|rg|sed|awk|tree|du|df|date|stat|file|"
    r"git\s+(?:status|diff|log|show|branch|remote|blame))\b"
)

# Penanda bahwa sebuah hasil verifikasi berkata GAGAL. Membedakan "verifikasi
# dijalankan" dari "verifikasi LULUS" adalah inti gerbang di blok E: sebelum ini
# `code_check` yang melaporkan sintaks rusak tetap dihitung sebagai bukti, sehingga
# agent justru boleh menyatakan pekerjaan selesai pada saat pemeriksaannya sendiri
# berkata kodenya rusak. Itu bukan gerbang yang bocor sedikit — itu gerbang yang
# menyetujui persis kasus yang harus dicegahnya.
_VERIFY_FAIL_MARKERS = (
    "SINTAKS RUSAK",
    "[BUG]",
    "REGRESI YANG TERDETEKSI",
    "TIDAK BISA di-parse",
    "test GAGAL",
    "Hasil test: GAGAL",
    RENDER_FAIL_MARK,
)


def verification_outcome(tool_name: str, result: str, tool_args: dict | None = None) -> str | None:
    """
    Membaca PUTUSAN sebuah hasil verifikasi: 'pass', 'fail', atau None (bukan verifikasi).

    Isi hasil tool sengaja dibaca dengan penanda tekstual, bukan exit code terstruktur,
    karena itulah bentuk yang benar-benar dilihat model — dan kalau penandanya berubah,
    yang harus ikut berubah adalah tempat ini, bukan interpretasi model.
    """
    if not isinstance(result, str):
        return None
    if tool_name == "reproduce_bug":
        # Hanya fase 'after' yang memberi putusan. Fase 'before' yang berhasil justru
        # berarti bug-nya ADA — itu bukti masalah, bukan bukti perbaikan.
        if "STATUS: TERVERIFIKASI" in result:
            return "pass"
        if "STATUS: BELUM TERPERBAIKI" in result:
            return "fail"
        return None
    if result.startswith(("Error", "Ditolak")):
        return "fail" if tool_name in VERIFYING_TOOLS else None

    if tool_name == "code_check":
        if any(m in result for m in _VERIFY_FAIL_MARKERS):
            return "fail"
        if "TIDAK ADA file yang diperiksa" in result or result.startswith("Tidak ada file yang berubah"):
            # Semua file dilewati (mis. tipe yang tidak didukung) — tidak ada yang terbukti.
            return None
        return "pass"

    if tool_name == "run_tests":
        low = result.lower()
        if "semua test lulus" in low or "hasil test: lulus" in low:
            return "pass"
        if "tidak ada test yang dijalankan" in low:
            return None          # tidak lulus, tidak gagal — belum membuktikan apa pun
        if "gagal" in low or "failed" in low or "error" in low:
            return "fail"
        return "pass"

    if tool_name == "run_terminal_command":
        command = str((tool_args or {}).get("command") or "")
        if _INSPECTION_CMD.match(command):
            return None
        if result.startswith("Exit Code: 0"):
            return "pass"
        if result.startswith("Exit Code:"):
            return "fail"
        return None

    return None


# Kata yang menandakan agent mengklaim pekerjaan selesai. Dipakai gerbang verifikasi:
# klaim tanpa bukti eksekusi adalah kebiasaan yang paling merusak kepercayaan.
_DONE_CLAIMS = (
    "sudah diperbaiki", "sudah selesai", "telah diperbaiki", "telah selesai",
    "berhasil diperbaiki", "perbaikan selesai", "sudah saya perbaiki",
    "sudah diterapkan", "sudah berhasil", "fixed", "done.", "berhasil ditambahkan",
)


# Tool yang putusan gagalnya bisa berasal dari TEST yang keliru, bukan dari kode.
# code_check tidak termasuk: sintaks rusak dan pemanggil yang putus tidak bisa dibantah.
TEST_VERDICT_TOOLS = {"run_tests", "run_terminal_command", "reproduce_bug"}

# Frasa yang berarti model menyatakan TEST-nya yang salah. Sengaja spesifik: "test
# gagal karena kode salah" tidak boleh lolos sebagai bantahan.
_TEST_DISPUTE_CLAIMS = (
    "test-nya yang salah", "test yang salah", "test-nya keliru", "test yang keliru",
    "kesalahan di test", "kesalahan pada test", "kesalahan di file test",
    "nilai harapan test", "nilai harapan di test", "harapan test keliru",
    "harapan test salah", "bukan bug di kode", "bukan kesalahan kode",
    "the test is wrong", "test is incorrect", "test expectation is wrong",
    "expected value in the test is wrong",
)


# Permintaan yang melaporkan bug. Untuk permintaan seperti ini giliran tidak boleh ditutup
# sebelum ada TEST NYATA yang lulus — `code_check` saja tidak cukup, karena sintaks dan
# tipe yang benar tidak membuktikan perilakunya benar (kejadian nyata, 24 Okt 2026:
# code_check melewati file .rs dan tetap dihitung lulus).
# Dua sinyal: kata kerja perbaikan ("perbaiki", "fix") selalu berarti bug-fix; laporan
# masalah ("ngebug", "error", "crash") hanya bila kalimatnya bukan permintaan analisis —
# "sebutkan bug di file ini" atau "kenapa error?" meminta penjelasan, bukan perbaikan.
_FIX_VERB = re.compile(
    r"\b(perbaiki|perbaikin|benerin|betulin|betulkan|fix|fixing|atasi|solve|resolve)\b", re.I)
_PROBLEM_REPORT = re.compile(
    r"\b(bug|ngebug|bugs|error|errornya|eror|gagal|rusak|crash|panic|panicked|traceback|"
    r"exception|failing|failed|broken|tidak jalan|ga jalan|gak jalan|nggak jalan|"
    r"tidak bekerja|salah hasil)\b", re.I)
_ANALYSIS_ONLY = re.compile(
    r"\b(sebutkan|jelaskan|cari|carikan|temukan|review|analisa|analisis|kenapa|mengapa|"
    r"apa|apakah|explain|list|find|why|what)\b", re.I)

# Mode tugas (revisi #3, xplan/revision-aj-bot-3-ketelitian-tradeoff.md §2). Gerbang
# ketelitian berikutnya (rencana sebelum edit, eksekusi nyata untuk kode baru, pemeriksa
# rujukan) berbeda per mode, jadi loop perlu tahu jenis pekerjaannya — deterministik,
# tanpa panggilan LLM tambahan.
TASK_MODES = ("fix", "refactor", "generate", "analyze", "chat")

_REFACTOR_VERB = re.compile(
    r"(refactor|refaktor|\b(pisahkan|pisahin|rapikan|rapihkan|rapiin|rename|restrukturisasi|"
    r"restructure|split|extract|ekstrak|optimalkan|optimasi|optimize|optimise|percepat|"
    r"speed up|sederhanakan|simplify|ganti nama)\b)", re.I)
_GENERATE_VERB = re.compile(
    r"\b(buat|buatkan|buatin|bikin|bikinin|tambah|tambahkan|tambahin|implementasikan|"
    r"implementasi|implement|tulis|tuliskan|tulisin|generate|add|create|write|build|"
    r"ubah|ubahlah|ganti|change|update|integrasikan|integrate|pasang)\b", re.I)
# Bentuk analisa berimbuhan yang tidak tertangkap `_ANALYSIS_ONLY` (batas kata gagal pada
# "dianalisa", "menjelaskan"), plus kata tanya informal.
_ANALYSIS_EXTRA = re.compile(
    r"(analisa|analisis|analyze|analyse|jelasin|jelaskan|menjelaskan|\b(gimana|bagaimana|"
    r"how|bandingkan|compare|evaluasi|evaluate|audit|periksa|cek|check|pahami|understand)\b)",
    re.I)


def _last_user_text(messages: list[dict]) -> str | None:
    from core.context import is_real_user_message
    for msg in reversed(messages):
        if is_real_user_message(msg):
            content = msg.get("content", "")
            if isinstance(content, list):
                content = " ".join(
                    str(p.get("text", "")) for p in content if isinstance(p, dict)
                )
            return str(content)
    return None


def classify_text(text: str) -> str:
    """
    Mode tugas dari satu kalimat user. Urutan prioritas, dari yang paling mengikat:

    1. kata kerja perbaikan → fix; laporan masalah yang bukan permintaan analisa → fix
       (persis perilaku `_is_bugfix_request` sebelumnya — test_bugfix_gate menjaganya).
    2. kata tanya / analisa → analyze. Sengaja di atas generate: salah mengira generate
       sebagai analyze murah karena mode NAIK sendiri begitu agent mengedit
       (`escalate_mode`), sedangkan kebalikannya memasang gerbang pada pertanyaan biasa.
    3. refactor → refactor. Di atas generate karena "buat" sering jadi kata bantu
       ("buat jadi lebih rapi").
    4. kata kerja membuat/mengubah → generate. Selain itu → chat.
    """
    text = text or ""
    if _FIX_VERB.search(text):
        return "fix"
    analysis = bool(_ANALYSIS_ONLY.search(text) or _ANALYSIS_EXTRA.search(text)
                    or text.rstrip().endswith("?"))
    if _PROBLEM_REPORT.search(text) and not _ANALYSIS_ONLY.search(text):
        return "fix"
    if analysis:
        return "analyze"
    if _REFACTOR_VERB.search(text):
        return "refactor"
    if _GENERATE_VERB.search(text):
        return "generate"
    return "chat"


def classify_task(messages: list[dict]) -> str:
    """Mode tugas dari pesan user terakhir (lihat `classify_text`)."""
    text = _last_user_text(messages)
    return classify_text(text) if text is not None else "chat"


def escalate_mode(mode: str, user_text: str) -> str:
    """
    Mode setelah agent MENGUBAH file. Mode hanya naik, tidak pernah turun: "analisa"
    yang diam-diam mengedit tidak boleh lolos dari gerbang mode yang mengedit. Arahnya
    ditentukan isi permintaan: ada laporan masalah → fix, selain itu → generate.
    """
    if mode not in ("analyze", "chat"):
        return mode
    return "fix" if _PROBLEM_REPORT.search(user_text or "") else "generate"


# Tool yang menjalankan kode sungguhan. Putusan 'pass' dari salah satunya adalah satu-
# satunya bukti yang diterima gerbang bug-fix.
TESTING_TOOLS = {"run_tests", "run_terminal_command", "reproduce_bug"}

# Berapa kali gerbang bug-fix boleh menahan giliran. Tiap dorongan hanya diberikan bila
# agent MENJALANKAN sesuatu sejak dorongan sebelumnya — jawaban teks berulang tanpa tool
# berarti buntu, dan memaksanya lagi hanya menjadi loop.
MAX_BUGFIX_NUDGES = 5


class ToolDenied(Exception):
    """Dilempar saat user menolak eksekusi sebuah tool."""


# Tool yang deterministik: argumen sama + sudah gagal 2x = pasti gagal lagi,
# jadi percobaan ketiga diblokir. (run_terminal_command TIDAK termasuk — perintah
# yang sama wajar dijalankan ulang setelah kode diperbaiki.)
DETERMINISTIC_TOOLS = {"edit_file", "write_file"}

# Tool yang hasilnya BERUBAH ketika kode berubah, jadi pemanggilan berulang dengan
# argumen yang sama justru bentuk verifikasi — bukan perulangan sia-sia. Memblokirnya
# berarti menghukum agent karena menjalankan test lagi setelah memperbaiki bug, dan
# itu bertabrakan langsung dengan gerbang verifikasi yang menuntut bukti.
REPEATABLE_TOOLS = {"run_terminal_command", "run_tests", "code_check", "db_query", "reproduce_bug"}


def _signature_path(signature: str) -> str:
    """Path file yang dituju sebuah signature tool ('' bila tidak ada / bukan JSON)."""
    _, _, raw = signature.partition(":")
    try:
        args = json.loads(raw)
    except ValueError:
        return ""
    if not isinstance(args, dict):
        return ""
    path = args.get("relative_path") or args.get("path") or ""
    return os.path.normpath(path) if isinstance(path, str) and path else ""

MAX_SAME_FAILURE = 2
MAX_FAILURE_STREAK = 3
# Peringatan di MAX_FAILURE_STREAK hanya teks, dan model bisa mengabaikannya selama tiap
# percobaan memakai argumen BERBEDA (penjaga signature identik tidak kena). Kejadian nyata
# (25 Okt 2026, toko-online Rust, nemotron-3-ultra): edit_file gagal "old_string dan
# new_string identik" di main.rs, frontend_handlers.rs, models/mod.rs, ... berturut-turut.
# Di ambang ini tool itu diblokir untuk sisa giliran, dan blokirannya ikut dihitung _give_up.
MAX_HARD_FAILURE_STREAK = 6
# Batas berapa kali pemanggilan yang sudah diblokir masih diulang sebelum giliran
# dihentikan — supaya user tidak menonton error yang sama sampai iterasi habis.
MAX_BLOCKED_CALLS = 3
# Berapa pemanggilan tool non-edit yang masih dibolehkan selagi file yang baru saja dirusak
# edit agent sendiri belum bisa di-parse. Dua cukup untuk membaca ulang baris yang rusak.
MAX_CALLS_WHILE_BROKEN = 2
# Tool call yang datang tanpa parameter wajib. Tiap percobaan gagal memakan satu
# putaran model penuh (pada model lokal besar: prefill + generate = puluhan detik),
# jadi batasnya rendah dan pesan pemulihannya harus langsung berguna.
MAX_ARG_FAILURES = 3
# Anggaran riset web per giliran. Pengulangan identik sudah ditangkap di atas, tetapi
# pencarian web jarang identik: saat hasilnya tidak relevan model terus MENGGANTI kueri
# sedikit demi sedikit sampai batas iterasi habis. Skill web-debugging menyebut ~6
# pencarian & ~4 halaman per bug; batas keras di sini memberi kelonggaran di atasnya.
WEB_SEARCH_TOOLS = {"google_search", "stackoverflow_search", "github_issue_search"}
MAX_WEB_SEARCHES = 10
MAX_WEB_FETCHES = 8

# Nama parameter yang sering dikarang model, dipetakan ke nama asli di skema tool.
# Model kecil menyalin gaya penamaan dari framework lain ('path', 'file_path',
# 'replacement'), lalu tool menolaknya sebagai parameter wajib yang belum diisi —
# padahal maksudnya sudah jelas. Memetakan lebih murah daripada satu putaran ulang.
ARG_ALIASES = {
    "path": "relative_path",
    "file": "relative_path",
    "file_path": "relative_path",
    "filepath": "relative_path",
    "filename": "relative_path",
    "file_name": "relative_path",
    "dir": "relative_path",
    "directory": "relative_path",
    "target_file": "relative_path",
    "new_content": "content",
    "file_content": "content",
    "text": "content",
    "body": "content",
    "old": "old_string",
    "old_text": "old_string",
    "old_str": "old_string",
    "search": "old_string",
    "search_string": "old_string",
    "find": "old_string",
    "target_string": "old_string",
    "new": "new_string",
    "new_text": "new_string",
    "new_str": "new_string",
    "replace": "new_string",
    "replacement": "new_string",
    "replace_with": "new_string",
    "from_line": "start_line",
    "line_start": "start_line",
    "first_line": "start_line",
    "to_line": "end_line",
    "line_end": "end_line",
    "last_line": "end_line",
    "cmd": "command",
    "shell_command": "command",
    "terminal_command": "command",
    "q": "query",
    "search_query": "query",
    "keyword": "query",
    "regex": "pattern",
    "glob": "pattern",
    "file_pattern": "pattern",
    "error": "traceback",
    "error_text": "traceback",
    "stack_trace": "traceback",
    "symbol": "target",
    "function": "target",
    "function_name": "target",
}


def _so_status(line: str) -> None:
    """Baris status second opinion ke stderr (UI CLI & ekstensi VS Code membacanya)."""
    import sys
    print(line, file=sys.stderr, flush=True)


def _first_lines(text: str, limit: int = 6) -> str:
    """Beberapa baris paling informatif dari hasil verifikasi yang gagal."""
    if not isinstance(text, str):
        return ""
    interesting = [
        ln.strip() for ln in text.splitlines()
        if ln.strip() and any(
            mark in ln for mark in ("✗", "[BUG]", "SINTAKS RUSAK", "GAGAL", "Exit Code:", "Error")
        )
    ]
    chosen = interesting or [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " | ".join(chosen[:limit])[:600]


def _looks_like_tool_call(text: str) -> bool:
    """
    Mendeteksi jawaban yang jelas-jelas bermaksud memanggil tool tetapi JSON-nya rusak,
    supaya loop tidak berhenti diam-diam saat model kecil salah format.
    """
    if not text:
        return False
    lowered = text.lower()
    if "<tool_call>" in lowered:
        return True
    if "```json" not in lowered and '"arguments"' not in lowered:
        return False
    return any(key in lowered for key in ('"tool"', '"name"', '"arguments"', '"parameters"'))


class CodingAgent:
    """
    Core Agent: menjalankan ReAct (Reasoning and Acting) loop.

    Bergantung pada interface LLMProvider dan ToolRegistry (Dependency Inversion),
    bukan implementasi konkret, sehingga provider dan tool bisa ditukar bebas.
    """

    def __init__(self, provider: LLMProvider, tool_registry: ToolRegistry, subagent_role: str | None = None,
                 is_subagent: bool = False):
        self.provider = provider
        self.raw_tool_registry = tool_registry
        # Agent utama vs sub-agent HARUS eksplisit, bukan disimpulkan dari `role`: CLI
        # membuat agent utama dengan role default "coder" (`--role`), sehingga pemeriksaan
        # lama "role kosong = agent utama" tidak pernah benar di pemakaian nyata — begin_turn
        # gerbang desain dan snapshot penjaga data diam-diam mati (ketahuan di eval s12
        # 23 Nov 2026: data_gated=0 padahal penjualan.csv diedit). Test lolos karena
        # membuat CodingAgent tanpa role.
        self.is_subagent = is_subagent
        
        if subagent_role:
            from core.subagents import get_subagent_role
            self.role = get_subagent_role(subagent_role)
            self.tool_registry = self.role.filter_registry(tool_registry)
        else:
            self.role = None
            self.tool_registry = tool_registry

        self.last_stats: dict = {}
        self.budget_warning: str = ""
        self._system_cache: tuple[str, str] = ("", "")

    # ------------------------------------------------------------------ utils

    def history_budget(self, max_tokens: int, tools_payload: list[dict] | None) -> int:
        """
        Anggaran token untuk riwayat, diturunkan dari window model yang sedang melayani.

        Sebelumnya angkanya konstanta 240.000 KARAKTER (≈60k token) sementara Ollama
        berjalan pada num_ctx 32.768 — selisih itu tidak pernah memunculkan error,
        Ollama hanya memotong token tertua diam-diam. Yang terpotong adalah system
        prompt dan permintaan asli user, jadi gejalanya muncul sebagai agent yang
        "kehilangan context lalu berhalusinasi".
        """
        window = getattr(self.provider, "context_window", DEFAULT_CONTEXT_WINDOW)
        try:
            window = int(window)
        except (TypeError, ValueError):
            window = DEFAULT_CONTEXT_WINDOW

        schema_tokens = 0
        if tools_payload:
            schema_tokens = count_tokens(json.dumps(tools_payload, ensure_ascii=False))

        # Dua batas, ambil yang paling ketat: proporsi window, dan sisa nyata setelah
        # keluaran + skema tool + margin untuk hasil tool berikutnya.
        by_ratio = int(window * HISTORY_BUDGET_RATIO)
        by_reserve = window - max_tokens - schema_tokens - 1_500

        # Window terlalu sempit bahkan untuk skema tool + keluaran. Ini harus DILAPORKAN,
        # bukan dibiarkan: kalau kita diam saja, batas bawah anggaran memaksa prompt
        # melewati window, dan model memotong token tertua tanpa memberi tahu — persis
        # bentuk kegagalan yang seluruh perbaikan ini dimaksudkan untuk menghilangkan.
        self.budget_warning = ""
        if by_reserve < MIN_HISTORY_BUDGET_TOKENS:
            self.budget_warning = (
                f"context window model ini hanya {window} token, sementara skema "
                f"{schema_tokens} + keluaran {max_tokens} sudah menghabiskan hampir semuanya. "
                f"Jalankan dengan --no-extras, turunkan --max-tokens, atau naikkan OLLAMA_NUM_CTX."
            )
        return max(MIN_HISTORY_BUDGET_TOKENS, min(by_ratio, by_reserve))

    def _system_prompt(self, workspace_path: str) -> str:
        cached_path, cached_prompt = self._system_cache
        if cached_path != workspace_path or not cached_prompt:
            cached_prompt = build_system_prompt(workspace_path)
            if self.role and self.role.system_instruction:
                cached_prompt = f"=== SUB-AGENT ROLE: {self.role.display_name} ===\n{self.role.system_instruction}\n\n" + cached_prompt
            self._system_cache = (workspace_path, cached_prompt)
        return cached_prompt

    @staticmethod
    def _normalize_args(raw) -> dict:
        """Argumen tool bisa datang sebagai dict, string JSON, atau JSON ganda-encode."""
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                return {}
            for _ in range(2):
                try:
                    parsed = json.loads(text)
                except (json.JSONDecodeError, TypeError):
                    return {"_raw": raw}
                if isinstance(parsed, dict):
                    return parsed
                if isinstance(parsed, str):
                    text = parsed
                    continue
                return {"_raw": raw}
        return {}

    @staticmethod
    def _recover_args_from_text(text: str, tool_name: str) -> dict:
        """
        Mencari argumen tool di dalam teks jawaban model.

        Dipakai saat native tool call datang tanpa argumen: model sering sudah
        menuliskan JSON-nya di kanal teks (Qwen menulis `{"name": ..., "arguments": ...}`
        apa adanya), atau pemanggilan native-nya terpotong batas token sementara
        teksnya masih utuh. Memulihkan dari situ menghemat satu putaran model penuh.
        """
        if not text or "{" not in text:
            return {}
        name, args = parse_text_tool_call(text)
        if args and (not name or name == tool_name):
            return args
        # Tidak ada blok tool call utuh: ambil object JSON pertama yang bisa di-parse.
        depth, start = 0, -1
        for i, ch in enumerate(text):
            if ch == "{":
                if depth == 0:
                    start = i
                depth += 1
            elif ch == "}" and depth:
                depth -= 1
                if depth == 0 and start >= 0:
                    try:
                        data = json.loads(text[start:i + 1])
                    except Exception:
                        continue
                    if not isinstance(data, dict):
                        continue
                    for key in ("arguments", "parameters", "args", "input"):
                        inner = data.get(key)
                        if isinstance(inner, dict) and inner:
                            return inner
                    if data and not {"name", "tool", "function"} & set(data):
                        return data
        return {}

    @staticmethod
    def _coerce_args(tool, args: dict) -> tuple[dict, list[str]]:
        """
        Menyelaraskan argumen dengan skema tool.

        Mengembalikan (argumen bersih, daftar parameter wajib yang masih kosong).
        Alias nama parameter diterjemahkan, kunci yang tidak dikenal dibuang supaya
        tidak memicu TypeError, dan nilai kosong dianggap tidak terisi.
        """
        schema = tool.parameters or {}
        props = schema.get("properties", {}) or {}
        required = [r for r in (schema.get("required") or []) if r in props]

        cleaned: dict = {}
        for key, value in (args or {}).items():
            if key == "_raw":
                continue
            target = key if key in props else ARG_ALIASES.get(key.lower(), "")
            if target and target in props and cleaned.get(target) in (None, ""):
                cleaned[target] = value

        missing = [
            r for r in required
            if cleaned.get(r) is None or (isinstance(cleaned[r], str) and not cleaned[r].strip())
        ]
        return cleaned, missing

    @staticmethod
    def _release_evicted(guard: dict, evicted_ids: list[str]) -> None:
        """
        Mengizinkan lagi pemanggilan tool yang hasilnya sudah dibuang dari context.

        Tanpa ini agent terkunci di antara dua aturan yang saling bertentangan:
        pemangkasan menyuruh "panggil ulang bila detailnya dibutuhkan", sementara
        loop guard menolak dengan "hasilnya sudah ada di percakapan di atas" —
        padahal hasil itu baru saja dihapus. Buntu semacam itu berakhir di _give_up,
        dan dari sisi user terlihat seperti agent yang menyerah tanpa sebab.
        """
        if not evicted_ids:
            return
        sig_by_id = guard.get("sig_by_id") or {}
        for tool_id in evicted_ids:
            sig = sig_by_id.get(tool_id)
            if not sig:
                continue
            guard.setdefault("evicted", set()).add(sig)
            guard["failed"].pop(sig, None)
            guard["recent"] = [s for s in guard["recent"] if s != sig]

    @staticmethod
    def _claims_done(text: str) -> bool:
        low = (text or "").lower()
        return any(claim in low for claim in _DONE_CLAIMS)

    @staticmethod
    def _is_bugfix_request(messages: list[dict]) -> bool:
        """Apakah pesan user terakhir melaporkan bug / meminta perbaikan."""
        return classify_task(messages) == "fix"

    @staticmethod
    def _bugfix_nudge(guard: dict, attempt: int) -> str:
        """Dorongan gerbang bug-fix: jalankan test, atau perbaiki yang masih gagal."""
        left = MAX_BUGFIX_NUDGES - attempt
        fail_note = guard.get("verify_fail") or ""
        if fail_note:
            return (
                f"[SISTEM] User melaporkan bug, dan test/verifikasi terakhir MASIH GAGAL — "
                f"bug-nya belum terperbaiki.\nTemuan: {fail_note}\n"
                f"Lanjutkan sampai lulus: (1) baca pesan error itu baris demi baris dan "
                f"tentukan penyebabnya di kode (bukan di test); (2) kalau perbaikan sebelumnya "
                f"tidak mengubah hasil, hipotesisnya salah — kumpulkan fakta baru (read_file "
                f"pada baris yang disebut error, grep) sebelum mengedit lagi, jangan mengulang "
                f"perbaikan yang sama; (3) edit; (4) jalankan ulang test yang sama. "
                f"Sisa kesempatan: {left}. Kalau benar-benar buntu, laporkan ke user apa yang "
                f"sudah dicoba dan error aslinya — jangan menyatakan selesai."
            )
        return (
            "[SISTEM] User melaporkan bug, tetapi belum ada satu pun test atau perintah nyata "
            "yang LULUS setelah perubahan terakhir — perbaikannya belum terbukti. Jalankan "
            "`run_tests` sekarang (ia mengenali pytest, bun/npm, go, dan cargo). Kalau proyek "
            "belum punya test untuk bug ini, buat dengan `reproduce_bug` (phase='before', lalu "
            "'after' setelah diperbaiki), atau jalankan perintah build/run proyeknya lewat "
            "`run_terminal_command`. Kalau hasilnya gagal, perbaiki lalu jalankan ulang sampai "
            f"lulus. Sisa kesempatan: {left}."
        )

    @staticmethod
    def _disputes_test(text: str) -> bool:
        low = (text or "").lower()
        return any(claim in low for claim in _TEST_DISPUTE_CLAIMS)

    @staticmethod
    def _status_board(messages: list[dict], workspace_path: str) -> str:
        """
        Blok pendek berisi tujuan, daftar tugas, fakta terkunci, dan file yang sudah basi.

        Alasannya: pada giliran panjang, permintaan asli tenggelam di antara puluhan
        hasil tool, dan begitu pemangkasan mulai bekerja ia bisa hilang sama sekali.
        Mengulang SELURUH permintaan mahal dan merusak prefix cache; yang dikirim di
        sini hanya intisarinya, dan hanya sesekali.
        """
        from core.context import is_real_user_message
        from tools.file_state import tracker
        from tools.todo_tools import state as todo_state

        goal = ""
        for msg in reversed(messages):
            if is_real_user_message(msg):
                content = msg.get("content", "")
                if isinstance(content, list):
                    content = " ".join(
                        str(p.get("text", "")) for p in content if isinstance(p, dict)
                    )
                goal = " ".join(str(content).split())[:300]
                break

        from core.plan_doc import state as plan_state

        lines = ["## Status Kerja"]
        if goal:
            lines.append(f"Tujuan asli user: {goal}")

        rencana = plan_state.board(workspace_path)
        if rencana:
            lines.append("")
            lines.append(rencana)

        if todo_state.items:
            lines.append("")
            lines.append("Daftar tugas:")
            lines.append(todo_state.render())

        facts = todo_state.render_facts()
        if facts:
            lines.append("")
            lines.append("Fakta terkunci (sudah dibuktikan lewat tool, jangan ditebak ulang):")
            lines.append(facts)

        stale = tracker.stale_paths()
        if stale:
            lines.append("")
            lines.append(
                "⚠ File berikut BERUBAH di disk sejak terakhir Anda baca, jadi isi yang "
                "ada di percakapan sudah usang — baca ulang sebelum mengeditnya:"
            )
            for path in stale[:5]:
                try:
                    shown = os.path.relpath(path, workspace_path)
                except ValueError:
                    shown = path
                lines.append(f"  - {shown}")

        if len(lines) == 1:
            return ""
        lines.append("")
        lines.append("[Blok ini pengingat otomatis, bukan permintaan baru. Lanjutkan pekerjaan.]")
        return "\n".join(lines)

    def _prepare_call(self, tool_name: str, tool_args: dict, hint_text: str) -> tuple[dict, str]:
        """
        Memvalidasi & merapikan satu pemanggilan tool sebelum dijalankan.

        Mengembalikan (argumen siap pakai, pesan error). Pesan error tidak kosong
        berarti pemanggilan tidak layak dijalankan — dan itu diketahui SEBELUM user
        diminta menyetujui apa pun.
        """
        tool = self.tool_registry.get(tool_name)
        if not tool:
            available = ", ".join(self.tool_registry.names())
            return {}, f"Error: Tool '{tool_name}' tidak dikenal. Tool yang tersedia: {available}"

        args, missing = self._coerce_args(tool, tool_args)

        # Argumen hilang atau terpotong: sering kali model sudah menuliskannya di
        # kanal teks pada putaran yang sama. Pulihkan dari situ daripada membuang
        # satu putaran model penuh hanya untuk menanyakan ulang.
        if missing:
            recovered = self._recover_args_from_text(hint_text, tool_name)
            if recovered:
                merged = dict(recovered)
                merged.update({k: v for k, v in args.items() if v not in (None, "")})
                args, missing = self._coerce_args(tool, merged)

        if missing:
            schema = tool.parameters or {}
            props = schema.get("properties", {}) or {}
            example = {
                key: f"<{props.get(key, {}).get('type', 'string')}>"
                for key in (schema.get("required") or [])
            }
            terkirim = ", ".join(sorted(tool_args)) if tool_args else "(tidak ada)"
            return {}, (
                f"Error: pemanggilan '{tool_name}' tidak dijalankan karena parameter wajib "
                f"belum terisi: {', '.join(missing)}. Yang Anda kirim: {terkirim}.\n"
                f"Kirim ulang dalam SATU pemanggilan yang lengkap, contoh bentuknya:\n"
                f"{json.dumps({'tool': tool_name, 'arguments': example}, ensure_ascii=False)}\n"
                f"Kalau sebelumnya output Anda terpotong: jangan menulis ulang seluruh file — "
                f"pakai edit_file dengan old_string/new_string sekecil mungkin, satu perubahan "
                f"per pemanggilan."
            )
        return args, ""

    def _execute_tool(self, tool_name: str, tool_args: dict, workspace_path: str) -> str:
        tool = self.tool_registry.get(tool_name)
        if not tool:
            available = ", ".join(self.tool_registry.names())
            return f"Error: Tool '{tool_name}' tidak dikenal. Tool yang tersedia: {available}"
        try:
            return tool.execute(workspace_path, **tool_args)
        except TypeError as e:
            schema = json.dumps(tool.parameters.get("properties", {}), ensure_ascii=False)
            return f"Error: argumen tidak sesuai untuk '{tool_name}' ({e}). Parameter yang valid: {schema}"
        except Exception as e:
            return f"Error saat menjalankan '{tool_name}': {type(e).__name__}: {e}"

    # ------------------------------------------------------------------- main

    def run(
        self,
        messages: list[dict],
        model: str,
        workspace_path: str,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        max_iterations: int = 50,
        on_chunk=None,
        on_tool_start=None,
        on_tool_end=None,
        on_thinking=None,
        context_budget: int | None = None,
        turn_extra: str = "",
    ) -> list[dict]:
        """
        Menjalankan ReAct loop sampai model berhenti memanggil tool.

        Callbacks:
            on_chunk(delta: str)                  -> dipanggil tiap potongan teks baru.
            on_tool_start(name: str, args: dict)  -> kembalikan False untuk MENOLAK eksekusi tool.
            on_tool_end(name: str, result: str)   -> dipanggil setelah tool selesai.
            on_thinking(delta: str)               -> reasoning terpisah dari model thinking.

        turn_extra: instruksi tambahan untuk giliran ini (dipakai menyuntikkan skill yang
            relevan — lihat core/skills.py). Dikirim sebagai pesan tersendiri di UJUNG
            percakapan, bukan disisipkan ke system prompt: isinya berubah antar giliran,
            dan apa pun yang berubah di awal prompt membatalkan prefix cache Ollama untuk
            seluruh percakapan (terukur: prefill 0,1 detik -> 18,7 detik pada gemma4:26b).
            Pesan ini ikut dikembalikan sebagai riwayat supaya giliran berikutnya
            menyusun prefix yang sama persis.

        context_budget: anggaran riwayat dalam TOKEN. None berarti dihitung sendiri dari
            context window provider yang sedang melayani (lihat `history_budget`).

        Returns:
            list[dict]: pesan-pesan baru yang dihasilkan selama loop ini.
        """
        api_messages: list[dict] = [
            {"role": "system", "content": self._system_prompt(workspace_path)}
        ]

        for msg in messages:
            payload = {"role": msg["role"], "content": msg.get("content", "")}
            for key in ("tool_calls", "tool_call_id", "name"):
                if msg.get(key):
                    payload[key] = msg[key]
            api_messages.append(payload)

        new_history: list[dict] = []

        # Blok skill masuk sebagai pesan tersendiri di UJUNG percakapan, lalu ikut
        # dikembalikan sebagai riwayat. Dua hal ini harus berjalan bersama: menaruhnya
        # di ujung menjaga token awal tidak bergeser, dan menyimpannya ke riwayat
        # membuat giliran berikutnya menyusun prefix yang sama persis. Tanpa yang kedua,
        # pesan ini hilang saat rekonstruksi dan seluruh percakapan ter-prefill ulang
        # (terukur: 47,9 detik pada gemma4:26b).
        if turn_extra:
            skill_msg = {
                "role": "user",
                "content": (
                    f"{turn_extra}\n\n"
                    f"[Panduan di atas berlaku untuk permintaan terakhir saya. "
                    f"Kerjakan permintaan itu sekarang.]"
                ),
            }
            api_messages.append(skill_msg)
            new_history.append(skill_msg)

        # Penjaga perulangan: signature terakhir, jumlah kegagalan per signature,
        # dan kegagalan berturut-turut per tool.
        guard = {
            "recent": [], "failed": {}, "streak": {}, "blocked": 0, "argfail": 0,
            # sig_by_id memetakan tool_call_id -> signature, supaya saat sebuah hasil
            # tool dibuang dari context kita tahu pemanggilan MANA yang harus
            # diizinkan lagi. 'evicted' berisi signature yang izinnya sudah dipulihkan.
            "sig_by_id": {}, "evicted": set(),
            # Dipakai gerbang verifikasi (blok E). 'verify_fail' menyimpan ringkasan
            # verifikasi terakhir yang GAGAL — dibedakan dari "belum diverifikasi"
            # karena dorongan yang tepat untuk keduanya berbeda: yang satu perlu
            # menjalankan pemeriksaan, yang satu perlu memperbaiki temuan.
            "mutated": False, "verified": False, "verify_fail": "",
            # 'tested': ada test/perintah nyata yang LULUS setelah perubahan terakhir.
            "tested": False,
        }
        user_text = _last_user_text(messages) or ""
        if not self.is_subagent:
            # Hanya agent utama: tugas sub-agent bukan pesan user, dan tidak boleh
            # mengubah status 'stop' rencana desain jadi 'answered'.
            from tools.bug_hunt import state as bug_state
            bug_state.begin_turn(user_text)
        guard["mode"] = classify_text(user_text)
        guard["mode_initial"] = guard["mode"]
        # Penahanan tampilan untuk analisa/review. Eval s19 28 Nov (Ultra #1 batch final):
        # gerbang klaim menangkap tuduhan palsu dan agent meralatnya dengan benar, tetapi
        # drafnya sudah ter-stream — user membaca "limit jadi NaN, query rusak" lebih dulu.
        # Teks satu iterasi ditahan sampai iterasi itu diputuskan: ditampilkan bila lanjut
        # ke tool / gerbang lain / selesai, dan DIBUANG hanya bila gerbang klaim menolaknya.
        held: list[str] = []
        hold = bool(on_chunk) and not self.is_subagent and guard["mode_initial"] == "analyze"

        def _flush_held() -> None:
            if held:
                text = "".join(held)
                held.clear()
                on_chunk(text)
        guard["user_text"] = user_text
        # Penjaga data (tools/data_guard.py): isi file data user saat giliran dimulai,
        # supaya perubahan lewat edit_file MAUPUN terminal bisa dikenali di akhir giliran.
        if not self.is_subagent:
            from tools import data_guard
            try:
                guard["data_snapshot"] = data_guard.snapshot(workspace_path)
            except OSError:
                guard["data_snapshot"] = {}
        data_nudged = False
        contract_nudged = False
        claim_nudged = False
        claim_rechecked = False
        second_opinion_done = False
        # Gerbang bug-fix tetap memakai klasifikasi AWAL: eskalasi analyze → fix belum
        # boleh memicu dorongan test (perubahan perilaku itu milik Fase 3 revisi #3).
        bugfix = guard["mode"] == "fix"
        bugfix_nudges = 0
        tools_at_bugfix_nudge = -1
        tools_used: list[str] = []
        iteration = 0
        malformed_retries = 0
        empty_retries = 0
        truncated_retries = 0
        continued_answers = 0
        answer_cut = False
        unverified_nudges = 0
        last_status_iter = 0
        timing = {"prefill_s": 0.0, "gen_s": 0.0, "in_tokens": 0, "out_tokens": 0}

        tools_payload = self.tool_registry.to_openai_tools()
        budget_tokens = context_budget or self.history_budget(max_tokens, tools_payload)
        ctx = ContextManager(budget_tokens)
        system_tokens = count_tokens(api_messages[0]["content"])
        if not self.budget_warning and budget_tokens - system_tokens < MIN_FREE_HISTORY_TOKENS:
            # history_budget hanya membandingkan dengan batas minimum, padahal system
            # prompt ikut dihitung di anggaran yang sama. Kejadian nyata (23 Okt 2026,
            # -p nvidia): anggaran 4.735 token, system prompt 5.537 — setiap hasil tool
            # dibuang begitu masuk dan agent membaca bank.py 17 kali tanpa sekali mengedit.
            self.budget_warning = (
                f"anggaran riwayat {budget_tokens} token, system prompt sendiri "
                f"{system_tokens} token — hasil tool hampir pasti langsung dibuang. Turunkan "
                f"--max-tokens, jalankan dengan --no-extras, atau pakai model ber-window lebih besar."
            )

        while iteration < max_iterations:
            iteration += 1
            _flush_held()
            api_messages, evicted = ctx.fit(api_messages)
            self._release_evicted(guard, evicted)

            # Papan status disisipkan di UJUNG percakapan, dan hanya sesekali. Dua
            # alasannya: posisi terakhir adalah tempat perhatian model paling tinggi,
            # dan menambah di ujung tidak menggeser token awal sehingga prefix cache
            # tetap utuh. Dipasang setelah pemangkasan benar-benar membuang sesuatu —
            # persis saat tujuan asli paling berisiko tenggelam.
            trimmed = (ctx.last_report.get("dropped", 0) + ctx.last_report.get("summarized", 0)) > 0
            if (iteration == 3 or (trimmed and iteration - last_status_iter >= 5)) \
                    and iteration > last_status_iter:
                board = self._status_board(messages, workspace_path)
                if board:
                    last_status_iter = iteration
                    api_messages.append({"role": "user", "content": board})

            full_response = ""
            thinking_text = ""
            tool_calls_detected: list[dict] = []
            done_reason = ""

            stream = self.provider.chat_stream(
                messages=api_messages,
                model=model,
                tools=tools_payload,
                temperature=temperature,
                max_tokens=max_tokens,
            )

            for chunk in stream:
                if chunk["type"] == "content":
                    delta = chunk["delta"]
                    full_response += delta
                    if hold:
                        held.append(delta)
                    elif on_chunk:
                        on_chunk(delta)
                elif chunk["type"] == "thinking":
                    thinking_text += chunk["delta"]
                    if on_thinking:
                        on_thinking(chunk["delta"])
                elif chunk["type"] == "tool_calls":
                    tool_calls_detected = chunk["tool_calls"]
                elif chunk["type"] == "stats":
                    done_reason = chunk.get("done_reason", "")
                    timing["prefill_s"] += chunk.get("prefill_s", 0.0)
                    timing["gen_s"] += chunk.get("gen_s", 0.0)
                    timing["in_tokens"] = chunk.get("in_tokens", 0)
                    timing["out_tokens"] += chunk.get("out_tokens", 0)

            # --- A. Native tool calling ---
            if tool_calls_detected:
                _flush_held()
                assistant_msg = {
                    "role": "assistant",
                    "content": full_response,
                    "tool_calls": tool_calls_detected,
                }
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)

                for tc in tool_calls_detected:
                    tool_name = tc.get("name") or ""
                    tool_args = self._normalize_args(tc.get("arguments"))
                    tool_id = tc.get("id") or f"call_{iteration}"

                    result = self._dispatch(
                        tool_name, tool_args, workspace_path,
                        guard, tools_used,
                        on_tool_start, on_tool_end,
                        hint_text=full_response,
                        tool_id=tool_id,
                    )

                    tool_msg = {
                        "role": "tool",
                        "tool_call_id": tool_id,
                        "name": tool_name,
                        "content": result,
                    }
                    api_messages.append(tool_msg)
                    new_history.append(tool_msg)

                self._attach_pending_images(api_messages, new_history)
                if self._give_up(guard, new_history, on_chunk):
                    break
                continue

            # --- B. Fallback: tool call ditulis sebagai blok JSON di teks ---
            tool_name, tool_args = parse_text_tool_call(full_response)
            if tool_name and tool_args is not None:
                _flush_held()
                assistant_msg = {"role": "assistant", "content": full_response}
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)

                result = self._dispatch(
                    tool_name, tool_args, workspace_path,
                    guard, tools_used,
                    on_tool_start, on_tool_end,
                )

                tool_msg = {
                    "role": "user",
                    "content": f"[HASIL TOOL '{tool_name}']:\n{result}",
                }
                api_messages.append(tool_msg)
                new_history.append(tool_msg)

                self._attach_pending_images(api_messages, new_history)
                if self._give_up(guard, new_history, on_chunk):
                    break
                continue

            # --- B2. Output terpotong batas token di tengah tool call ---
            # Diukur pada gemma4:26b: saat num_predict habis (`done_reason=length`),
            # model ini mengirim balasan KOSONG TOTAL — tanpa teks, tanpa tool call —
            # karena tool call-nya disusun utuh dulu. Model lain (qwen2.5-coder)
            # meninggalkan JSON separuh. Keduanya hampir selalu terjadi saat model
            # mencoba menulis ulang seluruh file dalam satu argumen, jadi dorongannya
            # harus menyuruh mengecilkan perubahan — bukan sekadar "kirim ulang".
            if (
                done_reason == "length" and truncated_retries < 2
                and (not full_response.strip() or _looks_like_tool_call(full_response))
            ):
                truncated_retries += 1
                if full_response.strip():
                    api_messages.append({"role": "assistant", "content": full_response})
                    new_history.append({"role": "assistant", "content": full_response})
                api_messages.append({"role": "user", "content": (
                    f"[SISTEM] Jawaban Anda terputus karena mencapai batas {max_tokens} token "
                    f"output, jadi tidak ada tool call yang bisa dijalankan. Perkecil langkahnya: "
                    f"pakai edit_file untuk SATU perubahan kecil (old_string/new_string beberapa "
                    f"baris saja), jangan menulis ulang seluruh file, dan jangan menyalin isi file "
                    f"panjang ke dalam argumen. Kerjakan satu potongan sekarang."
                )})
                continue

            # --- B3. Jawaban teks terpotong batas token ---
            # Berbeda dari B2: di sini model sedang menulis jawaban biasa, jadi yang
            # dibutuhkan adalah meneruskan kalimatnya, bukan mengecilkan tool call.
            # Sambungannya mengalir ke layar lewat on_chunk yang sama, sehingga user
            # melihat satu jawaban utuh. Kalau jatah sambungan habis, giliran ditutup
            # dengan peringatan — jawaban separuh tidak boleh tampak seperti selesai.
            if done_reason == "length" and full_response.strip():
                assistant_msg = {"role": "assistant", "content": full_response}
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)
                if continued_answers < 3:
                    continued_answers += 1
                    api_messages.append({"role": "user", "content": (
                        f"[SISTEM] Jawaban Anda terpotong di tengah karena mencapai batas "
                        f"{max_tokens} token output. Lanjutkan TEPAT dari karakter terakhir "
                        f"yang Anda tulis — jangan mengulang bagian yang sudah ada, jangan "
                        f"membuka dengan kalimat pengantar, dan selesaikan jawabannya."
                    )})
                    continue
                answer_cut = True
                break

            # --- C. Teks tampak seperti tool call tapi gagal di-parse ---
            # Model kecil sering menulis JSON yang tidak valid. Tanpa penanganan ini
            # giliran berhenti diam-diam padahal model masih ingin memanggil tool.
            if malformed_retries < 2 and _looks_like_tool_call(full_response):
                malformed_retries += 1
                assistant_msg = {"role": "assistant", "content": full_response}
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)
                api_messages.append({"role": "user", "content": (
                    "[SISTEM] Anda tampak ingin memanggil tool, tetapi blok JSON-nya tidak valid "
                    "sehingga tidak bisa dijalankan. Kirim ulang sebagai satu blok JSON yang valid: "
                    '```json\n{"tool": "nama_tool", "arguments": {"param": "nilai"}}\n``` '
                    "Semua string harus memakai tanda kutip ganda dan di-escape dengan benar. "
                    "Kalau sebenarnya sudah selesai, jawab biasa tanpa JSON."
                )})
                continue

            # --- D. Model thinking yang berhenti tanpa jawaban maupun tool call ---
            # Terjadi pada model reasoning (gemma4, qwen3) ketika seluruh output
            # masuk ke kanal thinking. Tanpa dorongan ini, giliran selesai kosong.
            if not full_response.strip() and thinking_text.strip() and empty_retries < 2:
                empty_retries += 1
                api_messages.append({"role": "assistant", "content": ""})
                api_messages.append({"role": "user", "content": (
                    "[SISTEM] Anda hanya mengirim proses berpikir tanpa jawaban maupun pemanggilan tool. "
                    "Lanjutkan sekarang: panggil tool yang diperlukan, atau tulis jawaban akhirnya."
                )})
                continue

            # --- E. Gerbang verifikasi: klaim selesai wajib punya bukti eksekusi ---
            # Ini kebiasaan yang paling merusak kepercayaan pada agent: melaporkan
            # "sudah diperbaiki" berdasarkan RENCANA, bukan berdasarkan hasil tool
            # yang benar-benar sukses. Dorongan dibatasi sekali per giliran supaya
            # tidak berubah jadi loop bila model memang tidak sanggup memverifikasi.
            # Dua keadaan yang berbeda dan butuh dorongan berbeda:
            #   (a) belum ada verifikasi sama sekali    -> jalankan pemeriksaannya;
            #   (b) verifikasi sudah dijalankan dan GAGAL -> perbaiki temuannya.
            # Keadaan (b) dulu tidak terdeteksi: `guard["verified"]` diset hanya karena
            # tool-nya sukses dijalankan, tanpa membaca putusannya, sehingga `code_check`
            # yang melaporkan sintaks rusak justru MENGIZINKAN klaim "sudah selesai".
            #
            # Giliran yang berakhir tepat setelah mengubah kode juga ikut dijaga, bukan
            # hanya yang memakai kata "sudah selesai": model sering menutup dengan
            # deskripsi perubahan tanpa kata klaim apa pun, dan efeknya ke user sama —
            # kode berubah tanpa satu pun bukti.
            claims = self._claims_done(full_response)
            gate_limit = 2 if claims else 1
            # Model yang berhenti dengan test gagal sambil MENJELASKAN bahwa test-nya
            # yang keliru sedang melakukan hal yang benar — itulah yang diminta aturan
            # "jangan konstanta koreksi". Menyelanya dengan "perbaiki sampai LULUS"
            # mendorongnya kembali mengakali kode, dan user menerima jawaban dobel
            # (kejadian nyata, 23 Okt 2026, skenario bank.py run6). Hanya berlaku bila
            # yang gagal memang test: hasil code_check atau kerusakan pasca-tulis
            # tidak bisa dibantah dengan cara ini.
            disputed = bool(
                guard.get("verify_fail")
                and guard.get("verify_fail_tool") in TEST_VERDICT_TOOLS
                and self._disputes_test(full_response)
            )
            if disputed:
                guard["test_disputed"] = True
            if (
                guard.get("mutated")
                and (not guard.get("verified") or guard.get("verify_fail"))
                and not disputed
                and unverified_nudges < gate_limit
                and self.tool_registry.get("code_check")
            ):
                unverified_nudges += 1
                assistant_msg = {"role": "assistant", "content": full_response}
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)

                fail_note = guard.get("verify_fail") or ""
                if fail_note:
                    nudge = (
                        f"[SISTEM] Verifikasi terakhir di giliran ini GAGAL, jadi perubahan Anda "
                        f"belum terbukti benar — dan kalau temuannya soal regresi, perubahan itu "
                        f"justru merusak kode lain.\n"
                        f"Temuan: {fail_note}\n"
                        f"Perbaiki temuan itu lebih dulu, lalu jalankan ulang pemeriksaan yang sama "
                        f"sampai LULUS. Kalau Anda menilai temuannya salah, katakan alasannya secara "
                        f"spesifik ke user — jangan diam-diam mengabaikannya, dan jangan menyatakan "
                        f"pekerjaan selesai selama temuan ini masih ada. Khusus test yang nilai "
                        f"harapannya sendiri keliru (rumus Anda sudah benar): JANGAN mengakali kode "
                        f"dengan konstanta koreksi agar cocok — biarkan test itu gagal dan laporkan "
                        f"kedua angka beserta perhitungannya."
                    )
                else:
                    nudge = (
                        "[SISTEM] Anda mengubah file tetapi belum ada satu pun verifikasi yang lulus "
                        "di giliran ini. Jalankan `code_check` pada file yang Anda ubah — selain "
                        "sintaks dan linter, ia juga memeriksa apakah perubahan Anda memutus "
                        "pemanggil di file LAIN (itu bug baru, dan paling sering terlewat). "
                        "Kalau proyek punya test yang menyentuh file itu, jalankan `run_tests` "
                        "dengan scope tersebut. Lalu laporkan hasil SEBENARNYA — kalau gagal, "
                        "katakan gagal beserta pesan errornya, jangan diperhalus."
                    )
                api_messages.append({"role": "user", "content": nudge})
                continue

            # --- E2. Gerbang bug-fix: laporan bug wajib ditutup dengan test yang LULUS ---
            # User yang bilang "project ini ngebug" butuh perbaikan yang terbukti, bukan
            # analisis. Blok E hanya menjaga giliran yang MENGUBAH kode dan puas dengan
            # code_check; di sini yang dituntut adalah test/perintah nyata yang lulus,
            # dan dorongannya diulang selama agent masih membuat kemajuan (menjalankan
            # tool sejak dorongan terakhir). Model yang membalas teks tanpa tool dua kali
            # berturut-turut dibiarkan berhenti — memaksanya lagi hanya menjadi loop.
            asks_user = not tools_used and full_response.rstrip().endswith("?")
            if (
                bugfix
                and (not guard.get("tested") or guard.get("verify_fail"))
                and not disputed
                and not asks_user
                and bugfix_nudges < MAX_BUGFIX_NUDGES
                and len(tools_used) > tools_at_bugfix_nudge
                and self.tool_registry.get("run_tests")
            ):
                bugfix_nudges += 1
                tools_at_bugfix_nudge = len(tools_used)
                assistant_msg = {"role": "assistant", "content": full_response}
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)
                api_messages.append({"role": "user", "content": self._bugfix_nudge(
                    guard, bugfix_nudges)})
                continue

            # --- E3. Penjaga data user: file data berubah tanpa diminta & tanpa disebut ---
            # Eval s12: baris uji ditambahkan ke penjualan.csv dan jawaban akhir diam soal
            # itu. Lewat edit_file sudah ditolak sekali di _dispatch; ini menangkap jalur
            # terminal dan percobaan kedua. Sekali per giliran.
            if not data_nudged and guard.get("data_snapshot"):
                from tools import data_guard
                changed = [
                    r for r in data_guard.changed_files(workspace_path, guard["data_snapshot"])
                    if not data_guard.mentioned(r, user_text)
                ]
                nudge = data_guard.end_nudge(changed, full_response)
                if nudge:
                    data_nudged = True
                    assistant_msg = {"role": "assistant", "content": full_response}
                    api_messages.append(assistant_msg)
                    new_history.append(assistant_msg)
                    api_messages.append({"role": "user", "content": nudge})
                    continue

            # --- E4. Kontrak & edge case untuk kode baru (revisi #3 F5) ---
            # Eval s04: model menjalankan kodenya tapi SENGAJA memilih '' -> 0 untuk input
            # konfigurasi; s12: batas "qty 10 atau lebih" tidak diuji di 9/10. Hanya bila
            # permintaan memuat sinyal kontrak (ambang angka / input dari luar) — lihat
            # tools/contract_gate.py. Sekali per giliran, tidak memblokir.
            if (
                not contract_nudged
                and guard.get("mode") == "generate"
                and guard.get("mutated")
                and not asks_user
                and self.tool_registry.get("run_terminal_command")
            ):
                from tools import contract_gate
                from tools.bug_hunt import state as bug_state
                nudge = contract_gate.nudge(
                    user_text, guard.get("mutated_paths"),
                    bug_state.plan if not self.is_subagent else None)
                if nudge:
                    contract_nudged = True
                    guard["contract_nudged"] = True
                    assistant_msg = {"role": "assistant", "content": full_response}
                    api_messages.append(assistant_msg)
                    new_history.append(assistant_msg)
                    api_messages.append({"role": "user", "content": nudge})
                    continue

            # --- E4b. Klaim runtime di analisa/review wajib dibuktikan (tools/claim_gate.py) ---
            # Eval s19: tuduhan "`Math.min(NaN, 100)` → `NaN`" padahal kode memakai
            # `|| 20` lebih dulu — tanpa satu pun eksekusi. Sekali per giliran.
            if claim_nudged and not claim_rechecked and guard.get("claim_flagged") and not asks_user:
                # Tahap 2: klaim ⚠ (ekspresi tak tertulis di kode) masih ada setelah dorongan.
                from tools import claim_gate
                left = claim_gate.stale(claim_gate.runtime_claims(full_response),
                                        guard["claim_flagged"])
                if left:
                    claim_rechecked = True
                    guard["claim_rechecked"] = len(left)
                    assistant_msg = {"role": "assistant", "content": full_response}
                    api_messages.append(assistant_msg)
                    new_history.append(assistant_msg)
                    api_messages.append({"role": "user", "content": claim_gate.stale_nudge(
                        left, guard["claim_flagged"], claim_gate.terminal_runs(new_history))})
                    if held:
                        held.clear()
                        _so_status("⟳ jawaban ditahan: klaim yang terbantah masih tertulis, ditulis ulang…")
                    continue
            if not claim_nudged and not asks_user:
                from tools import claim_gate
                # Mode AWAL, bukan mode sekarang: eval s19 28 Nov (Ultra #2 batch final) —
                # file sementara `test_injection.js` (dibuat lalu dihapus) menaikkan mode ke
                # generate dan membuat gerbang diam di depan "`Math.min(NaN, 100)` = `NaN`".
                # Permintaan review tetap review walau agent sempat menulis file.
                claims, flagged = claim_gate.should_nudge(
                    guard.get("mode_initial", "chat"), False,
                    any(t in TESTING_TOOLS for t in tools_used), full_response, workspace_path)
                if claims and self.tool_registry.get("run_terminal_command"):
                    claim_nudged = True
                    guard["claim_nudged"] = len(claims)
                    assistant_msg = {"role": "assistant", "content": full_response}
                    api_messages.append(assistant_msg)
                    new_history.append(assistant_msg)
                    guard["claim_flagged"] = flagged
                    api_messages.append({"role": "user", "content": claim_gate.nudge(
                        claims, flagged)})
                    if held:
                        held.clear()
                        _so_status("⟳ jawaban ditahan: memverifikasi klaim runtime sebelum ditampilkan…")
                    continue

            # --- E5. Second opinion dari model lain (tools/second_opinion.py) ---
            # Setelah semua gerbang puas dan verifikasi LULUS, diff file yang diubah
            # di-review Qwen di Groq (request kecil, muat di batas gratis 8.000 TPM).
            # Temuan yang kutipannya tidak ada di file dibuang; sisanya diserahkan ke model
            # utama sebagai masukan, bukan putusan. Sekali per giliran, tidak memblokir.
            if (
                not second_opinion_done
                and not self.is_subagent
                and guard.get("mutated")
                and guard.get("verified")
                and not guard.get("verify_fail")
                and not asks_user
            ):
                second_opinion_done = True
                from tools import second_opinion as so
                paths = so.reviewable(guard.get("mutated_paths"))
                if paths and so.enabled(model):
                    from tools.bug_hunt import state as bug_state
                    plan = bug_state.plan or {}
                    diff = so.collect_diff(workspace_path, paths)
                    raw, err = so.review(user_text, diff, plan.get("root_cause") or "") if diff else ([], "")
                    kept = so.verify(raw, workspace_path, paths)
                    guard["second_opinion"] = {"raw": len(raw), "kept": len(kept), "error": err}
                    _so_status(f"⚖ second opinion ({so.model_name()}): "
                               + (f"gagal — {err}" if err else
                                  f"{len(kept)} temuan" + (f" (dari {len(raw)}, sisanya tak terbukti di kode)" if len(raw) > len(kept) else "")))
                    if kept:
                        assistant_msg = {"role": "assistant", "content": full_response}
                        api_messages.append(assistant_msg)
                        new_history.append(assistant_msg)
                        api_messages.append({"role": "user", "content": so.nudge(kept)})
                        continue

            # --- F. Tidak ada tool call lagi: selesai ---
            _flush_held()
            new_history.append({"role": "assistant", "content": full_response})
            break
        else:
            _flush_held()
            warning = (
                f"\n\n⚠️ Batas {max_iterations} iterasi tercapai — pekerjaan mungkin belum tuntas. "
                f"Ketik 'lanjutkan' untuk meneruskan."
            )
            if on_chunk:
                on_chunk(warning)
            new_history.append({"role": "assistant", "content": warning})

        _flush_held()
        if answer_cut:
            warning = (
                f"\n\n⚠️ Jawaban terpotong batas {max_tokens} token output dan belum selesai. "
                f"Ketik 'lanjutkan' untuk meneruskan, atau naikkan batasnya dengan --max-tokens."
            )
            if on_chunk:
                on_chunk(warning)
            new_history.append({"role": "assistant", "content": warning})

        self.last_stats = {
            "iterations": iteration,
            "tool_calls": len(tools_used),
            "tools_used": tools_used,
            # Pemisahan prefill vs generate penting saat menilai "kok lambat": pada
            # model yang tidak muat di VRAM, prefill-lah yang memakan hampir seluruh
            # waktu, dan itu diperbaiki dengan cara berbeda dari generate yang lambat.
            "prefill_s": round(timing["prefill_s"], 1),
            "gen_s": round(timing["gen_s"], 1),
            "in_tokens": timing["in_tokens"],
            "out_tokens": timing["out_tokens"],
            # Anggaran & pemakaian context: satu-satunya cara melihat apakah riwayat
            # sedang dipangkas diam-diam, dan seberapa dekat kita ke batas window.
            "context_budget": budget_tokens,
            "context_used": ctx.last_report.get("total", 0),
            "context_trimmed": ctx.last_report.get("dropped", 0) + ctx.last_report.get("summarized", 0),
            # Keadaan bukti di akhir giliran. Dipakai lapisan CLI untuk memberi tahu user
            # ketika kode berubah tanpa verifikasi yang lulus — informasi itu tidak boleh
            # bergantung pada kejujuran model dalam menuliskan laporannya sendiri.
            "mutated": bool(guard.get("mutated")),
            "verified": bool(guard.get("verified")),
            "verify_fail": guard.get("verify_fail") or "",
            # Giliran ditutup dengan test gagal yang menurut model keliru. CLI tetap
            # memperingatkan — klaim itu belum diperiksa siapa pun selain model.
            "test_disputed": bool(guard.get("test_disputed") and guard.get("verify_fail")),
            "bugfix": bugfix,
            "tested": bool(guard.get("tested")),
            "design_gated": guard.get("design_gated", 0),
            "plan_offscope": guard.get("plan_offscope", 0),
            "task_mode": guard.get("mode", "chat"),
            "task_mode_initial": guard.get("mode_initial", "chat"),
            # File data user yang berubah di giliran ini tanpa disebut user. Diambil dari
            # disk, bukan dari laporan model — CLI memperingatkan user tentang ini.
            "data_changed": self._data_changed(guard, workspace_path, user_text),
            "data_gated": guard.get("data_gated", 0),
            "contract_nudged": bool(guard.get("contract_nudged")),
            "claim_nudged": guard.get("claim_nudged", 0),
            "claim_rechecked": guard.get("claim_rechecked", 0),
            "install_gated": guard.get("install_gated", 0),
            "second_opinion": guard.get("second_opinion") or {},
        }
        return new_history

    @staticmethod
    def _data_changed(guard: dict, workspace_path: str, user_text: str) -> list[str]:
        snap = guard.get("data_snapshot")
        if not snap:
            return []
        from tools import data_guard
        return [r for r in data_guard.changed_files(workspace_path, snap)
                if not data_guard.mentioned(r, user_text)]

    # -------------------------------------------------------------- dispatch

    def _dispatch(
        self, tool_name, tool_args, workspace_path,
        guard, tools_used,
        on_tool_start, on_tool_end,
        hint_text: str = "",
        tool_id: str = "",
    ) -> str:
        """Menjalankan satu tool: validasi argumen, cek izin, deteksi loop, eksekusi, laporkan."""
        tool_args, arg_error = self._prepare_call(tool_name, tool_args, hint_text)
        if arg_error:
            guard["argfail"] = guard.get("argfail", 0) + 1
            if on_tool_end:
                on_tool_end(tool_name, arg_error)
            return arg_error

        signature = f"{tool_name}:{json.dumps(tool_args, sort_keys=True, default=str)}"
        if tool_id:
            guard.setdefault("sig_by_id", {})[tool_id] = signature
        blocked = self._loop_block(tool_name, tool_args, signature, guard)
        if blocked:
            guard["blocked"] = guard.get("blocked", 0) + 1
            guard["last_blocked"] = tool_name
            if on_tool_end:
                on_tool_end(tool_name, blocked)
            return blocked

        # Gerbang desain (revisi #3 F2): dependency baru tanpa rencana trade-off ditolak
        # sekali. Diperiksa SEBELUM izin user, supaya user tidak diminta menyetujui sesuatu
        # yang toh akan ditolak; dan tidak masuk `recent`, supaya tidak dihitung sebagai
        # pengulangan oleh loop guard saat model mencoba lagi setelah menyusun rencana.
        if tool_name in MUTATING_TOOLS:
            from tools.bug_hunt import state as bug_state
            from tools.design_gate import check as design_check
            gated = design_check(workspace_path, tool_name, tool_args, guard, bug_state.plan)
            if gated:
                guard["design_gated"] = guard.get("design_gated", 0) + 1
                if on_tool_end:
                    on_tool_end(tool_name, gated)
                return gated
            # Penjaga data (eval s12): file data user dipakai sebagai tempat uji.
            from tools.data_guard import check_edit as data_check
            gated = data_check(workspace_path, tool_name, tool_args, guard)
            if gated:
                guard["data_gated"] = guard.get("data_gated", 0) + 1
                if on_tool_end:
                    on_tool_end(tool_name, gated)
                return gated
        # Review tanpa jejak (tools/claim_gate.py): install ditolak di giliran analisa.
        from tools.claim_gate import install_block
        gated = install_block(guard.get("mode_initial", "chat"), tool_name, tool_args,
                              guard.get("user_text", ""))
        if gated:
            guard["install_gated"] = guard.get("install_gated", 0) + 1
            if on_tool_end:
                on_tool_end(tool_name, gated)
            return gated
        guard["recent"].append(signature)

        if on_tool_start:
            try:
                decision = on_tool_start(tool_name, tool_args)
            except ToolDenied as e:
                # Bukan "ditolak oleh user": ToolDenied juga dilempar oleh lapisan izin
                # saat MODE yang menolak (plan mode), bukan orangnya. Pesannya sendiri
                # yang menjelaskan siapa yang menolak dan kenapa. Awalan "Ditolak"
                # dipertahankan karena dipakai untuk menandai kegagalan (baris 58, 907).
                return f"Ditolak: {e}"
            if decision is False:
                result = (
                    f"Ditolak oleh user: eksekusi '{tool_name}' tidak diizinkan. "
                    f"Jangan coba lagi dengan cara lain; tanyakan langkah yang diinginkan user."
                )
                if on_tool_end:
                    on_tool_end(tool_name, result)
                return result

        tools_used.append(tool_name)
        result = self._execute_tool(tool_name, tool_args, workspace_path)
        result = self._track_outcome(tool_name, signature, result, guard)

        failed = isinstance(result, str) and result.startswith(("Error", "Ditolak"))
        if tool_name in MUTATING_TOOLS and not failed:
            guard["mutated"] = True
            if "mode" in guard:
                guard["mode"] = escalate_mode(guard["mode"], guard.get("user_text", ""))
            # Perubahan baru membatalkan verifikasi sebelumnya: bukti yang sudah ada
            # berlaku untuk kode versi lama, bukan untuk yang barusan ditulis.
            guard["verified"] = False
            guard["tested"] = False
            guard["verify_fail"] = ""
            guard["verify_fail_tool"] = tool_name
            # Tool-nya sukses, tetapi umpan balik pasca-tulis bisa berkata file itu
            # sekarang rusak. Itu kegagalan verifikasi, bukan catatan tambahan —
            # tanpa mencatatnya, agent boleh menyatakan selesai atas file yang
            # bahkan tidak bisa di-parse.
            if isinstance(result, str) and (
                "TIDAK BISA di-parse" in result or "[BUG]" in result
            ):
                guard["verify_fail"] = (
                    f"'{tool_name}' berhasil menulis, tetapi pemeriksaan otomatis setelah "
                    f"penulisan menemukan kerusakan di file itu."
                )
            # File yang tidak bisa di-parse akibat edit barusan harus diperbaiki lebih dulu.
            # Kejadian nyata (17 Okt 2026, nemotron-3-super): setelah merusak cli.py, model
            # membaca ulang file itu belasan kali dengan offset yang sedikit berbeda — penjaga
            # signature identik tidak pernah kena — sampai user menghentikannya.
            path = tool_args.get("relative_path") or ""
            if path:
                guard.setdefault("mutated_paths", set()).add(path)
                # Rencana terstruktur (revisi #9): file di luar rencana diberi catatan,
                # sekali per file per giliran. Catatan, bukan penolakan — file test atau
                # import pendukung sah ditambahkan, dan gerbang yang salah menolak lebih
                # mahal daripada satu kalimat pengingat.
                from core.plan_doc import state as plan_state
                diberi = guard.setdefault("plan_noted", set())
                note = "" if path in diberi else plan_state.scope_note(path)
                if note and isinstance(result, str):
                    diberi.add(path)
                    guard["plan_offscope"] = guard.get("plan_offscope", 0) + 1
                    result += note
            self._release_mutated(guard, path, signature)
            if isinstance(result, str) and "TIDAK BISA di-parse" in result:
                guard["broken"] = {"path": path, "calls": 0}
            elif guard.get("broken", {}).get("path") == path:
                guard.pop("broken")
        else:
            outcome = verification_outcome(tool_name, result, tool_args)
            if outcome == "pass":
                guard["verified"] = True
                guard["verify_fail"] = ""
                # Render halaman = eksekusi nyata (browser menjalankan HTML/CSS/JS-nya), jadi
                # untuk perbaikan UI ia setara test: tanpa ini gerbang bug-fix menuntut
                # run_tests di proyek statis yang tidak punya test sama sekali.
                if tool_name in TESTING_TOOLS or (
                        tool_name == "code_check" and RENDER_PASS_MARK in str(result)):
                    guard["tested"] = True
            elif outcome == "fail":
                # Verifikasi yang GAGAL bukan bukti — dan yang lebih penting, ia
                # tidak boleh menghapus fakta bahwa belum ada bukti sama sekali.
                guard["verified"] = False
                guard["verify_fail"] = _first_lines(result)
                guard["verify_fail_tool"] = tool_name

        if on_tool_end:
            on_tool_end(tool_name, result)
        return result

    # ----------------------------------------------------------- loop guard
    #
    # Model lokal cenderung mengulang pemanggilan tool yang gagal apa adanya
    # sampai batas iterasi habis. Penjaga di bawah memutus pola itu lebih awal
    # dan mengganti pesan error yang sama dengan instruksi pemulihan konkret.

    @staticmethod
    def _release_mutated(guard: dict, path: str, own_signature: str) -> None:
        """
        Mengizinkan lagi pembacaan dan edit pada file yang baru saja berubah.

        Hasil read_file sebelum edit menggambarkan isi file versi LAMA. Membacanya ulang
        setelah edit bukan perulangan sia-sia — itu satu-satunya cara mendapat old_string
        yang benar. Kejadian nyata (18 Okt 2026, todo_rust): setelah beberapa edit pada
        repository.rs, edit_file gagal dan pesannya menyuruh "baca ulang file", tetapi
        read_file diblokir karena sudah dipanggil 2 kali di giliran itu. Model terpaksa
        mengedit berdasarkan isi basi, gagal lagi, dan _give_up menghentikan giliran.
        Begitu juga edit yang gagal pada versi lama: hasilnya belum tentu sama di versi baru.
        """
        target = os.path.normpath(path) if path else ""
        if not target:
            return
        guard["recent"] = [
            s for s in guard["recent"]
            if s == own_signature or _signature_path(s) != target
        ]
        for sig in [s for s in guard["failed"] if _signature_path(s) == target]:
            guard["failed"].pop(sig)
        repeats = guard.get("evicted_repeats") or {}
        for sig in [s for s in repeats if _signature_path(s) == target]:
            repeats.pop(sig)

    @staticmethod
    def _loop_block(tool_name, tool_args, signature, guard) -> str | None:
        """Mengembalikan pesan penolakan bila pemanggilan ini jelas perulangan sia-sia."""
        broken = guard.get("broken")
        if broken and tool_name not in MUTATING_TOOLS:
            broken["calls"] += 1
            if broken["calls"] > MAX_CALLS_WHILE_BROKEN:
                return (
                    f"Error: '{broken['path']}' masih TIDAK BISA di-parse akibat edit Anda sendiri, "
                    f"dan '{tool_name}' tidak dijalankan sampai file itu diperbaiki. Lokasi "
                    f"kerusakannya sudah ada di hasil edit terakhir di atas — membacanya lagi tidak "
                    f"menambah informasi. Panggil edit_file pada '{broken['path']}' SEKARANG dengan "
                    f"start_line & end_line untuk memperbaiki baris itu."
                )

        streak = guard.get("streak", {}).get(tool_name, 0)
        if streak >= MAX_HARD_FAILURE_STREAK:
            alt = (
                "Untuk file kecil, tulis ulang SELURUH isinya dengan write_file berdasarkan isi "
                "terkini yang sudah Anda baca. "
                if tool_name == "edit_file" else ""
            )
            return (
                f"Error: '{tool_name}' sudah gagal {streak} kali berturut-turut, jadi diblokir "
                f"untuk sisa giliran ini — mengulangnya dengan variasi argumen tidak membuat "
                f"kemajuan. {alt}Kalau tidak ada jalan lain, berhenti dan laporkan ke user apa "
                f"yang ingin diubah dan error terakhirnya."
            )

        recent = guard["recent"]

        # Hasilnya sudah dibuang dari context oleh pemangkasan: pemanggilan ulang
        # BUKAN perulangan sia-sia, ia satu-satunya cara mendapatkan kembali data
        # yang memang sudah tidak ada. Izin dipulihkan sekali per pembuangan.
        # Pemanggilan ulang itu sendiri tidak memicu eviction lagi bila diblokir, sehingga
        # batasnya dicek terpisah dari set 'evicted' — kalau tidak, panggilan berikutnya
        # lolos lewat jalur biasa (signature-nya sudah dihapus dari 'recent').
        repeats = guard.setdefault("evicted_repeats", {})
        if signature in guard.get("evicted", set()):
            guard["evicted"].discard(signature)
            repeats[signature] = repeats.get(signature, 0) + 1
            if repeats[signature] <= MAX_EVICTED_REPEATS:
                return None
        if tool_name not in REPEATABLE_TOOLS and repeats.get(signature, 0) > MAX_EVICTED_REPEATS:
            path = tool_args.get("relative_path") or tool_args.get("path") or ""
            target = f" pada '{path}'" if path else ""
            return (
                f"Error: '{tool_name}'{target} sudah diulang {MAX_EVICTED_REPEATS} kali karena "
                f"hasilnya terus terbuang dari context — context window terlalu sempit untuk "
                f"memuatnya utuh, jadi mengulangnya lagi tidak akan berhasil. Ganti pendekatan:\n"
                f"1. Ambil bagian yang lebih kecil: read_file dengan offset/limit, atau grep.\n"
                f"2. Kalau sudah tahu baris yang harus diubah, panggil edit_file dengan "
                f"start_line & end_line sekarang.\n"
                f"3. Kalau tetap buntu, jelaskan ke user bahwa window model terlalu kecil."
            )

        if tool_name in DETERMINISTIC_TOOLS and guard["failed"].get(signature, 0) >= MAX_SAME_FAILURE:
            path = tool_args.get("relative_path") or tool_args.get("path") or "file itu"
            extra = ""
            if tool_name == "edit_file":
                # Menyuruh "salin lebih teliti" adalah nasihat yang sudah gagal dua kali
                # di titik ini. Jalur nomor baris tidak menuntut penyalinan sama sekali,
                # jadi itulah yang ditawarkan lebih dulu.
                extra = (
                    f"1. Panggil edit_file lagi dengan start_line & end_line (nomor baris dari "
                    f"output read_file) alih-alih old_string — jalur itu tidak perlu menyalin teks "
                    f"apa pun, jadi tidak bisa gagal karena selisih karakter.\n"
                )
            return (
                f"Error: pemanggilan '{tool_name}' ini SUDAH gagal {MAX_SAME_FAILURE} kali dengan argumen "
                f"yang sama, jadi tidak dijalankan lagi — hasilnya pasti sama. Ganti pendekatan sekarang:\n"
                f"{extra}"
                f"2. Salin teksnya PERSIS (tanpa nomor baris) dari isi file terkini yang sudah ada di "
                f"percakapan — pesan error edit sebelumnya menampilkannya — atau panggil "
                f"read_file('{path}') dengan offset di sekitar bagian yang mau diubah.\n"
                f"3. Atau perkecil old_string menjadi satu baris unik saja.\n"
                f"4. Kalau tetap tidak bisa, jelaskan ke user apa yang menghalangi — jangan mencoba lagi "
                f"dengan argumen yang sama."
            )

        web_limit = (MAX_WEB_SEARCHES if tool_name in WEB_SEARCH_TOOLS
                     else MAX_WEB_FETCHES if tool_name == "fetch_url" else None)
        if web_limit is not None:
            used = guard.setdefault("web_calls", {})
            kind = "fetch" if tool_name == "fetch_url" else "search"
            if used.get(kind, 0) >= web_limit:
                return (
                    f"Error: anggaran riset web giliran ini habis ({web_limit} "
                    f"{'halaman dibaca' if kind == 'fetch' else 'pencarian'}), jadi '{tool_name}' "
                    f"tidak dijalankan. Mencari lebih banyak tidak akan membantu: hasil yang ada "
                    f"di atas adalah yang bisa ditemukan. Kembali ke bukti lokal (kode, log, "
                    f"reproduksi), uji hipotesis terbaik dari hasil web yang sudah ada, atau "
                    f"laporkan ke user apa yang sudah dicari dan apa yang belum terjawab."
                )

        if recent[-2:].count(signature) == 2:
            return CodingAgent._repeat_message(
                tool_name, tool_args,
                "dengan argumen yang sama persis diulang 3 kali berturut-turut",
            )

        # Pemanggilan identik yang berulang TIDAK berurutan: model lokal sering
        # berputar (code_context → read_file → code_context → read_file ...) sampai
        # batas iterasi habis. Pengulangan kedua masih wajar — membaca ulang file
        # setelah diedit itu verifikasi — tetapi yang ketiga tidak menambah informasi
        # apa pun, dan tiap putaran memakan satu panggilan model penuh.
        # Tool di REPEATABLE_TOOLS dikecualikan: menjalankan test/pemeriksaan yang sama
        # setelah kode diperbaiki justru cara memverifikasi.
        if tool_name not in REPEATABLE_TOOLS and recent.count(signature) >= 2:
            return CodingAgent._repeat_message(
                tool_name, tool_args, "dengan argumen yang sama sudah dipanggil 2 kali di giliran ini",
            )
        if web_limit is not None:
            used[kind] = used.get(kind, 0) + 1  # hanya pemanggilan yang benar-benar jalan
        return None

    @staticmethod
    def _repeat_message(tool_name: str, tool_args: dict, what: str) -> str:
        """Pesan blokir pengulangan yang menawarkan jalan yang MASIH terbuka."""
        # Menyuruh "baca ulang" di sini sama dengan mengulang tool yang baru saja diblokir.
        path = tool_args.get("relative_path") or tool_args.get("path") or ""
        if path:
            return (
                f"Error: '{tool_name}' pada '{path}' {what}, jadi tidak dijalankan lagi. "
                f"'{path}' TIDAK berubah sejak itu (setiap edit yang berhasil membuka izin baca "
                f"lagi), jadi isi yang ada di percakapan di atas masih akurat. Pilih salah satu:\n"
                f"1. Untuk mengubah file: panggil edit_file dengan start_line & end_line yang "
                f"diambil dari output baca terakhir — tidak perlu menyalin old_string.\n"
                f"2. Untuk melihat bagian lain: ubah argumennya (offset/rentang berbeda), atau "
                f"cari dengan grep.\n"
                f"3. Kalau informasinya sudah cukup, tulis jawaban akhir sekarang."
            )
        return (
            f"Error: '{tool_name}' {what}, jadi tidak dijalankan lagi — hasilnya sudah ada di "
            f"percakapan di atas. Pakai hasil itu. Kalau butuh informasi lain, ubah argumennya "
            f"(file/rentang/target yang berbeda); kalau informasinya sudah cukup, kerjakan "
            f"perubahannya atau tulis jawaban akhir sekarang."
        )

    @staticmethod
    def _attach_pending_images(api_messages: list[dict], new_history: list[dict]) -> None:
        """
        Gambar dari view_image untuk model yang bisa melihat (revisi #5 F3).

        Pesan berperan 'tool' hanya boleh berisi teks di API OpenAI-compatible, jadi gambar
        dikirim sebagai pesan 'user' bergambar tepat setelah hasil tool. Base64-nya hanya
        masuk `api_messages` giliran ini; riwayat yang disimpan cukup mencatat path-nya —
        menyimpan base64 berarti mengirim ulang ratusan KB di setiap giliran berikutnya.
        Bila router berpindah ke model buta, RouterProvider membuang bagian gambarnya.
        """
        try:
            from tools.image_tools import take_pending
        except Exception:
            return
        items = take_pending()
        if not items:
            return
        paths = ", ".join(it["path"] for it in items)
        content = [{"type": "text", "text": f"[Gambar dari view_image: {paths}]"}]
        content += [{"type": "image_url",
                     "image_url": {"url": f"data:{it['mime']};base64,{it['b64']}"}}
                    for it in items]
        api_messages.append({"role": "user", "content": content})
        new_history.append({"role": "user",
                            "content": f"[Gambar dari view_image dilampirkan: {paths}]"})

    @staticmethod
    def _give_up(guard, new_history, on_chunk) -> bool:
        """
        Menghentikan giliran saat model hanya mengulang pemanggilan yang sudah diblokir.

        Lebih baik berhenti dan melapor daripada menghabiskan sisa iterasi untuk
        error yang sama — itu yang membuat agent terlihat 'ngelantur'.
        """
        if guard.get("argfail", 0) >= MAX_ARG_FAILURES:
            message = (
                f"\n\n⚠️ Saya menghentikan giliran ini: model mengirim pemanggilan tool tanpa "
                f"parameter wajib sebanyak {guard['argfail']} kali. Ini biasanya terjadi saat "
                f"jawaban model terpotong batas token di tengah tool call — sering karena "
                f"perubahan yang diminta terlalu besar untuk sekali jalan.\n"
                f"Yang membantu: pecah permintaan jadi langkah kecil (satu fungsi per permintaan), "
                f"naikkan `--max-tokens`, atau pakai model yang lebih patuh format tool call "
                f"(mis. qwen2.5-coder)."
            )
            if on_chunk:
                on_chunk(message)
            new_history.append({"role": "assistant", "content": message})
            return True

        if guard.get("blocked", 0) < MAX_BLOCKED_CALLS:
            return False
        broken = guard.get("broken")
        if broken:
            # Pesan umum di bawah (old_string tidak cocok) menyesatkan di sini, dan yang paling
            # penting justru tidak terucap: file user sedang dalam keadaan rusak.
            message = (
                f"\n\n⚠️ Saya menghentikan giliran ini: edit saya membuat `{broken['path']}` "
                f"TIDAK BISA di-parse, dan saya tidak berhasil memperbaikinya. File itu masih "
                f"rusak sekarang. Lihat diff edit terakhir di atas, lalu kembalikan bagian itu "
                f"(mis. `git checkout -p {broken['path']}`) atau sebutkan baris yang harus saya ganti."
            )
            if on_chunk:
                on_chunk(message)
            new_history.append({"role": "assistant", "content": message})
            return True
        # Penyebab dan saran disesuaikan dengan tool yang terakhir diblokir. Dulu pesannya
        # selalu soal `old_string`, termasuk saat yang berputar adalah grep atau pencarian
        # web — user lalu mencari kesalahan edit yang tidak pernah ada.
        last = guard.get("last_blocked") or ""
        if last in ("edit_file", "write_file"):
            hint = (
                "biasanya penyebabnya `old_string` yang tidak cocok dengan isi file. "
                "Coba sebutkan nomor baris yang harus diubah (mis. \"ganti baris 20-24 jadi ...\") "
                "supaya saya mengeditnya lewat rentang baris, atau perjelas perubahan yang Anda inginkan."
            )
        elif last in WEB_SEARCH_TOOLS or last == "fetch_url":
            hint = (
                "riset web tidak menemukan sumber yang relevan dalam anggaran giliran ini. "
                "Kirim pesan error lengkap, versi library/runtime, dan langkah reproduksinya, "
                "atau sebutkan URL dokumentasi/issue yang ingin saya baca."
            )
        else:
            hint = (
                f"model terus memanggil `{last or 'tool'}` dengan argumen yang hasilnya sudah ada "
                f"di atas. Perjelas langkah berikutnya yang Anda inginkan (mis. file/fungsi yang "
                f"harus diubah), atau minta saya menulis kesimpulan dari informasi yang sudah ada."
            )
        message = (
            "\n\n⚠️ Saya menghentikan giliran ini: pemanggilan tool yang sama terus diulang "
            "padahal sudah gagal, jadi tidak ada kemajuan. Lihat pesan error terakhir di atas — "
            + hint
        )
        if on_chunk:
            on_chunk(message)
        new_history.append({"role": "assistant", "content": message})
        return True

    @staticmethod
    def _track_outcome(tool_name, signature, result, guard) -> str:
        """Mencatat sukses/gagal dan menambahkan instruksi eskalasi saat gagal berturut-turut."""
        failed = isinstance(result, str) and result.startswith(("Error", "Ditolak"))
        streaks = guard["streak"]

        if not failed:
            streaks[tool_name] = 0
            return result

        guard["failed"][signature] = guard["failed"].get(signature, 0) + 1
        streaks[tool_name] = streaks.get(tool_name, 0) + 1
        if streaks[tool_name] < MAX_FAILURE_STREAK:
            return result

        return result + (
            f"\n\n[PERINGATAN SISTEM] '{tool_name}' sudah gagal {streaks[tool_name]} kali berturut-turut. "
            f"Berhenti mengulang pola yang sama. Pilih salah satu: (a) kumpulkan fakta baru dulu "
            f"(read_file pada rentang baris yang tepat, grep untuk menemukan lokasi sebenarnya), "
            f"(b) pakai tool lain untuk mencapai tujuan yang sama, atau (c) berhenti dan laporkan ke user "
            f"apa yang gagal beserta pesan errornya. JANGAN mengarang isi file — baca dulu."
        )
