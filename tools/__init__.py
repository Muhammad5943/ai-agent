from tools.base import BaseTool
from tools.file_tools import ListDirectoryTool, ReadFileTool, WriteFileTool
from tools.search_tools import SearchCodeTool
from tools.terminal_tools import RunTerminalCommandTool, ToolRegistry

def get_default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(ListDirectoryTool())
    registry.register(ReadFileTool())
    registry.register(WriteFileTool())
    registry.register(SearchCodeTool())
    registry.register(RunTerminalCommandTool())
    return registry
