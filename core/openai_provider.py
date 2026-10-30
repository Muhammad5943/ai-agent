import json
import os

import httpx
from openai import OpenAI
from core.llm_provider import LLMProvider, DEFAULT_CONTEXT_WINDOW

# Gemini 3 menempelkan `extra_content.google.thought_signature` pada setiap tool call
# dan MENOLAK (400 "Function call is missing a thought_signature") giliran berikutnya
# bila signature itu tidak dikirim balik. Tool call yang dibuat provider lain — riwayat
# campuran saat router berpindah tingkat — tidak punya signature asli; untuk itu Google
# menyediakan nilai pengganti ini (diuji 23 Okt 2026 pada gemini-3.5/3.6-flash).
GEMINI_DUMMY_SIGNATURE = "skip_thought_signature_validator"

# Batas tunggu per-baca (bukan total): pada stream, jeda antar-chunk. Tanpa batas, SDK
# memakai 600 detik dan mengulang 2x — satu request macet menahan agent 10–30 menit
# sebelum router sempat turun ke tingkat berikutnya.
# NIM reasoning dapat diam lama sebelum stream menghasilkan token pertama.
# Timeout harus cukup panjang untuk reasoning, tetapi koneksi yang benar-benar mati
# tetap dibatasi AJBOT_HTTP_TIMEOUT (bawaan 300 detik).
HTTP_READ_TIMEOUT_S = float(os.getenv("AJBOT_HTTP_TIMEOUT", "300"))
HTTP_CONNECT_TIMEOUT_S = 15.0

# Penanda error yang benar-benar berarti "model ini tidak mendukung tools/gambar".
# Hanya untuk ini request diulang tanpa tools. Sebelumnya cukup ada kata "400" atau
# "function" — termasuk 400 thought_signature Gemini — dan agent diam-diam kehilangan
# semua tool-nya: model tidak bisa lagi mengedit apa pun.
_PLAIN_RETRY_MARKERS = (
    "does not support tools", "tools are not supported", "tool use is not supported",
    "does not support function", "function calling is not", "not support tool",
    "image", "vision", "multimodal",
)


def needs_plain_retry(exc: Exception) -> bool:
    """True bila error-nya berarti model menolak tools/gambar, bukan request yang cacat."""
    text = str(exc).lower()
    if "thought_signature" in text:
        return False
    return any(marker in text for marker in _PLAIN_RETRY_MARKERS)


def _extra_content_of(obj) -> dict | None:
    """`extra_content` dari objek tool call SDK (field di luar skema, ada di model_extra)."""
    extra = getattr(obj, "model_extra", None) or {}
    value = extra.get("extra_content")
    return value if isinstance(value, dict) else None

def glm_request_extra(model: str) -> dict:
    """Parameter khusus GLM untuk menghasilkan jawaban coding lebih langsung."""
    if "glm" not in (model or "").lower():
        return {}
    return {"chat_template_kwargs": {"enable_thinking": False}}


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

def _call_index(tc_delta, accumulated: dict, last_idx):
    """
    Kunci akumulasi untuk satu potongan tool call di stream.

    Spesifikasi OpenAI memberi `index` di setiap potongan, tetapi Gemini mengirim
    `index=None` untuk SEMUA tool call paralel — masing-masing utuh dalam satu potongan
    dengan id berbeda. Memakai index apa adanya menggabungkan semuanya menjadi satu call
    berargumen '{"fact":"a"}{"fact":"b"}' yang dibalas 400 "invalid argument" oleh
    Gemini di langkah berikutnya. Tanpa index, id baru berarti call baru.
    """
    if tc_delta.index is not None:
        return tc_delta.index
    if last_idx is None:
        return len(accumulated)
    if tc_delta.id and accumulated[last_idx]["id"] and accumulated[last_idx]["id"] != tc_delta.id:
        return len(accumulated)
    return last_idx


def _wire_extra(tc: dict, gemini: bool) -> dict | None:
    """extra_content yang dikirim untuk satu tool call, atau None bila tidak ada."""
    if not gemini:
        # Provider lain tidak mengenal field ini; sebagian server yang ketat menolaknya.
        return None
    extra = tc.get("extra_content")
    if isinstance(extra, dict) and (extra.get("google") or {}).get("thought_signature"):
        return extra
    return {"google": {"thought_signature": GEMINI_DUMMY_SIGNATURE}}


