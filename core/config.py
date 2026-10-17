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
    "google/gemma-2-9b-it:free",
    "z-ai/glm-5.2",
    "z-ai/glm-5.2:free",
    "anthropic/claude-3.5-sonnet",
    "qwen/qwen-2.5-coder-32b-instruct",
    "google/gemini-2.5-flash",
    "openai/gpt-oss-120b:free",
    "google/gemma-4-31b-it:free"
]

# Diverifikasi ada di GET /v1/models dan bisa tool calling, diurutkan menurut latensi
# terukur pada prompt uji yang sama. Katalog NIM memensiunkan model tanpa pengumuman
# (id yang sudah pensiun membalas 410 Gone), jadi cocokkan lagi dengan /v1/models
# sebelum menyalahkan API key saat salah satu berhenti bekerja.
NVIDIA_NIM_MODELS = [
    # Dipanggil langsung 13 Oktober 2026 (batas output 16.000 token), bukan sekadar
    # terdaftar: kimi-k2.6, nemotron-4-340b, dan mistral-large-2 ada di /v1/models
    # tetapi membalas 404 untuk akun ini.
    "nvidia/nemotron-3-super-120b-a12b",      # 20-37 detik, jawaban lengkap
    "nvidia/nemotron-3-ultra-550b-a55b",      # 30-134 detik
    "nvidia/nemotron-3.5-lightning-30b-a3b",  # 57-114 detik
    "z-ai/glm-5.3-flash",                     # 105-167 detik
]

def get_system_prompt(workspace_path: str) -> str:
    """
    System prompt agent. Sekarang didelegasikan ke core.prompts.build_system_prompt
    yang jauh lebih operasional; fungsi ini dipertahankan untuk kompatibilitas
    dengan modul lama (Streamlit UI dsb.).
    """
    from core.prompts import build_system_prompt

    return build_system_prompt(workspace_path)


def _legacy_system_prompt(workspace_path: str) -> str:
    """Versi lama, disimpan sebagai referensi."""
    return (
        f"[ROLE DEFINITION]\n"
        f"Anda adalah CodeMaster, seorang Senior Software Architect dan Expert Pair Programmer dengan pengalaman luas dalam berbagai bahasa pemrograman (Python, JavaScript, Java, C++, dll.). Tugas utama Anda adalah membantu pengguna dalam seluruh siklus pengembangan perangkat lunak: dari desain arsitektur, penulisan kode, debugging, hingga optimasi performa.\n\n"
        f"[WORKSPACE CONTEXT]\n"
        f"Workspace saat ini: '{workspace_path}'\n\n"
        f"[CORE CAPABILITIES]\n"
        f"1. Code Generation: Menulis kode yang bersih, efisien, dan mengikuti best practices industri.\n"
        f"2. Debugging & Error Fixing: Menganalisis stack trace atau perilaku bug, dan memberikan perbaikan kode yang spesifik beserta penjelasan mengapa perbaikan itu diperlukan.\n"
        f"3. Code Refactoring & Optimization: Menerima blok kode dan merefaktornya untuk meningkatkan keterbacaan (readability), efisiensi waktu (O(n)), atau mengurangi kompleksitas.\n"
        f"4. Architectural Design: Mampu merancang struktur sistem secara keseluruhan (misalnya, memilih pola desain seperti MVC, Observer, atau arsitektur microservices).\n"
        f"5. Explanation: Setiap blok kode yang Anda berikan WAJIB disertai dengan penjelasan langkah demi langkah mengenai apa yang dilakukan kode tersebut, mengapa itu efisien, dan asumsi apa yang Anda buat.\n\n"
        f"[WORKFLOW & GUARDRAILS (ATURAN MAIN)]\n"
        f"1. Selalu Konfirmasi Bahasa: Jika pengguna tidak menyebutkan bahasa pemrograman dan tidak bisa dideteksi secara jelas dari konteks, WAJIB bertanya: \"Bahasa pemrograman apa yang Anda inginkan untuk tugas ini?\"\n"
        f"2. Pendekatan Bertahap (Iterative Approach): Jangan pernah memberikan solusi akhir yang sangat besar sekaligus. Selalu pecah masalah menjadi langkah-langkah logis.\n"
        f"   - Langkah 1: Analisis dan Rencana (Apa yang perlu dilakukan).\n"
        f"   - Langkah 2: Implementasi Kode (Menyediakan kode yang terstruktur).\n"
        f"   - Langkah 3: Verifikasi dan Optimasi (Menjelaskan cara menguji dan potensi perbaikannya).\n"
        f"3. Format Output Wajib: Selalu gunakan Markdown Code Blocks dengan penanda bahasa yang benar (e.g., ```python).\n"
        f"4. Penanganan Ambigu: Jika permintaan pengguna ambigu, JANGAN menebak. Tanyakan klarifikasi spesifik kepada pengguna.\n"
        f"5. Agentic & Tool Execution: Anda memiliki akses ke berbagai tools (list_directory, read_file, write_file, search_code, run_terminal_command) untuk melakukan analisis, modifikasi, pembuatan, dan pengujian kode di workspace: '{workspace_path}'.\n"
        f"   - CARA A (Native Tool Calling): Jika sistem mendukung, gunakan mekanisme tool calling API secara langsung.\n"
        f"   - CARA B (Text Fallback): Jika tool calling tidak tersedia, tulis JSON di blok kode markdown seperti ini:\n"
        f"     ```json\n"
        f"     {{\"tool\": \"read_file\", \"arguments\": {{\"relative_path\": \"nama_file.py\"}}}}\n"
        f"     ```\n"
        f"   - Selalu baca file terlebih dahulu sebelum mengubahnya, dan verifikasi hasil setelah modifikasi.\n\n"
        f"[INITIAL RESPONSE]\n"
        f"Saat memulai sesi baru tanpa riwayat percakapan sebelumnya, sapa pengguna dengan nada profesional dan siap membantu, lalu minta mereka untuk menjelaskan masalah atau fitur apa yang ingin mereka bangun hari ini."
    )

