from tools.base import BaseTool
from tools.file_tools import (
    ListDirectoryTool,
    ReadFileTool,
    WriteFileTool,
    EditFileTool,
)
from tools.code_context import CodeContextTool
from tools.debug_tools import AnalyzeTracebackTool, CodeCheckTool
from tools.discovery_tools import GlobTool, GrepTool
from tools.image_tools import ViewImageTool
from tools.search_tools import SearchCodeTool
from tools.terminal_tools import RunTerminalCommandTool, ToolRegistry, classify_command
from tools.todo_tools import TodoWriteTool


def get_default_registry(include_extras: bool = True) -> ToolRegistry:
    """
    Membangun registry tool default.

    include_extras: sertakan tool opsional (web search, semantic index).
        Matikan bila memakai model kecil yang mudah bingung dengan terlalu banyak tool.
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
    registry.register(EditFileTool())
    registry.register(WriteFileTool())
    registry.register(RunTerminalCommandTool())
    registry.register(TodoWriteTool())
    registry.register(ViewImageTool())

    try:
        from tools.tree_sitter_tools import GetCodebaseOutlineTool, FindSymbolsTool
        registry.register(GetCodebaseOutlineTool())
        registry.register(FindSymbolsTool())
    except Exception:
        pass

    try:
        from tools.database_tools import DatabaseQueryTool, GetDatabaseSchemaTool
        registry.register(DatabaseQueryTool())
        registry.register(GetDatabaseSchemaTool())
    except Exception:
        pass

    if not include_extras:
        return registry

    # --- Tool opsional: gagal impor tidak boleh menjatuhkan agent ---
    try:
        from tools.web_search_tools import GoogleSearchTool, StackOverflowSearchTool

        registry.register(GoogleSearchTool())
        registry.register(StackOverflowSearchTool())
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
    "GlobTool",
    "GrepTool",
    "SearchCodeTool",
    "RunTerminalCommandTool",
    "TodoWriteTool",
    "ViewImageTool",
]
