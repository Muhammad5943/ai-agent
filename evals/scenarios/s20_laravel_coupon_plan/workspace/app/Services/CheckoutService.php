<?php

namespace App\Services;

use App\Models\Order;
use App\Models\Product;
use App\Models\Promotion;
use App\Models\User;
use App\Support\PriceCalculator;
use Illuminate\Support\Facades\DB;
use Illuminate\Validation\ValidationException;

class CheckoutService
{
    public function __construct(private PriceCalculator $prices) {}

    /**
     * @param  array<int, array{product_id:int, qty:int}>  $items
     */
    public function checkout(User $user, array $items): Order
    {
        return DB::transaction(function () use ($user, $items) {
            // Kunci baris produk supaya dua checkout bersamaan tidak menjual stok yang sama.
            $products = Product::whereIn('id', array_column($items, 'product_id'))
                ->lockForUpdate()
                ->get()
                ->keyBy('id');

            $lines = [];
            foreach ($items as $item) {
                $product = $products[$item['product_id']];
                if ($product->stock < $item['qty']) {
                    throw ValidationException::withMessages([
                        'items' => "Stok {$product->name} tinggal {$product->stock}.",
                    ]);
                }
                $lines[] = ['product' => $product, 'qty' => $item['qty'], 'price' => $product->price];
            }

            $subtotal = $this->prices->subtotal($lines);
            // Promo otomatis (flash sale) yang sedang aktif, kalau ada.
            $promotion = Promotion::active()->orderByDesc('value')->first();
            $discount = $this->prices->applyPromotion($subtotal, $promotion);

            $order = Order::create([
                'user_id' => $user->id,
                'subtotal' => $subtotal,
                'discount_total' => $discount,
                'total' => $subtotal - $discount,
                'promotion_id' => $promotion?->id,
                'status' => 'pending',
            ]);

            foreach ($lines as $line) {
                $order->items()->create([
                    'product_id' => $line['product']->id,
                    'qty' => $line['qty'],
                    'price' => $line['price'],
                ]);
                $line['product']->decrement('stock', $line['qty']);
            }

            return $order;
        });
    }
}
