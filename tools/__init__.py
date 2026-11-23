from tools.base import BaseTool
from tools.file_tools import (
    ListDirectoryTool,
    ReadFileTool,
    WriteFileTool,
    EditFileTool,
)
from tools.code_context import CodeContextTool
from tools.bug_hunt import FixPlanTool, ReproduceBugTool
from tools.debug_tools import AnalyzeTracebackTool, CodeCheckTool
from tools.discovery_tools import GlobTool, GrepTool
from tools.image_tools import ViewImageTool
from tools.search_tools import SearchCodeTool
from tools.terminal_tools import RunTerminalCommandTool, ToolRegistry, classify_command
from tools.todo_tools import TodoWriteTool, RememberFactTool


def get_default_registry(include_extras: bool = True,
                         include_delegate: bool = True) -> ToolRegistry:
    """
    Membangun registry tool default.

    include_extras: sertakan tool opsional (web search, semantic index).
        Matikan bila memakai model kecil yang mudah bingung dengan terlalu banyak tool.
    include_delegate: sertakan `delegate_task`. WAJIB False saat membangun registry
        untuk sub-agent — kalau tidak, sub-agent bisa memanggil sub-agent lagi tanpa
        batas.
    """
    registry = ToolRegistry()

    # --- Tool inti: eksplorasi, baca, ubah, jalankan ---
    registry.register(ListDirectoryTool())
    registry.register(GlobTool())
    registry.register(GrepTool())
    registry.register(ReadFileTool())
    registry.register(CodeContextTool())
    registry.register(AnalyzeTracebackTool())
    registry.register(CodeCheckTool())
    registry.register(ReproduceBugTool())
    registry.register(FixPlanTool())
    registry.register(EditFileTool())
    registry.register(WriteFileTool())
    registry.register(RunTerminalCommandTool())
    registry.register(TodoWriteTool())
    registry.register(RememberFactTool())
    registry.register(ViewImageTool())

    # --- Pemahaman struktur & kualitas desain ---
    try:
        from tools.repo_map import RepoMapTool, ImpactAnalysisTool
        registry.register(RepoMapTool())
        registry.register(ImpactAnalysisTool())
    except Exception:
        pass

    try:
        from tools.design_review import DesignReviewTool
        registry.register(DesignReviewTool())
    except Exception:
        pass

    try:
        from tools.test_runner import RunTestsTool
        registry.register(RunTestsTool())
    except Exception:
        pass

    try:
        from tools.dev_server import DevServerTool
        registry.register(DevServerTool())
    except Exception:
        pass

    try:
        from tools.memory_tools import RememberProjectTool
        registry.register(RememberProjectTool())
    except Exception:
        pass

    try:
        from tools.debug_knowledge import RecallBugLessonsTool, RecordBugLessonTool
        registry.register(RecallBugLessonsTool())
        registry.register(RecordBugLessonTool())
    except Exception:
        pass

    try:
        from tools.tree_sitter_tools import GetCodebaseOutlineTool, FindSymbolsTool
        registry.register(GetCodebaseOutlineTool())
        registry.register(FindSymbolsTool())
    except Exception:
        pass

    try:
        from tools.database_tools import (
            DatabaseQueryTool, GetDatabaseSchemaTool, DatabaseProfileTool,
        )
        registry.register(DatabaseQueryTool())
        registry.register(GetDatabaseSchemaTool())
        registry.register(DatabaseProfileTool())
    except Exception:
        pass

    if include_delegate:
        try:
            from tools.delegate_tools import DelegateTaskTool
            registry.register(DelegateTaskTool())
        except Exception:
            pass

    if not include_extras:
        return registry

    # --- Tool opsional: gagal impor tidak boleh menjatuhkan agent ---
    try:
        from tools.web_search_tools import (
            FetchUrlTool,
            GitHubIssueSearchTool,
            GoogleSearchTool,
            StackOverflowSearchTool,
        )

        registry.register(GoogleSearchTool())
        registry.register(StackOverflowSearchTool())
        registry.register(GitHubIssueSearchTool())
        registry.register(FetchUrlTool())
    except Exception:
        pass

    try:
        from tools.semantic_tools import (
            CodeIndexerTool,
            SemanticSearchTool,
            SymbolSearchTool,
        )

        registry.register(CodeIndexerTool())
        registry.register(SemanticSearchTool())
        registry.register(SymbolSearchTool())
    except Exception:
        pass

    return registry


__all__ = [
    "BaseTool",
    "ToolRegistry",
    "get_default_registry",
    "classify_command",
    "ListDirectoryTool",
    "ReadFileTool",
    "WriteFileTool",
    "EditFileTool",
    "CodeContextTool",
    "AnalyzeTracebackTool",
    "CodeCheckTool",
    "ReproduceBugTool",
    "FixPlanTool",
    "GlobTool",
    "GrepTool",
    "SearchCodeTool",
    "RunTerminalCommandTool",
    "TodoWriteTool",
    "RememberFactTool",
    "ViewImageTool",
]
