import os
import json
import logging
import requests

from core.llm_provider import LLMProvider

# Context window default. Agent coding sering membaca file panjang, jadi 8k terlalu kecil.
DEFAULT_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "32768"))
REQUEST_TIMEOUT = (10, 600)  # (connect, read) — read panjang karena model lokal bisa lambat

# Berapa lama model tetap dipegang di memori setelah permintaan terakhir. Default
# Ollama hanya 5 menit; begitu kedaluwarsa, model besar dimuat ulang dari disk dan
# itu terukur 7-20 detik (gemma4:26b 19 GB) sebelum token pertama keluar — jeda yang
# muncul justru saat user baru selesai mengetik. 30 menit menutup kasus itu.
DEFAULT_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")
REQUEST_TIMEOUT = (10, 600)  # (connect, read) — read panjang karena model lokal bisa lambat

# Logger untuk Ollama provider
_logger = logging.getLogger(__name__)

_capabilities_cache: dict[tuple[str, str], set[str]] = {}


def model_capabilities(model: str, base_url: str = "http://localhost:11434") -> set[str]:
    """
    Kapabilitas model menurut Ollama: 'completion', 'tools', 'vision', 'thinking'.

    Dipakai untuk menyesuaikan payload — mengirim opsi yang tidak didukung model
    membuat Ollama menolak permintaan dengan HTTP 400.
    """
    key = (base_url.rstrip("/"), model)
    if key in _capabilities_cache:
        return _capabilities_cache[key]
    caps: set[str] = set()
    try:
        resp = requests.post(f"{key[0]}/api/show", json={"model": model}, timeout=10)
        resp.raise_for_status()
        caps = {str(c).lower() for c in (resp.json().get("capabilities") or [])}
    except ConnectionError as e:
        caps = set()
        _logger.warning(f"Connection failed for {key}: {e}")
    except TimeoutError as e:
        caps = set()
        _logger.warning(f"Timeout for {key}: {e}")
    except requests.HTTPError as e:
        caps = set()
        _logger.warning(f"HTTP error for {key}: {e}")
    except Exception as e:
        caps = set()
        _logger.warning(f"Unexpected error for {key}: {e}")
    _capabilities_cache[key] = caps
    return caps


