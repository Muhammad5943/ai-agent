import json

from core.config import parse_text_tool_call
from core.prompts import build_system_prompt
from core.llm_provider import LLMProvider
from tools.terminal_tools import ToolRegistry

# Batas kasar ukuran percakapan yang dikirim ke model (karakter, ~4 char/token).
DEFAULT_CONTEXT_CHAR_BUDGET = 240_000


class ToolDenied(Exception):
    """Dilempar saat user menolak eksekusi sebuah tool."""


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

    def __init__(self, provider: LLMProvider, tool_registry: ToolRegistry):
        self.provider = provider
        self.tool_registry = tool_registry
        self.last_stats: dict = {}

    # ------------------------------------------------------------------ utils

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

    def _execute_tool(self, tool_name: str, tool_args: dict, workspace_path: str) -> str:
        tool = self.tool_registry.get(tool_name)
        if not tool:
            available = ", ".join(self.tool_registry.names())
            return f"Error: Tool '{tool_name}' tidak dikenal. Tool yang tersedia: {available}"
        if "_raw" in tool_args and len(tool_args) == 1:
            return (
                f"Error: argumen untuk '{tool_name}' bukan JSON object yang valid. "
                f"Kirim ulang sebagai object JSON sesuai skema tool."
            )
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
        context_budget: int = DEFAULT_CONTEXT_CHAR_BUDGET,
    ) -> list[dict]:
        """
        Menjalankan ReAct loop sampai model berhenti memanggil tool.

        Callbacks:
            on_chunk(delta: str)                  -> dipanggil tiap potongan teks baru.
            on_tool_start(name: str, args: dict)  -> kembalikan False untuk MENOLAK eksekusi tool.
            on_tool_end(name: str, result: str)   -> dipanggil setelah tool selesai.

        Returns:
            list[dict]: pesan-pesan baru yang dihasilkan selama loop ini.
        """
        system_prompt = build_system_prompt(workspace_path)
        api_messages: list[dict] = [{"role": "system", "content": system_prompt}]

        for msg in messages:
            payload = {"role": msg["role"], "content": msg.get("content", "")}
            for key in ("tool_calls", "tool_call_id", "name"):
                if msg.get(key):
                    payload[key] = msg[key]
            api_messages.append(payload)

        new_history: list[dict] = []
        recent_signatures: list[str] = []
        tools_used: list[str] = []
        iteration = 0
        malformed_retries = 0

        while iteration < max_iterations:
            iteration += 1
            api_messages = self._compact(api_messages, context_budget)

            full_response = ""
            tool_calls_detected: list[dict] = []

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
                elif chunk["type"] == "tool_calls":
                    tool_calls_detected = chunk["tool_calls"]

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
                        recent_signatures, tools_used,
                        on_tool_start, on_tool_end,
                    )

                    tool_msg = {
                        "role": "tool",
                        "tool_call_id": tool_id,
                        "name": tool_name,
                        "content": result,
                    }
                    api_messages.append(tool_msg)
                    new_history.append(tool_msg)
                continue

            # --- B. Fallback: tool call ditulis sebagai blok JSON di teks ---
            tool_name, tool_args = parse_text_tool_call(full_response)
            if tool_name and tool_args is not None:
                assistant_msg = {"role": "assistant", "content": full_response}
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)

                result = self._dispatch(
                    tool_name, tool_args, workspace_path,
                    recent_signatures, tools_used,
                    on_tool_start, on_tool_end,
                )

                tool_msg = {
                    "role": "user",
                    "content": f"[HASIL TOOL '{tool_name}']:\n{result}",
                }
                api_messages.append(tool_msg)
                new_history.append(tool_msg)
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

            # --- D. Tidak ada tool call lagi: selesai ---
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
        }
        return new_history

    # -------------------------------------------------------------- dispatch

    def _dispatch(
        self, tool_name, tool_args, workspace_path,
        recent_signatures, tools_used,
        on_tool_start, on_tool_end,
    ) -> str:
        """Menjalankan satu tool: cek izin, deteksi loop, eksekusi, laporkan."""
        signature = f"{tool_name}:{json.dumps(tool_args, sort_keys=True, default=str)}"
        if recent_signatures[-2:].count(signature) == 2:
            return (
                f"Error: pemanggilan '{tool_name}' dengan argumen yang sama persis diulang 3 kali "
                f"tanpa hasil berbeda. Hentikan pengulangan — ubah pendekatan Anda, atau laporkan "
                f"ke user apa yang menghalangi."
            )
        recent_signatures.append(signature)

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

        if on_tool_end:
            on_tool_end(tool_name, result)
        return result
