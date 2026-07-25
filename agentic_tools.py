# agentic_tools.py - File Operations & Code Execution
import os
import asyncio
import tempfile
import shutil
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any

class FileManager:
    def __init__(self, base_path: str = ".", safety_mode: bool = True):
        self.base_path = Path(base_path).resolve()
        self.safety_mode = safety_mode
        self.backups_dir = self.base_path / ".backups"
        try:
            self.backups_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            print(f"Warning: Could not create backups directory: {e}")
    
    def _resolve_path(self, path: str) -> Path:
        target = (self.base_path / path).resolve()
        if self.safety_mode:
            # Check if target is within base_path
            try:
                target.relative_to(self.base_path)
            except ValueError:
                raise ValueError(f"Access denied: '{path}' escapes base directory")
        return target
    
    def _create_backup(self, path: Path) -> Optional[str]:
        if not path.exists() or not path.is_file():
            return None
        try:
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            backup_name = f"{path.name}.{timestamp}.bak"
            backup_path = self.backups_dir / backup_name
            shutil.copy2(path, backup_path)
            return str(backup_path)
        except Exception as e:
            print(f"Warning: Could not create backup: {e}")
            return None
    
    def read(self, path: str, encoding: str = 'utf-8') -> Dict:
        try:
            target = self._resolve_path(path)
            
            if not target.exists():
                return {"success": False, "error": f"File not found: {path}"}
            
            if target.is_dir():
                contents = []
                try:
                    for item in target.iterdir():
                        stat = item.stat()
                        contents.append({
                            "name": item.name,
                            "type": "directory" if item.is_dir() else "file",
                            "size": stat.st_size if item.is_file() else None,
                            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat()
                        })
                except PermissionError:
                    return {"success": False, "error": f"Permission denied: {path}"}
                
                return {
                    "success": True,
                    "type": "directory",
                    "path": str(path),
                    "contents": contents
                }
            
            # It's a file
            try:
                content = target.read_text(encoding=encoding)
            except UnicodeDecodeError:
                # Try binary read
                content = target.read_bytes().decode('utf-8', errors='replace')
            
            return {
                "success": True,
                "type": "file",
                "path": str(path),
                "content": content,
                "size": len(content),
                "lines": content.count('') + 1
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e), "path": path}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {path}", "path": path}
        except Exception as e:
            return {"success": False, "error": f"Unexpected error: {str(e)}", "path": path}
    
    def write(self, path: str, content: str, backup: bool = True, encoding: str = 'utf-8') -> Dict:
        try:
            target = self._resolve_path(path)
            backup_path = None
            
            if backup and target.exists():
                backup_path = self._create_backup(target)
            
            # Ensure parent directory exists
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                return {"success": False, "error": f"Cannot create directory: {e}", "path": path}
            
            target.write_text(content, encoding=encoding)
            
            return {
                "success": True,
                "path": str(path),
                "bytes_written": len(content.encode(encoding)),
                "backup_created": backup_path
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e), "path": path}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {path}", "path": path}
        except Exception as e:
            return {"success": False, "error": f"Unexpected error: {str(e)}", "path": path}
    
    def edit(self, path: str, find: str, replace: str, regex: bool = False) -> Dict:
        try:
            target = self._resolve_path(path)
            
            if not target.exists():
                return {"success": False, "error": f"File not found: {path}"}
            
            if target.is_dir():
                return {"success": False, "error": f"Path is a directory: {path}"}
            
            content = target.read_text(encoding='utf-8')
            
            if regex:
                import re
                new_content, count = re.subn(find, replace, content)
                if count == 0:
                    return {"success": False, "error": f"Pattern not found in file: {find}"}
            else:
                if find not in content:
                    return {"success": False, "error": f"Text not found in file: {find[:50]}"}
                new_content = content.replace(find, replace, 1)
            
            backup_path = self._create_backup(target)
            target.write_text(new_content, encoding='utf-8')
            
            return {
                "success": True,
                "path": str(path),
                "backup_created": backup_path,
                "modified": True
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e), "path": path}
        except Exception as e:
            return {"success": False, "error": str(e), "path": path}
    
    def delete(self, path: str, backup: bool = True) -> Dict:
        try:
            target = self._resolve_path(path)
            
            if not target.exists():
                return {"success": False, "error": f"File not found: {path}"}
            
            backup_path = None
            if backup and target.is_file():
                backup_path = self._create_backup(target)
            
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
            
            return {
                "success": True,
                "path": str(path),
                "backup_created": backup_path
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e), "path": path}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {path}", "path": path}
        except Exception as e:
            return {"success": False, "error": str(e), "path": path}
    
    def search(self, pattern: str, path: str = ".", recursive: bool = True) -> Dict:
        try:
            target = self._resolve_path(path)
            
            if recursive:
                matches = list(target.rglob(pattern))
            else:
                matches = list(target.glob(pattern))
            
            result = []
            for item in matches:
                try:
                    stat = item.stat()
                    result.append({
                        "path": str(item.relative_to(self.base_path)),
                        "type": "directory" if item.is_dir() else "file",
                        "size": stat.st_size if item.is_file() else None,
                        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat()
                    })
                except (OSError, ValueError):
                    continue
            
            return {
                "success": True,
                "pattern": pattern,
                "path": str(path),
                "matches": result,
                "count": len(result)
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e)}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def grep(self, pattern: str, path: str = ".", file_pattern: str = "*") -> Dict:
        try:
            import re
            target = self._resolve_path(path)
            matches = []
            
            for file_path in target.rglob(file_pattern):
                if not file_path.is_file():
                    continue
                
                # Skip binary files
                try:
                    with open(file_path, 'rb') as f:
                        chunk = f.read(1024)
                        if b' ' in chunk:  # Likely binary
                            continue
                except:
                    continue
                
                try:
                    with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                        for line_num, line in enumerate(f, 1):
                            if re.search(pattern, line):
                                matches.append({
                                    "file": str(file_path.relative_to(self.base_path)),
                                    "line": line_num,
                                    "content": line.strip()[:200]
                                })
                except Exception:
                    continue
            
            return {
                "success": True,
                "pattern": pattern,
                "matches": matches,
                "count": len(matches)
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e)}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def exists(self, path: str) -> bool:
        try:
            return self._resolve_path(path).exists()
        except:
            return False
    
    def is_file(self, path: str) -> bool:
        try:
            target = self._resolve_path(path)
            return target.exists() and target.is_file()
        except:
            return False
    
    def is_dir(self, path: str) -> bool:
        try:
            target = self._resolve_path(path)
            return target.exists() and target.is_dir()
        except:
            return False

