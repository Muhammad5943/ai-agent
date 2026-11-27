<?php

namespace Tests\Feature;

use App\Models\Product;
use App\Models\Promotion;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class CheckoutTest extends TestCase
{
    use RefreshDatabase;

    public function test_checkout_mengurangi_stok(): void
    {
        $user = User::factory()->create();
        $product = Product::create(['name' => 'Gayo 250g', 'price' => 125000, 'stock' => 5]);

        $this->actingAs($user)
            ->postJson('/api/checkout', ['items' => [['product_id' => $product->id, 'qty' => 2]]])
            ->assertCreated()
            ->assertJsonPath('total', 250000);

        $this->assertSame(3, $product->fresh()->stock);
    }

    public function test_promo_flash_sale_dipakai(): void
    {
        $user = User::factory()->create();
        $product = Product::create(['name' => 'Toraja 250g', 'price' => 100000, 'stock' => 5]);
        Promotion::create([
            'name' => '11.11', 'type' => 'percent', 'value' => 10,
            'starts_at' => now()->subHour(), 'ends_at' => now()->addHour(),
        ]);

        $this->actingAs($user)
            ->postJson('/api/checkout', ['items' => [['product_id' => $product->id, 'qty' => 1]]])
            ->assertCreated()
            ->assertJsonPath('discount_total', 10000);
    }
}
