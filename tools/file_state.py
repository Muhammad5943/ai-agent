"""
Pelacak state file yang sudah dibaca agent.

Tujuannya meniru disiplin Claude Code: agent WAJIB membaca file sebelum
mengeditnya, dan edit ditolak jika file berubah di disk setelah dibaca
(mencegah agent menimpa perubahan yang tidak dia ketahui).
"""

import os


class FileTracker:
    def __init__(self):
        # abs_path -> mtime_ns saat terakhir dibaca agent
        self._read: dict[str, int] = {}

    def mark_read(self, abs_path: str) -> None:
        try:
            self._read[abs_path] = os.stat(abs_path).st_mtime_ns
        except OSError:
            self._read[abs_path] = 0

    def has_read(self, abs_path: str) -> bool:
        return abs_path in self._read

    def is_stale(self, abs_path: str) -> bool:
        """True jika file berubah di disk sejak terakhir dibaca agent."""
        if abs_path not in self._read:
            return False
        try:
            return os.stat(abs_path).st_mtime_ns != self._read[abs_path]
        except OSError:
            return False

    def stale_paths(self) -> list[str]:
        """
        Semua file yang sudah dibaca agent tetapi berubah di disk sesudahnya.

        Dipakai papan status agent: isi file yang ada di context sudah tidak
        menggambarkan keadaan sebenarnya, dan mengedit berdasarkan versi lama adalah
        kelas halusinasi tersendiri — sintaksnya benar, tetapi menimpa perubahan yang
        tidak diketahui agent.
        """
        return [path for path in self._read if self.is_stale(path)]

    def forget(self, abs_path: str) -> None:
        self._read.pop(abs_path, None)

    def reset(self) -> None:
        self._read.clear()


# Singleton yang dipakai bersama oleh semua file tools.
tracker = FileTracker()
