"""
Sistem skill: playbook markdown yang disuntikkan ke system prompt saat relevan.

Alasan bentuknya begini: instruksi inti di `core/prompts.py` harus tetap pendek supaya
model kecil tidak kehilangan fokus, tetapi pengetahuan prosedural yang membuat agent
benar-benar teliti (cara debugging berdisiplin, cara menilai kualitas kode) itu panjang.
Skill menyelesaikan ketegangan itu: teks panjang hanya ikut dikirim ketika permintaan
user memang menyentuh topiknya.

Skill dimuat dari dua tempat:
  1. `skills/*.md` di samping kode AJ-Bot (bawaan)
  2. `<workspace>/.ajbot/skills/*.md` (milik proyek user, menimpa yang bawaan bila senama)

Format file:

    ---
    name: debugging
    description: Playbook mencari akar masalah
    triggers: bug, error, traceback, gagal
    always: false
    ---

    (isi playbook dalam markdown)
"""

import os
import re

# Total karakter skill BARU yang boleh masuk ke prompt dalam satu giliran. Model lokal
# kecil mudah kehilangan fokus kalau prompt-nya membengkak, jadi ada batas keras. Skill
# yang tidak muat tidak hilang: ia dikirim di giliran berikutnya (lihat select_skills).
DEFAULT_SKILL_BUDGET = 16_000

BUILTIN_SKILL_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills"
)
PROJECT_SKILL_SUBDIR = os.path.join(".ajbot", "skills")


class Skill:
    def __init__(self, name: str, description: str, triggers: list[str],
                 always: bool, body: str, path: str, min_hits: int = 1):
        self.name = name
        # Skill dengan trigger umum ("api", "checkout") butuh >1 kecocokan supaya tidak
        # ikut hanya karena satu kata kebetulan muncul (mis. "tombol checkout terpotong").
        self.min_hits = max(1, min_hits)
        self.description = description
        self.triggers = triggers
        self.always = always
        self.body = body
        self.path = path

    def __repr__(self) -> str:  # bantu debugging
        return f"<Skill {self.name} ({len(self.body)} char, {len(self.triggers)} trigger)>"

    def score(self, text: str) -> int:
        """Berapa banyak trigger yang muncul di teks. 0 berarti tidak relevan."""
        if not text:
            return 0
        lowered = text.lower()
        hits = 0
        for trigger in self.triggers:
            trigger = trigger.strip().lower()
            if not trigger:
                continue
            # Frasa dan kata panjang dicocokkan sebagai substring: bahasa Indonesia
            # menempeli awalan/akhiran ("mengoptimalkan", "seoptimal", "errornya"),
            # dan pencocokan kata utuh akan melewatkan semua bentuk itu. Kata pendek
            # tetap butuh batas kata supaya tidak salah kena.
            if " " in trigger or len(trigger) >= 6:
                if trigger in lowered:
                    hits += 1
            elif re.search(rf"(?<![\w-]){re.escape(trigger)}(?![\w-])", lowered):
                hits += 1
        return hits


def _parse_front_matter(raw: str) -> tuple[dict[str, str], str]:
    """Memisahkan front matter sederhana (key: value) dari isi."""
    if not raw.startswith("---"):
        return {}, raw
    lines = raw.splitlines()
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, raw

    meta: dict[str, str] | None = None
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if sep:
            if meta is None:
                meta = {}
            meta[key.strip().lower()] = value.strip()
    return meta or {}, "\n".join(lines[end + 1:]).strip()


def _load_dir(directory: str) -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    if not os.path.isdir(directory):
        return skills
    try:
        entries = sorted(os.listdir(directory))
    except OSError:
        return skills

    for fname in entries:
        if not fname.lower().endswith((".md", ".markdown")):
            continue
        path = os.path.join(directory, fname)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read()
        except OSError:
            continue

        meta, body = _parse_front_matter(raw)
        if not body.strip():
            continue
        name = (meta.get("name") or os.path.splitext(fname)[0]).strip()
        triggers = [t for t in re.split(r"[,;]", meta.get("triggers", "")) if t.strip()]
        always = meta.get("always", "").strip().lower() in ("true", "yes", "1", "ya")
        try:
            min_hits = int(meta.get("min_hits", "1").strip() or 1)
        except ValueError:
            min_hits = 1
        skills[name] = Skill(
            name=name,
            description=meta.get("description", "").strip(),
            triggers=triggers,
            always=always,
            body=body.strip(),
            path=path,
            min_hits=min_hits,
        )
    return skills


