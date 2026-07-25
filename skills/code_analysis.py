# code_analysis.py - Skill untuk Membaca & Analisa Kode

import os
import re
import ast
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime
from collections import defaultdict


class CodeAnalysisSkill:
    """Skill untuk analisa kode structure, quality, dan patterns"""
    
    def __init__(self, workspace_path: str = "."):
        self.workspace = Path(workspace_path).resolve()
    
    def _safe_path(self, file_path: str) -> Path:
        """Ensure path is within workspace"""
        target = (self.workspace / file_path).resolve()
        try:
            target.relative_to(self.workspace)
        except ValueError:
            raise ValueError(f"Access denied: '{file_path}' escapes workspace")
        return target
    
    # === CODE STRUCTURE ANALYSIS ===
    def analyze_file(self, file_path: str) -> Dict[str, Any]:
        """
        Analyze single file structure
        
        Args:
            file_path: Path to code file
        
        Returns:
            Comprehensive analysis of file
        """
        try:
            target = self._safe_path(file_path)
            
            if not target.exists():
                return {"success": False, "error": f"File not found: {file_path}"}
            
            with open(target, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
            
            ext = target.suffix.lower()
            
            analysis = {
                "success": True,
                "file": str(file_path),
                "type": ext,
                "size": len(content),
                "lines": len(content.split('\n')),
            }
            
            # Language-specific analysis
            if ext in ['.py']:
                analysis.update(self._analyze_python(content))
            elif ext in ['.js', '.ts', '.jsx', '.tsx']:
                analysis.update(self._analyze_javascript(content))
            elif ext in ['.java']:
                analysis.update(self._analyze_java(content))
            elif ext in ['.go']:
                analysis.update(self._analyze_go(content))
            else:
                analysis.update(self._analyze_generic(content))
            
            return analysis
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "file": str(file_path)
            }
    
    def _analyze_python(self, content: str) -> Dict[str, Any]:
        """Analyze Python code"""
        try:
            tree = ast.parse(content)
            
            functions = []
            classes = []
            imports = []
            
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    functions.append({
                        "name": node.name,
                        "line": node.lineno,
                        "params": len(node.args.args),
                        "docstring": ast.get_docstring(node)
                    })
                elif isinstance(node, ast.ClassDef):
                    methods = [n.name for n in node.body if isinstance(n, ast.FunctionDef)]
                    classes.append({
                        "name": node.name,
                        "line": node.lineno,
                        "methods": methods,
                        "docstring": ast.get_docstring(node)
                    })
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    if isinstance(node, ast.Import):
                        imports.extend([alias.name for alias in node.names])
                    else:
                        imports.append(node.module or "")
            
            return {
                "language": "Python",
                "functions": functions,
                "classes": classes,
                "imports": list(set(imports)),
                "function_count": len(functions),
                "class_count": len(classes)
            }
        except SyntaxError as e:
            return {
                "language": "Python",
                "syntax_error": str(e),
                "error_line": e.lineno
            }
    
    def _analyze_javascript(self, content: str) -> Dict[str, Any]:
        """Analyze JavaScript/TypeScript code"""
        
        functions = []
        classes = []
        
        # Find function declarations
        func_pattern = r'(?:async\s+)?function\s+(\w+)\s*\((.*?)\)|const\s+(\w+)\s*=\s*(?:async\s+)?\(.*?\)\s*=>'
        for match in re.finditer(func_pattern, content):
            name = match.group(1) or match.group(3)
            if name:
                functions.append({
                    "name": name,
                    "type": "function" if match.group(1) else "arrow_function"
                })
        
        # Find class declarations
        class_pattern = r'class\s+(\w+)(?:\s+extends\s+(\w+))?'
        for match in re.finditer(class_pattern, content):
            classes.append({
                "name": match.group(1),
                "extends": match.group(2)
            })
        
        # Find imports
        import_pattern = r"(?:import|require)\s+.*?(?:from\s+['\"]([^'\"]+)['\"]|['\"]([^'\"]+)['\"])"
        imports = []
        for match in re.finditer(import_pattern, content):
            imports.append(match.group(1) or match.group(2))
        
        return {
            "language": "JavaScript/TypeScript",
            "functions": functions,
            "classes": classes,
            "imports": imports,
            "function_count": len(functions),
            "class_count": len(classes)
        }
    
    def _analyze_java(self, content: str) -> Dict[str, Any]:
        """Analyze Java code"""
        
        classes = []
        methods = []
        
        # Find classes
        class_pattern = r'(?:public\s+)?class\s+(\w+)(?:\s+extends\s+(\w+))?'
        for match in re.finditer(class_pattern, content):
            classes.append({
                "name": match.group(1),
                "extends": match.group(2)
            })
        
        # Find methods
        method_pattern = r'(?:public|private|protected)?\s+(?:static\s+)?(?:void|[\w<>]+)\s+(\w+)\s*\('
        for match in re.finditer(method_pattern, content):
            methods.append({"name": match.group(1)})
        
        # Find imports
        import_pattern = r'import\s+([^;]+);'
        imports = [m.group(1) for m in re.finditer(import_pattern, content)]
        
        return {
            "language": "Java",
            "classes": classes,
            "methods": methods,
            "imports": imports,
            "class_count": len(classes),
            "method_count": len(methods)
        }
    
    def _analyze_go(self, content: str) -> Dict[str, Any]:
        """Analyze Go code"""
        
        functions = []
        
        # Find functions
        func_pattern = r'func\s+(?:\(\s*\w+\s+\*?\w+\s*\)\s+)?(\w+)\s*\('
        for match in re.finditer(func_pattern, content):
            functions.append({"name": match.group(1)})
        
        # Find packages
        package_match = re.search(r'package\s+(\w+)', content)
        package = package_match.group(1) if package_match else None
        
        # Find imports
        import_pattern = r'import\s+(?:\(\s*(.*?)\s*\)|"(.*?)")'
        imports = []
        for match in re.finditer(import_pattern, content, re.DOTALL):
            if match.group(1):
                imports.extend(re.findall(r'"([^"]+)"', match.group(1)))
            else:
                imports.append(match.group(2))
        
        return {
            "language": "Go",
            "package": package,
            "functions": functions,
            "imports": imports,
            "function_count": len(functions)
        }
    
    def _analyze_generic(self, content: str) -> Dict[str, Any]:
        """Generic analysis for unknown languages"""
        
        lines = content.split('\n')
        
        # Count different line types
        comment_lines = sum(1 for line in lines if line.strip().startswith(('#', '//', '/*')))
        blank_lines = sum(1 for line in lines if line.strip() == '')
        code_lines = len(lines) - comment_lines - blank_lines
        
        return {
            "language": "Unknown",
            "code_lines": code_lines,
            "comment_lines": comment_lines,
            "blank_lines": blank_lines
        }
    
    # === PROJECT-LEVEL ANALYSIS ===
    def analyze_project(self, folder_path: str = ".") -> Dict[str, Any]:
        """
        Analyze entire project structure
        
        Args:
            folder_path: Root folder to analyze
        
        Returns:
            Project-wide analysis
        """
        try:
            target = self._safe_path(folder_path)
            
            if not target.is_dir():
                return {"success": False, "error": f"Not a directory: {folder_path}"}
            
            files_by_type = defaultdict(list)
            total_size = 0
            total_lines = 0
            
            # Scan all files
            for file_path in target.rglob('*'):
                if file_path.is_file() and not file_path.name.startswith('.'):
                    ext = file_path.suffix.lower()
                    if ext:
                        try:
                            rel_path = file_path.relative_to(target)
                            size = file_path.stat().st_size
                            
                            # Count lines for text files
                            try:
                                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                                    lines = len(f.readlines())
                            except:
                                lines = 0
                            
                            files_by_type[ext].append({
                                "path": str(rel_path),
                                "size": size,
                                "lines": lines
                            })
                            
                            total_size += size
                            total_lines += lines
                        except:
                            pass
            
            # Summary statistics
            file_type_stats = {}
            for ext, files in files_by_type.items():
                file_type_stats[ext] = {
                    "count": len(files),
                    "total_size": sum(f["size"] for f in files),
                    "total_lines": sum(f["lines"] for f in files)
                }
            
            return {
                "success": True,
                "project": str(folder_path),
                "file_types": file_type_stats,
                "total_files": sum(len(f) for f in files_by_type.values()),
                "total_size": total_size,
                "total_lines": total_lines,
                "files": dict(files_by_type)
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e)
            }
    
    # === CODE QUALITY CHECKS ===
    def check_code_quality(self, file_path: str) -> Dict[str, Any]:
        """
        Check code quality issues
        
        Args:
            file_path: Path to code file
        
        Returns:
            List of quality issues
        """
        try:
            target = self._safe_path(file_path)
            
            if not target.exists():
                return {"success": False, "error": f"File not found: {file_path}"}
            
            with open(target, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
            
            lines = content.split('\n')
            issues = []
            
            for i, line in enumerate(lines, 1):
                # Long lines
                if len(line) > 120:
                    issues.append({
                        "line": i,
                        "type": "long_line",
                        "severity": "low",
                        "message": f"Line too long: {len(line)} chars"
                    })
                
                # Trailing whitespace
                if line != line.rstrip():
                    issues.append({
                        "line": i,
                        "type": "trailing_whitespace",
                        "severity": "low",
                        "message": "Trailing whitespace"
                    })
                
                # Magic numbers
                if re.search(r'\b(?<!0x)[0-9]{3,}\b', line) and 'const' not in line and 'define' not in line:
                    issues.append({
                        "line": i,
                        "type": "magic_number",
                        "severity": "medium",
                        "message": "Magic number without constant"
                    })
                
                # Commented code
                if line.strip().startswith(('#', '//')) and any(kw in line for kw in ['=', '(', ')']):
                    issues.append({
                        "line": i,
                        "type": "commented_code",
                        "severity": "low",
                        "message": "Commented-out code"
                    })
            
            # Check for duplicates
            seen_lines = {}
            for i, line in enumerate(lines, 1):
                stripped = line.strip()
                if len(stripped) > 20 and stripped not in ['', '{', '}', ']', ')']:
                    if stripped in seen_lines:
                        issues.append({
                            "line": i,
                            "type": "duplicate_code",
                            "severity": "medium",
                            "message": f"Similar code at line {seen_lines[stripped]}"
                        })
                    seen_lines[stripped] = i
            
            return {
                "success": True,
                "file": str(file_path),
                "issues_count": len(issues),
                "issues": issues
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e)
            }
    
    # === CODE SEARCH ===
    def search_in_code(self, pattern: str, folder_path: str = ".") -> Dict[str, Any]:
        """
        Search for pattern in code
        
        Args:
            pattern: Regex pattern to search
            folder_path: Folder to search in
        
        Returns:
            Search results
        """
        try:
            target = self._safe_path(folder_path)
            
            if not target.is_dir():
                return {"success": False, "error": f"Not a directory: {folder_path}"}
            
            matches = []
            
            for file_path in target.rglob('*.py') | target.rglob('*.js') | target.rglob('*.java'):
                if file_path.is_file():
                    try:
                        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                            for line_num, line in enumerate(f, 1):
                                if re.search(pattern, line):
                                    rel_path = file_path.relative_to(target)
                                    matches.append({
                                        "file": str(rel_path),
                                        "line": line_num,
                                        "content": line.strip()
                                    })
                    except:
                        pass
            
            return {
                "success": True,
                "pattern": pattern,
                "matches": len(matches),
                "results": matches
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e)
            }


# Register skills with agent
def register_code_analysis_skill(registry) -> CodeAnalysisSkill:
    """Register code analysis skill with tool registry"""
    
    skill = CodeAnalysisSkill()
    
    # File analysis
    registry.register(
        name="analyze_file",
        func=skill.analyze_file,
        description="Analyze single code file structure",
        required=["file_path"]
    )
    
    # Project analysis
    registry.register(
        name="analyze_project",
        func=skill.analyze_project,
        description="Analyze entire project structure",
        required=["folder_path"]
    )
    
    # Code quality
    registry.register(
        name="check_code_quality",
        func=skill.check_code_quality,
        description="Check code for quality issues",
        required=["file_path"]
    )
    
    # Search
    registry.register(
        name="search_in_code",
        func=skill.search_in_code,
        description="Search for pattern in code files",
        required=["pattern"],
        optional=["folder_path"]
    )
    
    return skill
