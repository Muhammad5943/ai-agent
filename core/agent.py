import json

from core.config import parse_text_tool_call
from core.prompts import build_system_prompt
from core.llm_provider import LLMProvider
from tools.terminal_tools import ToolRegistry

# Batas kasar ukuran percakapan yang dikirim ke model (karakter, ~4 char/token).
DEFAULT_CONTEXT_CHAR_BUDGET = 240_000


class ToolDenied(Exception):
    """Dilempar saat user menolak eksekusi sebuah tool."""


# Tool yang deterministik: argumen sama + sudah gagal 2x = pasti gagal lagi,
# jadi percobaan ketiga diblokir. (run_terminal_command TIDAK termasuk — perintah
# yang sama wajar dijalankan ulang setelah kode diperbaiki.)
DETERMINISTIC_TOOLS = {"edit_file", "write_file"}

MAX_SAME_FAILURE = 2
MAX_FAILURE_STREAK = 3
# Batas berapa kali pemanggilan yang sudah diblokir masih diulang sebelum giliran
# dihentikan — supaya user tidak menonton error yang sama sampai iterasi habis.
MAX_BLOCKED_CALLS = 3
# Tool call yang datang tanpa parameter wajib. Tiap percobaan gagal memakan satu
# putaran model penuh (pada model lokal besar: prefill + generate = puluhan detik),
# jadi batasnya rendah dan pesan pemulihannya harus langsung berguna.
MAX_ARG_FAILURES = 3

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

    def __init__(self, provider: LLMProvider, tool_registry: ToolRegistry, subagent_role: str | None = None):
        self.provider = provider
        self.raw_tool_registry = tool_registry
        
        if subagent_role:
            from core.subagents import get_subagent_role
            self.role = get_subagent_role(subagent_role)
            self.tool_registry = self.role.filter_registry(tool_registry)
        else:
            self.role = None
            self.tool_registry = tool_registry

        self.last_stats: dict = {}
        self._system_cache: tuple[str, str] = ("", "")

    # ------------------------------------------------------------------ utils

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
    def _msg_size(msg: dict) -> int:
        content = msg.get("content", "")
        if isinstance(content, list):
            return sum(len(str(p)) for p in content)
        return len(str(content))

    def _compact(self, api_messages: list[dict], budget: int) -> list[dict]:
        """
        Memangkas percakapan agar muat di context window.

        Strategi: system prompt dan pesan-pesan terbaru dipertahankan utuh;
        hasil tool yang lama dipangkas jadi ringkasan pendek, karena isinya
        sudah tercermin di keputusan model berikutnya.
        """
        total = sum(self._msg_size(m) for m in api_messages)
        if total <= budget:
            return api_messages

        keep_recent = 12
        head = api_messages[:1]                    # system prompt
        middle = api_messages[1:-keep_recent] if len(api_messages) > keep_recent + 1 else []
        tail = api_messages[-keep_recent:] if len(api_messages) > keep_recent + 1 else api_messages[1:]

        compacted = []
        for m in middle:
            if m.get("role") == "tool" and self._msg_size(m) > 1500:
                shrunk = dict(m)
                content = str(m.get("content", ""))
                shrunk["content"] = (
                    content[:800]
                    + f"\n\n... [hasil tool lama dipangkas, {len(content) - 800} karakter dihilangkan "
                      f"untuk menghemat context. Panggil ulang tool bila detailnya masih dibutuhkan.]"
                )
                compacted.append(shrunk)
            else:
                compacted.append(m)

        result = head + compacted + tail
        total = sum(self._msg_size(m) for m in result)

        # Masih kebesaran: buang pesan-pesan tertua (selain system prompt).
        while total > budget and len(result) > keep_recent + 2:
            removed = result.pop(1)
            total -= self._msg_size(removed)

        # Upaya terakhir: pangkas isi hasil tool dari yang tertua, sisakan 3 pesan
        # terakhir utuh karena itulah konteks langsung yang sedang dikerjakan model.
        if total > budget:
            for idx in range(1, max(1, len(result) - 3)):
                if total <= budget:
                    break
                m = result[idx]
                if m.get("role") != "tool":
                    continue
                size = self._msg_size(m)
                if size <= 400:
                    continue
                # Salin dulu: dict yang sama juga dipegang riwayat percakapan milik
                # pemanggil, jadi memangkas in-place akan menghapus data user.
                shrunk = dict(m)
                shrunk["content"] = str(m.get("content", ""))[:400] + \
                    "\n\n... [dipangkas untuk menghemat context]"
                result[idx] = shrunk
                total -= size - self._msg_size(shrunk)
        return result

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
        context_budget: int = DEFAULT_CONTEXT_CHAR_BUDGET,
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
        guard = {"recent": [], "failed": {}, "streak": {}, "blocked": 0, "argfail": 0}
        tools_used: list[str] = []
        iteration = 0
        malformed_retries = 0
        empty_retries = 0
        truncated_retries = 0
        timing = {"prefill_s": 0.0, "gen_s": 0.0, "in_tokens": 0, "out_tokens": 0}

        while iteration < max_iterations:
            iteration += 1
            api_messages = self._compact(api_messages, context_budget)

            full_response = ""
            thinking_text = ""
            tool_calls_detected: list[dict] = []
            done_reason = ""

            stream = self.provider.chat_stream(
                messages=api_messages,
                model=model,
                tools=self.tool_registry.to_openai_tools(),
                temperature=temperature,
                max_tokens=max_tokens,
            )

            for chunk in stream:
                if chunk["type"] == "content":
                    delta = chunk["delta"]
                    full_response += delta
                    if on_chunk:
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
                    )

                    tool_msg = {
                        "role": "tool",
                        "tool_call_id": tool_id,
                        "name": tool_name,
                        "content": result,
                    }
                    api_messages.append(tool_msg)
                    new_history.append(tool_msg)

                if self._give_up(guard, new_history, on_chunk):
                    break
                continue

            # --- B. Fallback: tool call ditulis sebagai blok JSON di teks ---
            tool_name, tool_args = parse_text_tool_call(full_response)
            if tool_name and tool_args is not None:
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
            if done_reason == "length" and truncated_retries < 2:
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

            # --- E. Tidak ada tool call lagi: selesai ---
            new_history.append({"role": "assistant", "content": full_response})
            break
        else:
            warning = (
                f"\n\n⚠️ Batas {max_iterations} iterasi tercapai — pekerjaan mungkin belum tuntas. "
                f"Ketik 'lanjutkan' untuk meneruskan."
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
        }
        return new_history

    # -------------------------------------------------------------- dispatch

    def _dispatch(
        self, tool_name, tool_args, workspace_path,
        guard, tools_used,
        on_tool_start, on_tool_end,
        hint_text: str = "",
    ) -> str:
        """Menjalankan satu tool: validasi argumen, cek izin, deteksi loop, eksekusi, laporkan."""
        tool_args, arg_error = self._prepare_call(tool_name, tool_args, hint_text)
        if arg_error:
            guard["argfail"] = guard.get("argfail", 0) + 1
            if on_tool_end:
                on_tool_end(tool_name, arg_error)
            return arg_error

        signature = f"{tool_name}:{json.dumps(tool_args, sort_keys=True, default=str)}"
        blocked = self._loop_block(tool_name, tool_args, signature, guard)
        if blocked:
            guard["blocked"] = guard.get("blocked", 0) + 1
            if on_tool_end:
                on_tool_end(tool_name, blocked)
            return blocked
        guard["recent"].append(signature)

        if on_tool_start:
            try:
                decision = on_tool_start(tool_name, tool_args)
            except ToolDenied as e:
                return f"Ditolak oleh user: {e}"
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

        if on_tool_end:
            on_tool_end(tool_name, result)
        return result

    # ----------------------------------------------------------- loop guard
    #
    # Model lokal cenderung mengulang pemanggilan tool yang gagal apa adanya
    # sampai batas iterasi habis. Penjaga di bawah memutus pola itu lebih awal
    # dan mengganti pesan error yang sama dengan instruksi pemulihan konkret.

    @staticmethod
    def _loop_block(tool_name, tool_args, signature, guard) -> str | None:
        """Mengembalikan pesan penolakan bila pemanggilan ini jelas perulangan sia-sia."""
        recent = guard["recent"]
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
                f"2. Panggil read_file('{path}') dengan offset di sekitar bagian yang mau diubah, lalu "
                f"salin teksnya PERSIS dari output itu (tanpa nomor baris) sebagai old_string.\n"
                f"3. Atau perkecil old_string menjadi satu baris unik saja.\n"
                f"4. Kalau tetap tidak bisa, jelaskan ke user apa yang menghalangi — jangan mencoba lagi "
                f"dengan argumen yang sama."
            )

        if recent[-2:].count(signature) == 2:
            return (
                f"Error: pemanggilan '{tool_name}' dengan argumen yang sama persis diulang 3 kali "
                f"tanpa hasil berbeda. Hentikan pengulangan — ubah pendekatan Anda, atau laporkan "
                f"ke user apa yang menghalangi."
            )

        # Pemanggilan identik yang berulang TIDAK berurutan: model lokal sering
        # berputar (code_context → read_file → code_context → read_file ...) sampai
        # batas iterasi habis. Pengulangan kedua masih wajar — membaca ulang file
        # setelah diedit itu verifikasi — tetapi yang ketiga tidak menambah informasi
        # apa pun, dan tiap putaran memakan satu panggilan model penuh.
        # run_terminal_command dikecualikan: menjalankan test yang sama setelah kode
        # diperbaiki justru cara memverifikasi.
        if tool_name != "run_terminal_command" and recent.count(signature) >= 2:
            return (
                f"Error: '{tool_name}' dengan argumen yang sama sudah dipanggil 2 kali di giliran "
                f"ini, jadi tidak dijalankan lagi — hasilnya sudah ada di percakapan di atas. "
                f"Pakai hasil itu. Kalau butuh informasi lain, ubah argumennya (file/rentang/target "
                f"yang berbeda); kalau informasinya sudah cukup, kerjakan perubahannya atau tulis "
                f"jawaban akhir sekarang."
            )
        return None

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
        message = (
            "\n\n⚠️ Saya menghentikan giliran ini: pemanggilan tool yang sama terus diulang "
            "padahal sudah gagal, jadi tidak ada kemajuan. Lihat pesan error terakhir di atas — "
            "biasanya penyebabnya `old_string` yang tidak cocok dengan isi file. "
            "Coba sebutkan nomor baris yang harus diubah (mis. \"ganti baris 20-24 jadi ...\") "
            "supaya saya mengeditnya lewat rentang baris, atau perjelas perubahan yang Anda inginkan."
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
