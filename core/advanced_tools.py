# advanced_tools.py - Extended Tools untuk Debugging, Testing, dan Code Analysis

import os
import json
import subprocess
import re
import ast
from pathlib import Path
from typing import Dict, List, Any, Tuple
from datetime import datetime

class AdvancedDebugTools:
    """Tools khusus untuk debugging & error analysis"""
    
    def __init__(self, workspace_path: str):
        self.workspace = Path(workspace_path).resolve()
    
    def analyze_error(self, error_message: str, file_path: str = None) -> Dict:
        """Parse & analyze error message untuk mendapat insights"""
        error_info = {
            "original": error_message,
            "type": "unknown",
            "category": "unknown",
            "location": None,
            "suggestions": []
        }
        
        # Common error patterns
        patterns = {
            "SyntaxError": r"SyntaxError: (.+) \((\w+\.py), line (\d+)\)",
            "TypeError": r"TypeError: (.+)",
            "ValueError": r"ValueError: (.+)",
            "FileNotFoundError": r"FileNotFoundError: (.+)",
            "KeyError": r"KeyError: '(.+)'",
            "AttributeError": r"AttributeError: (.+)",
            "ImportError": r"ImportError: (.+)",
            "IndexError": r"IndexError: (.+)",
            "ZeroDivisionError": r"ZeroDivisionError: (.+)",
            "RuntimeError": r"RuntimeError: (.+)",
            "AssertionError": r"AssertionError: (.+)",
        }
        
        for error_type, pattern in patterns.items():
            match = re.search(pattern, error_message)
            if match:
                error_info["type"] = error_type
                error_info["message"] = match.group(1) if match.groups() else match.group(0)
                
                if error_type == "SyntaxError":
                    error_info["location"] = {"file": match.group(2), "line": match.group(3)}
                    error_info["category"] = "syntax"
                elif error_type in ["TypeError", "ValueError", "AttributeError"]:
                    error_info["category"] = "type_or_value"
                elif error_type in ["FileNotFoundError", "KeyError", "IndexError"]:
                    error_info["category"] = "lookup"
                elif error_type == "ZeroDivisionError":
                    error_info["category"] = "math"
                else:
                    error_info["category"] = "runtime"
                break
        
        # Generate suggestions based on error type
        error_suggestions = {
            "SyntaxError": [
                "Check for missing colons or parentheses",
                "Look for mismatched quotes or brackets",
                "Verify indentation is consistent"
            ],
            "TypeError": [
                "Check argument types match function signature",
                "Verify variable initialization",
                "Look for NoneType operations"
            ],
            "ValueError": [
                "Validate input format",
                "Check range constraints",
                "Verify data conversion compatibility"
            ],
            "FileNotFoundError": [
                "Check file path and working directory",
                "Verify file exists",
                "Check file permissions"
            ],
            "AttributeError": [
                "Verify object has the attribute",
                "Check for NoneType access",
                "Look for typos in attribute names"
            ],
            "ZeroDivisionError": [
                "Add division-by-zero checks",
                "Validate denominator before division",
                "Consider alternative calculations"
            ]
        }
        
        error_info["suggestions"] = error_suggestions.get(error_info["type"], [])
        return error_info
    
    def extract_stack_trace(self, output: str) -> Dict:
        """Extract & format stack trace information"""
        lines = output.split('\n')
        stack_frames = []
        
        in_traceback = False
        for line in lines:
            if "Traceback" in line:
                in_traceback = True
                continue
            
            if in_traceback:
                if line.startswith("  File"):
                    file_match = re.search(r'File "(.+?)", line (\d+)', line)
                    if file_match:
                        stack_frames.append({
                            "file": file_match.group(1),
                            "line": int(file_match.group(2)),
                            "code_line": None
                        })
                elif line.strip() and not line.startswith(" "):
                    # Error message
                    break
                elif stack_frames and line.strip().startswith("code"):
                    stack_frames[-1]["code_line"] = line.strip()
        
        return {
            "frames": stack_frames,
            "deepest_frame": stack_frames[-1] if stack_frames else None
        }
    
    def suggest_debug_commands(self, file_path: str, line_num: int = None) -> List[str]:
        """Suggest debugging commands"""
        suggestions = []
        
        file_ext = Path(file_path).suffix
        
        if file_ext == ".py":
            suggestions.append(f"python -m pdb {file_path}")
            if line_num:
                suggestions.append(f"python -c 'import pdb; pdb.set_trace()' # Add at line {line_num}")
            suggestions.append(f"python -m pytest {file_path} -v")
        
        return suggestions


