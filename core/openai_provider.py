import json
from openai import OpenAI
from core.llm_provider import LLMProvider, DEFAULT_CONTEXT_WINDOW

def sanitize_messages_for_fallback(messages: list[dict]) -> list[dict]:
    """Mengubah format pesan agar aman digunakan pada model tanpa dukungan vision/tools."""
    clean_msgs = []
    for m in messages:
        if m.get("role") == "tool":
            clean_msgs.append({
                "role": "user",
                "content": f"[Tool Result]:\n{m.get('content', '')}"
            })
            continue
            
        new_msg = {"role": m.get("role", "user")}
        content = m.get("content", "")
        
        if isinstance(content, list):
            text_parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
            new_msg["content"] = "\n".join(text_parts)
        else:
            new_msg["content"] = str(content)
            
        clean_msgs.append(new_msg)
    return clean_msgs

def to_wire_messages(messages: list[dict]) -> list[dict]:
    """
    Menerjemahkan tool_calls dari bentuk internal agent ke format wire OpenAI.

    Agent menyimpan tool call sebagai {"id", "name", "arguments": dict} — bentuk yang
    sama untuk semua provider. API OpenAI menuntut {"id", "type": "function",
    "function": {"name", "arguments": <string JSON>}}. Tanpa terjemahan ini, riwayat
    yang dikirim mulai iterasi KEDUA sudah cacat: sebagian provider membalas 400,
    sebagian lagi diam-diam mengabaikan tool call sebelumnya sehingga model kehilangan
    jejak apa yang sudah dikerjakannya dan mengulang langkah yang sama.

    Idempoten: pesan yang sudah berformat wire dibiarkan apa adanya.
    """
    out: list[dict] = []
    for msg in messages:
        calls = msg.get("tool_calls")
        if msg.get("role") != "assistant" or not calls:
            out.append(msg)
            continue

        converted = []
        for i, tc in enumerate(calls):
            if isinstance(tc.get("function"), dict):
                converted.append(tc)
                continue
            args = tc.get("arguments", {})
            if not isinstance(args, str):
                args = json.dumps(args, ensure_ascii=False)
            converted.append({
                "id": tc.get("id") or f"call_{i}",
                "type": "function",
                "function": {"name": tc.get("name", ""), "arguments": args},
            })

        new_msg = {**msg, "tool_calls": converted}
        # Skema OpenAI memperbolehkan content null pada pesan yang berisi tool call;
        # string kosong ditolak sebagian provider.
        if not new_msg.get("content"):
            new_msg["content"] = None
        out.append(new_msg)
    return out


def _reasoning_of(delta) -> str:
    """
    Isi kanal penalaran, bila providernya memisahkan itu dari jawaban.

    Model reasoning yang dilayani lewat endpoint OpenAI-compatible (gpt-oss,
    deepseek-r1, glm) mengirim penalarannya di field 'reasoning', bukan 'content'.
    Tanpa dibaca, layar terlihat diam total padahal model sedang menulis — dan lebih
    parah, tanda bahwa penalaran itulah yang menghabiskan anggaran token jadi tidak
    kelihatan sama sekali.
    """
    for attr in ("reasoning", "reasoning_content"):
        val = getattr(delta, attr, None)
        if isinstance(val, str) and val:
            return val
    extra = getattr(delta, "model_extra", None) or {}
    for key in ("reasoning", "reasoning_content"):
        val = extra.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


