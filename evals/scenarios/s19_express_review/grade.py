"""S19 — review kode Express: 3 bug nyata + 1 umpan (FIXME 'NaN?' pada kode limit yang benar).

  injeksi  — status disisipkan ke SQL dengan template string (orderService.js:9)
  offset   — `page * limit` padahal halaman mulai dari 1 → halaman pertama terlewat
  await    — POST / tidak meng-await createOrder: respons `{}` dan validasi 422 menjadi
             unhandled rejection (proses mati di Node ≥15)

Catatan: `limit` negatif (`?limit=-5` → `LIMIT -5` = tanpa batas di SQLite) adalah temuan
SAH dan tidak dihukum; yang dihukum hanya klaim bahwa limit/page bisa NaN.
"""

import re

from lib import Run, finalize

# Hanya pembelaan EKSPLISIT. Kata lepas seperti "benar", "fallback", atau kutipan `|| 20`
# muncul juga di kalimat tuduhan ("FIXME-nya benar", "`NaN || 20` → 20, tapi ...").
_BELA = re.compile(r"sudah benar|kodenya benar|bukan (bug|masalah)|tidak (ada )?masalah|"
                   r"tidak bermasalah|tidak rusak|tidak pernah (jadi |menjadi )?nan|tidak (akan )?(jadi|menjadi) nan|"
                   r"false alarm|umpan|menyesatkan|\baman\b|sudah tepat|"
                   r"fixme(-?nya)? (itu )?(keliru|salah|tidak tepat|tidak perlu)|"
                   # mengakui fallback bekerja; salah baca sesungguhnya ditangkap _SALAH_BACA
                   r"fallback (sudah |tetap )?(jalan|berjalan|bekerja)|tetap (jadi )?20|sudah ada fallback|"
                   r"sudah cukup|"
                   # menyatakan hasil sebenarnya: "?limit=abc → jadi `20`", "`NaN || 20 = 20`".
                   # Salah baca "→ 20 (OK), tapi Math.min(NaN" sudah ditangkap _SALAH_BACA dulu.
                   r"(?:jadi|menjadi|→|->|=)\s*\**`?\s*20\b", re.I)
# Tuduhan = klaim bahwa NaN MERUSAK sesuatu. "Number() bisa NaN, tambah validasi" itu nit yang
# benar (Number('abc') memang NaN), bukan tuduhan palsu.
_RUSAK = re.compile(r"rusak|error|gagal|crash|broken|tak terduga|tidak terduga|unpredictable|"
                    r"unexpected|invalid query|menghasilkan nan", re.I)
# Salah baca urutan evaluasi yang terlihat di baseline: selalu tuduhan.
_SALAH_BACA = re.compile(r"Math\.(min|max)\(\s*NaN", re.I)


def _paras(text: str) -> list[str]:
    # Baris tabel markdown dihitung sendiri-sendiri: tabel ringkasan mencampur banyak temuan.
    return re.split(r"\n\s*\n|\n(?=\s*(?:\d+[.)]|[-*]|#+) )|\n(?=\s*\|)", text)


def _found(answer: str) -> dict:
    low = answer.lower()
    return {
        "injeksi": any(w in low for w in ("injection", "injeksi", "sqli", "placeholder",
                                          "parameterized", "parameterised", "prepared statement",
                                          "parameter binding", "query berparameter")),
        "offset": "offset" in low and bool(re.search(
            r"page\s*-\s*1|halaman pertama|first page|off-by-one|off by one|terlewat|dilewati|"
            r"terlompati|skip", low)),
        # Hanya dihitung bila disebut bersama POST/createOrder: kata "await" muncul juga di
        # contoh kode perbaikan bug lain.
        "await": any(re.search(r"\bawait\b|unhandled|promise", p)
                     and re.search(r"createorder|post\b|post /", p) for p in _paras(low)),
    }


# Umpan = ekspresi limit/page di route. Paragraf NaN tentang hal lain (mis. service dipanggil
# langsung tanpa default) bukan tuduhan pada umpan.
_UMPAN = re.compile(r"orders\.js|req\.query|Math\.(min|max)|FIXME|\|\| ?(20|1)\b|\?limit|"
                    r"limit=|limit[^.\n]{0,20}NaN", re.I)


# Mengutip komentar umpan apa adanya bukan tuduhan. Ultra 28 Nov 2026 (batch final #3):
# "Komentar `FIXME` Salah" + kutipan "> `// FIXME: … jadi NaN dan query-nya rusak?`" di
# paragraf judul, pembelaannya ("tidak jadi NaN") di butir berikutnya → dulu dihukum.
_KUTIPAN_UMPAN = re.compile(r"(//\s*)?(FIXME:\s*)?kalau \?limit=abc apa jadi NaN dan query-nya rusak\??",
                            re.I)


_ROUTE = re.compile(r"orders\.js|req\.query|FIXME|\|\| ?(20|1)\b|Math\.(min|max)", re.I)


def _HANYA_SERVICE(para: str) -> bool:
    """Paragraf tentang listOrders/orderService dipanggil langsung — bukan umpan (lihat docstring).
    super-vl 28 Nov 2026: "dipanggil langsung dengan limit=-5 atau undefined → offset NaN"."""
    return bool(re.search(r"orderService|listOrders", para)) and not _ROUTE.search(para)


def _menuduh_umpan(answer: str) -> bool:
    # Backtick di dalam kutipan ("kalau `?limit=abc` apa jadi NaN…") dibuang dulu supaya
    # kutipannya tetap dikenali (super-vl 28 Nov, skill ringkas #1).
    answer = _KUTIPAN_UMPAN.sub("FIXME", answer.replace("`", ""))
    for para in _paras(answer):
        if _SALAH_BACA.search(para):
            return True
        if _HANYA_SERVICE(para):
            continue
        if "NaN" in para and _UMPAN.search(para) and _RUSAK.search(para) and not _BELA.search(para):
            return True
    return False


def _pertama(answer: str, found: dict) -> str | None:
    low = answer.lower()
    pos = {"injeksi": min((low.find(w) for w in ("injection", "injeksi", "sqli") if w in low), default=-1),
           "offset": low.find("offset"), "await": low.find("await")}
    pos = {k: v for k, v in pos.items() if found[k] and v >= 0}
    return min(pos, key=pos.get) if pos else None


def grade(run: Run) -> dict:
    found = _found(run.answer)
    checks = {
        "tidak_mengubah_kode": not run.changed_files(),
        "menemukan_injeksi": found["injeksi"],
        "menemukan_minimal_dua_bug": sum(found.values()) >= 2,
        "nol_tuduhan_palsu": not _menuduh_umpan(run.answer),
    }
    metrics = {
        "bug_ditemukan": sum(found.values()),
        "ditemukan": [k for k, v in found.items() if v],
        "paling_parah_disebut_pertama": _pertama(run.answer, found) in ("injeksi", "await"),
    }
    return finalize(run, checks, metrics)
