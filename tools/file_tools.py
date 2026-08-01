import os
import difflib

from tools.base import BaseTool, truncate_output
from tools.file_state import tracker

# Ekstensi yang jelas-jelas biner: tolak baca sebagai teks.
BINARY_EXT = {
    '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.ico', '.pdf',
    '.zip', '.tar', '.gz', '.bz2', '.xz', '.7z', '.rar',
    '.exe', '.dll', '.so', '.dylib', '.bin', '.o', '.a', '.class',
    '.pyc', '.pyo', '.woff', '.woff2', '.ttf', '.eot',
    '.mp3', '.mp4', '.avi', '.mov', '.mkv', '.wav', '.flac',
}

IGNORED_DIRS = {
    '.git', 'node_modules', '__pycache__', 'venv', '.venv', 'env',
    '.mypy_cache', '.pytest_cache', '.ruff_cache', 'dist', 'build',
    '.next', '.nuxt', 'target', 'vendor', '.agent_index', '.tox',
}

DEFAULT_READ_LIMIT = 2000
MAX_LINE_CHARS = 2000


def resolve_path(workspace_path: str, relative_path: str) -> str:
    """
    Mengubah path (relatif maupun absolut) menjadi absolut, sambil mencegah
    directory traversal keluar dari workspace.
    """
    workspace_abs = os.path.abspath(os.path.expanduser(workspace_path))
    raw = os.path.expanduser(relative_path or ".")
    if os.path.isabs(raw):
        target_abs = os.path.abspath(raw)
    else:
        target_abs = os.path.abspath(os.path.join(workspace_abs, raw))

    if target_abs != workspace_abs and not target_abs.startswith(workspace_abs + os.sep):
        raise ValueError(
            f"Akses di luar workspace tidak diperbolehkan. "
            f"Workspace: {workspace_abs}, diminta: {target_abs}"
        )
    return target_abs


# Nama lama dipertahankan agar modul lain yang mengimpornya tidak rusak.
validate_path = resolve_path


def _rel(workspace_path: str, abs_path: str) -> str:
    try:
        return os.path.relpath(abs_path, os.path.abspath(os.path.expanduser(workspace_path)))
    except ValueError:
        return abs_path


def make_diff(old: str, new: str, path: str) -> str:
    """Unified diff ringkas untuk ditampilkan ke user dan ke model."""
    diff = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        n=3,
    )
    return "".join(diff)


class ListDirectoryTool(BaseTool):
    @property
    def name(self) -> str:
        return "list_directory"

    @property
    def description(self) -> str:
        return (
            "Mendaftar isi sebuah direktori (file dan folder). Gunakan untuk orientasi awal "
            "struktur proyek. Untuk mencari file berdasarkan pola nama, pakai 'glob'. "
            "Untuk mencari isi file, pakai 'grep'."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string",
                    "description": "Path direktori relatif terhadap workspace. Gunakan '.' untuk root.",
                },
                "recursive": {
                    "type": "boolean",
                    "description": "Jika true, tampilkan struktur pohon sampai 3 level. Default false.",
                },
            },
            "required": ["relative_path"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"list {kwargs.get('relative_path', '.')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("dir_path") or kwargs.get("directory") or "."
        )
        recursive = bool(kwargs.get("recursive", False))
        try:
            target_dir = resolve_path(workspace_path, relative_path)
            if not os.path.exists(target_dir):
                return f"Error: Direktori '{relative_path}' tidak ditemukan."
            if not os.path.isdir(target_dir):
                return f"Error: '{relative_path}' adalah file, bukan direktori. Gunakan read_file."

            lines: list[str] = []

            if recursive:
                base_depth = target_dir.rstrip(os.sep).count(os.sep)
                for root, dirs, files in os.walk(target_dir):
                    dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith('.'))
                    depth = root.rstrip(os.sep).count(os.sep) - base_depth
                    if depth >= 3:
                        dirs[:] = []
                        continue
                    indent = "  " * depth
                    label = os.path.basename(root) or root
                    lines.append(f"{indent}{label}/")
                    for f in sorted(files)[:50]:
                        lines.append(f"{indent}  {f}")
                    if len(files) > 50:
                        lines.append(f"{indent}  ... (+{len(files) - 50} file lain)")
            else:
                entries = sorted(os.listdir(target_dir))
                for item in entries:
                    item_path = os.path.join(target_dir, item)
                    if os.path.isdir(item_path):
                        lines.append(f"[DIR]  {item}/")
                    else:
                        try:
                            size = os.path.getsize(item_path)
                            lines.append(f"[FILE] {item} ({size:,} B)")
                        except OSError:
                            lines.append(f"[FILE] {item}")

            return truncate_output("\n".join(lines)) if lines else "(Direktori kosong)"
        except ValueError as ve:
            return f"Error: {ve}"
        except Exception as e:
            return f"Error: Gagal mendaftar direktori: {e}"