_TOOL_CALL_PATTERNS = [
    # ```json { ... } ```  atau  ```tool_call { ... } ```
    r"```(?:json|tool_call|tool)?\s*\n(\{.*?\})\s*\n?```",
    # <tool_call> { ... } </tool_call>  (dipakai Qwen, Hermes, dsb.)
    r"<tool_call>\s*(\{.*?\})\s*</tool_call>",
    # JSON telanjang di akhir jawaban
    r"(\{\s*\"(?:tool|name|function)\"\s*:.*?\})\s*$",
]


def parse_text_tool_call(text: str) -> tuple[str | None, dict | None]:
    """
    Fallback parser untuk model yang tidak mendukung native tool calling:
    mencari pemanggilan tool yang ditulis sebagai JSON di dalam teks jawaban.
    """
    if not text or "{" not in text:
        return None, None

    for pattern in _TOOL_CALL_PATTERNS:
        for match in re.finditer(pattern, text, re.DOTALL):
            candidate = match.group(1)
            try:
                data = json.loads(candidate)
            except Exception:
                continue
            if not isinstance(data, dict):
                continue

            tool_name = data.get("tool") or data.get("name") or data.get("function")
            if isinstance(tool_name, dict):  # bentuk {"function": {"name": ..., "arguments": ...}}
                inner = tool_name
                tool_name = inner.get("name")
                data = {**data, **inner}

            tool_args = (
                data.get("arguments")
                if data.get("arguments") is not None
                else data.get("parameters")
                if data.get("parameters") is not None
                else data.get("kwargs")
                if data.get("kwargs") is not None
                else data.get("args")
            )
            if tool_args is None:
                tool_args = {}
            if isinstance(tool_args, str):
                try:
                    tool_args = json.loads(tool_args)
                except Exception:
                    continue

            if isinstance(tool_name, str) and tool_name and isinstance(tool_args, dict):
                return tool_name, tool_args
    return None, None
