"""
Second opinion dari model lain (Qwen3.8-27B di Groq Free Plan) atas perubahan kode
yang baru dibuat agent.

Kenapa bentuknya begini, bukan Qwen sebagai tingkat di rantai model:
Free Plan Groq membatasi 8.000 token per request (prompt + max_tokens), sedangkan satu
request agent ±18.900 token — selalu 413. Request review di sini hanya berisi permintaan
user, akar masalah dari fix_plan, dan diff file yang diubah (dibatasi ±4.000 token),
tanpa system prompt agent dan skema tool, jadi muat dan tetap gratis (1.000 RPD).

Kontrak presisi (lihat lapisan deteksi bug — nol tuduhan palsu):
- Temuan Qwen BUKAN putusan. Ia diserahkan ke model utama sebagai masukan yang wajib
  diperiksa ke kode, tidak pernah memblokir giliran, dan hanya sekali per giliran.
- Sebelum diserahkan, setiap temuan disaring mekanis: file-nya harus salah satu file yang
  diubah giliran ini, dan `quote` harus benar-benar ada di isi file SEKARANG. Temuan yang
  mengutip kode karangan dibuang — bentuk halusinasi reviewer yang paling sering.
- Semua kegagalan (tanpa key, 413/429, timeout, JSON rusak) = diam. Second opinion yang
  gagal tidak boleh mengganggu giliran.
"""

from __future__ import annotations

import json
import os
import re
import subprocess

from core.secret_files import is_secret_path

GROQ_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "qwen/qwen3.8-27b"

# Anggaran request: batas Groq 8.000 token MENGHITUNG max_tokens. 14.000 karakter diff
# ≈ 4.000-4.700 token kode; + instruksi ±350 + permintaan user ≤ 400 + output 1.200.
MAX_DIFF_CHARS = 14_000
MAX_USER_CHARS = 1_200
MAX_OUTPUT_TOKENS = 1_200
MAX_CONCERNS = 3
TIMEOUT_S = 45

LOGIC_EXTS = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx", ".vue", ".svelte", ".go", ".rs",
    ".java", ".kt", ".php", ".rb", ".cs", ".c", ".cc", ".cpp", ".swift", ".dart", ".scala",
}

SYSTEM = (
    "You are a senior code reviewer giving a second opinion on a change another coding agent "
    "just made. Report ONLY concrete defects in the changed code that you can point to: wrong "
    "logic, a requirement from the user request that the code does not meet, off-by-one / "
    "boundary errors, unhandled None/empty input that the request implies, broken callers, "
    "resource or late-binding bugs. Do NOT report style, naming, missing comments, missing "
    "tests, or speculation about code you cannot see. If nothing is clearly wrong, return an "
    "empty list — an empty list is a good answer.\n"
    "Reply with JSON only, no prose:\n"
    '{"concerns":[{"file":"<path as in the diff>","quote":"<ONE line of code copied exactly '
    'from the diff>","issue":"<what is wrong>","why":"<concrete input or scenario that '
    'breaks>"}]}'
)


def model_name() -> str:
    return os.getenv("AJBOT_SECOND_OPINION_MODEL", DEFAULT_MODEL)