class CodeExecutor:
    SUPPORTED_LANGUAGES = {
        "python": (".py", ["python3"]),
        "javascript": (".js", ["node"]),
        "bash": (".sh", ["bash"]),
        "shell": (".sh", ["sh"])
    }
    
    def __init__(self, working_dir: str = ".", timeout: int = 30):
        self.working_dir = Path(working_dir).resolve()
        self.default_timeout = timeout
    
    async def run(self, language: str, code: str, timeout: int = None) -> Dict:
        language = language.lower()
        
        if language not in self.SUPPORTED_LANGUAGES:
            return {
                "success": False,
                "error": f"Language '{language}' not supported. Supported: {list(self.SUPPORTED_LANGUAGES.keys())}"
            }
        
        if not code.strip():
            return {"success": False, "error": "Empty code"}
        
        ext, cmd = self.SUPPORTED_LANGUAGES[language]
        actual_timeout = timeout or self.default_timeout
        
        # Create temp file in working directory
        try:
            with tempfile.NamedTemporaryFile(
                mode='w',
                suffix=ext,
                delete=False,
                dir=str(self.working_dir),
                encoding='utf-8'
            ) as f:
                f.write(code)
                temp_path = f.name
        except Exception as e:
            return {"success": False, "error": f"Failed to create temp file: {e}"}
        
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                temp_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(self.working_dir)
            )
            
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=actual_timeout
                )
                
                return {
                    "success": process.returncode == 0,
                    "returncode": process.returncode,
                    "stdout": stdout.decode('utf-8', errors='replace'),
                    "stderr": stderr.decode('utf-8', errors='replace')
                }
                
            except asyncio.TimeoutError:
                try:
                    process.kill()
                    await process.wait()
                except:
                    pass
                return {
                    "success": False,
                    "error": f"Execution timed out after {actual_timeout}s"
                }
                
        except Exception as e:
            return {"success": False, "error": f"Execution error: {e}"}
            
        finally:
            # Cleanup temp file
            try:
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
            except:
                pass

def get_tools(base_path: str = ".") -> Tuple[FileManager, CodeExecutor]:
    return FileManager(base_path), CodeExecutor(base_path)
