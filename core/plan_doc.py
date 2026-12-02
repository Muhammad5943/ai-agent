"""
Rencana terstruktur AJ-Bot (revisi #9, xplan/revision-aj-bot-9-rencana-terstruktur.md).

Satu dokumen markdown, dua pembaca:

- **User** membacanya seperti dokumen biasa: tujuan, analisa, keputusan, langkah, risiko.
- **AJ-Bot** mem-parse blok langkahnya (`### [ ] L1. Judul` + field tetap) supaya saat
  eksekusi ia tahu langkah mana yang aktif, file mana yang boleh disentuh, kapan sebuah
  langkah dianggap selesai, dan perintah apa yang membuktikannya.

KENAPA markdown yang di-parse, bukan JSON/tool call: (1) model lokal sering gagal menyusun
argumen tool yang panjang (lihat ajbot-latency-and-prefix-cache), sedangkan menulis
markdown hampir selalu berhasil; (2) user boleh menyunting dokumennya sendiri, jadi
dokumen itu satu-satunya sumber kebenaran — tidak ada salinan JSON yang bisa basi.
Karena itu parser di sini sengaja toleran (bold/backtick/alias nama field), dan validator
hanya melaporkan hal yang bisa dibuktikan secara mekanis.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

STATUS_ICON = {"pending": "[ ]", "in_progress": "[~]", "completed": "[x]"}
_ICON_STATUS = {" ": "pending", "": "pending", "~": "in_progress", "x": "completed", "X": "completed"}

# `### [x] L2. Judul`, `### L2: Judul`, `#### Langkah 2 - Judul`
_STEP_RE = re.compile(
    r"^(?P<hashes>#{3,4})\s*(?:\[(?P<box>[ xX~]?)\]\s*)?"
    r"(?:L|Langkah\s+)(?P<num>\d+)\s*[.:)\-–—]?\s*(?P<title>.*?)\s*$"
)
_SECTION_RE = re.compile(r"^##\s+(?P<name>[^#].*?)\s*$")
# `- **File:** x`, `- File: x`, `* **Selesai bila**: x`
_FIELD_RE = re.compile(r"^\s*[-*]\s+\**\s*(?P<key>[A-Za-z][A-Za-z /]{0,24}?)\s*\**\s*:\s*\**\s*(?P<val>.*)$")

_FIELD_ALIASES = {
    "files": ("file", "files", "berkas"),
    "change": ("ubah", "perubahan", "apa", "change", "what", "isi"),
    "done_when": ("selesai bila", "selesai jika", "selesai", "done", "done when", "kriteria"),
    "verify": ("verifikasi", "verify", "cek", "bukti", "test"),
    "after": ("bergantung pada", "bergantung", "setelah", "depends", "depends on", "butuh"),
}
_KEY_TO_FIELD = {alias: f for f, aliases in _FIELD_ALIASES.items() for alias in aliases}

_SECTION_ALIASES = {
    "tujuan": ("tujuan", "goal", "sasaran"),
    "analisa": ("analisa", "analisa logika", "analisis", "konteks", "masalah"),
    "keputusan": ("keputusan", "keputusan & asumsi", "keputusan dan asumsi", "desain"),
    "langkah": ("langkah", "rencana perubahan", "langkah kerja", "steps"),
    "kriteria": ("kriteria selesai", "definition of done", "selesai bila"),
    "risiko": ("risiko", "risiko & dampak", "risiko dan dampak", "dampak"),
    "pertanyaan": ("pertanyaan", "pertanyaan untuk user", "pertanyaan untuk anda", "open questions"),
    "luar": ("di luar cakupan", "tidak dikerjakan", "out of scope"),
}
_NONE_VALUES = {"-", "—", "tidak ada", "none", "n/a", "tanpa file", "(tidak ada)"}


@dataclass
class PlanFile:
    path: str
    kind: str = "ubah"   # ubah | baru | hapus


@dataclass
class PlanStep:
    id: str
    title: str
    status: str = "pending"
    files: list[PlanFile] = field(default_factory=list)
    change: str = ""
    done_when: str = ""
    verify: str = ""
    after: list[str] = field(default_factory=list)
    present: set[str] = field(default_factory=set)   # field yang ditulis (meski "-")

    def files_text(self) -> str:
        return ", ".join(f"{f.path} ({f.kind})" for f in self.files) or "-"


@dataclass
class Plan:
    title: str = ""
    sections: dict[str, str] = field(default_factory=dict)
    steps: list[PlanStep] = field(default_factory=list)

    @property
    def goal(self) -> str:
        return self.sections.get("tujuan", "").strip()

    def step(self, sid: str) -> PlanStep | None:
        sid = sid.upper()
        return next((s for s in self.steps if s.id == sid), None)

    def done_ids(self) -> set[str]:
        return {s.id for s in self.steps if s.status == "completed"}

    def next_step(self) -> PlanStep | None:
        """Langkah aktif: yang sedang dikerjakan, atau yang pertama siap dikerjakan."""
        for s in self.steps:
            if s.status == "in_progress":
                return s
        done = self.done_ids()
        sebelum: set[str] = set()
        for s in self.steps:
            # Ketergantungan ke langkah di belakangnya diabaikan (rencana yang lolos tanpa
            # diperbaiki): urutan dokumen lebih bisa dipercaya daripada panah yang terbalik.
            if s.status == "pending" and all(a in done for a in s.after if a in sebelum):
                return s
            sebelum.add(s.id)
        return next((s for s in self.steps if s.status != "completed"), None)

    def progress(self) -> tuple[int, int]:
        return len(self.done_ids()), len(self.steps)

    def questions(self) -> list[str]:
        return _bullets(self.sections.get("pertanyaan", ""))

    def files(self) -> set[str]:
        """Semua path yang disebut rencana: kolom File, plus file di perintah Verifikasi."""
        hasil = {norm_path(f.path) for s in self.steps for f in s.files}
        for s in self.steps:
            for tok in re.findall(r"[\w./-]+\.[A-Za-z0-9]{1,6}\b", s.verify):
                hasil.add(norm_path(tok))
        return {p for p in hasil if p}


def norm_path(path: str) -> str:
    p = str(path or "").strip().strip("`'\"")
    p = re.sub(r":\d+(?:[-–]\d+)?$", "", p)   # file.py:12 / file.py:12-30
    p = os.path.normpath(p) if p else ""
    return "" if p == "." else p.removeprefix("./")


def _bullets(text: str) -> list[str]:
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"^\s*(?:[-*]|\d+[.)])\s+(?:\[[ xX]\]\s*)?(.+)$", line)
        if m and m.group(1).strip().lower() not in _NONE_VALUES:
            out.append(m.group(1).strip())
    return out


def _canon_section(name: str) -> str:
    low = re.sub(r"[*`:]", "", name).strip().lower()
    for canon, aliases in _SECTION_ALIASES.items():
        if low in aliases:
            return canon
    return low


def _parse_files(value: str) -> list[PlanFile]:
    if value.strip().lower() in _NONE_VALUES:
        return []
    hasil: list[PlanFile] = []
    for item in re.split(r"[,;]\s*(?![^()]*\))", value):
        item = item.strip()
        if not item or item.lower() in _NONE_VALUES:
            continue
        kode = re.search(r"`([^`]+)`", item)
        path = kode.group(1) if kode else item.split()[0]
        low = item.lower()
        kind = "ubah"
        if re.search(r"\((?:baru|new|buat)\)", low):
            kind = "baru"
        elif re.search(r"\((?:hapus|delete|remove)\)", low):
            kind = "hapus"
        path = norm_path(path)
        if path:
            hasil.append(PlanFile(path, kind))
    return hasil


def parse(text: str) -> Plan:
    plan = Plan()
    section = ""
    sections: dict[str, list[str]] = {}
    step: PlanStep | None = None
    last_field = ""

    for line in (text or "").splitlines():
        if not plan.title:
            m = re.match(r"^#\s+(?:Rencana:\s*)?(.+?)\s*$", line)
            if m:
                plan.title = m.group(1)
                continue

        m = _STEP_RE.match(line)
        if m:
            step = PlanStep(
                id=f"L{int(m.group('num'))}",
                title=m.group("title").strip() or f"Langkah {m.group('num')}",
                status=_ICON_STATUS.get(m.group("box") or "", "pending"),
            )
            plan.steps.append(step)
            last_field = ""
            continue

        m = _SECTION_RE.match(line)
        if m:
            section = _canon_section(m.group("name"))
            sections.setdefault(section, [])
            step = None
            continue

        if step is not None:
            fm = _FIELD_RE.match(line)
            key = fm and _KEY_TO_FIELD.get(fm.group("key").strip().lower())
            if key:
                val = fm.group("val").strip().rstrip("*").strip()
                step.present.add(key)
                last_field = key
                _set_field(step, key, val)
            elif last_field and line.startswith(("  ", "\t")) and line.strip():
                # Lanjutan nilai field yang ditulis multi-baris.
                _set_field(step, last_field, line.strip(), append=True)
            continue

        sections.setdefault(section, []).append(line)

    plan.sections = {k: "\n".join(v).strip() for k, v in sections.items()}
    return plan


def _set_field(step: PlanStep, key: str, val: str, append: bool = False) -> None:
    if key == "files":
        step.files.extend(_parse_files(val))
    elif key == "after":
        step.after.extend(f"L{n}" for n in re.findall(r"L?(\d+)", val, flags=re.I)
                          if val.strip().lower() not in _NONE_VALUES)
    else:
        lama = getattr(step, key)
        setattr(step, key, f"{lama} {val}".strip() if append else val)


def looks_like_plan(text: str) -> bool:
    """Balasan ini rencana, atau sekadar jawaban percakapan di dalam plan mode?"""
    plan = parse(text)
    if plan.steps:
        return True
    dikenal = {s for s in plan.sections if s in _SECTION_ALIASES}
    return len(dikenal) >= 2


def validate(plan: Plan, workspace: str = "") -> list[str]:
    """
    Kekurangan yang membuat rencana tidak bisa dieksekusi dengan tepat.

    Hanya hal yang terbukti mekanis — tidak ada penilaian "kurang detail". Tuduhan
    palsu di sini memicu putaran perbaikan yang sia-sia (kontrak nol-tuduhan-palsu,
    lihat tools/claim_gate.py).
    """
    issues: list[str] = []
    if not plan.goal:
        issues.append("Bagian `## Tujuan` tidak ada atau kosong.")
    if not plan.steps:
        issues.append("Tidak ada langkah berformat `### [ ] L1. Judul` di bawah `## Langkah`.")
        return issues

    ids = [s.id for s in plan.steps]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        issues.append(f"ID langkah {dup} dipakai lebih dari sekali.")

    nama = {"files": "File", "change": "Ubah", "done_when": "Selesai bila", "verify": "Verifikasi"}
    for s in plan.steps:
        kurang = [label for key, label in nama.items()
                  if key not in s.present or (key != "files" and not getattr(s, key).strip())]
        if kurang:
            issues.append(f"{s.id} belum punya: " + ", ".join(kurang) + ".")
        urutan = {sid: i for i, sid in enumerate(ids)}
        for a in s.after:
            if a not in ids:
                issues.append(f"{s.id} bergantung pada {a}, padahal langkah itu tidak ada.")
            elif urutan[a] >= urutan[s.id]:
                # Terukur 2 Des 2026 (nemotron-3-ultra): "Setelah: L2" ditulis di L1 dengan
                # arti "langkah berikutnya L2" → rantai terbalik, eksekusi mulai dari L3.
                issues.append(
                    f"{s.id} bergantung pada {a}, padahal {a} urutannya tidak sebelum {s.id}. "
                    f"`Bergantung pada` berarti langkah yang harus SELESAI lebih dulu, bukan "
                    f"langkah berikutnya — hapus atau perbaiki."
                )
        if workspace:
            for f in s.files:
                if any(ch in f.path for ch in "*?<>{}"):
                    continue
                ada = os.path.exists(os.path.join(workspace, f.path))
                if f.kind in ("ubah", "hapus") and not ada:
                    issues.append(
                        f"{s.id}: `{f.path}` tidak ada di workspace. Perbaiki path-nya, atau "
                        f"tandai `(baru)` bila memang file baru."
                    )
    return issues


def set_status(text: str, sid: str, status: str) -> str:
    """Mengganti kotak centang di judul langkah `sid` tanpa menyentuh baris lain."""
    icon = STATUS_ICON.get(status, "[ ]")
    out = []
    for line in text.splitlines(keepends=True):
        m = _STEP_RE.match(line.rstrip("\n"))
        if m and f"L{int(m.group('num'))}" == sid.upper():
            judul = m.group("title").strip()
            akhir = "\n" if line.endswith("\n") else ""
            line = f"{m.group('hashes')} {icon} {sid.upper()}. {judul}{akhir}"
        out.append(line)
    return "".join(out)


def render_step(s: PlanStep, indent: str = "   ") -> str:
    baris = [f"{s.id}. {s.title}  {STATUS_ICON.get(s.status, '[ ]')}"]
    baris.append(f"{indent}File: {s.files_text()}")
    if s.change:
        baris.append(f"{indent}Ubah: {s.change}")
    if s.done_when:
        baris.append(f"{indent}Selesai bila: {s.done_when}")
    if s.verify:
        baris.append(f"{indent}Verifikasi: {s.verify}")
    if s.after:
        baris.append(f"{indent}Bergantung pada: {', '.join(s.after)}")
    return "\n".join(baris)


def render_brief(plan: Plan) -> str:
    """Ringkasan yang bisa dieksekusi: tujuan, keputusan, seluruh langkah, kriteria selesai."""
    bagian = []
    if plan.goal:
        bagian += ["Tujuan:", plan.goal[:800], ""]
    if plan.sections.get("keputusan"):
        bagian += ["Keputusan & asumsi (sudah disetujui, jangan diganti diam-diam):",
                   plan.sections["keputusan"][:1500], ""]
    if plan.sections.get("analisa"):
        bagian += ["Analisa kode saat ini (bukti file:baris):",
                   plan.sections["analisa"][:2500], ""]
    bagian.append("Langkah:")
    bagian += [render_step(s) for s in plan.steps]
    kriteria = _bullets(plan.sections.get("kriteria", ""))
    if kriteria:
        bagian += ["", "Kriteria selesai keseluruhan:"] + [f"  - {k}" for k in kriteria]
    luar = _bullets(plan.sections.get("luar", ""))
    if luar:
        bagian += ["", "Di luar cakupan (JANGAN dikerjakan):"] + [f"  - {k}" for k in luar]
    return "\n".join(bagian)


# ------------------------------------------------------------------ rencana aktif

class PlanState:
    """
    Rencana yang sedang dieksekusi. Dipakai bersama oleh CLI (memuat & menyimpan
    progres ke dokumen) dan agent (papan status & catatan file di luar rencana).
    """

    def __init__(self):
        self.clear()

    def clear(self) -> None:
        self.path = ""
        self.plan: Plan | None = None

    @property
    def active(self) -> bool:
        return self.plan is not None and bool(self.plan.steps)

    def load(self, path: str) -> Plan:
        with open(path, "r", encoding="utf-8") as f:
            self.plan = parse(f.read())
        self.path = path
        return self.plan

    def todo_items(self) -> list[dict]:
        if not self.plan:
            return []
        return [{"content": f"{s.id}. {s.title}", "status": s.status} for s in self.plan.steps]

    def sync_from_todos(self, items: list[dict]) -> list[str]:
        """
        Menyalin status `todo_write` (item berawalan `L<n>`) ke dokumen rencana.
        Mengembalikan ID langkah yang statusnya berubah.
        """
        if not self.active:
            return []
        berubah = []
        for item in items or []:
            m = re.match(r"^\s*\[?\s*L(\d+)\b", str(item.get("content", "")), flags=re.I)
            if not m:
                continue
            s = self.plan.step(f"L{int(m.group(1))}")
            status = item.get("status")
            if s and status in STATUS_ICON and s.status != status:
                s.status = status
                berubah.append(s.id)
        if berubah and self.path:
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    teks = f.read()
                for sid in berubah:
                    teks = set_status(teks, sid, self.plan.step(sid).status)
                with open(self.path, "w", encoding="utf-8") as f:
                    f.write(teks)
            except OSError:
                pass
        return berubah

    def in_plan(self, path: str) -> bool:
        if not self.active:
            return True
        p = norm_path(path)
        if self.path and os.path.basename(p) == os.path.basename(self.path):
            return True
        return any(p == f or p.endswith("/" + f) or f.endswith("/" + p) for f in self.plan.files())

    def scope_note(self, path: str) -> str:
        """Catatan (bukan penolakan) saat file yang diubah tidak disebut rencana."""
        if not path or self.in_plan(path):
            return ""
        aktif = self.plan.next_step()
        kembali = f" Langkah aktif: {aktif.id}. {aktif.title} ({aktif.files_text()})." if aktif else ""
        return (
            f"\n\n[RENCANA] `{norm_path(path)}` tidak tercantum di kolom File langkah mana pun. "
            f"Kalau memang perlu (mis. file test atau import pendukung), lanjutkan dan sebutkan "
            f"alasannya di laporan akhir. Kalau tidak, kembali ke rencana.{kembali}"
        )

    def board(self, workspace_path: str = "") -> str:
        """Blok papan status: progres dan detail langkah aktif."""
        if not self.active:
            return ""
        selesai, total = self.plan.progress()
        try:
            shown = os.path.relpath(self.path, workspace_path) if workspace_path else self.path
        except ValueError:
            shown = self.path
        baris = [f"Rencana disetujui: {shown} ({selesai}/{total} langkah selesai)"]
        aktif = self.plan.next_step()
        if aktif:
            baris.append("Langkah aktif:")
            baris.append(render_step(aktif, indent="  "))
            baris.append(
                f"Tandai lewat todo_write dengan awalan '{aktif.id}.': in_progress saat mulai, "
                f"completed hanya setelah Verifikasi-nya lulus."
            )
        else:
            baris.append("Semua langkah selesai — cek Kriteria selesai lalu laporkan.")
        return "\n".join(baris)


state = PlanState()
