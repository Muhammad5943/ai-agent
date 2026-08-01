from abc import ABC, abstractmethod

# Batas ukuran output yang dikirim balik ke LLM (karakter).
# Output lebih besar dari ini akan dipotong dengan penanda yang jelas.
MAX_TOOL_OUTPUT_CHARS = 30000


def truncate_output(text: str, limit: int = MAX_TOOL_OUTPUT_CHARS, note: str = "") -> str:
    """Memotong output tool yang terlalu panjang agar context window tidak jebol."""
    if text is None:
        return ""
    if len(text) <= limit:
        return text
    head = text[: int(limit * 0.7)]
    tail = text[-int(limit * 0.2):]
    omitted = len(text) - len(head) - len(tail)
    extra = f" {note}" if note else ""
    return (
        f"{head}\n\n"
        f"... [{omitted} karakter dipotong dari tengah output karena terlalu panjang.{extra}] ...\n\n"
        f"{tail}"
    )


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

    # --- Metadata opsional untuk UI/permission layer ---

    @property
    def mutates(self) -> bool:
        """True jika tool ini mengubah state (file/sistem), bukan sekadar membaca."""
        return False

    def preview(self, workspace_path: str, **kwargs) -> str:
        """Ringkasan singkat satu baris tentang apa yang akan dilakukan tool ini."""
        return self.name

    def to_openai_tool(self) -> dict:
        """Mengonversi tool ke format spesifikasi tool OpenAI."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class FunctionTool(BaseTool):
    """
    Adapter agar fungsi Python biasa bisa dipakai sebagai tool tanpa membuat
    subclass BaseTool. Dipakai oleh modul-modul yang mendaftarkan tool secara
    dinamis (mis. core/advanced_tools.py).
    """

    def __init__(self, name: str, func, description: str,
                 required: list[str] | None = None,
                 optional: list[str] | None = None,
                 param_schema: dict | None = None,
                 mutates: bool = False):
        self._name = name
        self._func = func
        self._description = description
        self._required = list(required or [])
        self._optional = list(optional or [])
        self._param_schema = param_schema
        self._mutates = mutates

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return self._description

    @property
    def mutates(self) -> bool:
        return self._mutates

    @property
    def parameters(self) -> dict:
        if self._param_schema:
            return self._param_schema
        props = {
            key: {"type": "string", "description": key.replace("_", " ")}
            for key in (*self._required, *self._optional)
        }
        return {"type": "object", "properties": props, "required": self._required}

    def execute(self, workspace_path: str, **kwargs) -> str:
        import inspect
        import json as _json

        try:
            sig = inspect.signature(self._func)
            accepted = set(sig.parameters)
            call_args = {k: v for k, v in kwargs.items() if k in accepted}
            if "workspace_path" in accepted and "workspace_path" not in call_args:
                call_args["workspace_path"] = workspace_path
            missing = [k for k in self._required if k not in call_args]
            if missing:
                return f"Error: parameter wajib belum diisi untuk '{self._name}': {', '.join(missing)}"
            result = self._func(**call_args)
        except TypeError as e:
            return f"Error: argumen tidak sesuai untuk '{self._name}': {e}"
        except Exception as e:
            return f"Error saat menjalankan '{self._name}': {type(e).__name__}: {e}"

        if isinstance(result, str):
            return result
        try:
            return _json.dumps(result, ensure_ascii=False, indent=2, default=str)
        except Exception:
            return str(result)
