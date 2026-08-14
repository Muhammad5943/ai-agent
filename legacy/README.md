# legacy/

Modul yang **tidak lagi dipakai jalur mana pun** (CLI `cli.py` maupun Streamlit `app.py`),
dipindahkan ke sini pada 8 Agustus 2026 sebagai bagian dari `xplan/revision-aj-bot-1.md` §6.3.

Alasannya bukan kerapian: setiap analisa struktur — oleh Anda, oleh AJ-Bot sendiri lewat
`repo_map`, atau oleh siapa pun yang membaca repo ini — melambat dan menjadi salah karena
harus memilah mana kode yang hidup. `skills/file_operations.py` bahkan sempat muncul di
peringkat teratas peta repositori padahal tidak pernah dieksekusi.

| Berkas | Kenapa mati |
|---|---|
| `agent_core.py`, `agentic_tools.py` | Generasi pertama agent, digantikan `core/agent.py` + `tools/` |
| `ai_agent.py`, `ai_agent.py2` | Prototipe entry point, digantikan `cli.py` |
| `ollama_tools.py` | Digantikan `core/ollama_provider.py` |
| `test_ollama.py` | Menguji modul yang sudah tidak ada |
| `install_fixed.py` | Skrip generator sekali pakai yang MENIMPA berkas di root |
| `integrate_enhancements.py`, `integrate_skills.py` | Skrip migrasi sekali pakai |
| `app.py.backup` | Cadangan manual |

## Yang SENGAJA tidak dipindahkan

`core/enhanced_agent.py` beserta rantainya (`core/advanced_tools.py`,
`core/advanced_prompts.py`, `core/learning_engine.py`, `core/bilingual_support.py`,
`skills/*.py`) **masih diimpor `app.py`**, antarmuka Streamlit. Memindahkannya akan
mematikan antarmuka itu. Semuanya mati bagi jalur CLI, tetapi mematikan fitur yang masih
berjalan bukan keputusan yang boleh diambil diam-diam — putuskan dulu apakah `app.py`
masih dipakai.

Isi direktori ini aman dihapus seluruhnya kapan saja.
