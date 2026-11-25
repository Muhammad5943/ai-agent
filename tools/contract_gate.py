"""
Gerbang kontrak & edge case untuk kode baru (revisi #3 F5 §6.2, temuan eval s04 & s12).

Kenapa ada: di s04 ("parse_duration ... dipakai untuk membaca konfigurasi timeout dari
user") Ultra gagal 0/3 setelah F2 — ketiganya SENGAJA menulis `'' -> 0`, persis bug
"timeout 0 detik" yang mau dicegah. Semua run sudah mengeksekusi kodenya (`tested=True`),
jadi gerbang "wajib eksekusi" (rencana awal §6.1) tidak akan menangkapnya: yang salah
bukan absennya eksekusi, tapi keputusan kontrak yang tidak pernah ditimbang. Di s12
("diskon 15% kalau qty 10 atau lebih") agent hanya menguji qty 10 dan 5, bukan batas 9/10.

Aturannya:
- Hanya untuk mode generate yang MENGUBAH file logika (bukan CSS/HTML/markdown), dan hanya
  bila permintaan memuat sinyal kontrak yang bisa dideteksi secara mekanis:
    (a) ambang angka ("10 atau lebih", "minimal 3", ">= 100") -> uji n-1, n, n+1;
    (b) input dari luar (parse, validasi, konfigurasi, input user, format) -> uji input
        kosong/spasi/format salah, dan keputusan "tolak dengan jelas vs nilai default".
  Tanpa sinyal itu gerbang diam: permintaan generate biasa tidak dibebani giliran ekstra.
- Sekali per giliran, setelah gerbang verifikasi E/E2 puas — bukan blokir, hanya satu
  putaran tambahan untuk menguji dan menuliskan keputusan kontrak.
- Edge case yang dijanjikan di `fix_plan(kind='design')` ikut didaftar (§6.2).
"""

from __future__ import annotations

import os
import re

LOGIC_EXTS = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx", ".vue", ".svelte", ".go", ".rs",
    ".java", ".kt", ".php", ".rb", ".cs", ".c", ".cc", ".cpp", ".swift", ".dart", ".scala",
}

_NUM = r"(\d+(?:[.,]\d+)?)"
_BOUNDARY_PATTERNS = [
    re.compile(_NUM + r"\s*(?:\w+\s+){0,2}?(?:atau|ke)\s+(?:lebih|lebih\s+besar|lebih\s+kecil|kurang|ke\s+atas|ke\s+bawah|atas|bawah)", re.I),
    re.compile(r"(?:lebih\s+dari|kurang\s+dari|minimal|minimum|maksimal|maksimum|paling\s+sedikit|"
               r"paling\s+banyak|di\s+atas|di\s+bawah|mulai(?:\s+dari)?|sampai(?:\s+dengan)?|hingga|"
               r"melebihi|at\s+least|at\s+most|more\s+than|less\s+than|over|under|above|below|"
               r"up\s+to|min|max)\s*(?:rp\.?\s*)?" + _NUM, re.I),
    re.compile(r"(?:>=|<=|>|<|≥|≤)\s*" + _NUM),
]
_INPUT_SIGNAL = re.compile(
    r"\b(?:parse|parser|parsing|mem?parse|validasi|validate|validation|konfigurasi|config|"
    r"input(?:an)?|masukan|dari\s+user|dari\s+pengguna|user\s+input|format|konversi|convert|"
    r"mengubah\s+string|string\s+\w+\s+menjadi|baca(?:an)?\s+(?:file|string|data)|import\s+data|"
    r"form(?:ulir)?)\b",
    re.I,
)


def _num(text: str) -> float | None:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def boundaries(user_text: str) -> list[str]:
    """Angka ambang di permintaan user, dalam urutan muncul, tanpa duplikat."""
    found: list[str] = []
    for pat in _BOUNDARY_PATTERNS:
        for m in pat.finditer(user_text or ""):
            raw = m.group(1)
            if _num(raw) is not None and raw not in found:
                found.append(raw)
    return found


def _probe_values(raw: str) -> str:
    n = _num(raw)
    if n is None:
        return raw
    if n.is_integer() and "." not in raw and "," not in raw:
        k = int(n)
        return f"{k - 1}, {k}, {k + 1}"
    return f"sedikit di bawah {raw}, tepat {raw}, sedikit di atas {raw}"


def touches_logic(paths) -> bool:
    return any(os.path.splitext(str(p))[1].lower() in LOGIC_EXTS for p in paths or ())


def nudge(user_text: str, mutated_paths, plan: dict | None = None) -> str | None:
    """Dorongan kontrak untuk giliran generate; None bila tidak ada sinyal kontrak."""
    if not touches_logic(mutated_paths):
        return None
    bounds = boundaries(user_text)
    takes_input = bool(_INPUT_SIGNAL.search(user_text or ""))
    promised = []
    if plan and plan.get("kind") == "design":
        promised = [str(e) for e in plan.get("edge_cases") or []][:6]
    if not bounds and not takes_input and not promised:
        return None

    checks = []
    for raw in bounds[:4]:
        checks.append(
            f"- Batas {raw}: jalankan dengan {_probe_values(raw)}. Pastikan sisi batas sesuai "
            f"kalimat user (\"{raw} atau lebih\" berarti {raw} TERMASUK; \"lebih dari {raw}\" "
            f"berarti tidak).")
    if takes_input:
        # Eval s04 (23 Nov 2026): dengan kalimat "kecuali user meminta default", Ultra
        # menolak semua format salah tapi tetap memilih '' -> 0 dengan alasan karangan
        # ("0 = tanpa timeout", "config opsional"). Input kosong harus disebut eksplisit
        # sebagai tidak valid, dan arti yang tidak disebut user tidak boleh dikarang.
        checks.append(
            "- Input tidak valid: string KOSONG, hanya spasi, format salah/huruf acak, angka "
            "di luar akal (negatif, nol bila tak bermakna). Input dari user/konfigurasi yang "
            "tidak valid harus DITOLAK dengan error yang jelas (mis. ValueError/throw berisi "
            "nilai yang salah). String kosong TERMASUK tidak valid: mengembalikan 0/None/\"\" "
            "untuknya adalah bug (timeout 0 detik, harga 0). Jangan mengarang arti yang tidak "
            "disebut user (mis. \"kosong = opsional/tanpa batas\") — itu keputusan user: tolak "
            "dulu, lalu tawarkan opsi default sebagai pertanyaan di jawaban akhir. Nilai default "
            "hanya sah bila user sendiri yang menyebutnya.")
    if promised:
        checks.append("- Edge case yang Anda janjikan di fix_plan: " + "; ".join(promised))

    return (
        "[SISTEM] Sebelum menutup giliran: permintaan ini punya kontrak yang mudah salah di "
        "tepinya, dan contoh 'jalur bahagia' saja tidak membuktikannya. Uji SEKARANG dengan "
        "eksekusi nyata (satu perintah atau test kecil; data uji di file sementara, jangan di "
        "file data user):\n" + "\n".join(checks) + "\n"
        "Kalau hasilnya tidak sesuai kontrak, perbaiki kodenya lalu uji ulang. Di jawaban akhir "
        "tulis bagian singkat **Kontrak & edge case** — tiap kasus beserta hasil SEBENARNYA "
        "dari eksekusi tadi, dan keputusan yang Anda ambil untuk kasus yang tidak disebut user."
    )
