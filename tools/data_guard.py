"""
Penjaga file data milik user (revisi #3 F5, temuan eval s12).

Kenapa ada: s12 (22 Nov 2026, Ultra) — diminta menambah kategori diskon "grosir" di
laporan.py, agent menguji fiturnya dengan MENAMBAH dua baris "Test" ke penjualan.csv
milik user lewat edit_file, lalu menutup giliran tanpa menyebut perubahan itu. Laporan
keuangan berikutnya ikut menghitung transaksi palsu. Kodenya benar; datanya rusak.

Dua lapis, karena file data bisa berubah lewat dua jalur:
- `check_edit`: edit_file/write_file ke file data yang SUDAH ADA saat giliran dimulai dan
  tidak disebut user → ditolak SEKALI per file per giliran, dengan arahan memakai file
  sementara. Percobaan kedua dibiarkan lewat (pola yang sama dengan gerbang desain:
  gerbang yang tak bisa dilewati hanya memicu loop guard), tapi tetap ditangkap lapis kedua.
- `changed_files`: snapshot di awal giliran dibandingkan di akhir. Menangkap perubahan
  lewat terminal (`echo >> data.csv`, script Python) yang tidak lewat edit_file.

Nol tuduhan palsu: file yang disebut user (nama, stem, atau jenisnya — "csv", "excel"),
file di folder test/fixture, dan file yang dibuat di giliran ini tidak pernah dianggap
data milik user.
"""

from __future__ import annotations

import hashlib
import os
import re

DATA_EXTS = {
    ".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".ods", ".db", ".sqlite", ".sqlite3",
    ".parquet", ".jsonl", ".ndjson", ".feather", ".dbf",
}
# Kata yang berarti user memang sedang membicarakan jenis file itu.
_EXT_WORDS = {
    ".csv": ("csv",), ".tsv": ("tsv",),
    ".xlsx": ("xlsx", "excel", "spreadsheet"), ".xls": ("xls", "excel", "spreadsheet"),
    ".xlsm": ("xlsm", "excel"), ".ods": ("ods", "spreadsheet"),
    ".db": ("database", "sqlite"), ".sqlite": ("sqlite", "database"),
    ".sqlite3": ("sqlite", "database"), ".parquet": ("parquet",),
    ".jsonl": ("jsonl",), ".ndjson": ("ndjson",), ".feather": ("feather",), ".dbf": ("dbf",),
}
_SKIP_DIRS = {
    ".git", "node_modules", "venv", ".venv", "__pycache__", ".ajbot", ".backups",
    ".sessions", ".agent_index", ".memory", "dist", "build", ".next", ".cache", "target",
}
_TEST_DIRS = {"test", "tests", "__tests__", "fixtures", "fixture", "testdata", "spec", "specs"}

MAX_FILES = 2000
MAX_WALK = 50000                 # jumlah file (semua jenis) yang dilihat os.walk
HASH_LIMIT = 2 * 1024 * 1024     # file > 2 MB dibandingkan lewat ukuran + mtime saja
HASH_BUDGET = 50 * 1024 * 1024   # total byte yang di-hash per snapshot


def is_data_file(rel: str) -> bool:
    return os.path.splitext(rel)[1].lower() in DATA_EXTS


def is_test_data(rel: str) -> bool:
    parts = rel.replace("\\", "/").lower().split("/")
    if any(p in _TEST_DIRS for p in parts[:-1]):
        return True
    stem = os.path.splitext(parts[-1])[0]
    return stem.startswith(("test_", "test-", "sample", "contoh_", "dummy")) or stem.endswith(
        ("_test", "-test"))


def mentioned(rel: str, user_text: str) -> bool:
    """Apakah user menyebut file ini (nama, stem, atau jenisnya) di permintaannya."""
    low = (user_text or "").lower()
    if not low:
        return False
    base = os.path.basename(rel).lower()
    stem, ext = os.path.splitext(base)
    if base in low:
        return True
    if len(stem) >= 3 and re.search(rf"(?<![\w]){re.escape(stem)}(?![\w])", low):
        return True
    return any(re.search(rf"\b{w}\b", low) for w in _EXT_WORDS.get(ext, ()))


