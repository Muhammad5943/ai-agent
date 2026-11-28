"""
Gerbang klaim runtime untuk jawaban analisa/review (revisi #6, langkah 2; eval s19).

Kenapa ada: di s19 ("review sebelum merge, jangan ubah kodenya") 4 dari 6 run NIM yang
gagal menuduh bug yang tidak ada dengan yakin — "`Math.min(NaN, 100)` → `NaN`, LIMIT
NaN error SQLite" — padahal di kode tertulis `Math.min(Number(x) || 20, 100)`, dan
`|| 20` dievaluasi lebih dulu. Tidak satu pun run menjalankan apa pun (tested=False,
3–5 tool). Satu `node -e` dengan ekspresi persis dari kode sudah cukup membantahnya.

Kontrak nol-tuduhan-palsu yang berlaku di jalur bug (lihat bug_hunt / code_check) belum
berlaku untuk review. Gerbang ini menutup celah itu secara mekanis dan murah:

- Hanya bila jawaban akhir memuat KLAIM EVALUASI yang konkret: potongan kode di backtick
  yang dinyatakan menghasilkan nilai anomali (`expr` → `NaN`/`undefined`/`null`/
  `TypeError`…). Ini bentuk klaim yang bisa dibuktikan atau dibantah dengan satu
  perintah, dan bentuk yang muncul di semua tuduhan salah s19.
- Hanya bila di giliran itu belum ada satu pun eksekusi kode (TESTING_TOOLS).
- Hanya mode analyze/chat yang tidak mengubah file. Mode yang mengedit sudah dijaga
  gerbang verifikasi E/E2.
- Sekali per giliran, tidak memblokir: model yang tidak sanggup memverifikasi tetap
  boleh menjawab, tapi diminta menandai klaimnya sebagai dugaan.
"""

from __future__ import annotations

import re

# Sisi kiri klaim: potongan kode yang bisa dievaluasi. Wajib memuat pemanggilan atau
# operator — `status` → `'paid'` adalah penjelasan nilai variabel, bukan klaim evaluasi.
_CODE = r"`([^`\n]{2,160})`"
_ARROW = (r"(?:→|->|=>|⇒|={1,3}|menghasilkan|bernilai|menjadi|jadi|mengembalikan|"
          r"returns?|evaluates\s+to|gives|yields)")
# Dicocokkan TUMPANG-TINDIH (lookahead): klaim sering ditulis berantai —
# "`?limit=abc` → `Number('abc')` = `NaN` → `NaN || 20` = `20` → `Math.min(NaN, 100)` = `NaN`".
# Pencocokan biasa memakan `Math.min(NaN, 100)` sebagai NILAI pasangan `20` → …, sehingga
# klaim terakhirnya tak pernah terlihat (eval s19 Ultra #2, 28 Nov, gerbang diam).
_CLAIM = re.compile(r"(?=" + _CODE + r"\s*\**\s*" + _ARROW + r"\s*\**\s*`([^`\n]{1,80})`)", re.I)
_EVALUABLE = re.compile(r"\w\s*\(|[+\-*/%]|\|\||&&|\?\?|[<>]=?|!==?|==|\[\s*\S")
# Sisi kanan: hanya nilai ANOMALI — bentuk tuduhan bug ("jadi NaN", "undefined", "throw
# TypeError"). Disaring karena klaim evaluasi biasa ("`config('roles.grants')` → array")
# adalah penelusuran yang sah: diukur 28 Nov 2026 pada 31 jawaban s07/s08/s18/s19/s20,
# tanpa saringan ini gerbang menyala di 7/7 s18 yang sudah lulus; dengan saringan, hanya
# di s19 (4 run, 3 di antaranya tuduhan salah).
_ANOMALY = re.compile(
    r"^-?(?:NaN|nan|undefined|null|None|nil|-?Infinity|-?inf|"
    r"\w*(?:Error|Exception)\b.*|error|crash|throws?\b.*)$", re.I)

MAX_LISTED = 6

