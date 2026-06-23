from core.config import get_system_prompt, parse_text_tool_call
from core.llm_provider import LLMProvider
from tools.terminal_tools import ToolRegistry

class CodingAgent:
    """
    Core Agent class yang bertanggung jawab untuk ReAct (Reasoning and Acting) loop.
    Mengikuti Dependency Inversion Principle karena bergantung pada interface 
    LLMProvider dan ToolRegistry, bukan implementasi konkrit.
    """
    
    def __init__(self, provider: LLMProvider, tool_registry: ToolRegistry):
        self.provider = provider
        self.tool_registry = tool_registry
        
    def run(self, 
            messages: list[dict], 
            model: str, 
            workspace_path: str,
            temperature: float = 0.2, 
            max_tokens: int = 2048,
            max_iterations: int = 8,
            on_chunk=None,
            on_tool_start=None,
            on_tool_end=None) -> list[dict]:
        """
        Menjalankan ReAct loop.
        
        Parameters:
            messages: list dari history percakapan saat ini.
            model: nama model yang digunakan.
            workspace_path: path direktori kerja absolut.
            on_chunk: callback function(text_delta: str) dipanggil saat ada chunk text baru.
            on_tool_start: callback function(name: str, args: dict) dipanggil sebelum tool berjalan.
            on_tool_end: callback function(name: str, result: str) dipanggil setelah tool selesai.
            
        Returns:
            list[dict]: List dari pesan-pesan baru yang dihasilkan selama eksekusi loop ini.
        """
        # 1. Bangun System Prompt
        system_prompt = get_system_prompt(workspace_path)
        
        # 2. Siapkan messages payload untuk API
        api_messages = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            msg_payload = {"role": msg["role"]}
            content = msg.get("content", "")
            
            # Normalisasi tipe content (multimodal/vision lists or standard string)
            if isinstance(content, list):
                msg_payload["content"] = content
            else:
                msg_payload["content"] = content
                
            if msg.get("tool_calls"):
                msg_payload["tool_calls"] = msg["tool_calls"]
            if msg.get("tool_call_id"):
                msg_payload["tool_call_id"] = msg["tool_call_id"]
            if msg.get("name"):
                msg_payload["name"] = msg["name"]
            api_messages.append(msg_payload)
            
        iteration = 0
        new_history = []
        
        while iteration < max_iterations:
            iteration += 1
            
            # Format list tools untuk API OpenAI
            openai_tools = self.tool_registry.to_openai_tools()
            
            full_response = ""
            tool_calls_detected = []
            
            # Panggil chat stream melalui provider
            stream = self.provider.chat_stream(
                messages=api_messages,
                model=model,
                tools=openai_tools,
                temperature=temperature,
                max_tokens=max_tokens
            )
            
            for chunk in stream:
                if chunk["type"] == "content":
                    delta = chunk["delta"]
                    full_response += delta
                    if on_chunk:
                        on_chunk(delta)
                elif chunk["type"] == "tool_calls":
                    tool_calls_detected = chunk["tool_calls"]
            
            # A. Tangani Native Tool Calling jika terdeteksi
            if tool_calls_detected:
                assistant_msg = {
                    "role": "assistant",
                    "content": full_response,
                    "tool_calls": tool_calls_detected
                }
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)
                
                # Jalankan masing-masing tool yang dipanggil
                for tc in tool_calls_detected:
                    tool_name = tc["name"]
                    tool_args = tc["arguments"]
                    tool_id = tc["id"]
                    
                    if on_tool_start:
                        on_tool_start(tool_name, tool_args)
                        
                    tool = self.tool_registry.get(tool_name)
                    if tool:
                        result = tool.execute(workspace_path, **tool_args)
                    else:
                        result = f"Error: Tool '{tool_name}' tidak dikenal."
                        
                    if on_tool_end:
                        on_tool_end(tool_name, result)
                        
                    tool_response_msg = {
                        "role": "tool",
                        "tool_call_id": tool_id,
                        "name": tool_name,
                        "content": result
                    }
                    api_messages.append(tool_response_msg)
                    new_history.append(tool_response_msg)
                
                # Lanjutkan iterasi berikutnya
                continue
                
            # B. Tangani Text-parsed Tool Calling (Fallback)
            else:
                tool_name, tool_args = parse_text_tool_call(full_response)
                
                if tool_name and tool_args:
                    assistant_msg = {
                        "role": "assistant",
                        "content": full_response
                    }
                    api_messages.append(assistant_msg)
                    new_history.append(assistant_msg)
                    
                    if on_tool_start:
                        on_tool_start(tool_name, tool_args)
                        
                    tool = self.tool_registry.get(tool_name)
                    if tool:
                        result = tool.execute(workspace_path, **tool_args)
                    else:
                        result = f"Error: Tool '{tool_name}' tidak dikenal."
                        
                    if on_tool_end:
                        on_tool_end(tool_name, result)
                        
                    tool_response_msg = {
                        "role": "user",
                        "content": f"[HASIL TOOL '{tool_name}']:\n{result}"
                    }
                    api_messages.append(tool_response_msg)
                    new_history.append(tool_response_msg)
                    
                    # Lanjutkan iterasi berikutnya
                    continue
                else:
                    # C. Selesai (Tidak ada pemanggilan tool lagi)
                    assistant_msg = {
                        "role": "assistant",
                        "content": full_response
                    }
                    new_history.append(assistant_msg)
                    break
        else:
            # Batas iterasi tercapai
            warning_msg = {
                "role": "assistant",
                "content": "⚠️ Batas iterasi maksimum tercapai."
            }
            new_history.append(warning_msg)
            
        return new_history
