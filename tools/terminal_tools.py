import os
import subprocess
from tools.base import BaseTool

class RunTerminalCommandTool(BaseTool):
    @property
    def name(self) -> str:
        return "run_terminal_command"
        
    @property
    def description(self) -> str:
        return "Menjalankan perintah terminal/bash (seperti composer, npm, git, mkdir, dsb.) di workspace proyek."
        
    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Perintah shell/bash lengkap yang ingin dijalankan."
                }
            },
            "required": ["command"]
        }
        
    def execute(self, workspace_path: str, **kwargs) -> str:
        command = kwargs.get("command")
        if not command:
            return "Error: parameter 'command' wajib diisi."
        try:
            workspace_abs = os.path.abspath(os.path.expanduser(workspace_path))
            result = subprocess.run(
                command,
                shell=True,
                cwd=workspace_abs,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=120
            )
            output = f"Exit Code: {result.returncode}\n\nStandard Output:\n{result.stdout}\n\nStandard Error:\n{result.stderr}"
            return output
        except Exception as e:
            return f"Error: Gagal menjalankan perintah terminal: {str(e)}"
        
class ToolRegistry:
    """Registry class untuk mengelola semua tools yang tersedia."""
    def __init__(self):
        self._tools = {}
        
    def register(self, tool: BaseTool):
        self._tools[tool.name] = tool
        
    def get(self, name: str) -> BaseTool:
        return self._tools.get(name)
        
    def get_all(self) -> list[BaseTool]:
        return list(self._tools.values())
        
    def to_openai_tools(self) -> list[dict]:
        return [tool.to_openai_tool() for tool in self.get_all()]
