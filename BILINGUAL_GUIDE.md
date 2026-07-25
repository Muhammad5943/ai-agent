# 🌍 Bilingual Support Guide - AJ-Bot AI Agent

AI Agent Anda sekarang **fully bilingual** - support **Bahasa Indonesia** dan **English**! 

## 📋 Fitur Bilingual

### ✨ Automatic Language Detection
Agent otomatis detect bahasa yang Anda gunakan:
- ✅ Indonesian keywords: "yang", "untuk", "dengan", "buat", "buatin", "debug", "analisa", dll
- ✅ English keywords: "the", "that", "with", "create", "debug", "analyze", dll
- ✅ Jika mixed language, akan memilih bahasa yang dominant

### 🎯 Language-Specific System Prompts
Setiap task mode memiliki prompt yang dioptimasi untuk bahasa:

**Indonesian Prompts:**
- Task-aware debugging dalam Bahasa Indonesia
- Code generation dengan contoh & best practices Bahasa Indonesia
- Code analysis dengan terminology Bahasa Indonesia
- Error messages & help text dalam Bahasa Indonesia

**English Prompts:**
- Professional English terminology
- International coding conventions
- English best practices & standards

## 🚀 Cara Pakai

### 1. **Bahasa Indonesia** (Auto-detect)
```bash
# Cukup gunakan Bahasa Indonesia, agent akan auto-detect
./aj-bot "buat folder structure: src/models, src/views, tests"
./aj-bot "buatkan fungsi untuk validasi email"
./aj-bot "debug: ada error ModuleNotFoundError di line 42"
./aj-bot "analisa kode ini untuk potential issues"
```

### 2. **English** (Auto-detect)
```bash
# Cukup gunakan English, agent akan auto-detect
./aj-bot "create folder structure: src, tests, config"
./aj-bot "generate REST API function"
./aj-bot "debug: undefined variable at line 15"
./aj-bot "analyze code for performance issues"
```

### 3. **Manual Language Selection**
```bash
# Force Indonesian
./aj-bot "create folder structure" -l id

# Force English
./aj-bot "membuat folder structure" -l en

# Auto-detect (default)
./aj-bot "your command" -l auto
```

### 4. **Interactive Mode**
```bash
# Start interactive session
./aj-bot

# Kemudian bisa mix Bahasa Indonesia & English
You: buat folder untuk project Django
Agent: [responds in Indonesian]

You: analyze this code for performance
Agent: [responds in English]

You: --help
Agent: [shows help in detected language]
```

## 📚 Contoh Penggunaan

### Scenario 1: Create Project Structure (Bahasa Indonesia)
```bash
./aj-bot "buatkan folder structure untuk Django project:
  - src/apps (untuk Django apps)
  - src/api (untuk API endpoints)
  - src/config (untuk konfigurasi)
  - tests (untuk unit tests)
  - static (untuk files static)
  - media (untuk user uploads)"
```

**Expected Output (in Indonesian):**
```
📁 Membuat folder structure untuk Django project...

✅ Folder dibuat:
- src/apps/
- src/api/
- src/config/
- tests/
- static/
- media/

📝 Langkah berikutnya:
1. Create Django apps di dalam src/apps/
2. Setup Django settings di src/config/
3. Create API endpoints di src/api/
```

### Scenario 2: Generate Code (Mixed Language)
```bash
./aj-bot "generate a function untuk convert JSON to CSV dan simpan ke utils/converter.py"
```

**Expected Output (mixed):**
```
📋 ANALISIS REQUIREMENT:
Membuat function yang convert JSON data ke CSV format

🏗️ ARSITEKTUR:
- Input: JSON file atau data
- Output: CSV file
- Error handling untuk malformed JSON

💻 IMPLEMENTATION:
[code dengan comments dalam Bahasa Indonesia]

🧪 TESTING:
[test examples]
```

### Scenario 3: Debug Error (Bahasa Indonesia)
```bash
./aj-bot "ada error 'list index out of range' di line 23, file process.py
Konteks: code ini untuk process data dari CSV file
Error: data = items[index] → IndexError

Bantuin debug dong, trus kasi solution!"
```

**Expected Output:**
```
🔴 ERROR TERIDENTIFIKASI: IndexError - list index out of range
📍 LOKASI: process.py:23
🔍 AKAR PENYEBAB: Akses list index yang melebihi jumlah elemen

🛠️ ANALISIS:
Kemungkinan data dari CSV tidak sesuai harapan, atau ada loop
yang tidak account untuk edge cases...

✅ SOLUSI:
1. Add validation sebelum akses index
2. Check panjang list dulu
3. Use try-except untuk handling error

🧪 VERIFIKASI:
Test dengan berbagai edge cases...
```

### Scenario 4: Code Analysis (English)
```bash
./aj-bot "review my code for security vulnerabilities and performance issues"
```

**Expected Output:**
```
📊 SUMMARY:
The codebase is well-structured but has 3 security issues and 2 performance concerns.

✅ STRENGTHS:
- Good separation of concerns
- Proper error handling in most places
- Clear function naming

⚠️ ISSUES FOUND:
[HIGH] - SQL Injection vulnerability
Description: Unchecked user input in SQL queries...
```

## 🎯 Language Detection Logic

### Indonesian Detection (Priority Keywords)
```python
indo_keywords = [
    'yang', 'untuk', 'dengan', 'dari', 'tidak', 'ada',
    'adalah', 'akan', 'telah', 'dapat',
    'buat', 'buatkan', 'buatin', 'dong', 'gimana',
    'debug', 'analisa', 'kode', 'file', 'folder'
]
```