# Pencarian baris sumber. Eval s19 28 Nov (run #1 dengan gerbang versi pertama): Ultra
# menjalankan `node -e "Math.min(NaN, 100)"` — POTONGAN yang tidak pernah ada di kode — lalu
# melaporkan tuduhannya sebagai "terbukti". Instruksi "salin persis" tidak cukup; gerbang
# sendiri yang harus menunjukkan baris aslinya.
_SOURCE_EXTS = {".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx", ".vue", ".py", ".php", ".rb", ".go",
                ".java", ".kt", ".dart", ".rs"}
_SKIP_DIRS = {"node_modules", "vendor", ".git", "dist", "build", "__pycache__", ".venv", "venv",
              ".next", ".nuxt", "coverage", ".ajbot"}
_MAX_FILES = 400
_MAX_BYTES = 200_000
_CALLEE = re.compile(r"[A-Za-z_$][\w$]*(?:\s*(?:\.|->|::)\s*[A-Za-z_$][\w$]*)*\s*\(")


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _source_lines(workspace: str):
    import os
    seen = 0
    for root, dirs, files in os.walk(workspace):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        for name in sorted(files):
            if os.path.splitext(name)[1] not in _SOURCE_EXTS:
                continue
            path = os.path.join(root, name)
            try:
                if os.path.getsize(path) > _MAX_BYTES:
                    continue
                with open(path, encoding="utf-8", errors="ignore") as f:
                    lines = f.read().splitlines()
            except OSError:
                continue
            seen += 1
            if seen > _MAX_FILES:
                return
            rel = os.path.relpath(path, workspace)
            for i, line in enumerate(lines, 1):
                yield rel, i, line


def locate(claims: list[str], workspace: str | None) -> dict[str, list[str]]:
    """
    Untuk tiap klaim yang ekspresinya TIDAK ada apa adanya di kode, baris sumber yang
    memanggil fungsi yang sama (`file:baris: isi`, maks 2). Klaim yang ekspresinya memang
    tertulis di kode tidak dimasukkan — tidak ada yang perlu dikoreksi dari sisi rujukan.
    """
    if not workspace or not claims:
        return {}
    wanted: dict[str, tuple[str, str]] = {}
    for claim in claims:
        expr = claim.split("` → `", 1)[0].lstrip("`")
        m = _CALLEE.search(expr)
        if m:
            wanted[claim] = (_squash(expr), _squash(m.group(0)))
    if not wanted:
        return {}
    present: set[str] = set()
    hits: dict[str, list[str]] = {c: [] for c in wanted}
    for rel, no, line in _source_lines(workspace):
        flat = _squash(line)
        for claim, (expr, callee) in wanted.items():
            if expr in flat:
                present.add(claim)
            elif callee in flat and len(hits[claim]) < 2:
                hits[claim].append(f"{rel}:{no}: {line.strip()[:160]}")
    return {c: h for c, h in hits.items() if c not in present and h}


def runtime_claims(text: str) -> list[str]:
    """Klaim evaluasi konkret di jawaban, dalam urutan muncul, tanpa duplikat."""
    found: list[str] = []
    for m in _CLAIM.finditer(text or ""):
        expr, value = m.group(1).strip(), m.group(2).strip()
        if not _EVALUABLE.search(expr) or expr == value or not _ANOMALY.match(value):
            continue
        claim = f"`{expr}` → `{value}`"
        if claim not in found:
            found.append(claim)
    return found


def should_nudge(mode: str, mutated: bool, executed: bool, text: str,
                 workspace: str | None = None) -> tuple[list[str], dict[str, list[str]]]:
    """
    (klaim yang perlu dibuktikan, klaim ⚠ beserta baris aslinya), atau ([], {}).

    Sudah ada eksekusi di giliran ini → hanya klaim ⚠ (ekspresinya tak tertulis di kode)
    yang dikejar. Eval s19 28 Nov (super-vl #2): agent menjalankan satu perintah soal offset,
    lalu menulis "`Math.min(NaN, 100)` = `NaN` → query rusak" tanpa pernah mengujinya —
    syarat "belum ada eksekusi" membuat gerbang diam.
    """
    if mutated or mode not in ("analyze", "chat"):
        return [], {}
    claims = runtime_claims(text)
    flagged = locate(claims, workspace) if claims else {}
    if executed:
        claims = [c for c in claims if c in flagged]
    return claims, flagged


