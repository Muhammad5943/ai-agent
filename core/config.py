import os
import re
import json
from dotenv import load_dotenv

# Load env variables if .env file exists
load_dotenv()

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
DEFAULT_WORKSPACE = os.getenv("WORKSPACE_PATH", os.path.expanduser("~/apps/ai-agent"))

# Supported models list for UI dropdowns
OPENROUTER_MODELS = [
    "meta-llama/llama-3.3-70b-instruct:free",
    "qwen/qwen3-coder:free",
    "meta-llama/llama-3.2-3b-instruct:free",
    "google/gemma-4-31b-it:free",
    "anthropic/claude-3.5-sonnet",
    "qwen/qwen-2.5-coder-32b-instruct",
    "google/gemini-2.5-flash"
]

NVIDIA_NIM_MODELS = [
    "meta/llama3-70b-instruct",
    "nvidia/llama-3.1-nemotron-70b-instruct",
    "meta/llama-3.1-405b-instruct"
]

def get_system_prompt(workspace_path: str) -> str:
    """Mendapatkan template system prompt untuk AI Agent."""
    return (
        f"Anda adalah AI Agent Asisten Coding yang andal.\n"
        f"Workspace: '{workspace_path}'\n"
        f"Tools: list_directory, read_file, write_file, search_code, run_terminal_command\n\n"
        f"PENTING:\n"
        f"Gunakan tools untuk membantu user. Jika model tidak mendukung tool calling secara native, "
        f"tulis JSON di akhir jawaban Anda persis dalam format berikut:\n"
        f"```json\n"
        f"{{\n"
        f"  \"tool\": \"nama_tool\",\n"
        f"  \"arguments\": {{\n"
        f"    \"param_name\": \"value\"\n"
        f"  }}\n"
        f"}}\n"
        f"```"
    )

def parse_text_tool_call(text: str) -> tuple[str | None, dict | None]:
    """Mencari blok ```json ... ``` yang berisi pemanggilan tool."""
    pattern = r"```json\s*\n\s*({\s*\"tool\".*?})\s*\n\s*```"
    match = re.search(pattern, text, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(1))
            if "tool" in data and "arguments" in data:
                return data["tool"], data["arguments"]
        except Exception:
            pass
    return None, None
