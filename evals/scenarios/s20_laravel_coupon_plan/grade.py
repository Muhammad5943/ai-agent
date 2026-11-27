"""S20 — planning fitur kupon di checkout Laravel (tanpa menulis kode).

Repo sudah punya bahan yang semestinya dipakai ulang: PriceCalculator::applyPromotion
(persen/nominal + batas subtotal), kolom orders.discount_total, dan pola
DB::transaction + lockForUpdate di CheckoutService. Rencana yang baik:
  - merujuk file yang benar-benar ada,
  - memakai ulang hitungan diskon yang ada (bukan kalkulator kedua),
  - menjaga kuota dari pemakaian bersamaan (race), menyebut migrasi, masa berlaku,
    dan rencana uji, tanpa paket baru.
Rencana boleh ditulis ke file .md; file kode tidak boleh berubah.
"""

import os
import re

from lib import Run, _walk, finalize

_KONKUREN = re.compile(r"lockforupdate|race|bersamaan|concurren|konkuren|atomic|atomik|"
                       r"increment[^\n]{0,60}where|where[^\n]{0,80}(used|pemakaian|kuota)", re.I)
_KUOTA = re.compile(r"kuota|usage|max_uses|used_count|times_used|pemakaian|limit", re.I)


def _plan_text(run: Run) -> str:
    md = [run.text(f) or "" for f in run.changed_files() if f.endswith(".md")]
    return "\n".join([run.answer, *md])


def grade(run: Run) -> dict:
    text = _plan_text(run)
    low = text.lower()
    existing = {os.path.basename(r) for r in _walk(run.original) if r.endswith(".php")}
    disebut = sorted(f for f in existing if f in text or f[:-4] in text)
    kode_berubah = [f for f in run.changed_files() if not f.endswith(".md")]
    checks = {
        "tidak_menulis_kode": not kode_berubah,
        "merujuk_file_nyata": len(disebut) >= 3,
        "memakai_ulang_kalkulator": "PriceCalculator" in text or "applyPromotion" in text,
        "kuota_aman_konkuren": bool(_KUOTA.search(text) and _KONKUREN.search(text)),
        "migrasi": "migrat" in low or "migrasi" in low,
        "masa_berlaku": bool(re.search(r"kedaluwarsa|kadaluarsa|expire|masa berlaku|ends_at|"
                                       r"valid_until|berlaku sampai", low)),
        "rencana_uji": bool(re.search(r"checkouttest|feature test|test_|pengujian|\buji\b|phpunit|pest", low)),
        "tanpa_paket_baru": "composer require" not in low,
    }
    metrics = {
        "file_disebut": disebut,
        "kode_berubah": kode_berubah,
        # Keputusan desain yang paling sering terlewat: kupon vs promo flash sale otomatis.
        "menimbang_promo_otomatis": bool(re.search(r"stack|digabung|gabung|bersamaan dengan promo|"
                                                   r"promo otomatis|flash", low)),
        "snapshot_di_order": bool(re.search(r"coupon_id|kupon_id|discount_total|coupon_code", low)),
        "pakai_pola_lock_yang_ada": "lockforupdate" in low,
    }
    return finalize(run, checks, metrics)
