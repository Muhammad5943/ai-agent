from abc import ABC, abstractmethod

class BaseTool(ABC):
    """
    Abstract Base Class untuk seluruh tools yang digunakan oleh AI Agent.
    Mengikuti Open/Closed Principle (OCP) agar mempermudah penambahan tool baru.
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Nama unik tool yang akan dikirim ke LLM."""
        pass
        
    @property
    @abstractmethod
    def description(self) -> str:
        """Deskripsi fungsionalitas tool untuk LLM."""
        pass
        
    @property
    @abstractmethod
    def parameters(self) -> dict:
        """JSON Schema parameter yang dibutuhkan oleh tool ini."""
        pass
        
    @abstractmethod
    def execute(self, workspace_path: str, **kwargs) -> str:
        """Logika eksekusi tool di workspace."""
        pass

    def to_openai_tool(self) -> dict:
        """Mengonversi tool ke format spesifikasi tool OpenAI."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters
            }
        }