def to_wire_messages(messages: list[dict], gemini: bool = False) -> list[dict]:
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
                wire = {k: v for k, v in tc.items() if k != "extra_content"}
            else:
                args = tc.get("arguments", {})
                if not isinstance(args, str):
                    args = json.dumps(args, ensure_ascii=False)
                wire = {
                    "id": tc.get("id") or f"call_{i}",
                    "type": "function",
                    "function": {"name": tc.get("name", ""), "arguments": args},
                }
            extra = _wire_extra(tc, gemini)
            if extra:
                wire["extra_content"] = extra
            converted.append(wire)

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
        self.gemini = "generativelanguage.googleapis.com" in (base_url or "")
        self.client = OpenAI(
            base_url=base_url, api_key=api_key, default_headers=extra_headers,
            timeout=httpx.Timeout(HTTP_READ_TIMEOUT_S, connect=HTTP_CONNECT_TIMEOUT_S),
            # Di bawah router, mengulang di tempat hanya menunda failover: tingkat
            # berikutnya yang mencoba. Tanpa router, satu ulangan masih masuk akal.
            max_retries=0 if strict else 1,
        )

    @property
    def context_window(self) -> int:
        return self._context_window

    def list_models(self) -> list[str]:
        # Karena OpenRouter & NIM memiliki ratusan model, kita return list kosong 
        # dan dropdown model diurus oleh UI.
        return []
        
    def chat(self, messages: list[dict], model: str, tools: list[dict] = None, 
             temperature: float = 0.2, max_tokens: int = 2048) -> tuple[str, list[dict]]:
        messages = to_wire_messages(messages, gemini=self.gemini)
        try:
            try:
                response = self.client.chat.completions.create(
                    model=model,
                    messages=messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_body=glm_request_extra(model) or None
                )
            except Exception as e:
                if needs_plain_retry(e):
                    fallback_msgs = sanitize_messages_for_fallback(messages)
                    response = self.client.chat.completions.create(
                        model=model,
                        messages=fallback_msgs,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        extra_body=glm_request_extra(model) or None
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
                    call = {
                        "id": tc.id,
                        "name": tc.function.name,
                        "arguments": args
                    }
                    extra = _extra_content_of(tc)
                    if extra:
                        call["extra_content"] = extra
                    tool_calls.append(call)
            return content, tool_calls
        except Exception as e:
            if self.strict:
                raise
            return f"Error API: {str(e)}", []
            
    def chat_stream(self, messages: list[dict], model: str, tools: list[dict] = None,
                    temperature: float = 0.2, max_tokens: int = 2048):
        messages = to_wire_messages(messages, gemini=self.gemini)
        try:
            try:
                stream = self.client.chat.completions.create(
                    model=model,
                    messages=messages,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=True,
                    extra_body=glm_request_extra(model) or None
                )
            except Exception as e:
                if needs_plain_retry(e):
                    fallback_msgs = sanitize_messages_for_fallback(messages)
                    stream = self.client.chat.completions.create(
                        model=model,
                        messages=fallback_msgs,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        stream=True,
                        extra_body=glm_request_extra(model) or None
                    )
                else:
                    raise e
            
            tool_calls_accumulated = {}
            last_idx = None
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
                        idx = _call_index(tc_delta, tool_calls_accumulated, last_idx)
                        last_idx = idx
                        if idx not in tool_calls_accumulated:
                            tool_calls_accumulated[idx] = {
                                "id": tc_delta.id or "",
                                "name": "",
                                "arguments": ""
                            }
                        if tc_delta.id:
                            tool_calls_accumulated[idx]["id"] = tc_delta.id
                        extra = _extra_content_of(tc_delta)
                        if extra:
                            tool_calls_accumulated[idx]["extra_content"] = extra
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
                    call = {
                        "id": tc["id"] or f"call_{idx}",
                        "name": tc["name"],
                        "arguments": args
                    }
                    if tc.get("extra_content"):
                        call["extra_content"] = tc["extra_content"]
                    tool_calls.append(call)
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
