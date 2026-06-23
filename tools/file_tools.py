import os
from tools.base import BaseTool

def validate_path(workspace_path: str, relative_path: str) -> str:
    """Memvalidasi path untuk mencegah Directory Traversal."""
    workspace_abs = os.path.abspath(workspace_path)
    target_abs = os.path.abspath(os.path.join(workspace_abs, relative_path))
    if not target_abs.startswith(workspace_abs):
        raise ValueError("Akses di luar direktori workspace tidak diperbolehkan.")
    return target_abs

class ListDirectoryTool(BaseTool):
    @property
    def name(self) -> str:
        return "list_directory"
        
    @property
    def description(self) -> str:
        return "Mendaftar semua file dan folder di dalam direktori proyek."
        
    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string",
                    "description": "Path relatif direktori yang ingin didaftar. Gunakan '.' untuk root."
                }
            },
            "required": ["relative_path"]
        }
        
    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = kwargs.get("relative_path", ".")
        try:
            target_dir = validate_path(workspace_path, relative_path)
            
            if not os.path.exists(target_dir):
                return f"Error: Direktori '{relative_path}' tidak ditemukan."
                
            items = os.listdir(target_dir)
            results = []
            for item in items:
                item_path = os.path.join(target_dir, item)
                is_dir = os.path.isdir(item_path)
                type_str = "[DIR]" if is_dir else "[FILE]"
                results.append(f"{type_str} {item}")
            return "\n".join(results) if results else "(Direktori kosong)"
        except ValueError as ve:
            return f"Error: {str(ve)}"
        except Exception as e:
            return f"Error: Gagal mendaftar direktori: {str(e)}"

class ReadFileTool(BaseTool):
    @property
    def name(self) -> str:
        return "read_file"
        
    @property
    def description(self) -> str:
        return "Membaca isi konten dari suatu file teks di workspace."
        
    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string",
                    "description": "Path relatif file yang ingin dibaca."
                }
            },
            "required": ["relative_path"]
        }
        
    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = kwargs.get("relative_path")
        if not relative_path:
            return "Error: parameter 'relative_path' wajib diisi."
        try:
            target_file = validate_path(workspace_path, relative_path)
            
            if not os.path.exists(target_file):
                return f"Error: File '{relative_path}' tidak ditemukan."
                
            if os.path.isdir(target_file):
                return f"Error: '{relative_path}' adalah direktori, bukan file."
            
            # Check file size (limit 5MB)
            file_size = os.path.getsize(target_file)
            if file_size > 5 * 1024 * 1024:
                return f"Error: File terlalu besar ({file_size / 1024 / 1024:.2f}MB). Maksimal 5MB."
                
            with open(target_file, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
            return content
        except ValueError as ve:
            return f"Error: {str(ve)}"
        except Exception as e:
            return f"Error: Gagal membaca file: {str(e)}"

class WriteFileTool(BaseTool):
    @property
    def name(self) -> str:
        return "write_file"
        
    @property
    def description(self) -> str:
        return "Menulis/membuat file baru atau menimpa file yang sudah ada."
        
    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string", 
                    "description": "Path relatif file."
                },
                "content": {
                    "type": "string", 
                    "description": "Konten lengkap file."
                }
            },
            "required": ["relative_path", "content"]
        }
        
    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = kwargs.get("relative_path")
        content = kwargs.get("content")
        if not relative_path or content is None:
            return "Error: parameter 'relative_path' dan 'content' wajib diisi."
        try:
            target_file = validate_path(workspace_path, relative_path)
            
            os.makedirs(os.path.dirname(target_file), exist_ok=True)
            
            with open(target_file, 'w', encoding='utf-8') as f:
                f.write(content)
            return f"Sukses: Berhasil menulis file ke '{relative_path}'."
        except ValueError as ve:
            return f"Error: {str(ve)}"
        except Exception as e:
            return f"Error: Gagal menulis file: {str(e)}"