def enabled(main_model: str = "") -> bool:
    """Aktif bila ada GROQ_API_KEY dan tidak dimatikan; tidak me-review dirinya sendiri."""
    if os.getenv("AJBOT_SECOND_OPINION", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    if not os.getenv("GROQ_API_KEY"):
        return False
    return (main_model or "") != model_name()


def reviewable(paths) -> list[str]:
    """File logika yang diubah, tanpa file rahasia, urutan stabil."""
    out = []
    for p in sorted(paths or ()):
        if os.path.splitext(p)[1].lower() in LOGIC_EXTS and not is_secret_path(p):
            out.append(p)
    return out


def _git(ws: str, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", ws, *args], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _as_new_file(rel: str, text: str) -> str:
    lines = text.splitlines()
    return f"--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{l}\n" for l in lines)


def collect_diff(ws: str, paths: list[str]) -> str:
    """
    Diff tiap file terhadap git HEAD (pembanding yang sama dengan regression_check);
    file baru/untracked atau repo tanpa git → seluruh isi file sebagai file baru.
    Dipotong per file supaya satu file besar tidak menghabiskan seluruh anggaran.
    """
    if not paths:
        return ""
    in_git = _git(ws, "rev-parse", "--verify", "-q", "HEAD") is not None
    per_file = max(2_000, MAX_DIFF_CHARS // len(paths))
    parts: list[str] = []
    for rel in paths:
        full = os.path.join(ws, rel)
        if not os.path.isfile(full):
            continue
        d = _git(ws, "diff", "--no-color", "--no-ext-diff", "-U3", "HEAD", "--", rel) if in_git else None
        if not d:
            tracked = in_git and _git(ws, "ls-files", "--error-unmatch", "--", rel) is not None
            if tracked:
                continue  # tidak berubah terhadap HEAD (mis. edit dibatalkan)
            try:
                with open(full, encoding="utf-8", errors="replace") as f:
                    d = _as_new_file(rel, f.read())
            except OSError:
                continue
        if len(d) > per_file:
            d = d[:per_file] + "\n... (diff dipotong)\n"
        parts.append(d)
    out = "\n".join(parts)
    return out[:MAX_DIFF_CHARS]


def build_messages(user_text: str, diff: str, root_cause: str = "") -> list[dict]:
    req = " ".join((user_text or "").split())[:MAX_USER_CHARS]
    body = [f"User request: {req}"]
    if root_cause:
        body.append(f"Root cause stated by the agent before editing: {root_cause[:600]}")
    body.append(f"Diff:\n{diff[:MAX_DIFF_CHARS]}")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n\n".join(body)}]


def parse(text: str) -> list[dict]:
    """JSON concerns dari jawaban model; toleran pada pagar ``` dan blok <think>."""
    if not text:
        return []
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []
    items = data.get("concerns") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out = []
    for c in items:
        if isinstance(c, dict) and all(isinstance(c.get(k), str) and c[k].strip() for k in ("file", "quote", "issue")):
            out.append({k: str(c.get(k) or "").strip() for k in ("file", "quote", "issue", "why")})
    return out


def _norm(s: str) -> str:
    return " ".join(s.split())


def verify(concerns: list[dict], ws: str, paths: list[str]) -> list[dict]:
    """
    Buang temuan yang tidak bisa dibuktikan dari kode: file di luar perubahan, atau
    kutipan yang tidak ada di isi file sekarang. Temuan yang lolos diberi nomor baris.
    """
    kept: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for c in concerns:
        target = c["file"].lstrip("./").removeprefix("a/").removeprefix("b/")
        rel = next((p for p in paths if p == target or p.endswith("/" + target)
                    or target.endswith("/" + p)), None)
        if not rel:
            continue
        quote = _norm(c["quote"].lstrip("+- "))
        if len(quote) < 6:
            continue
        try:
            with open(os.path.join(ws, rel), encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        line = next((i for i, l in enumerate(lines, 1) if quote in _norm(l) or
                     (len(_norm(l)) >= 6 and _norm(l) in quote and len(_norm(l)) * 2 >= len(quote))), 0)
        if not line or (rel, line) in seen:
            continue
        seen.add((rel, line))
        kept.append({**c, "file": rel, "line": line})
        if len(kept) >= MAX_CONCERNS:
            break
    return kept


def review(user_text: str, diff: str, root_cause: str = "") -> tuple[list[dict], str]:
    """(temuan mentah, error). Error berisi alasan singkat; temuan kosong bila gagal."""
    try:
        from openai import OpenAI
        client = OpenAI(base_url=GROQ_URL, api_key=os.environ["GROQ_API_KEY"],
                        # Groq membalas 403 untuk User-Agent bawaan beberapa klien Python.
                        default_headers={"User-Agent": "aj-bot"},
                        max_retries=0, timeout=TIMEOUT_S)
        resp = client.chat.completions.create(
            model=model_name(), messages=build_messages(user_text, diff, root_cause),
            temperature=0.1, max_tokens=MAX_OUTPUT_TOKENS,
        )
        return parse(resp.choices[0].message.content or ""), ""
    except Exception as e:  # noqa: BLE001 — second opinion tidak boleh menggagalkan giliran
        status = getattr(e, "status_code", None)
        return [], f"{type(e).__name__}{f' {status}' if status else ''}"


def nudge(concerns: list[dict]) -> str:
    items = "\n".join(
        f"{i}. {c['file']}:{c['line']} — `{c['quote'][:160]}`\n   Masalah: {c['issue']}"
        + (f"\n   Skenario: {c['why']}" if c.get("why") else "")
        for i, c in enumerate(concerns, 1)
    )
    return (
        f"[SISTEM] Second opinion dari model lain ({model_name()}) yang me-review diff Anda. "
        f"Ini BUKAN putusan — reviewer itu hanya melihat diff, bukan seluruh proyek, dan bisa "
        f"salah:\n{items}\n\n"
        "Untuk tiap poin: periksa ke kode sebenarnya (baca bagian terkait, atau jalankan input "
        "dari skenarionya). Perbaiki HANYA bila Anda bisa membuktikan masalahnya nyata, lalu "
        "jalankan ulang verifikasi. Kalau poinnya keliru, jangan ubah kode; cukup sebut satu "
        "kalimat alasannya di jawaban akhir. Jangan menambah fitur atau refactor di luar poin ini."
    )
