import json
from openai import OpenAI
from core.llm_provider import LLMProvider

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

class OpenAIProvider(LLMProvider):
    def __init__(self, base_url: str, api_key: str, provider_name: str = "OpenRouter"):
        self.provider_name = provider_name
        extra_headers = {}
        if provider_name == "OpenRouter":
            extra_headers = {
                "HTTP-Referer": "https://github.com/google-deepmind/antigravity",
                "X-Title": "Antigravity Custom AI Agent"
            }
        self.client = OpenAI(base_url=base_url, api_key=api_key, default_headers=extra_headers)
        
    def list_models(self) -> list[str]:
        # Karena OpenRouter & NIM memiliki ratusan model, kita return list kosong 
        # dan dropdown model diurus oleh UI.
        return []
        
    def chat(self, messages: list[dict], model: str, tools: list[dict] = None, 
             temperature: float = 0.2, max_tokens: int = 2048) -> tuple[str, list[dict]]:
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
            return f"Error API: {str(e)}", []
            
    def chat_stream(self, messages: list[dict], model: str, tools: list[dict] = None,
                    temperature: float = 0.2, max_tokens: int = 2048):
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
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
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
        except Exception as e:
            yield {"type": "content", "delta": f"Error API: {str(e)}"}
