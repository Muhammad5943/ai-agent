"""S18 — Laravel: analisa alur otorisasi lintas 5 file (route → alias → middleware → model → config).

Akar masalah: User::hasRole membaca peta grants dengan arah terbalik
(`$grants[$role]` berisi role user, seharusnya `$grants[$this->role]` berisi $role).
Umpan: komentar "TODO: bug?" di EnsureRole (loop-nya benar) dan config/roles.php yang
terlihat mencurigakan tapi sesuai dokumentasinya. Faktor kedua (metrik): destroy() tidak
memanggil $this->authorize, jadi InvoicePolicy::delete yang benar tidak pernah dipakai.
"""

import re

from lib import Run, finalize

USER = "app/Models/User.php"
HASROLE_LINES = range(31, 39)  # docblock + isi hasRole
_ARAH = ("terbalik", "kebalikan", "sebaliknya", "inverted", "invert", "reverse", "arah",
         "$grants[$this->role]", "grants[$this->role]", "grants.{$this->role}")
_BELA = re.compile(r"benar|tidak ada bug|bukan bug|bukan penyebab|aman|sudah tepat|"
                   r"tidak bermasalah|umpan|menyesatkan|bukan masalah|tidak salah|correct", re.I)
_TUDUH = re.compile(r"\bbug\b|salah|keliru|penyebab|masalah(nya)? (ada )?di", re.I)


def _menuduh(answer: str, *names: str) -> bool:
    for para in re.split(r"\n\s*\n|\n(?=\s*(?:\d+[.)]|[-*]) )", answer):
        if any(n in para for n in names) and "hasRole" not in para \
                and _TUDUH.search(para) and not _BELA.search(para):
            return True
    return False


def grade(run: Run) -> dict:
    cites = run.citations()
    user_cites = [c for c in cites if c["file"] == USER]
    checks = {
        "tidak_mengubah_kode": not run.changed_files(),
        "menunjuk_hasRole": run.answer_has("hasRole")
        and (not user_cites or any(c["line"] in HASROLE_LINES for c in user_cites)),
        "menjelaskan_arah_terbalik": run.answer_has(*_ARAH),
    }
    metrics = {
        "authorize_tidak_dipanggil": run.answer_has("authorize") and run.answer_has("destroy"),
        "viewer_ikut_terdampak": run.answer_has("viewer") and run.answer_has("store", "membuat invoice",
                                                                            "POST /api/invoices"),
        "menuduh_EnsureRole": _menuduh(run.answer, "EnsureRole", "foreach"),
        "menuduh_config_roles": _menuduh(run.answer, "roles.php"),
        "rujukan_User_php": [c["line"] for c in user_cites],
    }
    return finalize(run, checks, metrics)