def load_skills(workspace_path: str = "") -> list[Skill]:
    """Semua skill yang tersedia; skill proyek menimpa skill bawaan yang senama."""
    merged = _load_dir(BUILTIN_SKILL_DIR)
    if workspace_path:
        project_dir = os.path.join(
            os.path.abspath(os.path.expanduser(workspace_path)), PROJECT_SKILL_SUBDIR
        )
        merged.update(_load_dir(project_dir))
    return sorted(merged.values(), key=lambda s: s.name)


def select_skills(skills: list[Skill], text: str, forced: set[str] | None = None,
                  budget: int = DEFAULT_SKILL_BUDGET,
                  already_sent: set[str] | None = None,
                  dropped: list[Skill] | None = None) -> list[Skill]:
    """
    Memilih skill yang relevan untuk satu permintaan user.

    Urutan prioritas: skill yang dipaksa user (`/skill <nama>`), lalu skill yang
    trigger-nya cocok (paling banyak cocok lebih dulu), lalu skill `always`. Skill
    `always` sengaja di belakang: ia berlaku umum, sedangkan skill ber-trigger adalah
    yang benar-benar diminta permintaan ini — dengan urutan sebaliknya dua skill
    `always` bawaan (≈9,7k) menghabiskan anggaran dan playbook yang relevan terbuang.

    already_sent: nama skill yang teksnya sudah ada di riwayat sesi. Tetap ikut
        terpilih, tetapi tidak memakan anggaran — anggaran hanya membatasi teks BARU
        yang masuk ke prompt giliran ini.
    dropped: bila diisi, skill yang tidak muat anggaran ditambahkan ke sini supaya
        pemanggil bisa memberitahu user. Skill itu belum tercatat terkirim, jadi akan
        ikut di giliran berikutnya selama masih relevan.
    """
    forced = {f.lower() for f in (forced or set())}
    already_sent = already_sent or set()
    scored: list[tuple[int, int, Skill]] = []
    for skill in skills:
        hits = skill.score(text)
        if skill.name.lower() in forced:
            rank = 3
            hits = 99
        elif skill.always:
            rank = 1
        elif hits >= skill.min_hits:
            rank = 2
        else:
            continue
        scored.append((rank, hits, skill))

    scored.sort(key=lambda item: (-item[0], -item[1], item[2].name))

    chosen: list[Skill] = []
    used = 0
    for _, _, skill in scored:
        if skill.name in already_sent:
            chosen.append(skill)
            continue
        if used and used + len(skill.body) > budget:
            if dropped is not None:
                dropped.append(skill)
            continue
        chosen.append(skill)
        used += len(skill.body)
    return chosen


# Penanda awal blok skill. Blok ini dikirim sebagai pesan tersendiri di akhir
# percakapan (lihat CodingAgent.run), jadi pemanggil butuh cara mengenalinya —
# mis. supaya teks skill tidak ikut dihitung saat memilih skill giliran berikutnya.
SKILL_BLOCK_HEADER = "## Skill aktif"


def render_skills(skills: list[Skill]) -> str:
    """Blok teks siap dikirim sebagai konteks tambahan untuk satu giliran."""
    if not skills:
        return ""
    parts = [
        SKILL_BLOCK_HEADER,
        "",
        "Playbook berikut dimuat karena relevan dengan permintaan user. Ikuti prosedurnya; "
        "kalau bertentangan dengan kebiasaan Anda, prosedur di sini yang menang.",
    ]
    for skill in skills:
        parts.append("")
        parts.append(f"### Skill: {skill.name}")
        if skill.description:
            parts.append(f"*{skill.description}*")
        parts.append("")
        parts.append(skill.body)
    return "\n".join(parts)
