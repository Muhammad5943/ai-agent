"""
Tools penemuan cepat: glob (cari file berdasarkan pola nama) dan grep (cari isi file).

grep memakai ripgrep (`rg`) bila tersedia karena jauh lebih cepat, dengan fallback
murni Python sehingga tetap jalan di mesin tanpa ripgrep.
"""

import os
import re
import shutil
import subprocess

from tools.base import BaseTool, truncate_output
from tools.file_tools import IGNORED_DIRS, BINARY_EXT, resolve_path
from core.secret_files import RG_EXCLUDE_GLOBS, is_secret_path, secret_refusal


def _glob_to_regex(pattern: str) -> re.Pattern:
    """
    Menerjemahkan pola glob ke regex dengan semantik yang benar:
    '*' tidak melewati '/', '**' melewati direktori, '?' satu karakter.
    fnmatch tidak membedakan keduanya sehingga 'src/*.py' salah ikut cocok
    dengan 'src/sub/dalam.py'.
    """
    i, out = 0, []
    n = len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if pattern[i:i + 3] == "**/":
                out.append("(?:[^/]+/)*")
                i += 3
                continue
            if pattern[i:i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "{":
            end = pattern.find("}", i)
            if end == -1:
                out.append(re.escape(c))
                i += 1
                continue
            options = pattern[i + 1:end].split(",")
            out.append("(?:" + "|".join(re.escape(o.strip()) for o in options) + ")")
            i = end + 1
        elif c in "[]":
            out.append(c)
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def _iter_files(root: str):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        for fn in filenames:
            # File kredensial tidak ikut dipindai grep/glob (revisi #5 F0): isinya akan
            # tercetak di hasil dan terkirim ke provider LLM.
            if is_secret_path(fn):
                continue
            yield os.path.join(dirpath, fn)


class GlobTool(BaseTool):
    @property
    def name(self) -> str:
        return "glob"

    @property
    def description(self) -> str:
        return (
            "Mencari file berdasarkan pola nama/path, misal '**/*.py', 'src/**/*.ts', '**/test_*.py'. "
            "Hasil diurutkan dari yang paling baru dimodifikasi. "
            "Gunakan ini untuk menemukan file dengan cepat, bukan `find` lewat terminal."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Pola glob, contoh '**/*.py' atau 'core/*.py'.",
                },
                "path": {
                    "type": "string",
                    "description": "Direktori awal pencarian (relatif ke workspace). Default '.'.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maksimum jumlah hasil. Default 100.",
                },
            },
            "required": ["pattern"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"glob {kwargs.get('pattern', '?')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        pattern = kwargs.get("pattern") or kwargs.get("glob") or kwargs.get("query")
        if not pattern:
            return "Error: parameter 'pattern' wajib diisi."
        base = kwargs.get("path") or "."
        try:
            limit = int(kwargs.get("limit") or 100)
        except (TypeError, ValueError):
            limit = 100

        try:
            root = resolve_path(workspace_path, base)
        except ValueError as ve:
            return f"Error: {ve}"
        if not os.path.isdir(root):
            return f"Error: '{base}' bukan direktori."

        # Normalisasi: '*.py' diperlakukan sebagai '**/*.py' agar rekursif seperti ekspektasi user.
        pat = pattern
        if not pat.startswith("**/") and "/" not in pat:
            pat = f"**/{pat}"
        rx = _glob_to_regex(pat)

        matches = []
        for abs_path in _iter_files(root):
            rel = os.path.relpath(abs_path, root)
            rel_posix = rel.replace(os.sep, "/")
            if rx.match(rel_posix):
                try:
                    mtime = os.path.getmtime(abs_path)
                except OSError:
                    mtime = 0
                matches.append((mtime, rel_posix))

        if not matches:
            return f"Tidak ada file yang cocok dengan pola '{pattern}' di '{base}'."

        matches.sort(reverse=True)
        total = len(matches)
        shown = matches[:limit]
        body = "\n".join(rel for _, rel in shown)
        footer = f"\n\n[{len(shown)} dari {total} hasil ditampilkan]" if total > len(shown) else f"\n\n[{total} file]"
        return truncate_output(body) + footer


class GrepTool(BaseTool):
    @property
    def name(self) -> str:
        return "grep"

    @property
    def description(self) -> str:
        return (
            "Mencari pola REGEX di dalam isi file secara rekursif (pakai ripgrep bila ada). "
            "Ini cara utama untuk melacak definisi fungsi, pemakaian variabel, pesan error, atau TODO. "
            "Bisa difilter per tipe file lewat 'glob', dan bisa menampilkan baris konteks lewat 'context'."
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Pola regex yang dicari, contoh 'def\\s+run\\(' atau 'TODO'.",
                },
                "path": {
                    "type": "string",
                    "description": "Direktori atau file awal pencarian (relatif ke workspace). Default '.'.",
                },
                "glob": {
                    "type": "string",
                    "description": "Filter nama file, contoh '*.py' atau '*.{ts,tsx}'. Opsional.",
                },
                "case_insensitive": {
                    "type": "boolean",
                    "description": "Abaikan besar/kecil huruf. Default false.",
                },
                "context": {
                    "type": "integer",
                    "description": "Jumlah baris konteks sebelum & sesudah tiap hasil. Default 0.",
                },
                "output_mode": {
                    "type": "string",
                    "enum": ["content", "files_with_matches", "count"],
                    "description": "'content' (default) tampilkan baris, 'files_with_matches' hanya nama file, 'count' jumlah per file.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maksimum baris hasil. Default 100.",
                },
            },
            "required": ["pattern"],
        }

    def preview(self, workspace_path: str, **kwargs) -> str:
        return f"grep {kwargs.get('pattern', '?')}"

    def execute(self, workspace_path: str, **kwargs) -> str:
        pattern = kwargs.get("pattern") or kwargs.get("query") or kwargs.get("regex")
        if not pattern:
            return "Error: parameter 'pattern' wajib diisi."

        base = kwargs.get("path") or "."
        glob_filter = kwargs.get("glob") or kwargs.get("include")
        ignore_case = bool(kwargs.get("case_insensitive", False))
        try:
            context = max(0, int(kwargs.get("context") or 0))
        except (TypeError, ValueError):
            context = 0
        mode = kwargs.get("output_mode") or "content"
        if mode not in ("content", "files_with_matches", "count"):
            mode = "content"
        try:
            limit = int(kwargs.get("limit") or 100)
        except (TypeError, ValueError):
            limit = 100

        try:
            root = resolve_path(workspace_path, base)
        except ValueError as ve:
            return f"Error: {ve}"
        if not os.path.exists(root):
            return f"Error: path '{base}' tidak ditemukan."
        if os.path.isfile(root) and is_secret_path(root):
            return secret_refusal(base, "mencari di dalam")

        if shutil.which("rg"):
            out = self._run_ripgrep(root, pattern, glob_filter, ignore_case, context, mode, limit)
            if out is not None:
                return out
        return self._run_python(root, pattern, glob_filter, ignore_case, context, mode, limit)

    # --- backend ripgrep ---

    def _run_ripgrep(self, root, pattern, glob_filter, ignore_case, context, mode, limit):
        cmd = ["rg", "--no-heading", "--color", "never"]
        if mode == "files_with_matches":
            cmd.append("--files-with-matches")
        elif mode == "count":
            cmd.append("--count")
        else:
            cmd.extend(["--line-number"])
            if context:
                cmd.extend(["-C", str(context)])
        if ignore_case:
            cmd.append("-i")
        if glob_filter:
            cmd.extend(["--glob", glob_filter])
        for d in sorted(IGNORED_DIRS):
            cmd.extend(["--glob", f"!{d}/"])
        for g in RG_EXCLUDE_GLOBS:
            cmd.extend(["--glob", g])
        cmd.extend(["-e", pattern, root])

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        except (subprocess.TimeoutExpired, OSError):
            return None

        if proc.returncode not in (0, 1):
            return None  # regex error dsb → fallback ke Python
        if proc.returncode == 1 or not proc.stdout.strip():
            return f"Tidak ditemukan kecocokan untuk '{pattern}'."

        lines = proc.stdout.splitlines()
        total = len(lines)
        lines = [ln.replace(root + os.sep, "") for ln in lines[:limit]]
        body = "\n".join(lines)
        footer = f"\n\n[{limit} dari {total} baris hasil ditampilkan — persempit pola atau pakai 'glob']" if total > limit else f"\n\n[{total} baris hasil]"
        return truncate_output(body) + footer

    # --- backend Python murni ---

    def _run_python(self, root, pattern, glob_filter, ignore_case, context, mode, limit):
        try:
            rx = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        except re.error as e:
            return f"Error: pola regex tidak valid: {e}"

        glob_rx = _glob_to_regex(glob_filter) if glob_filter else None
        glob_rx_any = _glob_to_regex(f"**/{glob_filter}") if glob_filter and "/" not in glob_filter else None

        files = [root] if os.path.isfile(root) else list(_iter_files(root))
        results: list[str] = []
        counts: dict[str, int] = {}
        matched_files: list[str] = []
        total_hits = 0

        for abs_path in files:
            if os.path.splitext(abs_path)[1].lower() in BINARY_EXT:
                continue
            rel = os.path.relpath(abs_path, root if os.path.isdir(root) else os.path.dirname(root))
            rel = rel.replace(os.sep, "/")
            if glob_rx is not None:
                base = os.path.basename(abs_path)
                if not (glob_rx.match(base) or glob_rx.match(rel)
                        or (glob_rx_any is not None and glob_rx_any.match(rel))):
                    continue
            try:
                with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
                    file_lines = f.read().splitlines()
            except OSError:
                continue

            hits = [i for i, line in enumerate(file_lines) if rx.search(line)]
            if not hits:
                continue

            total_hits += len(hits)
            counts[rel] = len(hits)
            matched_files.append(rel)

            if mode == "content":
                emitted: set[int] = set()
                for i in hits:
                    lo = max(0, i - context)
                    hi = min(len(file_lines), i + context + 1)
                    for j in range(lo, hi):
                        if j in emitted:
                            continue
                        emitted.add(j)
                        sep = ":" if j == i else "-"
                        text = file_lines[j]
                        if len(text) > 400:
                            text = text[:400] + "…"
                        results.append(f"{rel}{sep}{j + 1}{sep}{text}")
                    if len(results) >= limit * 3:
                        break
            if len(results) >= limit * 3 and mode == "content":
                break

        if mode == "files_with_matches":
            if not matched_files:
                return f"Tidak ditemukan kecocokan untuk '{pattern}'."
            body = "\n".join(sorted(set(matched_files))[:limit])
            return truncate_output(body) + f"\n\n[{len(set(matched_files))} file cocok]"

        if mode == "count":
            if not counts:
                return f"Tidak ditemukan kecocokan untuk '{pattern}'."
            body = "\n".join(f"{f}: {c}" for f, c in sorted(counts.items(), key=lambda kv: -kv[1])[:limit])
            return truncate_output(body) + f"\n\n[total {total_hits} kecocokan di {len(counts)} file]"

        if not results:
            return f"Tidak ditemukan kecocokan untuk '{pattern}'."
        shown = results[:limit]
        footer = (
            f"\n\n[{len(shown)} dari {total_hits} kecocokan ditampilkan — persempit pola atau pakai 'glob']"
            if total_hits > len(shown)
            else f"\n\n[{total_hits} kecocokan di {len(counts)} file]"
        )
        return truncate_output("\n".join(shown)) + footer
