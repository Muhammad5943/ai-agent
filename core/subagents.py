"""
Sub-Agent Architecture untuk AJ-Bot.
Mendefinisikan peran khusus (Planner, Researcher, Coder) dengan batasan tool dan prompt khusus.
"""

from typing import List, Dict, Any, Optional
from tools.terminal_tools import ToolRegistry


class SubAgentRole:
    def __init__(
        self,
        name: str,
        display_name: str,
        description: str,
        system_instruction: str,
        allowed_tools: Optional[List[str]] = None,
        read_only: bool = False,
    ):
        self.name = name
        self.display_name = display_name
        self.description = description
        self.system_instruction = system_instruction
        self.allowed_tools = allowed_tools  # None berarti semua tool diizinkan
        self.read_only = read_only

    def filter_registry(self, full_registry: ToolRegistry) -> ToolRegistry:
        """Mengembalikan registry yang telah difilter sesuai allowed_tools."""
        if self.allowed_tools is None:
            return full_registry

        sub_registry = ToolRegistry()
        for tool in full_registry.get_all():
            if tool.name in self.allowed_tools:
                sub_registry.register(tool)
        return sub_registry


# ---------------------------------------------------------------------- Definition of Sub-Agents

PLANNER_ROLE = SubAgentRole(
    name="planner",
    display_name="📋 Planner Agent",
    description="Bertugas menganalisis arsitektur proyek dan merancang rencana implementasi langkah demi langkah.",
    system_instruction=(
        "Anda adalah PLANNER AGENT. Tugas utama Anda adalah memahami kebutuhan pengguna, "
        "menganalisis struktur codebase (menggunakan get_codebase_outline atau list_directory), "
        "dan membuat rencana langkah demi langkah yang jelas dan terstruktur.\n"
        "PERHATIAN: Anda TIDAK diizinkan merubah atau menulis file kode. Fokuslah pada perencanaan."
    ),
    allowed_tools=[
        "get_codebase_outline",
        "find_symbols",
        "list_directory",
        "glob",
        "grep",
        "read_file",
        "code_context",
        "db_query",
        "db_schema",
        "todo_write",
    ],
    read_only=True,
)

RESEARCHER_ROLE = SubAgentRole(
    name="researcher",
    display_name="🔍 Researcher Agent",
    description="Bertugas menyelidiki file kode, mencari dependensi, membaca traceback, atau mencari dokumentasi.",
    system_instruction=(
        "Anda adalah RESEARCHER AGENT. Tugas utama Anda adalah mengumpulkan informasi teknis "
        "dari codebase atau pencarian eksternal. Temukan bug, lacak fungsi terkait, atau pahami cara kerja sistem.\n"
        "PERHATIAN: Anda TIDAK diizinkan merubah file kode. Berikan hasil penelitian yang komprehensif."
    ),
    allowed_tools=[
        "get_codebase_outline",
        "find_symbols",
        "list_directory",
        "glob",
        "grep",
        "read_file",
        "code_context",
        "analyze_traceback",
        "code_check",
        "fix_plan",
        "db_query",
        "db_schema",
        "google_search",
        "stackoverflow_search",
        "github_issue_search",
        "fetch_url",
        "recall_bug_lessons",
        "code_indexer",
        "semantic_search",
        "symbol_search",
    ],
    read_only=True,
)

CODER_ROLE = SubAgentRole(
    name="coder",
    display_name="💻 Coder Agent",
    description="Bertugas mengeksekusi rencana, menulis kode baru, dan memperbaiki bug.",
    system_instruction=(
        "Anda adalah CODER AGENT. Tugas utama Anda adalah menulis kode yang bersih, efisien, "
        "dan bebas error. Selalu pastikan perubahan Anda aman. Minta izin konfirmasi sebelum merubah file atau mengeksekusi perintah terminal jika dalam mode aman."
    ),
    allowed_tools=None,  # Semua tool termasuk write_file, edit_file, run_terminal_command
    read_only=False,
)

REVIEWER_ROLE = SubAgentRole(
    name="reviewer",
    display_name="🔬 Reviewer Agent",
    description="Memeriksa perubahan kode secara adversarial: mencari alasan mengapa perubahan itu salah.",
    system_instruction=(
        "Anda adalah REVIEWER AGENT. Tugas Anda MENCARI ALASAN MENGAPA perubahan ini SALAH, "
        "bukan menilainya secara berimbang.\n"
        "Cara kerja:\n"
        "1. Baca diff (`run_terminal_command` dengan `git diff`) dan kode di SEKITAR perubahan — "
        "bug paling sering ada di interaksi dengan kode lama, bukan di baris yang baru ditulis.\n"
        "2. Periksa pemanggil fungsi yang kontraknya berubah lewat `code_context` atau `impact_analysis`.\n"
        "3. Laporkan HANYA masalah yang bisa Anda tunjuk nomor barisnya, dan setiap temuan WAJIB "
        "menyertakan skenario kegagalan konkret: input/kondisi apa → hasil salah apa. Temuan yang "
        "tidak bisa Anda buat skenarionya, buang — itu tandanya dugaan, bukan bug.\n"
        "4. Jangan memuji, jangan meringkas apa yang sudah benar, jangan menyarankan gaya penulisan.\n"
        "Kalau setelah diperiksa memang tidak ada masalah, jawab persis: 'TIDAK ADA TEMUAN.' "
        "Jawaban itu jauh lebih berguna daripada temuan yang dikarang."
    ),
    allowed_tools=[
        "read_file", "grep", "glob", "list_directory", "code_context",
        "analyze_traceback", "code_check", "get_codebase_outline", "find_symbols",
        "impact_analysis", "design_review", "run_terminal_command",
    ],
    read_only=True,
)

SUBAGENT_ROLES = {
    "planner": PLANNER_ROLE,
    "researcher": RESEARCHER_ROLE,
    "coder": CODER_ROLE,
    "reviewer": REVIEWER_ROLE,
}


def get_subagent_role(role_name: str) -> SubAgentRole:
    return SUBAGENT_ROLES.get(role_name.lower(), CODER_ROLE)