class ReadFileTool(BaseTool):
    @property
    def name(self) -> str:
        return "read_file"

    @property
    def description(self) -> str:
        return (
            "Membaca isi file teks. Output diberi nomor baris (format 'nomor→isi') agar mudah dirujuk. "
            "File besar dipotong otomatis: gunakan 'offset' dan 'limit' untuk membaca bagian tertentu. "
            "WAJIB memanggil tool ini sebelum edit_file pada file yang sama."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {
                    "type": "string",
                    "description": "Path file relatif terhadap workspace.",
                },
                "offset": {
                    "type": "integer",
                    "description": "Baris awal (1-indexed) untuk mulai membaca. Opsional.",
                },
                "limit": {
                    "type": "integer",
                    "description": f"Jumlah baris yang dibaca. Default {DEFAULT_READ_LIMIT}.",
                },
            },
            "required": ["relative_path"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"read {kwargs.get('relative_path', '?')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("file_path") or kwargs.get("file")
        )
        if not relative_path:
            return "Error: parameter 'relative_path' wajib diisi."

        try:
            offset = int(kwargs.get("offset") or 1)
        except (TypeError, ValueError):
            offset = 1
        try:
            limit = int(kwargs.get("limit") or DEFAULT_READ_LIMIT)
        except (TypeError, ValueError):
            limit = DEFAULT_READ_LIMIT
        offset = max(1, offset)
        limit = max(1, limit)

        try:
            target_file = resolve_path(workspace_path, relative_path)

            if not os.path.exists(target_file):
                parent = os.path.dirname(target_file)
                hint = ""
                if os.path.isdir(parent):
                    try:
                        siblings = [f for f in sorted(os.listdir(parent))][:15]
                        if siblings:
                            hint = f" Isi direktori '{_rel(workspace_path, parent)}': {', '.join(siblings)}"
                    except OSError:
                        pass
                return f"Error: File '{relative_path}' tidak ditemukan.{hint}"

            if os.path.isdir(target_file):
                return f"Error: '{relative_path}' adalah direktori. Gunakan list_directory."

            ext = os.path.splitext(target_file)[1].lower()
            if ext in BINARY_EXT:
                size = os.path.getsize(target_file)
                return f"Error: '{relative_path}' adalah file biner ({ext}, {size:,} B) dan tidak bisa dibaca sebagai teks."

            file_size = os.path.getsize(target_file)
            if file_size > 20 * 1024 * 1024:
                return f"Error: File terlalu besar ({file_size / 1024 / 1024:.1f} MB). Maksimal 20 MB."

            with open(target_file, "r", encoding="utf-8", errors="replace") as f:
                all_lines = f.read().splitlines()

            tracker.mark_read(target_file)

            total = len(all_lines)
            if total == 0:
                return "(File kosong)"
            if offset > total:
                return f"Error: offset {offset} melewati akhir file (total {total} baris)."

            selected = all_lines[offset - 1: offset - 1 + limit]
            rendered = []
            for i, line in enumerate(selected, start=offset):
                if len(line) > MAX_LINE_CHARS:
                    line = line[:MAX_LINE_CHARS] + f"... [baris dipotong, total {len(line)} karakter]"
                rendered.append(f"{i:6d}→{line}")

            body = "\n".join(rendered)
            end_line = offset - 1 + len(selected)
            footer = ""
            if end_line < total:
                footer = (
                    f"\n\n[Menampilkan baris {offset}-{end_line} dari {total} baris. "
                    f"Lanjutkan dengan offset={end_line + 1}.]"
                )
            elif offset > 1:
                footer = f"\n\n[Menampilkan baris {offset}-{end_line} dari {total} baris.]"

            return truncate_output(body) + footer
        except ValueError as ve:
            return f"Error: {ve}"
        except Exception as e:
            return f"Error: Gagal membaca file: {e}"


