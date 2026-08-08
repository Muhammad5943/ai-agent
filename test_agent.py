import os
import shutil
import json
import re

# Import the new refactored tools and configurations
from tools import ListDirectoryTool, ReadFileTool, WriteFileTool
from tools.search_tools import SearchCodeTool
from core.config import parse_text_tool_call

def run_tests():
    print("=== Memulai Pengujian Unit Tools AI Agent (S.O.L.I.D.) ===")
    
    # Instantiate tools
    list_tool = ListDirectoryTool()
    read_tool = ReadFileTool()
    write_tool = WriteFileTool()
    search_tool = SearchCodeTool()
    
    # Define a temporary workspace
    workspace = os.path.expanduser("~/apps/ai-agent/test_workspace")
    if os.path.exists(workspace):
        shutil.rmtree(workspace)
    os.makedirs(workspace, exist_ok=True)
    
    print(f"Menggunakan temporary workspace di: {workspace}")
    
    # Test 1: Write File
    print("\n[Test 1] Menulis file...")
    test_file_path = "subfolder/hello.py"
    test_content = "def hello():\n    print('Hello, Antigravity Agent!')\n"
    write_result = write_tool.execute(workspace, relative_path=test_file_path, content=test_content)
    print(f"Hasil: {write_result}")
    assert "Sukses" in write_result, "Gagal menulis file!"
    
    # Test 2: Membaca file...
    print("\n[Test 2] Membaca file...")
    read_result = read_tool.execute(workspace, relative_path=test_file_path)
    print(f"Konten yang dibaca:\n{read_result}")
    # Extract actual lines from formatted output (strip line numbers and arrows)
    lines = read_result.splitlines()
    content_lines = []
    for line in lines:
        if '→' in line:
            # format: "     1→def hello():"
            content_lines.append(line.split('→', 1)[1])
        else:
            # footer or empty lines; ignore for content comparison
            pass
    extracted = '\n'.join(content_lines) + ('\n' if test_content.endswith('\n') else '')
    assert extracted == test_content, "Konten yang dibaca tidak sesuai!"
    
    # Test 3: List Directory
    print("\n[Test 3] Mendaftar direktori...")
    list_result = list_tool.execute(workspace, relative_path="subfolder")
    print(f"Hasil list:\n{list_result}")
    assert "hello.py" in list_result, "File hello.py tidak ada di daftar!"
    
    # Test 4: Search Code
    print("\n[Test 4] Melakukan pencarian teks (grep)...")
    search_result = search_tool.execute(workspace, query="Antigravity")
    print(f"Hasil pencarian:\n{search_result}")
    assert "hello.py" in search_result and "Antigravity" in search_result, "Pencarian gagal menemukan kata kunci!"
    
    # Test 5: Parse Text Tool Call
    print("\n[Test 5] Menguji parsing text tool call (Cara B)...")
    mock_llm_response = (
        "Tentu, saya akan membaca file tersebut.\n"
        "```json\n"
        "{\n"
        "  \"tool\": \"read_file\",\n"
        "  \"arguments\": {\n"
        "    \"relative_path\": \"subfolder/hello.py\"\n"
        "  }\n"
        "}\n"
        "```\n"
        "Semoga ini membantu."
    )
    tool_name, tool_args = parse_text_tool_call(mock_llm_response)
    print(f"Tool terpilih: {tool_name}")
    print(f"Arguments: {tool_args}")
    assert tool_name == "read_file", "Gagal memparsing nama tool!"
    assert tool_args.get("relative_path") == "subfolder/hello.py", "Gagal memparsing argumen tool!"
    
    # Test 7: Tree-sitter AST & Python Symbol Extraction
    print("\n[Test 7] Menguji Tree-sitter AST Symbol Extraction (Python)...")
    from tools.tree_sitter_tools import GetCodebaseOutlineTool, FindSymbolsTool, parse_symbols_from_code
    py_code = b"class Calculator:\n    def add(self, a, b):\n        return a + b\n\ndef main():\n    pass\n"
    symbols = parse_symbols_from_code(py_code, ".py")
    print(f"Extracted Symbols: {symbols}")
    symbol_names = [s["name"] for s in symbols]
    assert "Calculator" in symbol_names and "add" in symbol_names and "main" in symbol_names, "Gagal mengesktrak simbol Python!"

    with open(os.path.join(workspace, "calc.py"), "wb") as f:
        f.write(py_code)

    outline_tool = GetCodebaseOutlineTool()
    outline = outline_tool.execute(workspace)
    print(f"Outline Result:\n{outline}")
    assert "Calculator" in outline, "Outline gagal memuat kelas Calculator!"

    # Test 8: Code Context & Complexity Metrics
    print("\n[Test 8] Menguji Analisis Kompleksitas & Aliran Data (code_context)...")
    from tools.code_context import CodeContextTool
    complex_file = "subfolder/complex.py"
    full_complex_path = os.path.join(workspace, complex_file)
    with open(full_complex_path, "w") as f:
        f.write(
            "def calculate_total(items, discount=0):\n"
            "    total = 0\n"
            "    for item in items:\n"
            "        if item.get('active'):\n"
            "            if item.get('price') > 100:\n"
            "                total += item['price'] * 0.9\n"
            "            else:\n"
            "                total += item['price']\n"
            "    return total - discount\n"
        )
    ctx_tool = CodeContextTool()
    ctx_result = ctx_tool.execute(workspace, path=complex_file, symbol="calculate_total")
    print(f"Code Context Output:\n{ctx_result}")
    assert "McCabe" in ctx_result and "Aliran Data" in ctx_result, "Metrik kompleksitas atau aliran data gagal ditampilkan!"

    # Test 9: Database Tools (SQLite Local Test)
    print("\n[Test 9] Menguji Database Tools (SQLite)...")
    import sqlite3
    db_path = os.path.join(workspace, "test.db")
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT);")
    cursor.execute("INSERT INTO users (name, email) VALUES ('Budi', 'budi@example.com');")
    conn.commit()
    conn.close()

    from tools.database_tools import GetDatabaseSchemaTool, DatabaseQueryTool
    db_schema_tool = GetDatabaseSchemaTool()
    db_query_tool = DatabaseQueryTool()

    schema_res = db_schema_tool.execute(workspace, db_type="sqlite", db_name=db_path)
    print(f"Hasil Schema SQLite:\n{schema_res}")
    assert "users" in schema_res, "Gagal mendapatkan skema tabel SQLite!"

    query_res = db_query_tool.execute(workspace, db_type="sqlite", db_name=db_path, query="SELECT * FROM users;")
    print(f"Hasil Kueri SQLite:\n{query_res}")
    assert "budi@example.com" in query_res, "Gagal menjalankan kueri SQL SQLite!"

    # Clean up
    shutil.rmtree(workspace)
    print("\n=== SEMUA PENGUJIAN SELESAI & BERHASIL! ===")

if __name__ == "__main__":
    run_tests()
