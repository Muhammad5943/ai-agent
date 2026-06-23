import requests
import json
from core.llm_provider import LLMProvider

class OllamaProvider(LLMProvider):
    def __init__(self, base_url: str = "http://localhost:11434"):
        self.base_url = base_url
        
    def list_models(self) -> list[str]:
        try:
            resp = requests.get(f"{self.base_url}/api/tags", timeout=5)
            resp.raise_for_status()
            return [m["name"] for m in resp.json()["models"]]
        except Exception:
            return []
            
    def _convert_messages(self, messages: list[dict]) -> list[dict]:
        """Konversi OpenAI message format ke format Ollama."""
        ollama_messages = []
        for msg in messages:
            role = msg["role"]
            content = msg.get("content", "")
            
            if role == "system":
                ollama_messages.append({"role": "system", "content": content})
            elif role == "user":
                if isinstance(content, list):
                    text_parts = []
                    images = []
                    for part in content:
                        if part.get("type") == "text":
                            text_parts.append(part["text"])
                        elif part.get("type") == "image_url":
                            image_url = part["image_url"]["url"]
                            if image_url.startswith("data:image"):
                                base64_data = image_url.split(",")[1]
                                images.append(base64_data)
                    ollama_msg = {"role": "user", "content": "\n".join(text_parts)}
                    if images:
                        ollama_msg["images"] = images
                    ollama_messages.append(ollama_msg)
                else:
                    ollama_messages.append({"role": "user", "content": content})
            elif role == "assistant":
                if isinstance(content, str):
                    ollama_messages.append({"role": "assistant", "content": content})
            elif role == "tool":
                ollama_messages.append({"role": "user", "content": f"[TOOL RESULT]: {content}"})
        return ollama_messages

    def chat(self, messages: list[dict], model: str, tools: list[dict] = None, 
             temperature: float = 0.2, max_tokens: int = 2048) -> tuple[str, list[dict]]:
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": model,
            "messages": self._convert_messages(messages),
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_ctx": 8192,
                "num_predict": max_tokens,
            }
        }
        if tools:
            payload["tools"] = tools
            
        try:
            resp = requests.post(url, json=payload, timeout=120)
            resp.raise_for_status()
            res_json = resp.json()
            message = res_json.get("message", {})
            content = message.get("content", "")
            
            tool_calls = []
            if message.get("tool_calls"):
                for tc in message["tool_calls"]:
                    tool_calls.append({
                        "id": tc.get("id", "ollama_tool"),
                        "name": tc["function"]["name"],
                        "arguments": tc["function"]["arguments"]
                    })
            return content, tool_calls
        except Exception as e:
            return f"Error: Gagal menghubungi Ollama: {str(e)}", []

    def chat_stream(self, messages: list[dict], model: str, tools: list[dict] = None,
                    temperature: float = 0.2, max_tokens: int = 2048):
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": model,
            "messages": self._convert_messages(messages),
            "stream": True,
            "options": {
                "temperature": temperature,
                "num_ctx": 8192,
                "num_predict": max_tokens,
            }
        }
        if tools:
            payload["tools"] = tools
            
        try:
            with requests.post(url, json=payload, stream=True, timeout=120) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if line:
                        chunk = json.loads(line)
                        if not chunk.get("done"):
                            content = chunk["message"].get("content", "")
                            if content:
                                yield {"type": "content", "delta": content}
                        if chunk.get("done"):
                            message = chunk.get("message", {})
                            if message.get("tool_calls"):
                                tool_calls = []
                                for tc in message["tool_calls"]:
                                    tool_calls.append({
                                        "id": tc.get("id", "ollama_tool"),
                                        "name": tc["function"]["name"],
                                        "arguments": tc["function"]["arguments"]
                                    })
                                yield {"type": "tool_calls", "tool_calls": tool_calls}
        except requests.exceptions.ConnectionError:
            yield {"type": "content", "delta": "Error: Tidak dapat terhubung ke Ollama. Pastikan Ollama berjalan di localhost:11434"}
        except Exception as e:
            yield {"type": "content", "delta": f"Error: {str(e)}"}