### English Detection (Priority Keywords)
```python
en_keywords = [
    'the', 'that', 'this', 'with', 'from', 'have',
    'debug', 'analyze', 'generate', 'create', 'write',
    'would', 'should', 'need', 'help'
]
```

### Detection Rule
- If Indonesian keywords > English keywords × 1.5 → Indonesian
- If English keywords > Indonesian keywords × 1.5 → English
- Otherwise → Mixed (use dominant language)

## 📖 Help Text dalam Berbagai Bahasa

### Get Indonesian Help
```bash
./aj-bot --help
./aj-bot -h
./aj-bot -l id --help
```

### Get English Help
```bash
./aj-bot --help -l en
./aj-bot -h -l en
```

### Interactive Help
```bash
./aj-bot
You: --help
Agent: [shows help in your language]
```

## 🔧 System Prompts by Mode & Language

### Indonesian Debug Mode
```
Anda adalah AI Assistant EXPERT dalam debugging...
- Identifikasi error dengan methodology yang sistematis
- Jelaskan akar penyebab dalam Bahasa Indonesia
- Provide solusi dengan langkah-langkah jelas
```

### English Debug Mode
```
You are an AI Assistant EXPERT in debugging...
- Identify errors using systematic methodology
- Explain root cause clearly
- Provide solutions with clear steps
```

### Indonesian Generate Mode
```
Anda adalah AI Assistant EXPERT dalam code generation...
- Generate clean, tested, production-ready code
- Provide Indonesian explanations & documentation
- Include unit tests & usage examples
```

### English Generate Mode
```
You are an AI Assistant EXPERT in code generation...
- Generate clean, tested, production-ready code
- Provide professional explanations
- Include comprehensive tests & examples
```

## ⚙️ CLI Options

```bash
-l, --lang {id|en|auto}    Language selection:
                           - id: Force Indonesian
                           - en: Force English
                           - auto: Auto-detect (default)
```

## 💡 Tips & Best Practices

1. **Be Specific** - Lebih detail = hasil lebih baik
   ```bash
   # Good
   ./aj-bot "buat folder structure untuk Flask web app dengan MVC pattern: src/models, src/views, src/controllers"
   
   # Not specific enough
   ./aj-bot "buat folder"
   ```

2. **Mix Languages When Needed** - Cukup jangan force satu bahasa
   ```bash
   # OK - agent akan handle
   ./aj-bot "generate API endpoint untuk REST using FastAPI dan return JSON response"
   ```

3. **Use Interactive Mode for Complex Tasks**
   ```bash
   ./aj-bot
   You: buat project structure untuk Django
   Agent: [creates structure]
   You: now generate models.py untuk users, posts, comments
   Agent: [generates with context dari previous conversation]
   ```

4. **Leverage Language-Specific Prompts** - Use bahasa yang paling describe task
   ```bash
   # Untuk debugging Indonesian codebase
   ./aj-bot "debug error di app.py yang dibulis team lokal"
   
   # Untuk generate code dengan international standards
   ./aj-bot "generate REST API following OpenAPI specification"
   ```

## 🔄 Auto-Detection Examples

```bash
# → Detected as Indonesian
./aj-bot "buat folder"
./aj-bot "buatkan fungsi"
./aj-bot "debug: ada error"
./aj-bot "analisa kode ini"
./aj-bot "gimana cara membuat..."

# → Detected as English
./aj-bot "create folder"
./aj-bot "generate function"
./aj-bot "debug this code"
./aj-bot "analyze for performance"
./aj-bot "how to create..."

# → Detected as Mixed (using dominant)
./aj-bot "create folder structure: src/models, src/views (untuk MVC pattern)"
./aj-bot "generate API function yang bisa handle large datasets efficiently"
```

## 📝 Message Responses

Agent akan respond dalam:
1. **Language yang Anda gunakan** (if auto-detect works)
2. **Language yang Anda force** (if `-l` option digunakan)
3. **Indonesian as default** (if language tidak bisa didetect)

## 🚀 Getting Started

```bash
# 1. Check help dalam Bahasa Indonesia (default)
./aj-bot --help

# 2. Coba command pertama dalam Bahasa Indonesia
./aj-bot "buat folder: src, tests, config"

# 3. Start interactive session
./aj-bot

# 4. Try mix language & see auto-detection
You: buat folder untuk API project
Agent: [Indonesian response]

You: now generate a REST endpoint
Agent: [English response]
```

## ✨ Fitur Unggulan Bilingual

✅ **Auto Language Detection** - No manual switching needed
✅ **Language-Specific Prompts** - Optimized untuk setiap bahasa
✅ **Bilingual Help** - Help text dalam dua bahasa
✅ **Mixed Language Support** - Combine Indonesian & English
✅ **Context Aware** - Maintain language context dalam conversation
✅ **Production Ready** - All UI messages terlocalize

---

**Happy coding dalam Bahasa Indonesia atau English!** 🎉

Dengan bilingual support ini, AI Agent Anda sekarang bisa membantu developer:
- 🇮🇩 Indonesia dengan prompts & explanations dalam Bahasa Indonesia
- 🇬🇧 International teams dengan English prompts & documentation
- 🌍 Mixed teams yang pakai both languages

Enjoy! 🚀
