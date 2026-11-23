import os
from tools.base import BaseTool

from core.secret_files import is_secret_path


class SearchCodeTool(BaseTool):
    @property
    def name(self) -> str:
        return "search_code"
        
    @property
    def description(self) -> str:
        return "Mencari string teks tertentu di seluruh file dalam workspace."
        
    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string", 
                    "description": "Kata kunci yang dicari."
                }
            },
            "required": ["query"]
        }
        
    def execute(self, workspace_path: str, **kwargs) -> str:
        query = kwargs.get("query")
        if not query:
            return "Error: parameter 'query' wajib diisi."
        try:
            results = []
            for root, dirs, files in os.walk(workspace_path):
                # Ignore common folders
                if any(ignore in root for ignore in ['.git', 'node_modules', '__pycache__', 'venv', '.venv']):
                    continue
                for file in files:
                    if is_secret_path(file):  # revisi #5 F0: isi kredensial tak ikut tercetak
                        continue
                    file_path = os.path.join(root, file)
                    rel_file_path = os.path.relpath(file_path, workspace_path)
                    try:
                        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                            for line_num, line in enumerate(f, 1):
                                if query.lower() in line.lower():
                                    results.append(f"{rel_file_path}:{line_num}: {line.strip()}")
                                    if len(results) >= 50:
                                        return "\n".join(results) + "\n\n(Hasil pencarian dibatasi hingga 50 baris teratas)"
                    except Exception:
                        continue
            return "\n".join(results) if results else "Tidak ditemukan kecocokan."
        except Exception as e:
            return f"Error: Gagal melakukan pencarian: {str(e)}"
