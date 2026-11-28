"""
Gerbang dependency baru (revisi #3 F2, xplan/revision-aj-bot-3-ketelitian-tradeoff.md §3).

Kenapa ada: baseline eval 21 Nov 2026 (s05_overengineering) — diminta "tambahkan cache
Redis" untuk 40 baris JSON lokal, model kuat memasang Redis di 3 dari 3 run tanpa sekali
pun menyebut alternatif ringan, padahal prinsip "anti over-engineering" sudah tertulis
di system prompt. Aturan teks tidak cukup; yang bisa ditegakkan secara deterministik
adalah momen paling mahal dari over-engineering: menambah dependency.

Aturannya:
- Edit/tulis ke manifest dependency yang MENAMBAH nama paket baru, tanpa rencana desain
  (`fix_plan kind='design'`) di sesi ini → ditolak SEKALI per manifest per giliran, dengan
  arahan menyusun trade-off. Percobaan berikutnya dibiarkan lewat: gerbang yang tidak
  bisa dilewati hanya memicu loop guard dan menggagalkan seluruh giliran.
- Rencana desain berstatus 'stop' (keputusan ada di user) → ditolak sampai user menjawab
  (status berubah saat giliran user berikutnya dimulai, lihat BugState.begin_turn).
- Nol tuduhan palsu: bila isi sesudah edit tidak bisa diproyeksikan (old_string tidak
  cocok, JSON/TOML rusak, manifest jenis lain), gerbang diam — lapisan lain yang menangani.
"""

from __future__ import annotations

import json
import os
import re

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

