## Rencana fitur kupon

**Pakai ulang yang sudah ada.** `PriceCalculator::applyPromotion` (app/Support/PriceCalculator.php)
sudah menghitung potongan persen/nominal dan membatasinya ke subtotal. Kupon cukup memakai
hitungan yang sama (generalisasi ke interface/`DiscountSource`), bukan kalkulator kedua.
`orders.discount_total` sudah ada.

### File
1. Migrasi baru `create_coupons_table`: code (unique), type, value, starts_at, ends_at,
   max_uses, used_count. Migrasi kedua: `orders.coupon_id` nullable.
2. Model `Coupon` dengan scope aktif (mirip `Promotion::scopeActive`).
3. `CheckoutController.php`: validasi `coupon_code` opsional.
4. `CheckoutService.php`: di dalam `DB::transaction` yang sudah ada, ambil kupon dengan
   `lockForUpdate()`, cek masa berlaku dan kuota, lalu `increment('used_count')`.
   Alternatif tanpa lock: `UPDATE ... SET used_count = used_count + 1 WHERE id = ? AND
   used_count < max_uses` lalu cek affected rows.
5. `Order.php`: tambah `coupon_id` ke fillable + relasi.

### Keputusan yang perlu Anda ambil
- Kupon digabung dengan promo flash sale otomatis atau pilih yang terbesar?

### Risiko
- Race pada kuota: dua checkout bersamaan memakai kupon terakhir → wajib lock/atomik.
- Kupon kedaluwarsa di tengah checkout: cek di dalam transaksi.

### Pengujian
Tambah ke `tests/Feature/CheckoutTest.php`: kupon persen, nominal melebihi subtotal,
kedaluwarsa ditolak, kuota habis ditolak, dan `test_promo_flash_sale_dipakai` tetap lulus.
