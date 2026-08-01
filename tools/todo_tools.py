"""
Task tracking sederhana ala Claude Code.

Memaksa agent memecah pekerjaan multi-langkah jadi daftar tugas eksplisit,
sehingga ia tidak "lupa" langkah di tengah jalan dan user bisa melihat progres.
"""

from tools.base import BaseTool

VALID_STATUS = ("pending", "in_progress", "completed")


class TodoState:
    def __init__(self):
        self.items: list[dict] = []

    def render(self) -> str:
        if not self.items:
            return "(belum ada task)"
        icons = {"pending": "[ ]", "in_progress": "[~]", "completed": "[x]"}
        return "\n".join(
            f"{icons.get(item.get('status'), '[ ]')} {item.get('content', '')}"
            for item in self.items
        )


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