class CodeAnalysisTools:
    """Tools untuk analisis code quality, complexity, dan patterns"""
    
    def __init__(self, workspace_path: str):
        self.workspace = Path(workspace_path).resolve()
    
    def analyze_complexity(self, file_path: str) -> Dict:
        """Analyze cyclomatic complexity & code metrics"""
        try:
            with open(file_path, 'r') as f:
                content = f.read()
            
            tree = ast.parse(content)
            
            metrics = {
                "functions": [],
                "classes": [],
                "lines_of_code": len(content.split('\n')),
                "complexity_score": 0
            }
            
            # Analyze functions
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    # Simple complexity: count if/for/while statements
                    complexity = sum(1 for _ in ast.walk(node) 
                                   if isinstance(_, (ast.If, ast.For, ast.While, ast.Try)))
                    
                    metrics["functions"].append({
                        "name": node.name,
                        "line": node.lineno,
                        "complexity": complexity,
                        "params": len(node.args.args),
                        "size": len(ast.get_source_segment(content, node).split('\n'))
                    })
                
                elif isinstance(node, ast.ClassDef):
                    metrics["classes"].append({
                        "name": node.name,
                        "line": node.lineno,
                        "methods": len([n for n in node.body if isinstance(n, ast.FunctionDef)])
                    })
            
            metrics["complexity_score"] = max([f["complexity"] for f in metrics["functions"]], default=0)
            
            return metrics
        except (KeyError, ValueError, TypeError) as e:
            return {"error": f"Metric calculation failed: {str(e)}", "type": "metric_error"}
        except Exception as e:
            return {"error": f"Unexpected error in metric calculation: {str(e)}", "type": "unexpected_error"}
    
    def find_code_issues(self, file_path: str) -> List[Dict]:
        """Find common code smells & potential issues"""
        issues = []
        
        try:
            with open(file_path, 'r') as f:
                content = f.read()
                lines = content.split('\n')
            
            # Check for issues
            for i, line in enumerate(lines, 1):
                # Long lines
                if len(line) > 120:
                    issues.append({
                        "line": i,
                        "type": "long_line",
                        "severity": "low",
                        "message": f"Line too long: {len(line)} chars"
                    })
                
                # Too many parameters (common smell)
                if "def " in line and line.count(",") > 5:
                    issues.append({
                        "line": i,
                        "type": "many_parameters",
                        "severity": "medium",
                        "message": "Function has too many parameters"
                    })
                
                # Magic numbers
                if re.search(r'\b[0-9]{3,}\b', line) and "magic" not in line.lower():
                    issues.append({
                        "line": i,
                        "type": "magic_number",
                        "severity": "low",
                        "message": f"Magic number found: {re.search(r'[0-9]{3,}', line).group()}"
                    })
                
                # Commented code
                if line.strip().startswith("#") and any(kw in line for kw in ["def ", "class ", "if ", "for ", "="]):
                    issues.append({
                        "line": i,
                        "type": "commented_code",
                        "severity": "low",
                        "message": "Commented-out code detected"
                    })
        
        except (FileNotFoundError, PermissionError) as e:
            issues.append({
                "type": "file_access_error",
                "message": f"Cannot access file {file_path}: {str(e)}"
            })
        except Exception as e:
            issues.append({
                "type": "analysis_error",
                "message": f"Unexpected error during analysis: {str(e)}"
            })
        
        return issues
    
    def find_similar_code(self, file_path: str, min_similarity: float = 0.8) -> List[Dict]:
        """Find duplicate or similar code patterns"""
        try:
            with open(file_path, 'r') as f:
                content = f.read()
            
            lines = content.split('\n')
            duplicates = []
            
            # Simple duplicate detection
            seen_patterns = {}
            for i, line in enumerate(lines):
                stripped = line.strip()
                if len(stripped) > 20:  # Only check substantial lines
                    for prev_line, prev_idx in seen_patterns.items():
                        if prev_line == stripped:
                            duplicates.append({
                                "type": "exact_duplicate",
                                "lines": [prev_idx + 1, i + 1],
                                "content": stripped[:50] + "..."
                            })
                    
                    seen_patterns[stripped] = i
            
            return duplicates
        except (FileNotFoundError, PermissionError) as e:
            return [{"error": f"Cannot access file {file_path}: {str(e)}", "type": "file_access_error"}]
        except Exception as e:
            return [{"error": f"Unexpected error during duplicate detection: {str(e)}", "type": "unexpected_error"}]


