# SKILLS_GUIDE.md - Panduan Menggunakan Skills AI Agent

## 📚 Apa Itu Skills?

Skills adalah extensions / plug-ins untuk AI agent yang memberikan kemampuan spesifik:
- **File Operations** - Membaca, menulis, mengorganisir files & folders
- **Terminal Execution** - Menjalankan commands di terminal/bash
- **Code Analysis** - Membaca & menganalisa structure kode

---

## 🎯 Skill 1: File Operations

### Kemampuan:
✅ Membaca file (dengan truncation support)
✅ Menulis file baru
✅ Edit/replace text dalam file
✅ Membuat folder & subfolder
✅ Hapus file/folder
✅ Cari file dengan pattern
✅ Lihat struktur direktori

### Tool Commands:

#### 1. Baca File
```
Tool: read_file
Parameters:
  - file_path: "path/to/file.txt"  (required)
  - lines: 50                        (optional - read first N lines)

Example Response:
{
  "success": true,
  "path": "src/main.py",
  "type": ".py",
  "size_bytes": 1500,
  "lines": 42,
  "content": "...",
  "truncated": false
}
```

#### 2. Daftar Directory
```
Tool: list_directory
Parameters:
  - dir_path: "src"  (default: ".")

Example Response:
{
  "success": true,
  "path": "src",
  "item_count": 5,
  "contents": [
    {"name": "main.py", "type": "file", "size": 1500},
    {"name": "utils", "type": "directory"}
  ]
}
```

#### 3. Buat File
```
Tool: create_file
Parameters:
  - file_path: "path/to/new_file.py"  (required)
  - content: "print('hello')"         (required)
  - overwrite: false                   (optional)

Example Response:
{
  "success": true,
  "path": "path/to/new_file.py",
  "size": 17,
  "lines": 1
}
```

#### 4. Tulis/Update File
```
Tool: write_file
Parameters:
  - file_path: "path/to/file.txt"   (required)
  - content: "new content"           (required)
  - append: false                     (optional - true to append)

Example Response:
{
  "success": true,
  "path": "path/to/file.txt",
  "operation": "written"
}
```

#### 5. Edit Teks dalam File
```
Tool: edit_file
Parameters:
  - file_path: "src/main.py"              (required)
  - old_text: "print('old')"              (required)
  - new_text: "print('new')"              (required)

Example Response:
{
  "success": true,
  "path": "src/main.py",
  "message": "File edited successfully",
  "changes": 1
}
```

#### 6. Buat Folder
```
Tool: create_folder
Parameters:
  - folder_path: "src/utils/helpers"  (required)

Example Response:
{
  "success": true,
  "path": "src/utils/helpers",
  "created": true
}
```

#### 7. Hapus File
```
Tool: delete_file
Parameters:
  - file_path: "temp_file.txt"  (required)
  - confirm: true               (required - safety check)

Example Response:
{
  "success": true,
  "path": "temp_file.txt",
  "message": "File deleted"
}
```

#### 8. Hapus Folder
```
Tool: delete_folder
Parameters:
  - folder_path: "temp_folder"  (required)
  - confirm: true               (required - safety check)

Example Response:
{
  "success": true,
  "path": "temp_folder",
  "message": "Folder deleted"
}
```

#### 9. Cari File
```
Tool: find_files
Parameters:
  - pattern: "*.py"                    (required - glob pattern)
  - file_type: ".py"                   (optional - filter extension)

Example Response:
{
  "success": true,
  "pattern": "*.py",
  "matches": 15,
  "files": [
    {"path": "src/main.py", "type": "file", "size": 1500},
    {"path": "tests/test_main.py", "type": "file", "size": 2000}
  ]
}
```

#### 10. Lihat Struktur Folder
```
Tool: get_file_structure
Parameters:
  - folder_path: "."          (default: ".")
  - max_depth: 3              (optional - tree depth)

Example Response:
{
  "success": true,
  "path": ".",
  "structure": [
    {
      "name": "src",
      "type": "directory",
      "children": [
        {"name": "main.py", "type": "file", "size": 1500}
      ]
    }
  ]
}
```

---

## 🚀 Skill 2: Terminal Execution

### Kemampuan:
✅ Jalankan bash/shell commands
✅ Jalankan script files
✅ Jalankan commands dengan pipeline
✅ Jalankan conditional execution
✅ Jalankan parallel commands
✅ Cek environment info
✅ Install packages

### Tool Commands:

#### 1. Execute Command
```
Tool: execute_command
Parameters:
  - command: "ls -la"               (required)
  - shell: true                      (optional - use shell)
  - capture_output: true             (optional - capture stdout/stderr)
  - timeout: 30                      (optional - seconds)

Example Response:
{
  "success": true,
  "command": "ls -la",
  "return_code": 0,
  "stdout": "total 24\ndrwxr-xr-x  5 user",
  "stderr": "",
  "duration_seconds": 0.05
}
```

#### 2. Run Script
```
Tool: run_script
Parameters:
  - script_path: "build.py"          (required)
  - language: "python"               (optional - override detection)

Supported Languages: py, js, sh, rb, go, java

Example Response:
{
  "success": true,
  "stdout": "Build completed successfully",
  "return_code": 0,
  "duration_seconds": 2.5
}
```

#### 3. Test Command Safety
```
Tool: test_command
Parameters:
  - command: "rm -rf /"  (required)

Example Response:
{
  "command": "rm -rf /",
  "is_safe": false,
  "reason": "Command blocked for safety: rm",
  "blocked": true
}
```

#### 4. Get Environment Info
```
Tool: get_environment_info
Parameters: (none)

Example Response:
{
  "success": true,
  "workspace": "/home/user/project",
  "python": "Python 3.11.0",
  "node": "v18.12.0",
  "git": "git version 2.38.0",
  "os": "posix",
  "platform": "Linux"
}
```

#### 5. Install Package
```
Tool: install_package
Parameters:
  - package: "requests"              (required)
  - manager: "pip"                   (optional - pip, npm, yarn)

Example Response:
{
  "success": true,
  "package": "requests",
  "manager": "pip",
  "stdout": "Successfully installed requests-2.28.1"
}
```

#### 6. Run Pipeline
```
Tool: run_pipeline
Parameters:
  - commands: ["ls -la", "grep 'py'"]  (required - list of commands to pipe)

Example: ls -la | grep 'py'

Example Response:
{
  "success": true,
  "stdout": "-rw-r--r-- main.py"
}
```

#### 7. Run Conditional
```
Tool: run_conditional
Parameters:
  - if_command: "test -f config.py"        (required)
  - then_command: "python config.py"       (required)
  - else_command: "echo 'No config found'" (optional)

Example: test -f config.py && python config.py || echo 'No config found'

Example Response:
{
  "success": true,
  "return_code": 0,
  "stdout": "Config loaded"
}
```

#### 8. Run Parallel
```
Tool: run_parallel
Parameters:
  - commands: ["task1.py", "task2.py", "task3.py"]  (required)
  - max_workers: 4                                    (optional)

Example Response:
{
  "success": true,
  "total_commands": 3,
  "results": {
    "0": {"success": true, "stdout": "Task 1 done"},
    "1": {"success": true, "stdout": "Task 2 done"},
    "2": {"success": true, "stdout": "Task 3 done"}
  }
}
```

### Safety Features:

**Blocked Commands** (untuk keamanan):
- Destructive: rm, mkfs, fdisk
- Privilege: sudo, su
- System: reboot, shutdown
- Force kill: kill -9, pkill -9

---

## 📖 Skill 3: Code Analysis

### Kemampuan:
✅ Analisa file structure (functions, classes, imports)
✅ Analisa seluruh project
✅ Check code quality issues
✅ Search pattern dalam kode
✅ Support: Python, JavaScript/TypeScript, Java, Go

### Tool Commands:

#### 1. Analyze File
```
Tool: analyze_file
Parameters:
  - file_path: "src/main.py"  (required)

Example Response:
{
  "success": true,
  "file": "src/main.py",
  "type": ".py",
  "language": "Python",
  "lines": 150,
  "functions": [
    {"name": "process_data", "line": 10, "params": 3},
    {"name": "validate", "line": 25, "params": 2}
  ],
  "classes": [
    {"name": "DataProcessor", "line": 50, "methods": ["process", "validate"]}
  ],
  "imports": ["os", "sys", "json"],
  "function_count": 5,
  "class_count": 2
}
```

#### 2. Analyze Project
```
Tool: analyze_project
Parameters:
  - folder_path: "."  (required)

Example Response:
{
  "success": true,
  "project": ".",
  "total_files": 45,
  "total_lines": 12500,
  "total_size": 450000,
  "file_types": {
    ".py": {"count": 20, "total_lines": 5000},
    ".js": {"count": 15, "total_lines": 4500},
    ".md": {"count": 5, "total_lines": 2000}
  }
}
```

#### 3. Check Code Quality
```
Tool: check_code_quality
Parameters:
  - file_path: "src/main.py"  (required)

Example Response:
{
  "success": true,
  "file": "src/main.py",
  "issues_count": 3,
  "issues": [
    {
      "line": 25,
      "type": "long_line",
      "severity": "low",
      "message": "Line too long: 135 chars"
    },
    {
      "line": 50,
      "type": "magic_number",
      "severity": "medium",
      "message": "Magic number without constant"
    },
    {
      "line": 80,
      "type": "commented_code",
      "severity": "low",
      "message": "Commented-out code"
    }
  ]
}
```