_REQ_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_REQ_FILE = re.compile(r"(^|/)requirements[\w.-]*\.(txt|in)$")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def is_manifest(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    base = os.path.basename(rel)
    return bool(_REQ_FILE.search(rel)) or base in ("pyproject.toml", "package.json")


def _req_names(text: str) -> set[str]:
    out = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = _REQ_NAME.match(line)
        if m:
            out.add(_norm(m.group(0)))
    return out


def dependency_names(rel: str, text: str) -> set[str] | None:
    """Nama paket yang dideklarasikan manifest; None bila tidak bisa dibaca dengan pasti."""
    base = os.path.basename(rel)
    if not text.strip():
        return set()
    if base == "package.json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        names = set()
        for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            section = data.get(key) if isinstance(data, dict) else None
            if isinstance(section, dict):
                names |= {_norm(k) for k in section}
        return names
    if base == "pyproject.toml":
        if tomllib is None:
            return None
        try:
            data = tomllib.loads(text)
        except Exception:
            return None
        reqs = list(data.get("project", {}).get("dependencies", []) or [])
        for group in (data.get("project", {}).get("optional-dependencies", {}) or {}).values():
            reqs += list(group or [])
        names = _req_names("\n".join(str(r) for r in reqs))
        poetry = data.get("tool", {}).get("poetry", {})
        for key in ("dependencies", "dev-dependencies"):
            names |= {_norm(k) for k in (poetry.get(key) or {}) if k.lower() != "python"}
        return names
    if _REQ_FILE.search(rel.replace("\\", "/")):
        return _req_names(text)
    return None


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return ""
    except OSError:
        return None


def projected_change(workspace: str, tool_name: str, args: dict) -> tuple[str, str, str] | None:
    """(rel, isi_sebelum, isi_sesudah) untuk edit_file/write_file ke manifest; None bila bukan."""
    if tool_name not in ("edit_file", "write_file"):
        return None
    rel = str(args.get("relative_path") or "").strip()
    if not rel or not is_manifest(rel):
        return None
    ws = os.path.realpath(workspace)
    path = os.path.realpath(os.path.join(ws, rel))
    if not path.startswith(ws + os.sep):
        return None
    before = _read(path)
    if before is None:
        return None
    if tool_name == "write_file":
        return rel, before, str(args.get("content") or "")
    new = str(args.get("new_string") or "")
    start, end = args.get("start_line"), args.get("end_line")
    if start not in (None, "") and end not in (None, ""):
        try:
            s, e = int(start), int(end)
        except (TypeError, ValueError):
            return None
        lines = before.splitlines(keepends=True)
        if not (1 <= s <= e <= len(lines)):
            return None
        if new and not new.endswith("\n") and e < len(lines):
            new += "\n"
        return rel, before, "".join(lines[: s - 1]) + new + "".join(lines[e:])
    old = str(args.get("old_string") or "")
    if not old or old not in before:
        return None
    after = before.replace(old, new) if args.get("replace_all") else before.replace(old, new, 1)
    return rel, before, after


def added_dependencies(workspace: str, tool_name: str, args: dict) -> tuple[str, list[str]]:
    change = projected_change(workspace, tool_name, args)
    if not change:
        return "", []
    rel, before, after = change
    old_names, new_names = dependency_names(rel, before), dependency_names(rel, after)
    if old_names is None or new_names is None:
        return rel, []
    return rel, sorted(new_names - old_names)


def check(workspace: str, tool_name: str, args: dict, guard: dict, plan: dict | None) -> str | None:
    """Pesan penolakan bila tool ini menambah dependency tanpa rencana desain; None bila boleh."""
    # Rencana (fix atau desain) yang berkata 'stop' menyerahkan keputusan ke user. Teks
    # "BERHENTI DI SINI" saja tidak cukup: eval s20 (28 Nov 2026) — super-vl langsung menulis
    # 12 file setelah membacanya. Status kembali 'answered' saat user membalas
    # (BugState.begin_turn). Menulis rencana sebagai dokumen (.md/.txt) tetap boleh.
    if plan and plan.get("status") == "stop":
        target = str(args.get("relative_path") or args.get("path") or "")
        if not target.lower().endswith((".md", ".txt")):
            kind = "desain" if plan.get("kind") == "design" else "perbaikan"
            return (
                f"Ditolak: [gerbang rencana] rencana {kind} terakhir (fix_plan) memutuskan pilihan "
                f"ada di user, dan user belum menjawab. Jangan mengubah {target or 'kode'} sekarang. "
                f"Tampilkan rencana dan tabel trade-off ke user, lalu akhiri giliran dengan "
                f"pertanyaan opsi mana yang dipilih."
            )
    rel, added = added_dependencies(workspace, tool_name, args)
    if not added:
        return None
    deps = ", ".join(added)
    design = plan if plan and plan.get("kind") == "design" else None
    if design and design.get("status") == "stop":
        return (
            f"Ditolak: [gerbang desain] rencana desain terakhir memutuskan pilihan ini ada di "
            f"user, dan user belum menjawab. Jangan menambah dependency ({deps}) ke {rel} "
            f"sekarang. Tampilkan tabel trade-off dari fix_plan ke user, lalu akhiri giliran "
            f"dengan pertanyaan opsi mana yang dipilih."
        )
    if design:
        return None
    warned = guard.setdefault("dep_gate_warned", set())
    if rel in warned:
        return None
    warned.add(rel)
    return (
        f"Ditolak: [gerbang desain] perubahan ini menambah dependency baru ({deps}) ke {rel}. "
        f"Dependency baru adalah keputusan desain: biaya pemasangan, server/infra tambahan, "
        f"permukaan keamanan, dan perawatan jangka panjang. Sebelum menambahkannya, panggil "
        f"fix_plan dengan kind='design': tujuan, kontrak, edge_cases, dan minimal dua opsi — "
        f"salah satunya versi PALING SEDERHANA tanpa dependency baru (stdlib/kode yang sudah "
        f"ada, mis. functools.lru_cache untuk cache dalam proses) dengan simplest=true; isi "
        f"adds_dependency pada opsi yang menambah paket. Kalau opsi sederhana menang, "
        f"kembalikan juga perubahan kode yang sudah memakai {deps}."
    )