def nudge(claims: list[str], sources: dict[str, list[str]] | None = None) -> str:
    sources = sources or {}
    rows = []
    for c in claims[:MAX_LISTED]:
        rows.append(f"- {c}")
        if c in sources:
            expr = c.split("` → `", 1)[0] + "`"
            rows.append(f"  ⚠ Ekspresi {expr} TIDAK tertulis di kode. Yang tertulis:")
            rows.extend(f"    {s}" for s in sources[c])
    listed = "\n".join(rows)
    more = f"\n- … dan {len(claims) - MAX_LISTED} lainnya" if len(claims) > MAX_LISTED else ""
    warn = (
        "\nKlaim bertanda ⚠ mengevaluasi potongan yang Anda susun sendiri, bukan kode user. "
        "Menjalankan potongan itu TIDAK membuktikan apa pun: yang harus dijalankan adalah baris "
        "aslinya di atas (operator di sekitarnya — `||`, `??`, default, guard — ikut dievaluasi "
        "lebih dulu), dengan input konkret yang Anda tuduhkan. Contoh bentuknya: "
        "`node -e \"const <variabel yang dipakai baris itu> = <input tuduhan>; "
        "const v = <ruas kanan baris itu>; console.log(v)\"`.\n"
        if sources else ""
    )
    return (
        "[SISTEM] Jawaban Anda menyatakan hasil evaluasi kode secara pasti, tetapi di giliran "
        "ini belum ada satu pun kode yang dijalankan:\n"
        f"{listed}{more}\n{warn}\n"
        "Tuduhan bug yang salah lebih mahal daripada bug yang terlewat: user akan 'memperbaiki' "
        "kode yang sudah benar. Sebelum melaporkan, buktikan tiap klaim dengan "
        "`run_terminal_command` (`node -e \"console.log(...)\"` untuk JS/TS, "
        "`python3 -c \"print(...)\"` untuk Python, `php -r` untuk PHP, `jshell` atau "
        "`java /tmp/Cek.java` untuk Java, `dart run /tmp/cek.dart` untuk Dart; Rust: test kecil "
        "di crate salinan di /tmp). Salin ekspresinya "
        "PERSIS dari baris kode yang Anda rujuk — lengkap dengan fallback/operator di sekitarnya, "
        "bukan potongan bagiannya — dan isi dengan input konkret yang Anda tuduhkan "
        "(mis. `'abc'`, `''`, `undefined`).\n"
        "Lalu tulis ulang jawabannya: temuan yang terbantah dibuang atau dikoreksi, yang "
        "terbukti boleh menyertakan output perintahnya. Jangan mengubah file apa pun — "
        "termasuk lewat `npm install`, migrasi, atau me-require modul yang membuka DB; cukup "
        "ekspresi murni dengan data tiruan. Kalau "
        "sebuah klaim memang tidak bisa dijalankan, tandai sebagai dugaan, bukan fakta."
    )


# --- Tahap 2: klaim ⚠ yang bertahan setelah dorongan pertama ---------------------------
# Eval s19 28 Nov (gerbang v2, Ultra #1): setelah dorongan, agent MENJALANKAN baris aslinya
# — `Math.min(Number('abc') || 20, 100)` → 20 — tetapi jawaban akhirnya tetap memuat
# "`Math.min(NaN, 100)` → `NaN`". Verifikasinya benar, penulisan ulangnya tidak. Tahap 2
# menyodorkan output perintah agent sendiri di samping klaim yang dibantahnya. Sekali.

