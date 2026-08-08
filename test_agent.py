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
    
    # Test 6: Safety Check (Path Traversal)
    print("\n[Test 6] Menguji pembatasan keamanan workspace...")
    traversal_result = read_tool.execute(workspace, relative_path="../../some_secret_file.txt")
    print(f"Hasil traversal read: {traversal_result}")
    assert "tidak diperbolehkan" in traversal_result or "Error" in traversal_result, "Gagal mencegah path traversal!"
    
    # Clean up
    shutil.rmtree(workspace)
    print("\n=== SEMUA PENGUJIAN SELESAI & BERHASIL! ===")

if __name__ == "__main__":
    run_tests()
