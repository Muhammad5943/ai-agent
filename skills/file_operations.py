# file_operations.py - Skill untuk File & Folder Operations

import os
import shutil
import json
from pathlib import Path
from typing import Dict, List, Any, Optional
from datetime import datetime
import tempfile


class FileOperationsSkill:
    """Skill untuk membaca, menulis, dan manage files/folders"""
    
    def __init__(self, workspace_path: str = "."):
        self.workspace = Path(workspace_path).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.operations_log = []
    
    def _safe_path(self, file_path: str) -> Path:
        """Ensure path is within workspace"""
        target = (self.workspace / file_path).resolve()
        try:
            target.relative_to(self.workspace)
        except ValueError:
            raise ValueError(f"Access denied: '{file_path}' escapes workspace")
        return target
    
    # === FILE READING ===
    def read_file(self, file_path: str, lines: int = None) -> Dict[str, Any]:
        """
        Read file content
        
        Args:
            file_path: Path to file relative to workspace
            lines: Optional - read only first N lines
        
        Returns:
            Dict dengan content, metadata, line count
        """
        try:
            target = self._safe_path(file_path)
            
            if not target.exists():
                return {
                    "success": False,
                    "error": f"File not found: {file_path}",
                    "path": str(file_path)
                }
            
            if target.is_dir():
                return self.list_directory(file_path)
            
            # Read file
            with open(target, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
            
            # Limit lines if requested
            file_lines = content.split('\n')
            if lines and len(file_lines) > lines:
                content = '\n'.join(file_lines[:lines])
                truncated = True
            else:
                truncated = False
            
            # Get file info
            stat = target.stat()
            file_size = stat.st_size
            
            return {
                "success": True,
                "path": str(file_path),
                "type": "file",
                "extension": target.suffix,
                "size_bytes": file_size,
                "lines": len(file_lines),
                "content": content,
                "truncated": truncated,
                "created": datetime.fromtimestamp(stat.st_ctime).isoformat(),
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat()
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "path": str(file_path)
            }
    
    def list_directory(self, dir_path: str = ".") -> Dict[str, Any]:
        """
        List directory contents with metadata
        
        Args:
            dir_path: Directory path relative to workspace
        
        Returns:
            Directory listing with file info
        """
        try:
            target = self._safe_path(dir_path)
            
            if not target.is_dir():
                return {
                    "success": False,
                    "error": f"Not a directory: {dir_path}"
                }
            
            contents = []
            for item in sorted(target.iterdir()):
                stat = item.stat()
                
                item_info = {
                    "name": item.name,
                    "type": "directory" if item.is_dir() else "file",
                    "size": stat.st_size if item.is_file() else None,
                    "modified": datetime.fromtimestamp(stat.st_mtime).isoformat()
                }
                
                if item.is_file():
                    item_info["extension"] = item.suffix
                
                contents.append(item_info)
            
            return {
                "success": True,
                "path": str(dir_path),
                "type": "directory",
                "item_count": len(contents),
                "contents": contents
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "path": str(dir_path)
            }
    
    # === FILE WRITING ===
    def create_file(self, file_path: str, content: str, overwrite: bool = False) -> Dict[str, Any]:
        """
        Create new file with content
        
        Args:
            file_path: Path to create
            content: File content
            overwrite: Allow overwriting existing file
        
        Returns:
            Success/failure result
        """
        try:
            target = self._safe_path(file_path)
            
            # Check if exists
            if target.exists() and not overwrite:
                return {
                    "success": False,
                    "error": f"File already exists: {file_path}",
                    "exists": True,
                    "path": str(file_path)
                }
            
            # Create parent directories
            target.parent.mkdir(parents=True, exist_ok=True)
            
            # Write file
            with open(target, 'w', encoding='utf-8') as f:
                f.write(content)
            
            self.operations_log.append({
                "operation": "create_file",
                "path": str(file_path),
                "timestamp": datetime.now().isoformat()
            })
            
            return {
                "success": True,
                "path": str(file_path),
                "size": len(content),
                "lines": content.count('\n') + 1,
                "message": f"File created: {file_path}"
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "path": str(file_path)
            }
    
    def write_file(self, file_path: str, content: str, append: bool = False) -> Dict[str, Any]:
        """
        Write/update file content
        
        Args:
            file_path: Path to file
            content: Content to write
            append: Append instead of overwrite
        
        Returns:
            Success/failure result
        """
        try:
            target = self._safe_path(file_path)
            
            # Create parent directories if needed
            target.parent.mkdir(parents=True, exist_ok=True)
            
            # Write or append
            mode = 'a' if append else 'w'
            with open(target, mode, encoding='utf-8') as f:
                f.write(content)
            
            operation = "append_file" if append else "write_file"
            self.operations_log.append({
                "operation": operation,
                "path": str(file_path),
                "timestamp": datetime.now().isoformat()
            })
            
            return {
                "success": True,
                "path": str(file_path),
                "operation": "appended" if append else "written",
                "size": len(content),
                "message": f"File {'appended' if append else 'written'}: {file_path}"
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "path": str(file_path)
            }
    
    def edit_file(self, file_path: str, old_text: str, new_text: str) -> Dict[str, Any]:
        """
        Replace text in file
        
        Args:
            file_path: Path to file
            old_text: Text to find and replace
            new_text: Replacement text
        
        Returns:
            Success/failure result
        """
        try:
            target = self._safe_path(file_path)
            
            if not target.exists():
                return {
                    "success": False,
                    "error": f"File not found: {file_path}"
                }
            
            # Read file
            with open(target, 'r', encoding='utf-8') as f:
                content = f.read()
            
            # Check if old_text exists
            if old_text not in content:
                return {
                    "success": False,
                    "error": f"Text not found in file",
                    "searched_for": old_text[:50]
                }
            
            # Replace
            new_content = content.replace(old_text, new_text, 1)
            
            # Write back
            with open(target, 'w', encoding='utf-8') as f:
                f.write(new_content)
            
            self.operations_log.append({
                "operation": "edit_file",
                "path": str(file_path),
                "timestamp": datetime.now().isoformat()
            })
            
            return {
                "success": True,
                "path": str(file_path),
                "message": "File edited successfully",
                "changes": 1
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "path": str(file_path)
            }
    
    # === DIRECTORY OPERATIONS ===
    def create_folder(self, folder_path: str) -> Dict[str, Any]:
        """
        Create directory/folder
        
        Args:
            folder_path: Path to create
        
        Returns:
            Success/failure result
        """
        try:
            target = self._safe_path(folder_path)
            
            if target.exists() and target.is_dir():
                return {
                    "success": True,
                    "path": str(folder_path),
                    "message": f"Folder already exists: {folder_path}",
                    "created": False
                }
            
            # Create folder with parents
            target.mkdir(parents=True, exist_ok=True)
            
            self.operations_log.append({
                "operation": "create_folder",
                "path": str(folder_path),
                "timestamp": datetime.now().isoformat()
            })
            
            return {
                "success": True,
                "path": str(folder_path),
                "message": f"Folder created: {folder_path}",
                "created": True
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "path": str(folder_path)
            }
    
    def delete_file(self, file_path: str, confirm: bool = False) -> Dict[str, Any]:
        """
        Delete file
        
        Args:
            file_path: Path to file
            confirm: Must confirm deletion
        
        Returns:
            Success/failure result
        """
        if not confirm:
            return {
                "success": False,
                "error": "Deletion requires confirmation (confirm=True)",
                "path": str(file_path)
            }
        
        try:
            target = self._safe_path(file_path)
            
            if not target.exists():
                return {
                    "success": False,
                    "error": f"File not found: {file_path}"
                }
            
            if target.is_dir():
                return {
                    "success": False,
                    "error": "Use delete_folder for directories"
                }
            
            target.unlink()
            
            self.operations_log.append({
                "operation": "delete_file",
                "path": str(file_path),
                "timestamp": datetime.now().isoformat()
            })
            
            return {
                "success": True,
                "path": str(file_path),
                "message": f"File deleted: {file_path}"
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e)
            }
    
    def delete_folder(self, folder_path: str, confirm: bool = False) -> Dict[str, Any]:
        """
        Delete directory recursively
        
        Args:
            folder_path: Path to folder
            confirm: Must confirm deletion
        
        Returns:
            Success/failure result
        """
        if not confirm:
            return {
                "success": False,
                "error": "Deletion requires confirmation (confirm=True)",
                "path": str(folder_path)
            }
        
        try:
            target = self._safe_path(folder_path)
            
            if not target.exists():
                return {
                    "success": False,
                    "error": f"Folder not found: {folder_path}"
                }
            
            shutil.rmtree(target)
            
            self.operations_log.append({
                "operation": "delete_folder",
                "path": str(folder_path),
                "timestamp": datetime.now().isoformat()
            })
            
            return {
                "success": True,
                "path": str(folder_path),
                "message": f"Folder deleted: {folder_path}"
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e)
            }
    
    # === SEARCH & ANALYSIS ===
    def find_files(self, pattern: str = "*", file_type: str = None) -> Dict[str, Any]:
        """
        Find files by pattern/type
        
        Args:
            pattern: Glob pattern (e.g., "*.py")
            file_type: Filter by extension
        
        Returns:
            List of matching files
        """
        try:
            matches = list(self.workspace.rglob(pattern))
            
            results = []
            for match in matches:
                if file_type and not match.name.endswith(file_type):
                    continue
                
                try:
                    rel_path = match.relative_to(self.workspace)
                    results.append({
                        "path": str(rel_path),
                        "type": "directory" if match.is_dir() else "file",
                        "size": match.stat().st_size if match.is_file() else None
                    })
                except:
                    pass
            
            return {
                "success": True,
                "pattern": pattern,
                "matches": len(results),
                "files": results
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "pattern": pattern
            }
    
    def get_file_structure(self, folder_path: str = ".", max_depth: int = 3) -> Dict[str, Any]:
        """
        Get hierarchical file structure
        
        Args:
            folder_path: Root folder
            max_depth: Maximum depth to traverse
        
        Returns:
            Tree structure of files
        """
        try:
            target = self._safe_path(folder_path)
            
            def build_tree(path: Path, depth: int = 0) -> Dict:
                if depth > max_depth:
                    return None
                
                items = []
                try:
                    for item in sorted(path.iterdir()):
                        if item.name.startswith('.'):
                            continue
                        
                        item_dict = {
                            "name": item.name,
                            "type": "directory" if item.is_dir() else "file"
                        }
                        
                        if item.is_dir():
                            item_dict["children"] = build_tree(item, depth + 1)
                        else:
                            item_dict["size"] = item.stat().st_size
                        
                        items.append(item_dict)
                except PermissionError:
                    pass
                
                return items
            
            structure = build_tree(target)
            
            return {
                "success": True,
                "path": str(folder_path),
                "structure": structure
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e)
            }
    
    def get_operations_log(self) -> List[Dict]:
        """Get log of all file operations"""
        return self.operations_log