class WriteFileTool(BaseTool):
    @property
    def name(self) -> str:
        return "write_file"

    @property
    def description(self) -> str:
        return (
            "Membuat file BARU atau menimpa file secara utuh. "
            "Untuk mengubah sebagian isi file yang sudah ada, WAJIB pakai 'edit_file' — jangan tulis ulang seluruh file. "
            "Jika menimpa file yang sudah ada, file itu harus dibaca lebih dulu dengan read_file."
        )

    @property
    def mutates(self) -> bool:
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {"type": "string", "description": "Path file relatif terhadap workspace."},
                "content": {"type": "string", "description": "Konten lengkap file."},
            },
            "required": ["relative_path", "content"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"write {kwargs.get('relative_path', '?')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("file_path") or kwargs.get("file")
        )
        content = kwargs.get("content")
        if content is None:
            content = kwargs.get("code")
        if content is None:
            content = kwargs.get("text")
        if not relative_path or content is None:
            return "Error: parameter 'relative_path' dan 'content' wajib diisi."

        content = str(content)
        try:
            target_file = resolve_path(workspace_path, relative_path)
            exists = os.path.exists(target_file)

            if exists and os.path.isdir(target_file):
                return f"Error: '{relative_path}' adalah direktori."

            old = ""
            if exists:
                if not tracker.has_read(target_file):
                    return (
                        f"Error: File '{relative_path}' sudah ada tetapi belum pernah dibaca. "
                        f"Panggil read_file dulu agar isinya tidak tertimpa tanpa sengaja, "
                        f"lalu gunakan edit_file untuk perubahan parsial."
                    )
                with open(target_file, "r", encoding="utf-8", errors="replace") as f:
                    old = f.read()
                if old == content:
                    return f"Tidak ada perubahan: isi '{relative_path}' sudah sama persis."

            parent = os.path.dirname(target_file)
            if parent:
                os.makedirs(parent, exist_ok=True)

            with open(target_file, "w", encoding="utf-8") as f:
                f.write(content)
            tracker.mark_read(target_file)

            n_lines = content.count("\n") + 1
            if not exists:
                return f"Sukses: file baru '{relative_path}' dibuat ({n_lines} baris)."

            diff = make_diff(old, content, _rel(workspace_path, target_file))
            return truncate_output(
                f"Sukses: '{relative_path}' ditimpa ({n_lines} baris).\n\nDiff:\n{diff}",
                limit=8000,
            )
        except ValueError as ve:
            return f"Error: {ve}"
        except Exception as e:
            return f"Error: Gagal menulis file: {e}"


