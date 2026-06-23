from abc import ABC, abstractmethod

class LLMProvider(ABC):
    """
    Abstract Base Class untuk LLM Providers.
    Menerapkan prinsip Interface Segregation & Dependency Inversion.
    """
    
    @abstractmethod
    def list_models(self) -> list[str]:
        """Mendapatkan daftar model yang tersedia untuk provider ini."""
        pass
        
    @abstractmethod
    def chat(self, messages: list[dict], model: str, tools: list[dict] = None, 
             temperature: float = 0.2, max_tokens: int = 2048) -> tuple[str, list[dict]]:
        """
        Melakukan chat dengan LLM.
        Mengembalikan tuple (content, tool_calls).
        
        Format tool_calls yang dikembalikan:
        [
            {
                "id": str,
                "name": str,
                "arguments": dict
            }
        ]
        """
        pass
        
    @abstractmethod
    def chat_stream(self, messages: list[dict], model: str, tools: list[dict] = None,
                    temperature: float = 0.2, max_tokens: int = 2048):
        """
        Melakukan chat streaming dengan LLM.
        Yields chunk teks. Di akhir, jika ada tool calls, yield special format atau simpan ke state.
        Untuk keselarasan arsitektur, chat_stream akan menghasilkan text chunks dan jika di akhir 
        terdapat tool calls, provider akan memberikan representasi tool_calls.
        """
        pass