# Register skills with agent
def register_file_operations_skill(registry) -> FileOperationsSkill:
    """Register file operations skill with tool registry"""
    
    skill = FileOperationsSkill()
    
    # Read operations
    registry.register(
        name="read_file",
        func=skill.read_file,
        description="Read file content with metadata",
        required=["file_path"],
        optional=["lines"]
    )
    
    registry.register(
        name="list_directory",
        func=skill.list_directory,
        description="List directory contents",
        required=["dir_path"]
    )
    
    # Write operations
    registry.register(
        name="create_file",
        func=skill.create_file,
        description="Create new file with content",
        required=["file_path", "content"],
        optional=["overwrite"]
    )
    
    registry.register(
        name="write_file",
        func=skill.write_file,
        description="Write/update file content",
        required=["file_path", "content"],
        optional=["append"]
    )
    
    registry.register(
        name="edit_file",
        func=skill.edit_file,
        description="Replace text in file",
        required=["file_path", "old_text", "new_text"]
    )
    
    # Directory operations
    registry.register(
        name="create_folder",
        func=skill.create_folder,
        description="Create directory/folder",
        required=["folder_path"]
    )
    
    registry.register(
        name="delete_file",
        func=skill.delete_file,
        description="Delete file (requires confirmation)",
        required=["file_path", "confirm"]
    )
    
    registry.register(
        name="delete_folder",
        func=skill.delete_folder,
        description="Delete folder recursively (requires confirmation)",
        required=["folder_path", "confirm"]
    )
    
    # Search & analysis
    registry.register(
        name="find_files",
        func=skill.find_files,
        description="Find files by pattern",
        required=["pattern"],
        optional=["file_type"]
    )
    
    registry.register(
        name="get_file_structure",
        func=skill.get_file_structure,
        description="Get hierarchical file/folder structure",
        required=["folder_path"],
        optional=["max_depth"]
    )
    
    return skill
