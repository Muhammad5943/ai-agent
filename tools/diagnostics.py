"""
Meringkas output compiler/test yang gagal menjadi daftar `file:baris: pesan`.

Model lokal kecil kewalahan oleh output `cargo build` mentah: puluhan baris ASCII-art
per error, error dari beberapa crate bercampur, dan bagian tengahnya terpotong oleh
truncate_output sehingga sebagian error tidak pernah terlihat. Kejadian nyata (18 Okt
2026, todo_rust): error `rsx!` di frontend dan `Vec::map` di backend muncul dalam satu
output yang terpotong, lalu model melompat-lompat di antara keduanya tanpa
menyelesaikan satu pun.

Ringkasan dihitung dari output UTUH (sebelum dipotong), dikelompokkan per file, dan
menyuruh model membereskan satu file dulu sebelum pindah ke file berikutnya.
"""

import os
import re
from dataclasses import dataclass

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# Rust: "error[E0599]: pesan" lalu "  --> path:baris:kolom" beberapa baris kemudian.
_RUST_HEAD_RE = re.compile(r"^(error|warning)(?:\[(E\d{4})\])?: (.+)$")
_RUST_LOC_RE = re.compile(r"^\s*--> (.+?):(\d+):(\d+)\s*$")
# tsc: "src/a.ts(12,5): error TS2322: pesan" atau "src/a.ts:12:5 - error TS2322: pesan".
_TSC_RE = re.compile(
    r"^(.+?\.(?:ts|tsx|mts|cts|js|jsx|vue))(?:\((\d+),(\d+)\)|:(\d+):(\d+))"
    r":?\s*-?\s*(error|warning) (TS\d+): (.+)$"
)
# gcc/clang/go/eslint-unix: "path:baris:kolom: error: pesan" (go tanpa kata severity).
_UNIX_RE = re.compile(
    r"^(.+?\.[A-Za-z0-9]{1,5}):(\d+):(?:(\d+):)?\s*(?:(fatal error|error|warning):\s*)?(.+)$"
)
# pytest: "FAILED tests/x.py::test_a - AssertionError: ..."
_PYTEST_RE = re.compile(r"^(?:FAILED|ERROR) ([^\s:]+\.py)::(\S+)(?: - (.+))?$")
# Traceback Python: frame terakhir di proyek + baris exception terakhir.
_PY_FRAME_RE = re.compile(r'^\s*File "([^"]+)", line (\d+)')
_PY_EXC_RE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt)): ?(.*)$")

# Error tanpa lokasi yang hanya mengulang kegagalan sebelumnya.
_NOISE = ("could not compile", "aborting due to", "Some errors have detailed explanations")

MAX_FILES = 6
MAX_PER_FILE = 8
_LIB_MARKERS = ("site-packages", "dist-packages", "/.rustup/", "/.cargo/registry/",
                "node_modules", "/usr/lib/", "/usr/include/")


@dataclass(frozen=True)
class Diagnostic:
    file: str
    line: int
    col: int
    severity: str  # "error" | "warning"
    message: str
    code: str = ""


def _in_project(path: str, workspace: str) -> bool:
    if any(marker in path for marker in _LIB_MARKERS):
        return False
    if not os.path.isabs(path):
        return True
    try:
        return os.path.commonpath([os.path.abspath(path), workspace]) == workspace
    except ValueError:
        return False


def _rel(path: str, workspace: str) -> str:
    if os.path.isabs(path):
        try:
            return os.path.relpath(path, workspace)
        except ValueError:
            return path
    return os.path.normpath(path)


