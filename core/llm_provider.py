from abc import ABC, abstractmethod

# Window paling konservatif yang aman diasumsikan bila provider tidak tahu ukurannya.
# Sengaja kecil: melebihi window nyata TIDAK memunculkan error — model diam-diam
# membuang token tertua (system prompt & permintaan asli user), dan itu muncul ke
# permukaan sebagai "agent kehilangan context lalu berhalusinasi".
DEFAULT_CONTEXT_WINDOW = 32_000


class LLMProvider(ABC):
    """
    Abstract Base Class untuk LLM Providers.
    Menerapkan prinsip Interface Segregation & Dependency Inversion.
    """

    @property
    def context_window(self) -> int:
        """
        Jumlah token prompt yang benar-benar diterima model yang sedang melayani.

        Bukan properti abstract supaya provider lama tetap jalan, tetapi setiap
        provider yang tahu angka sebenarnya WAJIB menimpanya — agent memakai nilai
        ini untuk menghitung anggaran pemangkasan riwayat.
        """
        return DEFAULT_CONTEXT_WINDOW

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