#### 4. Search in Code
```
Tool: search_in_code
Parameters:
  - pattern: "def.*test.*:"           (required - regex pattern)
  - folder_path: "."                  (optional)

Example Response:
{
  "success": true,
  "pattern": "def.*test.*:",
  "matches": 12,
  "results": [
    {
      "file": "tests/test_main.py",
      "line": 5,
      "content": "def test_process_data():"
    },
    {
      "file": "tests/test_utils.py",
      "line": 10,
      "content": "def test_validation():"
    }
  ]
}
```

---

## 🔧 Contoh Penggunaan Dalam Prompt

### Contoh 1: Create Project Structure
```
User: "Buatkan folder structure untuk project baru:
- src/
  - main.py
  - utils.py
- tests/
- config.json"

Agent Response:
1. execute_command("mkdir -p src tests")
2. create_file("src/main.py", "# Main file")
3. create_file("src/utils.py", "# Utils")
4. create_file("tests/__init__.py", "")
5. create_file("config.json", "{}")
6. get_file_structure(".")
```

### Contoh 2: Generate & Test Code
```
User: "Generate Python function untuk fibonacci, 
       save ke fib.py, dan test hasilnya"

Agent Response:
1. create_file("fib.py", "def fibonacci(n): ...")
2. create_file("test_fib.py", "def test_fib(): ...")
3. run_script("test_fib.py", "python")
4. analyze_file("fib.py")
```

### Contoh 3: Code Analysis & Quality
```
User: "Analisa folder src/, cek quality issues,
       dan cari semua functions yang > 50 lines"

Agent Response:
1. analyze_project("src")
2. find_files("*.py", "src")
   - loop: check_code_quality(file) untuk setiap file
3. search_in_code("def.*50.*lines")
4. generate quality report
```

### Contoh 4: Build & Deploy
```
User: "Build project dan run tests"

Agent Response:
1. execute_command("python -m pytest")
2. execute_command("python setup.py build")
3. create_file("build_log.txt", output)
4. get_environment_info()
```

---

## 🚀 Integrasi dengan Enhanced Agent

Skills sudah terintegrasi dengan EnhancedCodingAgent:

```python
# Di dalam enhanced_agent.py
from skills import register_all_skills

# Dalam __init__:
register_all_skills(self.tool_registry)

# Skills sekarang tersedia sebagai tools untuk agent!
```

---

## 📊 Skills Statistics

### Available Tools:
- **File Operations**: 10 tools
- **Terminal Execution**: 8 tools  
- **Code Analysis**: 4 tools

**Total**: 22 powerful tools untuk AI agent

---

## ⚙️ Configuration

### File Operations Workspace
Default: Current working directory
```python
skill = FileOperationsSkill(workspace_path="./project")
```

### Terminal Execution Timeout
Default: 30 seconds
```python
skill = TerminalExecutionSkill(timeout=60)
```

### Code Analysis Max Depth
Default: 3 levels
```python
analyze_project(".", max_depth=5)
```

---

## 🔒 Security & Safety

### File Operations
- Paths restricted to workspace (no escape)
- Confirmation required untuk delete operations
- No direct symlink following

### Terminal Execution  
- Command whitelist enforcement
- Destructive commands blocked (rm, fdisk, etc)
- Privilege escalation prevented (sudo, su blocked)
- Timeout protection (default 30s)
- Output size limited (10K chars)

### Code Analysis
- Read-only operations
- Safe parsing dengan error handling
- No code execution

---

## 📝 Troubleshooting

### Issue: "Access denied" pada file operations
**Solution**: Check workspace path & file permissions

### Issue: Command timeout
**Solution**: Increase timeout parameter atau split command

### Issue: Code analysis returns syntax error
**Solution**: File might have syntax issues - fix first atau use generic analysis

### Issue: Terminal command not recognized
**Solution**: Check if it's in whitelist (see BLOCKED_COMMANDS)

---

## 📚 Next Steps

1. **Test Skills** dalam Streamlit app:
   ```bash
   streamlit run app.py
   ```

2. **Try Example Prompts** dari Skill-specific sections

3. **Monitor Execution** via execution logs:
   ```python
   terminal_skill.get_execution_log()
   file_skill.get_operations_log()
   ```

4. **Customize** untuk kebutuhan Anda:
   - Adjust timeouts
   - Modify whitelist
   - Add new tools

---

Happy coding dengan AI agent yang powerful! 🎉
