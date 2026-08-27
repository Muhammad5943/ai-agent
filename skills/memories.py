# memories.py - Skill untuk mencatat dan mereferensi tindakan yang sudah dilakukan

import json
from pathlib import Path
from typing import Dict, List, Any, Optional
from datetime import datetime
from dataclasses import dataclass, asdict
from enum import Enum


class ActionType(Enum):
    """Tipe tindakan yang bisa dicatat"""
    CODE_GENERATION = "code_generation"
    CODE_MODIFICATION = "code_modification"
    FILE_READ = "file_read"
    FILE_WRITE = "file_write"
    COMMAND_EXECUTION = "command_execution"
    ANALYSIS = "analysis"
    TEST_RUN = "test_run"
    OTHER = "other"


@dataclass
class MemoryEntry:
    """Entri catatan tindakan"""
    timestamp: str
    action_type: str
    description: str
    files_involved: List[str]
    result: Dict[str, Any]
    success: bool
    metadata: Dict[str, Any] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data['action_type'] = self.action_type.value
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'MemoryEntry':
        data = data.copy()
        data['action_type'] = ActionType(data['action_type'])
        return cls(**data)


class MemoriesSkill:
    """Skill untuk mencatat dan mereferensi tindakan yang sudah dilakukan"""

    def __init__(self, workspace_path: str = ".", memories_file: str = "memories.md"):
        self.workspace = Path(workspace_path).resolve()
        self.memories_file = self.workspace / memories_file
        self.max_entries = 1000  # Batasi jumlah entri yang disimpan

    def _ensure_memories_file(self):
        """Memastikan file memories ada"""
        self.memories_file.parent.mkdir(parents=True, exist_ok=True)
        if not self.memories_file.exists():
            # Buat header markdown
            with open(self.memories_file, 'w', encoding='utf-8') as f:
                f.write("# Memori Tindakan Agent\n\n")
                f.write("Catatan ini melacak semua tindakan yang telah dilakukan oleh agent.\n\n")

    def record_action(self,
                     action_type: ActionType,
                     description: str,
                     files_involved: List[str],
                     result: Dict[str, Any],
                     success: bool,
                     metadata: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Mencatat tindakan yang sudah dilakukan

        Args:
            action_type: Tipe tindakan
            description: Deskripsi tindakan
            files_involved: Daftar file yang terlibat
            result: Hasil tindakan
            success: Apakah tindakan berhasil
            metadata: Metadata tambahan

        Returns:
            Dict dengan status dan info entri
        """
        try:
            self._ensure_memories_file()

            # Buat entri
            entry = MemoryEntry(
                timestamp=datetime.now().isoformat(),
                action_type=action_type,
                description=description,
                files_involved=files_involved,
                result=result,
                success=success,
                metadata=metadata or {}
            )

            # Simpan ke file JSON (untuk kemudahan parsing)
            json_file = self.memories_file.with_suffix('.json')
            entries = []

            # Baca entri yang sudah ada
            if json_file.exists():
                with open(json_file, 'r', encoding='utf-8') as f:
                    entries = json.load(f)

            # Tambahkan entri baru
            entries.append(entry.to_dict())

            # Batasi jumlah entri
            if len(entries) > self.max_entries:
                entries = entries[-self.max_entries:]

            # Simpan kembali
            with open(json_file, 'w', encoding='utf-8') as f:
                json.dump(entries, f, indent=2, ensure_ascii=False)

            # Tambahkan ke file markdown (untuk tampilan)
            self._append_to_markdown(entry)

            return {
                "success": True,
                "entry_id": len(entries) - 1,
                "timestamp": entry.timestamp,
                "message": f"Tindakan '{description}' dicatat"
            }

        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "message": f"Gagal mencatat tindakan: {description}"
            }

    def _append_to_markdown(self, entry: MemoryEntry):
        """Menambahkan entri ke file markdown"""
        # Format timestamp
        dt = datetime.fromisoformat(entry.timestamp)
        formatted_time = dt.strftime("%Y-%m-%d %H:%M:%S")

        # Emoji berdasarkan status
        status_emoji = "✅" if entry.success else "❌"
        action_emoji = self._get_action_emoji(entry.action_type)

        # Format file yang terlibat
        files_str = ", ".join(entry.files_involved) if entry.files_involved else "-"

        # Buat blok markdown
        markdown_block = f"""
### {status_emoji} {action_emoji} {entry.description}

- **Waktu**: {formatted_time}
- **Tipe**: {entry.action_type.value}
- **File**: {files_str}
- **Hasil**: {'Berhasil' if entry.success else 'Gagal'}

```json
{json.dumps(entry.result, indent=2, ensure_ascii=False)}
```

"""

        # Append ke file
        with open(self.memories_file, 'a', encoding='utf-8') as f:
            f.write(markdown_block)

    def _get_action_emoji(self, action_type: ActionType) -> str:
        """Mendapatkan emoji untuk tipe tindakan"""
        emoji_map = {
            ActionType.CODE_GENERATION: "💻",
            ActionType.CODE_MODIFICATION: "📝",
            ActionType.FILE_READ: "📖",
            ActionType.FILE_WRITE: "💾",
            ActionType.COMMAND_EXECUTION: "⚡",
            ActionType.ANALYSIS: "🔍",
            ActionType.TEST_RUN: "🧪",
            ActionType.OTHER: "📌"
        }
        return emoji_map.get(action_type, "📌")

    def read_memories(self,
                      limit: int = 10,
                      action_type: Optional[ActionType] = None,
                      success_only: bool = False) -> Dict[str, Any]:
        """
        Membaca catatan memori

        Args:
            limit: Jumlah entri maksimum yang dikembalikan
            action_type: Filter berdasarkan tipe tindakan
            success_only: Hanya kembalikan entri yang sukses

        Returns:
            Dict dengan daftar entri dan metadata
        """
        try:
            self._ensure_memories_file()

            # Baca dari file JSON
            json_file = self.memories_file.with_suffix('.json')
            if not json_file.exists():
                return {
                    "success": True,
                    "entries": [],
                    "total": 0,
                    "message": "Tidak ada catatan memori"
                }

            with open(json_file, 'r', encoding='utf-8') as f:
                entries = json.load(f)

            # Konversi ke MemoryEntry
            memory_entries = [MemoryEntry.from_dict(entry) for entry in entries]

            # Terapkan filter
            if action_type:
                memory_entries = [e for e in memory_entries if e.action_type == action_type]

            if success_only:
                memory_entries = [e for e in memory_entries if e.success]

            # Urutkan berdasarkan timestamp (terbaru dulu)
            memory_entries.sort(key=lambda x: x.timestamp, reverse=True)

            # Batasi hasil
            memory_entries = memory_entries[:limit]

            return {
                "success": True,
                "entries": [e.to_dict() for e in memory_entries],
                "total": len(entries),
                "filtered_count": len(memory_entries),
                "message": f"Menampilkan {len(memory_entries)} dari {len(entries)} entri"
            }

        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "entries": [],
                "message": f"Gagal membaca memori: {str(e)}"
            }

    def get_recent_actions(self, limit: int = 5) -> Dict[str, Any]:
        """
        Mendapatkan tindakan terbaru (convenience method)

        Args:
            limit: Jumlah tindakan terbaru yang diinginkan

        Returns:
            Dict dengan tindakan terbaru
        """
        return self.read_memories(limit=limit, success_only=True)

    def clear_memories(self, confirm: bool = False) -> Dict[str, Any]:
        """
        Menghapus semua catatan memori

        Args:
            confirm: Harus true untuk mengkonfirmasi penghapusan

        Returns:
            Dict dengan status penghapusan
        """
        if not confirm:
            return {
                "success": False,
                "error": "Konfirmasi diperlukan untuk menghapus memori",
                "message": "Set confirm=true untuk menghapus semua memori"
            }

        try:
            # Hapus file JSON
            json_file = self.memories_file.with_suffix('.json')
            if json_file.exists():
                json_file.unlink()

            # Reset file markdown ke header saja
            with open(self.memories_file, 'w', encoding='utf-8') as f:
                f.write("# Memori Tindakan Agent\n\n")
                f.write("Catatan ini melacak semua tindakan yang telah dilakukan oleh agent.\n\n")

            return {
                "success": True,
                "message": "Semua memori telah dihapus"
            }

        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "message": f"Gagal menghapus memori: {str(e)}"
            }

    def get_memories_summary(self) -> Dict[str, Any]:
        """
        Mendapatkan ringkasan statistik memori

        Returns:
            Dict dengan statistik
        """
        try:
            self._ensure_memories_file()

            # Baca dari file JSON
            json_file = self.memories_file.with_suffix('.json')
            if not json_file.exists():
                return {
                    "success": True,
                    "total_entries": 0,
                    "action_counts": {},
                    "success_rate": 0,
                    "recent_activity": []
                }

            with open(json_file, 'r', encoding='utf-8') as f:
                entries = json.load(f)

            # Konversi ke MemoryEntry
            memory_entries = [MemoryEntry.from_dict(entry) for entry in entries]

            # Hitung statistik
            total = len(memory_entries)
            success_count = sum(1 for e in memory_entries if e.success)
            success_rate = (success_count / total * 100) if total > 0 else 0

            # Hitung berdasarkan tipe tindakan
            action_counts = {}
            for entry in memory_entries:
                action_type = entry.action_type.value
                action_counts[action_type] = action_counts.get(action_type, 0) + 1

            # Aktivitas terbaru (5 terakhir)
            recent = memory_entries[-5:] if len(memory_entries) >= 5 else memory_entries
            recent_activity = []
            for entry in reversed(recent):
                dt = datetime.fromisoformat(entry.timestamp)
                formatted_time = dt.strftime("%Y-%m-%d %H:%M:%S")
                recent_activity.append({
                    "timestamp": formatted_time,
                    "action": entry.description,
                    "success": entry.success,
                    "files": entry.files_involved
                })

            return {
                "success": True,
                "total_entries": total,
                "success_count": success_count,
                "success_rate": success_rate,
                "action_counts": action_counts,
                "recent_activity": recent_activity,
                "memories_file": str(self.memories_file),
                "json_file": str(json_file)
            }

        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "message": f"Gagal mendapatkan ringkasan memori: {str(e)}"
            }


# Register skills with agent
def register_memories_skill(registry) -> MemoriesSkill:
    """Register memories skill with tool registry"""

    skill = MemoriesSkill()

    # Record actions
    registry.register(
        name="record_action",
        func=skill.record_action,
        description="Mencatat tindakan yang sudah dilakukan",
        required=["action_type", "description", "files_involved", "result", "success"],
        optional=["metadata"]
    )

    registry.register(
        name="read_memories",
        func=skill.read_memories,
        description="Membaca catatan memori",
        optional=["limit", "action_type", "success_only"]
    )

    registry.register(
        name="get_recent_actions",
        func=skill.get_recent_actions,
        description="Mendapatkan tindakan terbaru",
        optional=["limit"]
    )

    registry.register(
        name="clear_memories",
        func=skill.clear_memories,
        description="Menghapus semua catatan memori",
        required=["confirm"]
    )

    registry.register(
        name="get_memories_summary",
        func=skill.get_memories_summary,
        description="Mendapatkan ringkasan statistik memori",
        optional=[]
    )

    return skill