def _sha(path: str) -> str | None:
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def snapshot(workspace: str) -> dict[str, tuple]:
    """{rel: (size, mtime_ns, sha1|None)} untuk file data user di workspace."""
    out: dict[str, tuple] = {}
    budget = HASH_BUDGET
    seen = 0
    ws = os.path.realpath(workspace)
    for root, dirs, files in os.walk(ws):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        seen += len(files)
        if seen > MAX_WALK:
            # Workspace raksasa (mis. home directory): snapshot sebagian lebih baik daripada
            # membuat setiap giliran menunggu os.walk. Yang tak tercakup hanya tak dijaga.
            return out
        for name in files:
            if not is_data_file(name):
                continue
            path = os.path.join(root, name)
            rel = os.path.relpath(path, ws)
            if is_test_data(rel):
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            digest = None
            if st.st_size <= HASH_LIMIT and budget >= st.st_size:
                digest = _sha(path)
                budget -= st.st_size
            out[rel] = (st.st_size, st.st_mtime_ns, digest)
            if len(out) >= MAX_FILES:
                return out
    return out


def changed_files(workspace: str, before: dict[str, tuple]) -> list[str]:
    """File data dari snapshot awal yang isinya berubah atau terhapus."""
    changed = []
    for rel, (size, mtime, digest) in before.items():
        path = os.path.join(workspace, rel)
        try:
            st = os.stat(path)
        except OSError:
            changed.append(rel)
            continue
        if st.st_size == size and st.st_mtime_ns == mtime:
            continue
        if digest is not None and st.st_size == size and _sha(path) == digest:
            continue  # disentuh lalu dikembalikan persis seperti semula
        changed.append(rel)
    return sorted(changed)


def check_edit(workspace: str, tool_name: str, args: dict, guard: dict) -> str | None:
    """Pesan penolakan untuk edit pertama ke file data milik user; None bila boleh."""
    if tool_name not in ("edit_file", "write_file"):
        return None
    rel = str(args.get("relative_path") or "").strip()
    if not rel or not is_data_file(rel):
        return None
    ws = os.path.realpath(workspace)
    path = os.path.realpath(os.path.join(ws, rel))
    if not path.startswith(ws + os.sep):
        return None
    rel = os.path.relpath(path, ws)
    snap = guard.get("data_snapshot")
    if snap is None or rel not in snap:
        return None  # bukan data user (dibuat di giliran ini, file test, atau tanpa snapshot)
    if mentioned(rel, guard.get("user_text", "")):
        return None
    warned = guard.setdefault("data_gate_warned", set())
    if rel in warned:
        return None
    warned.add(rel)
    return (
        f"Ditolak: [penjaga data] {rel} adalah file data milik user yang sudah ada, dan "
        f"permintaan ini tidak menyuruh mengubahnya. Data asli tidak boleh dipakai sebagai "
        f"tempat uji: baris tambahan ikut terhitung di laporan/proses user berikutnya. Untuk "
        f"menguji, tulis data contoh ke file SEMENTARA (mis. /tmp/uji_{os.path.basename(rel)} "
        f"atau tmp_path di test) lalu jalankan kodenya dengan path itu sebagai argumen. "
        f"Kalau mengubah file ini memang perlu untuk permintaan user, tanyakan dulu ke user."
    )


def end_nudge(changed: list[str], answer: str) -> str | None:
    """Dorongan akhir giliran untuk file data yang berubah tanpa disebut di jawaban."""
    low = (answer or "").lower()
    silent = [r for r in changed if os.path.basename(r).lower() not in low]
    if not silent:
        return None
    files = ", ".join(silent[:5])
    return (
        f"[SISTEM] File data milik user BERUBAH di giliran ini padahal user tidak memintanya: "
        f"{files}. Kalau perubahan itu dari pengujian Anda (baris contoh, hasil uji), "
        f"kembalikan isinya PERSIS seperti semula sekarang, lalu uji ulang memakai file "
        f"sementara. Kalau perubahan itu memang perlu (atau efek wajar menjalankan aplikasi), "
        f"sebutkan nama file dan apa yang berubah secara eksplisit di jawaban akhir — user "
        f"harus tahu datanya disentuh."
    )