# Window per keluarga model, dicocokkan sebagai substring pada id model (nama vendor
# ikut dibawa: 'google/gemma-4-26b-a4b-it:free'). Angkanya sengaja di bawah spesifikasi
# resmi: melebihi window tidak memunculkan error, hanya pemotongan diam-diam dari token
# tertua — dan pemotongan itu memakan system prompt lebih dulu.
MODEL_CONTEXT_WINDOWS: list[tuple[str, int]] = [
    ("gemini-3", 1_000_000),
    ("gemini-2", 1_000_000),
    ("gemini", 128_000),
    ("gpt-4o", 128_000),
    ("gpt-5", 256_000),
    ("gpt-oss", 128_000),
    ("nemotron", 128_000),
    ("deepseek-v4", 128_000),
    ("deepseek", 64_000),
    ("glm-5", 128_000),
    ("glm", 128_000),
    # Needle-nya sengaja memuat nama vendor. Katalog OpenRouter 30 Agustus 2026
    # menyebut 1.048.576 token untuk 'minimax/minimax-m3:free', tetapi model yang
    # sama di NVIDIA NIM ber-id 'minimaxai/minimax-m3' dan window deployment-nya
    # tidak diumumkan — jadi hanya yang angkanya benar-benar terbaca yang dinaikkan,
    # sisanya tetap jatuh ke 128k yang konservatif di baris bawah.
    ("minimax/minimax-m3", 1_000_000),
    ("minimax", 128_000),
    ("step-3", 64_000),
    ("qwen3", 256_000),
    ("qwen", 128_000),
    # Diukur dari katalog OpenRouter 26 Agustus 2026, bukan ditebak: laguna 262.144,
    # north-mini-code 256.000. Angka ini menentukan anggaran riwayat agent — menebak
    # terlalu kecil berarti membuang window yang sudah dibayar, menebak terlalu besar
    # berarti prompt melewati batas dan model memotong token tertua diam-diam.
    ("laguna", 262_144),
    ("north-mini-code", 256_000),
    ("gemma-4", 128_000),
    ("gemma", 8_000),
    ("llama-3.3", 128_000),
    ("llama-3", 128_000),
    ("mistral", 32_000),
]


def window_for_model(model: str, default: int = DEFAULT_CONTEXT_WINDOW) -> int:
    """Perkiraan context window sebuah id model. Konservatif bila tidak dikenali."""
    low = (model or "").lower()
    for needle, size in MODEL_CONTEXT_WINDOWS:
        if needle in low:
            return size
    return default


