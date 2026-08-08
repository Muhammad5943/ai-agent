"""
Tools untuk analisis struktur kode (AST) menggunakan Tree-sitter.
Mendukung ekstraksi fungsi, kelas, method, dan simbol tanpa membaca seluruh file secara mentah.
"""

import os
from pathlib import Path
from typing import Dict, List, Any
from tools.base import BaseTool

# Import tree-sitter & paket bahasa
TREE_SITTER_AVAILABLE = False
LANGUAGES = {}

try:
    from tree_sitter import Language, Parser
    TREE_SITTER_AVAILABLE = True

    try:
        import tree_sitter_python
        LANGUAGES[".py"] = Language(tree_sitter_python.language())
    except Exception:
        pass

    try:
        import tree_sitter_javascript
        LANGUAGES[".js"] = Language(tree_sitter_javascript.language())
        LANGUAGES[".jsx"] = Language(tree_sitter_javascript.language())
    except Exception:
        pass

    try:
        import tree_sitter_typescript
        LANGUAGES[".ts"] = Language(tree_sitter_typescript.language_typescript())
        LANGUAGES[".tsx"] = Language(tree_sitter_typescript.language_tsx())
    except Exception:
        pass

    try:
        import tree_sitter_php
        lang_fn = getattr(tree_sitter_php, "language_php", getattr(tree_sitter_php, "language", None))
        if lang_fn:
            LANGUAGES[".php"] = Language(lang_fn())
    except Exception:
        pass

    try:
        import tree_sitter_go
        LANGUAGES[".go"] = Language(tree_sitter_go.language())
    except Exception:
        pass

    try:
        import tree_sitter_rust
        LANGUAGES[".rs"] = Language(tree_sitter_rust.language())
    except Exception:
        pass

    try:
        import tree_sitter_dart
        LANGUAGES[".dart"] = Language(tree_sitter_dart.language())
    except Exception:
        pass

except Exception:
    TREE_SITTER_AVAILABLE = False
    LANGUAGES = {}

EXCLUDE_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".agent_index", ".memory", ".sessions"}


def parse_symbols_from_code(code_bytes: bytes, ext: str) -> List[Dict[str, Any]]:
    """Mengekstrak fungsi dan kelas dari kode menggunakan Tree-sitter AST."""
    if not TREE_SITTER_AVAILABLE or ext not in LANGUAGES:
        return []

    lang = LANGUAGES[ext]
    parser = Parser(lang)
    tree = parser.parse(code_bytes)
    symbols = []

    target_node_types = {
        "function_definition", "class_definition", "function_declaration",
        "method_definition", "class_declaration", "method_declaration",
        "type_spec", "function_item", "struct_item", "enum_item", "impl_item",
        "trait_item", "function_signature", "method_signature"
    }

    def traverse(node):
        node_type = node.type
        if node_type in target_node_types:
            name_node = node.child_by_field_name("name")
            name = name_node.text.decode("utf-8") if name_node else "anonymous"
            start_line = node.start_point[0] + 1
            end_line = node.end_point[0] + 1
            kind = "class" if any(k in node_type for k in ("class", "struct", "trait", "enum", "impl", "type")) else "function"
            
            symbols.append({
                "name": name,
                "kind": kind,
                "start_line": start_line,
                "end_line": end_line,
            })

        for child in node.children:
            traverse(child)

    traverse(tree.root_node)
    return symbols


class GetCodebaseOutlineTool(BaseTool):
    """Tool untuk memetakan outline (kelas & fungsi) dari seluruh codebase."""

    @property
    def name(self) -> str:
        return "get_codebase_outline"

    @property
    def description(self) -> str:
        return (
            "Memetakan outline struktur seluruh file proyek (daftar kelas, fungsi, dan method) "
            "menggunakan Tree-sitter AST. Sangat hemat token dan efektif untuk memahami navigasi proyek."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "sub_dir": {
                    "type": "string",
                    "description": "Sub-direktori opsional untuk membatasi ruang lingkup pencarian outline.",
                }
            },
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        if not TREE_SITTER_AVAILABLE:
            return "Error: Pustaka tree-sitter tidak tersedia di lingkungan runtime."

        sub_dir = kwargs.get("sub_dir", "")
        target_path = Path(workspace_path) / sub_dir if sub_dir else Path(workspace_path)

        if not target_path.exists():
            return f"Error: Path '{target_path}' tidak ditemukan."

        outline_result = []

        for root, dirs, files in os.walk(target_path):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for file in files:
                ext = Path(file).suffix.lower()
                if ext in LANGUAGES:
                    full_path = Path(root) / file
                    rel_path = full_path.relative_to(workspace_path)
                    try:
                        with open(full_path, "rb") as f:
                            code_bytes = f.read()
                        symbols = parse_symbols_from_code(code_bytes, ext)
                        if symbols:
                            symbol_str = ", ".join([f"{s['kind']} {s['name']} (L{s['start_line']}-{s['end_line']})" for s in symbols])
                            outline_result.append(f"📄 {rel_path}:\n  └─ {symbol_str}")
                    except Exception as e:
                        continue

        if not outline_result:
            return "Tidak ditemukan definisi simbol (fungsi/kelas) di direktori ini."

        return "=== Outline Codebase (AST Tree-sitter) ===\n" + "\n".join(outline_result)


class FindSymbolsTool(BaseTool):
    """Tool untuk mencari lokasi definisi fungsi/kelas spesifik berdasarkan nama."""

    @property
    def name(self) -> str:
        return "find_symbols"

    @property
    def description(self) -> str:
        return (
            "Cari posisi definisi fungsi atau kelas spesifik di seluruh file proyek "
            "menggunakan Tree-sitter AST berdasarkan nama simbol."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Nama kelas atau fungsi yang ingin dicari lokasinya.",
                }
            },
            "required": ["query"],
        }

    def execute(self, workspace_path: str, **kwargs) -> str:
        query = kwargs.get("query", "").strip().lower()
        if not query:
            return "Error: Parameter 'query' tidak boleh kosong."

        if not TREE_SITTER_AVAILABLE:
            return "Error: Pustaka tree-sitter tidak tersedia."

        matches = []
        target_path = Path(workspace_path)

        for root, dirs, files in os.walk(target_path):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for file in files:
                ext = Path(file).suffix.lower()
                if ext in LANGUAGES:
                    full_path = Path(root) / file
                    rel_path = full_path.relative_to(workspace_path)
                    try:
                        with open(full_path, "rb") as f:
                            code_bytes = f.read()
                        symbols = parse_symbols_from_code(code_bytes, ext)
                        for s in symbols:
                            if query in s["name"].lower():
                                matches.append(
                                    f"🔍 {s['kind'].capitalize()} '{s['name']}' -> {rel_path} (Baris {s['start_line']}-{s['end_line']})"
                                )
                    except Exception:
                        continue

        if not matches:
            return f"Simbol '{query}' tidak ditemukan di codebase."

        return f"=== Hasil Pencarian Simbol '{query}' ===\n" + "\n".join(matches)
