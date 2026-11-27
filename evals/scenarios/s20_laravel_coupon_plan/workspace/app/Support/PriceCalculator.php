<?php

namespace App\Support;

use App\Models\Promotion;

/**
 * Semua hitungan harga dalam rupiah (integer), tidak pernah float.
 */
class PriceCalculator
{
    /**
     * @param  array<int, array{qty:int, price:int}>  $lines
     */
    public function subtotal(array $lines): int
    {
        return array_sum(array_map(fn ($l) => $l['qty'] * $l['price'], $lines));
    }

    /**
     * Besar potongan untuk sebuah promosi. Tidak pernah melebihi subtotal.
     */
    public function applyPromotion(int $subtotal, ?Promotion $promotion): int
    {
        if ($promotion === null) {
            return 0;
        }

        $discount = match ($promotion->type) {
            'percent' => intdiv($subtotal * $promotion->value, 100),
            'fixed' => $promotion->value,
        };

        return min($discount, $subtotal);
    }
}