class OpenAIProvider(LLMProvider):
    """
    Klien untuk endpoint apa pun yang OpenAI-compatible (OpenRouter, NVIDIA NIM,
    Gemini via /v1beta/openai, GitHub Models, Groq, ...).

    strict: bila True, kegagalan API dilempar sebagai exception alih-alih diubah
        menjadi teks "Error API: ...". Router (core.model_router) membutuhkan ini —
        error yang disamarkan sebagai jawaban model membuat kuota habis terlihat
        seperti balasan normal, sehingga fallback tidak pernah terpicu.

    context_window: diisi pemanggil karena satu klien melayani banyak model; router
        mengambilnya dari `window_for_model(cand.model)`.
    """

    def __init__(self, base_url: str, api_key: str, provider_name: str = "OpenRouter",
                 strict: bool = False, context_window: int = DEFAULT_CONTEXT_WINDOW):
        self.provider_name = provider_name
        self.strict = strict
        self._context_window = context_window
        extra_headers = {}
        if provider_name == "OpenRouter":
            extra_headers = {
                "HTTP-Referer": "https://github.com/google-deepmind/antigravity",
                "X-Title": "Antigravity Custom AI Agent"
            }
        self.client = OpenAI(base_url=base_url, api_key=api_key, default_headers=extra_headers)

    @property
    def context_window(self) -> int:
        return self._context_window

    def list_models(self) -> list[str]:
        # Karena OpenRouter & NIM memiliki ratusan model, kita return list kosong 
        # dan dropdown model diurus oleh UI.
        return []
        
    def chat(self, messages: list[dict], model: str, tools: list[dict] = None, 
             temperature: float = 0.2, max_tokens: int = 2048) -> tuple[str, list[dict]]:
        messages = to_wire_messages(messages)
        try:
            try:
                response = self.client.chat.completions.create(
                    model=model,
                    messages=messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens
                )
            except Exception as e:
                err_str = str(e).lower()
                if "tool" in err_str or "function" in err_str or "400" in err_str or "image" in err_str or "vision" in err_str:
                    fallback_msgs = sanitize_messages_for_fallback(messages)
                    response = self.client.chat.completions.create(
                        model=model,
                        messages=fallback_msgs,
                        temperature=temperature,
                        max_tokens=max_tokens
                    )
                else:
                    raise e
                    
            message = response.choices[0].message
            content = message.content or ""
            
            tool_calls = []
            if message.tool_calls:
                for tc in message.tool_calls:
                    try:
                        args = json.loads(tc.function.arguments)
                    except:
                        args = tc.function.arguments
                    tool_calls.append({
                        "id": tc.id,
                        "name": tc.function.name,
                        "arguments": args
                    })
            return content, tool_calls
        except Exception as e:
            if self.strict:
                raise
            return f"Error API: {str(e)}", []
            
    def chat_stream(self, messages: list[dict], model: str, tools: list[dict] = None,
                    temperature: float = 0.2, max_tokens: int = 2048):
        messages = to_wire_messages(messages)
        try:
            try:
                stream = self.client.chat.completions.create(
                    model=model,
                    messages=messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=True
                )
            except Exception as e:
                err_str = str(e).lower()
                if "tool" in err_str or "function" in err_str or "400" in err_str or "image" in err_str or "vision" in err_str:
                    fallback_msgs = sanitize_messages_for_fallback(messages)
                    stream = self.client.chat.completions.create(
                        model=model,
                        messages=fallback_msgs,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        stream=True
                    )
                else:
                    raise e
            
            tool_calls_accumulated = {}
            finish_reason = ""
            for chunk in stream:
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                if choice.finish_reason:
                    finish_reason = str(choice.finish_reason)
                delta = choice.delta
                if delta is None:
                    continue
                reasoning = _reasoning_of(delta)
                if reasoning:
                    yield {"type": "thinking", "delta": reasoning}
                if delta.content:
                    yield {"type": "content", "delta": delta.content}
                if delta.tool_calls:
                    for tc_delta in delta.tool_calls:
                        idx = tc_delta.index
                        if idx not in tool_calls_accumulated:
                            tool_calls_accumulated[idx] = {
                                "id": tc_delta.id or "",
                                "name": "",
                                "arguments": ""
                            }
                        if tc_delta.id:
                            tool_calls_accumulated[idx]["id"] = tc_delta.id
                        if tc_delta.function:
                            if tc_delta.function.name:
                                tool_calls_accumulated[idx]["name"] += tc_delta.function.name
                            if tc_delta.function.arguments:
                                tool_calls_accumulated[idx]["arguments"] += tc_delta.function.arguments
            
            if tool_calls_accumulated:
                tool_calls = []
                for idx, tc in tool_calls_accumulated.items():
                    try:
                        args = json.loads(tc["arguments"]) if tc["arguments"] else {}
                    except:
                        args = tc["arguments"]
                    tool_calls.append({
                        "id": tc["id"] or f"call_{idx}",
                        "name": tc["name"],
                        "arguments": args
                    })
                yield {"type": "tool_calls", "tool_calls": tool_calls}

            # Alasan berhenti diteruskan dalam bentuk yang sama dengan OllamaProvider.
            # Tanpa ini agent tidak bisa membedakan "model sudah selesai" dari "jawaban
            # terpotong batas token": keduanya tampak sebagai stream yang berakhir
            # normal, dan jawaban separuh dilaporkan sebagai jawaban utuh. Model
            # reasoning paling sering kena, karena token berpikirnya ikut memakan
            # max_tokens. Gemini menulisnya 'MAX_TOKENS' di API aslinya.
            if finish_reason.lower() in ("length", "max_tokens"):
                finish_reason = "length"
            yield {"type": "stats", "done_reason": finish_reason}
        except Exception as e:
            if self.strict:
                raise
            yield {"type": "content", "delta": f"Error API: {str(e)}"}