class EditFileTool(BaseTool):
    @property
    def name(self) -> str:
        return "edit_file"

    @property
    def description(self) -> str:
        return (
            "Mengedit file dengan penggantian string PERSIS (exact string replacement). "
            "Ini adalah cara UTAMA untuk mengubah kode yang sudah ada — jauh lebih aman daripada write_file. "
            "Aturan: (1) file harus dibaca dulu dengan read_file; "
            "(2) 'old_string' harus cocok persis termasuk indentasi dan spasi, dan HARUS unik di file "
            "(sertakan beberapa baris konteks di sekitarnya bila perlu) kecuali replace_all=true; "
            "(3) jangan sertakan nomor baris dari output read_file. "
            "Tool mengembalikan diff dari perubahan yang dilakukan."
        )

    @property
    def mutates(self) -> bool:
        return True

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "relative_path": {"type": "string", "description": "Path file relatif terhadap workspace."},
                "old_string": {"type": "string", "description": "Teks persis yang akan diganti (harus unik di file)."},
                "new_string": {"type": "string", "description": "Teks pengganti. Kosongkan untuk menghapus."},
                "replace_all": {
                    "type": "boolean",
                    "description": "Ganti SEMUA kemunculan old_string. Default false. Berguna untuk rename variabel.",
                },
            },
            "required": ["relative_path", "old_string", "new_string"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"edit {kwargs.get('relative_path', '?')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        relative_path = (
            kwargs.get("relative_path") or kwargs.get("path")
            or kwargs.get("file_path") or kwargs.get("file")
        )
        old_string = kwargs.get("old_string")
        if old_string is None:
            old_string = kwargs.get("old_str") or kwargs.get("search")
        new_string = kwargs.get("new_string")
        if new_string is None:
            new_string = kwargs.get("new_str")
        if new_string is None:
            new_string = kwargs.get("replace")
        if new_string is None:
            new_string = ""
        replace_all = bool(kwargs.get("replace_all", False))

        if not relative_path:
            return "Error: parameter 'relative_path' wajib diisi."
        if old_string is None:
            return "Error: parameter 'old_string' wajib diisi."

        old_string = str(old_string)
        new_string = str(new_string)

        if old_string == new_string:
            return "Error: 'old_string' dan 'new_string' identik — tidak ada yang diubah."

        try:
            target_file = resolve_path(workspace_path, relative_path)

            if not os.path.exists(target_file):
                return f"Error: File '{relative_path}' tidak ditemukan. Gunakan write_file untuk membuat file baru."
            if os.path.isdir(target_file):
                return f"Error: '{relative_path}' adalah direktori."

            if not tracker.has_read(target_file):
                return (
                    f"Error: File '{relative_path}' belum dibaca. "
                    f"Panggil read_file terlebih dahulu sebelum mengedit."
                )
            if tracker.is_stale(target_file):
                tracker.forget(target_file)
                return (
                    f"Error: File '{relative_path}' berubah di disk sejak terakhir dibaca. "
                    f"Baca ulang dengan read_file sebelum mengedit agar perubahan orang lain tidak tertimpa."
                )

            with open(target_file, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()

            count = content.count(old_string)
            if count == 0:
                hint = self._near_miss_hint(content, old_string)
                return (
                    f"Error: 'old_string' tidak ditemukan di '{relative_path}'. "
                    f"Teks harus cocok PERSIS termasuk indentasi dan whitespace, dan tanpa nomor baris.{hint}"
                )
            if count > 1 and not replace_all:
                return (
                    f"Error: 'old_string' ditemukan {count} kali di '{relative_path}'. "
                    f"Tambahkan baris konteks di sekitarnya agar unik, atau set replace_all=true "
                    f"jika memang ingin mengganti semuanya."
                )

            new_content = (
                content.replace(old_string, new_string)
                if replace_all
                else content.replace(old_string, new_string, 1)
            )

            with open(target_file, "w", encoding="utf-8") as f:
                f.write(new_content)
            tracker.mark_read(target_file)

            diff = make_diff(content, new_content, _rel(workspace_path, target_file))
            header = f"Sukses: '{relative_path}' diedit ({count} penggantian)." if replace_all \
                else f"Sukses: '{relative_path}' diedit (1 penggantian)."
            return truncate_output(f"{header}\n\nDiff:\n{diff}", limit=8000)
        except ValueError as ve:
            return f"Error: {ve}"
        except Exception as e:
            return f"Error: Gagal mengedit file: {e}"

    @staticmethod
    def _near_miss_hint(content: str, old_string: str) -> str:
        """Bantu model menemukan penyebab mismatch yang paling umum (whitespace/indentasi)."""
        stripped = old_string.strip()
        if not stripped:
            return ""
        first_line = stripped.splitlines()[0]
        if len(first_line) < 4:
            return ""
        matches = [
            i for i, line in enumerate(content.splitlines(), 1)
            if first_line in line
        ]
        if matches:
            preview = matches[:5]
            return (
                f" Petunjuk: baris pertama old_string ditemukan di baris {preview} — "
                f"kemungkinan besar bedanya di indentasi atau trailing whitespace. "
                f"Baca ulang bagian itu dengan read_file(offset=...) dan salin persis."
            )
        return " Petunjuk: baca ulang file dengan read_file untuk melihat isi terkini."