def parse(output: str, workspace: str) -> list[Diagnostic]:
    """Semua diagnostik yang dikenali, urut kemunculan, tanpa duplikat."""
    workspace = os.path.abspath(workspace)
    lines = [_ANSI_RE.sub("", ln) for ln in output.splitlines()]
    found: list[Diagnostic] = []

    def add(path, line, col, severity, message, code=""):
        if not _in_project(path, workspace):
            return
        found.append(Diagnostic(_rel(path, workspace), int(line), int(col or 0),
                                "warning" if severity == "warning" else "error",
                                message.strip(), code))

    py_frame: tuple[str, str] | None = None
    i = 0
    while i < len(lines):
        ln = lines[i]

        head = _RUST_HEAD_RE.match(ln)
        if head and not any(n in ln for n in _NOISE):
            for nxt in lines[i + 1:i + 4]:
                loc = _RUST_LOC_RE.match(nxt)
                if loc:
                    add(loc.group(1), loc.group(2), loc.group(3),
                        head.group(1), head.group(3), head.group(2) or "")
                    break
            i += 1
            continue

        m = _TSC_RE.match(ln)
        if m:
            add(m.group(1), m.group(2) or m.group(4), m.group(3) or m.group(5),
                m.group(6), m.group(8), m.group(7))
            i += 1
            continue

        m = _PYTEST_RE.match(ln)
        if m:
            add(m.group(1), 0, 0, "error", f"{m.group(2)}: {m.group(3) or 'gagal'}")
            i += 1
            continue

        m = _PY_FRAME_RE.match(ln)
        if m:
            if _in_project(m.group(1), workspace):
                py_frame = (m.group(1), m.group(2))
            i += 1
            continue
        m = _PY_EXC_RE.match(ln)
        if m and py_frame:
            add(py_frame[0], py_frame[1], 0, "error", ln.strip())
            py_frame = None
            i += 1
            continue

        m = _UNIX_RE.match(ln)
        # Tanpa kata severity hanya diterima untuk Go — selain itu "file:12: teks"
        # terlalu mirip output grep atau log biasa.
        if m and (m.group(4) or m.group(1).endswith(".go")):
            add(m.group(1), m.group(2), m.group(3), m.group(4) or "error", m.group(5))
        i += 1

    unique, seen = [], set()
    for d in found:
        key = (d.file, d.line, d.severity, d.message)
        if key not in seen:
            seen.add(key)
            unique.append(d)
    return unique


def summarize(output: str, workspace: str) -> str:
    """Ringkasan error per file untuk model, atau '' bila tidak ada yang dikenali."""
    diags = parse(output, workspace)
    errors = [d for d in diags if d.severity == "error"]
    warnings = len(diags) - len(errors)
    if not errors:
        return ""

    by_file: dict[str, list[Diagnostic]] = {}
    for d in errors:
        by_file.setdefault(d.file, []).append(d)

    files = list(by_file)
    out = [f"RINGKASAN ERROR: {len(errors)} error di {len(files)} file"
           + (f" (+{warnings} warning, diabaikan dulu)" if warnings else "") + "."]
    areas = sorted({f.split(os.sep, 1)[0] for f in files if os.sep in f})
    if len(areas) > 1:
        out.append(f"Error tersebar di {len(areas)} bagian proyek: {', '.join(areas)}.")

    for path in files[:MAX_FILES]:
        items = by_file[path]
        out.append(f"\n{path} ({len(items)} error):")
        for d in items[:MAX_PER_FILE]:
            where = f"baris {d.line}" + (f":{d.col}" if d.col else "") if d.line else "-"
            code = f" [{d.code}]" if d.code else ""
            out.append(f"  {where}{code} {d.message[:200]}")
        if len(items) > MAX_PER_FILE:
            out.append(f"  … +{len(items) - MAX_PER_FILE} error lain di file ini")
    if len(files) > MAX_FILES:
        out.append(f"\n… +{len(files) - MAX_FILES} file lain dengan error.")

    first = files[0]
    out.append(
        f"\nLANGKAH: perbaiki '{first}' saja dulu sampai bersih — baca baris-baris di atas "
        f"dengan read_file, edit, lalu jalankan ulang perintah yang sama. Jangan melompat ke "
        f"file lain sebelum itu: error di file lain sering berubah atau hilang setelah file "
        f"pertama beres. Detail lengkap tiap error ada di output mentah di bawah."
    )
    return "\n".join(out)