class TestingTools:
    """Tools untuk generate tests & analyze test coverage"""
    
    def __init__(self, workspace_path: str):
        self.workspace = Path(workspace_path).resolve()
    
    def suggest_test_cases(self, function_signature: str) -> List[Dict]:
        """Suggest test cases untuk function"""
        suggestions = []
        
        # Parse function signature
        if "(" in function_signature and ")" in function_signature:
            params = re.findall(r'(\w+)(?::\s*(\w+))?', function_signature)
            
            suggestions.append({
                "name": "test_happy_path",
                "description": "Normal/expected usage",
                "example": "assert func(valid_input) == expected_output"
            })
            
            suggestions.append({
                "name": "test_edge_cases",
                "description": "Boundary conditions",
                "example": "assert func(None) raises ValueError"
            })
            
            suggestions.append({
                "name": "test_error_handling",
                "description": "Invalid inputs",
                "example": "assert func(invalid_input) raises TypeError"
            })
            
            if any("list" in str(p).lower() or "array" in str(p).lower() for p in params):
                suggestions.append({
                    "name": "test_empty_collection",
                    "description": "Empty list/array handling",
                    "example": "assert func([]) == expected_output"
                })
        
        return suggestions
    
    def estimate_test_coverage(self, test_results: str) -> Dict:
        """Parse test coverage information"""
        coverage_match = re.search(r'(\d+)%', test_results)
        
        return {
            "coverage_percent": int(coverage_match.group(1)) if coverage_match else None,
            "status": "good" if coverage_match and int(coverage_match.group(1)) >= 80 else "needs_improvement"
        }


class PerformanceTools:
    """Tools untuk performance analysis & optimization suggestions"""
    
    def __init__(self, workspace_path: str):
        self.workspace = Path(workspace_path).resolve()
    
    def analyze_algorithm_complexity(self, code_snippet: str) -> Dict:
        """Analyze algorithmic complexity"""
        
        # Simple pattern matching untuk common complexities
        patterns = {
            r'for.*in.*range\(len\(': "O(n)",
            r'for.*in.*\n.*for.*in': "O(n²)",
            r'while.*log': "O(log n)",
            r'sorted\(|\.sort\(': "O(n log n)",
        }
        
        detected_complexity = "O(n)"  # default
        for pattern, complexity in patterns.items():
            if re.search(pattern, code_snippet, re.MULTILINE):
                detected_complexity = complexity
                break
        
        return {
            "estimated_complexity": detected_complexity,
            "suggestions": [
                "Consider using built-in algorithms",
                "Check for nested loops",
                "Look for optimization opportunities"
            ]
        }


def register_advanced_tools(registry) -> None:
    """Register all advanced tools dengan tool registry"""
    workspace = os.getcwd()
    
    debug_tools = AdvancedDebugTools(workspace)
    analysis_tools = CodeAnalysisTools(workspace)
    testing_tools = TestingTools(workspace)
    performance_tools = PerformanceTools(workspace)
    
    # Register debug tools
    registry.register(
        name="analyze_error",
        func=debug_tools.analyze_error,
        description="Analyze error message untuk identify root cause & get suggestions",
        required=["error_message"],
        optional=["file_path"]
    )
    
    # Register analysis tools
    registry.register(
        name="analyze_code_complexity",
        func=analysis_tools.analyze_complexity,
        description="Analyze code complexity, LOC, dan metrics",
        required=["file_path"]
    )
    
    registry.register(
        name="find_code_issues",
        func=analysis_tools.find_code_issues,
        description="Find code smells, duplicate code, magic numbers",
        required=["file_path"]
    )
    
    # Register testing tools
    registry.register(
        name="suggest_tests",
        func=testing_tools.suggest_test_cases,
        description="Suggest test cases untuk function",
        required=["function_signature"]
    )
    
    # Register performance tools
    registry.register(
        name="analyze_complexity_algorithm",
        func=performance_tools.analyze_algorithm_complexity,
        description="Analyze algorithmic complexity dari code snippet",
        required=["code_snippet"]
    )