def terminal_runs(history: list[dict]) -> list[tuple[str, str]]:
    """(perintah, output) dari run_terminal_command di riwayat giliran ini, berurutan."""
    import json
    commands: dict[str, str] = {}
    runs: list[tuple[str, str]] = []
    for msg in history:
        for tc in msg.get("tool_calls") or []:
            if tc.get("name") != "run_terminal_command":
                continue
            args = tc.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            commands[tc.get("id") or ""] = str((args or {}).get("command") or "")
        if msg.get("role") == "tool" and msg.get("tool_call_id") in commands:
            runs.append((commands[msg["tool_call_id"]], str(msg.get("content") or "")))
    return runs


def stale(claims_now: list[str], flagged: dict[str, list[str]]) -> list[str]:
    return [c for c in claims_now if c in flagged]


def stale_nudge(claims: list[str], flagged: dict[str, list[str]],
                runs: list[tuple[str, str]]) -> str:
    rows = []
    for c in claims[:MAX_LISTED]:
        rows.append(f"- {c}")
        rows.extend(f"    kode: {s}" for s in flagged.get(c, []))
        expr = _squash(c.split("` → `", 1)[0].lstrip("`"))
        m = _CALLEE.search(c.split("` → `", 1)[0].lstrip("`"))
        callee = _squash(m.group(0)) if m else ""
        shown = 0
        for cmd, out in runs:
            flat = _squash(cmd)
            if callee and callee in flat and expr not in flat and shown < 2:
                rows.append(f"    Anda menjalankan: {cmd.strip()[:200]}")
                rows.append(f"    hasilnya: {out.strip()[:200]}")
                shown += 1
    return (
        "[SISTEM] Jawaban Anda masih memuat klaim yang ekspresinya TIDAK tertulis di kode:\n"
        + "\n".join(rows) + "\n\n"
        "Bandingkan dengan hasil perintah Anda sendiri di atas. Kalau baris aslinya tidak "
        "menghasilkan nilai yang Anda klaim, temuan itu BUKAN bug: hapus dari daftar (atau "
        "turunkan jadi catatan gaya dengan menyebut hasil sebenarnya), dan jangan menyisakan "
        "kalimat klaim lamanya. Tulis ulang jawaban lengkap. Jangan mengubah file apa pun."
    )


# --- Review tanpa jejak: install ditolak di giliran analisa -------------------------------
# Eval s19 28 Nov: super-vl `npm install` di tengah review "jangan ubah kodenya" (menulis
# package-lock.json) — dua kali, di dua versi skill. Larangan panjang di skill memang
# menghentikannya, tapi juga menurunkan recall super-vl dari 3 ke 1 bug di ketiga run.
# Jadi larangan dipindah ke sini: mekanis, tanpa biaya prompt.
_INSTALL = re.compile(
    r"\b(?:npm|pnpm|bun)\s+(?:install|i|add|ci)\b|\byarn(?:\s+(?:install|add))?\s*(?:$|&&|;|\|)|"
    r"\bcomposer\s+(?:install|require|update)\b|\b(?:pip3?|python3?\s+-m\s+pip)\s+install\b|"
    r"\b(?:flutter|dart)\s+pub\s+(?:add|upgrade)\b|\bcargo\s+(?:add|install|update)\b",
    re.I | re.M)
_ASKS_INSTALL = re.compile(r"\b(install|instal|pasang)\w*", re.I)


def install_block(mode_initial: str, tool_name: str, args: dict, user_text: str) -> str:
    if mode_initial != "analyze" or tool_name != "run_terminal_command":
        return ""
    cmd = str((args or {}).get("command") or "")
    if not _INSTALL.search(cmd) or _ASKS_INSTALL.search(user_text or ""):
        return ""
    return (
        "[DITOLAK] Ini permintaan analisa/review: memasang dependency menulis lockfile dan "
        "folder vendor di repo user. Buktikan perilaku dengan ekspresi murni dan data tiruan "
        "(`node -e`, `python3 -c`, `php -r`, `jshell`, atau file sementara di /tmp untuk "
        "Java/Dart) — salin baris yang dirujuk, ganti pemanggilan DB/"
        "modul luar dengan nilai tiruan. Klaim yang benar-benar butuh aplikasi utuh tulis sebagai "
        "dugaan beserta cara user membuktikannya."
    )