class OllamaProvider(LLMProvider):
    """
    Klien Ollama.

    think: kendali mode berpikir untuk model thinking (gemma4, qwen3, glm).
        Default False karena di dalam ReAct loop, reasoning panjang menghabiskan
        num_predict sampai jawaban dan tool call-nya keluar kosong — agent lalu
        terlihat "menggantung" atau mengulang langkah. Nyalakan lewat --thinking
        bila ingin melihat penalarannya.
    """

    def __init__(self, base_url: str = "http://localhost:11434",
                 num_ctx: int = DEFAULT_NUM_CTX, think: bool = False,
                 keep_alive: str = DEFAULT_KEEP_ALIVE):
        self.base_url = base_url.rstrip("/")
        self.num_ctx = num_ctx
        self.think = think
        self.keep_alive = keep_alive

    @property
    def context_window(self) -> int:
        """
        num_ctx adalah batas yang benar-benar berlaku di sini.

        Ollama TIDAK membalas error ketika prompt melewatinya — ia memotong token
        tertua diam-diam, jadi angka ini harus jadi patokan agent, bukan sekadar
        opsi yang dikirim ke server.
        """
        return self.num_ctx

    def list_models(self) -> list[str]:
        try:
            resp = requests.get(f"{self.base_url}/api/tags", timeout=5)
            resp.raise_for_status()
            return [m["name"] for m in resp.json()["models"]]
        except Exception:
            return []

    # ------------------------------------------------------------- konversi

    def _convert_messages(self, messages: list[dict]) -> list[dict]:
        """
        Konversi format pesan OpenAI ke format Ollama.

        Ollama mendukung role 'tool' secara native, jadi hasil tool TIDAK boleh
        disamarkan sebagai pesan user — itu merusak pasangan tool_call/tool_result
        dan membuat model kehilangan jejak apa yang sudah dikerjakannya.
        """
        out: list[dict] = []
        for msg in messages:
            role = msg.get("role")
            content = msg.get("content", "")

            if role == "system":
                out.append({"role": "system", "content": str(content)})

            elif role == "user":
                if isinstance(content, list):
                    text_parts, images = [], []
                    for part in content:
                        if not isinstance(part, dict):
                            continue
                        if part.get("type") == "text":
                            text_parts.append(part.get("text", ""))
                        elif part.get("type") == "image_url":
                            url = part.get("image_url", {}).get("url", "")
                            if url.startswith("data:image") and "," in url:
                                images.append(url.split(",", 1)[1])
                    m = {"role": "user", "content": "\n".join(text_parts)}
                    if images:
                        m["images"] = images
                    out.append(m)
                else:
                    out.append({"role": "user", "content": str(content)})

            elif role == "assistant":
                m = {"role": "assistant", "content": str(content or "")}
                tool_calls = msg.get("tool_calls")
                if tool_calls:
                    converted = []
                    for tc in tool_calls:
                        args = tc.get("arguments", {})
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except Exception:
                                args = {"_raw": args}
                        converted.append({"function": {"name": tc.get("name", ""), "arguments": args}})
                    m["tool_calls"] = converted
                out.append(m)

            elif role == "tool":
                out.append({
                    "role": "tool",
                    "content": str(content),
                    "tool_name": msg.get("name", ""),
                })
        return out

    def _payload(self, messages, model, tools, temperature, max_tokens, stream):
        payload = {
            "model": model,
            "messages": self._convert_messages(messages),
            "stream": stream,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": temperature,
                "num_ctx": self.num_ctx,
                "num_predict": max_tokens,
            },
        }
        if tools:
            payload["tools"] = tools
        if "thinking" in model_capabilities(model, self.base_url):
            payload["think"] = bool(self.think)
        return payload

    # Kunci tempat argumen bisa muncul. Template chat tiap keluarga model menamainya
    # berbeda ('arguments' pada Qwen/Llama, 'parameters' pada beberapa varian Gemma),
    # dan Ollama meneruskan apa adanya. Membaca hanya 'arguments' membuat argumen
    # terlihat kosong padahal modelnya sudah mengirimnya — itu penyebab error
    # "parameter 'relative_path' wajib diisi" yang berulang.
    _ARG_KEYS = ("arguments", "parameters", "args", "input", "kwargs")

    @classmethod
    def _pick_arguments(cls, *sources: dict) -> dict:
        """Argumen tool dari sumber pertama yang benar-benar berisi."""
        for src in sources:
            if not isinstance(src, dict):
                continue
            for key in cls._ARG_KEYS:
                raw = src.get(key)
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw)
                    except Exception:
                        continue
                if isinstance(raw, dict) and raw:
                    return raw
        return {}

    @classmethod
    def _extract_tool_calls(cls, message: dict) -> list[dict]:
        calls = []
        for i, tc in enumerate(message.get("tool_calls") or []):
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            name = fn.get("name") or tc.get("name") or ""
            args = cls._pick_arguments(fn, tc)
            if not args:
                # Sebagian template menaruh parameter sebagai kunci sejajar 'name'
                # (mis. {"name": "read_file", "relative_path": "a.py"}).
                inline = {
                    k: v for k, v in fn.items()
                    if k not in ("name", "index", "id", *cls._ARG_KEYS)
                }
                inline.update({
                    k: v for k, v in tc.items()
                    if k not in ("name", "index", "id", "type", "function", *cls._ARG_KEYS)
                })
                args = inline
            calls.append({
                "id": tc.get("id") or f"ollama_call_{i}",
                "name": name,
                "arguments": args,
            })
        return calls

    # ----------------------------------------------------------------- chat

    def chat(self, messages: list[dict], model: str, tools: list[dict] = None,
             temperature: float = 0.2, max_tokens: int = 2048) -> tuple[str, list[dict]]:
        try:
            resp = requests.post(
                f"{self.base_url}/api/chat",
                json=self._payload(messages, model, tools, temperature, max_tokens, stream=False),
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            message = resp.json().get("message", {})
            return message.get("content", ""), self._extract_tool_calls(message)
        except Exception as e:
            return f"Error: Gagal menghubungi Ollama: {e}", []

    def chat_stream(self, messages: list[dict], model: str, tools: list[dict] = None,
                    temperature: float = 0.2, max_tokens: int = 2048):
        url = f"{self.base_url}/api/chat"
        payload = self._payload(messages, model, tools, temperature, max_tokens, stream=True)
        try:
            yield from self._stream_request(url, payload)
        except requests.exceptions.HTTPError as e:
            details = ""
            status = None
            if e.response is not None:
                status = e.response.status_code
                try:
                    details = e.response.json().get("error", e.response.text)
                except Exception:
                    details = e.response.text

            # Model tidak mendukung tools: coba ulang tanpa tools, agent masih bisa
            # bekerja lewat fallback tool call berbasis teks.
            if status == 400 and payload.get("tools"):
                yield {"type": "content", "delta": (
                    f"⚠️ Model '{model}' sepertinya tidak mendukung tools API "
                    f"({details}). Mencoba ulang tanpa tools — gunakan format JSON tool call.\n\n"
                )}
                payload.pop("tools", None)
                try:
                    yield from self._stream_request(url, payload)
                except Exception as e2:
                    yield {"type": "content", "delta": f"\nError saat mencoba ulang: {e2}"}
            else:
                yield {"type": "content", "delta": f"Error Ollama ({status}): {details or e}"}
        except requests.exceptions.ConnectionError:
            yield {"type": "content", "delta": (
                f"Error: tidak dapat terhubung ke Ollama di {self.base_url}. "
                f"Jalankan `ollama serve` terlebih dahulu."
            )}
        except requests.exceptions.ReadTimeout:
            yield {"type": "content", "delta": "Error: Ollama tidak merespons (timeout). Coba model yang lebih kecil."}
        except Exception as e:
            yield {"type": "content", "delta": f"Error: {e}"}

    def _stream_request(self, url: str, payload: dict):
        with requests.post(url, json=payload, stream=True, timeout=REQUEST_TIMEOUT) as resp:
            if resp.status_code >= 400:
                # Muat body error sekarang: begitu blok 'with' ditutup, koneksi
                # streaming ikut ditutup dan resp.text jadi kosong — pesan asli
                # dari Ollama ('model not found', dll) hilang dari handler di atas.
                _ = resp.content
            resp.raise_for_status()
            tool_calls: list[dict] = []
            for line in resp.iter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue

                if chunk.get("error"):
                    yield {"type": "content", "delta": f"\nError Ollama: {chunk['error']}"}
                    return

                message = chunk.get("message", {}) or {}

                # Model thinking (gemma4, glm, qwen3) mengirim reasoning di kanal
                # terpisah; diteruskan sebagai tipe sendiri supaya bisa ditampilkan
                # tanpa mencemari jawaban akhir.
                thinking = message.get("thinking") or ""
                if thinking:
                    yield {"type": "thinking", "delta": thinking}

                content = message.get("content", "")
                if content:
                    yield {"type": "content", "delta": content}

                found = self._extract_tool_calls(message)
                if found:
                    tool_calls.extend(found)

                if chunk.get("done"):
                    # Chunk terakhir memuat metrik & alasan berhenti. 'length' berarti
                    # output terpotong batas num_predict — pada model yang menyusun tool
                    # call secara utuh (gemma4) hasilnya JSON separuh atau tidak ada
                    # tool call sama sekali, jadi agent perlu tahu bedanya dengan
                    # "model memang sudah selesai".
                    ns = 1e9
                    yield {
                        "type": "stats",
                        "done_reason": chunk.get("done_reason") or "",
                        "in_tokens": chunk.get("prompt_eval_count") or 0,
                        "out_tokens": chunk.get("eval_count") or 0,
                        "prefill_s": (chunk.get("prompt_eval_duration") or 0) / ns,
                        "gen_s": (chunk.get("eval_duration") or 0) / ns,
                        "load_s": (chunk.get("load_duration") or 0) / ns,
                    }
                    break

            if tool_calls:
                yield {"type": "tool_calls", "tool_calls": tool_calls}
