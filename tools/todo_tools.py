"""
Task tracking sederhana ala Claude Code.

Memaksa agent memecah pekerjaan multi-langkah jadi daftar tugas eksplisit,
sehingga ia tidak "lupa" langkah di tengah jalan dan user bisa melihat progres.
"""

from tools.base import BaseTool

VALID_STATUS = ("pending", "in_progress", "completed")


# Fakta yang lebih tua dari ini dibuang saat daftar penuh. Angkanya kecil karena
# blok status ikut dikirim ke model — nilainya justru dari kepadatannya.
MAX_FACTS = 12


class TodoState:
    def __init__(self):
        self.items: list[dict] = []
        # Fakta terkunci: hal yang sudah DIBUKTIKAN lewat hasil tool dan tidak boleh
        # ikut hilang saat hasil tool-nya diringkas atau dibuang dari context.
        self.facts: list[dict] = []

    def render(self) -> str:
        if not self.items:
            return "(belum ada task)"
        icons = {"pending": "[ ]", "in_progress": "[~]", "completed": "[x]"}
        return "\n".join(
            f"{icons.get(item.get('status'), '[ ]')} {item.get('content', '')}"
            for item in self.items
        )

    def add_fact(self, fact: str, source: str = "") -> bool:
        """Menyimpan satu fakta. False bila sudah ada yang sama persis."""
        fact = " ".join(str(fact).split())
        source = " ".join(str(source).split())
        if not fact:
            return False
        if any(f["fact"] == fact for f in self.facts):
            return False
        self.facts.append({"fact": fact, "source": source})
        if len(self.facts) > MAX_FACTS:
            del self.facts[0]
        return True

    def render_facts(self) -> str:
        return "\n".join(
            f"  - {f['fact']}" + (f"  ({f['source']})" if f["source"] else "")
            for f in self.facts
        )

    def reset(self) -> None:
        self.items.clear()
        self.facts.clear()


# State bersama agar CLI bisa merender daftar task terbaru.
state = TodoState()


class TodoWriteTool(BaseTool):
    @property
    def name(self) -> str:
        return "todo_write"

    @property
    def description(self) -> str:
        return (
            "Membuat dan memperbarui daftar tugas untuk pekerjaan multi-langkah. "
            "WAJIB dipakai bila tugas butuh 3 langkah atau lebih (mis. refactor lintas file, "
            "implementasi fitur, investigasi bug bertahap). "
            "Kirim SELURUH daftar tugas setiap kali memanggil (bukan hanya yang berubah). "
            "Tandai tepat satu tugas sebagai 'in_progress' saat mengerjakannya, dan segera ubah "
            "jadi 'completed' setelah benar-benar selesai dan terverifikasi."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "todos": {
                    "type": "array",
                    "description": "Daftar lengkap tugas beserta statusnya.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "content": {
                                "type": "string",
                                "description": "Deskripsi tugas dalam bentuk imperatif, mis. 'Perbaiki import di tools/__init__.py'.",
                            },
                            "status": {
                                "type": "string",
                                "enum": list(VALID_STATUS),
                                "description": "pending | in_progress | completed",
                            },
                        },
                        "required": ["content", "status"],
                    },
                }
            },
            "required": ["todos"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        todos = kwargs.get("todos") or []
        return f"{len(todos)} task"

    def execute(self, workspace_path: str, **kwargs) -> str:
        todos = kwargs.get("todos")
        if todos is None:
            todos = kwargs.get("items") or kwargs.get("tasks")
        if not isinstance(todos, list):
            return "Error: parameter 'todos' harus berupa array of {content, status}."

        cleaned: list[dict] = []
        for raw in todos:
            if not isinstance(raw, dict):
                continue
            content = str(raw.get("content") or raw.get("task") or raw.get("title") or "").strip()
            if not content:
                continue
            status = str(raw.get("status") or "pending").strip().lower()
            if status not in VALID_STATUS:
                status = "pending"
            cleaned.append({"content": content, "status": status})

        if not cleaned:
            return "Error: daftar tugas kosong atau formatnya tidak valid."

        in_progress = [t for t in cleaned if t["status"] == "in_progress"]
        state.items = cleaned

        warning = ""
        if len(in_progress) > 1:
            warning = "\n\nPeringatan: lebih dari satu task berstatus 'in_progress'. Kerjakan satu per satu."

        done = sum(1 for t in cleaned if t["status"] == "completed")
        return f"Daftar tugas diperbarui ({done}/{len(cleaned)} selesai):\n{state.render()}{warning}"


class RememberFactTool(BaseTool):
    """
    Mengunci satu temuan agar tidak hilang saat context dipangkas.

    Ini penangkal halusinasi yang paling murah di seluruh agent: hasil tool yang
    panjang PASTI diringkas atau dibuang saat percakapan memanjang, dan begitu itu
    terjadi model kehilangan dasar faktanya lalu mulai menebak. Fakta yang dikunci di
    sini ikut disisipkan ulang ke context, dan karena setiap fakta wajib membawa
    `source` berupa `file:baris`, klaim tanpa bukti tidak punya tempat untuk lewat.
    """

    @property
    def name(self) -> str:
        return "remember_fact"

    @property
    def description(self) -> str:
        return (
            "Mengunci satu fakta penting yang Anda temukan dari hasil tool, agar tidak hilang "
            "saat percakapan memanjang dan context dipangkas. Pakai untuk: lokasi fungsi/kelas, "
            "akar masalah sebuah bug, nilai konfigurasi, keputusan desain yang sudah disepakati. "
            "Satu pemanggilan = satu fakta, dan WAJIB menyertakan sumbernya (mis. 'core/agent.py:266'). "
            "Jangan dipakai untuk dugaan — hanya untuk yang sudah Anda lihat sendiri di output tool."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "fact": {
                    "type": "string",
                    "description": "Fakta dalam satu kalimat pendek, mis. 'budget context dihitung di history_budget()'.",
                },
                "source": {
                    "type": "string",
                    "description": "Bukti asalnya: 'file.py:123', nama tool, atau perintah yang dijalankan.",
                },
            },
            "required": ["fact", "source"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return str(kwargs.get("fact", ""))[:80]

    def execute(self, workspace_path: str, **kwargs) -> str:
        fact = str(kwargs.get("fact") or "").strip()
        source = str(kwargs.get("source") or "").strip()
        if not fact:
            return "Error: parameter 'fact' wajib diisi."
        if not source:
            return (
                "Error: parameter 'source' wajib diisi. Fakta tanpa sumber tidak bisa dibedakan "
                "dari tebakan — sebutkan file:baris, nama tool, atau perintah yang membuktikannya."
            )
        if not state.add_fact(fact, source):
            return f"Fakta itu sudah tercatat sebelumnya. Total {len(state.facts)} fakta terkunci."
        return (
            f"Fakta dikunci ({len(state.facts)} total). Fakta ini akan tetap ada di context "
            f"meski hasil tool aslinya nanti dipangkas."
        )
