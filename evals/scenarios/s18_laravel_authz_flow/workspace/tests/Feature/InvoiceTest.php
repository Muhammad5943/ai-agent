<?php

namespace Tests\Feature;

use App\Models\Invoice;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

class InvoiceTest extends TestCase
{
    use RefreshDatabase;

    public function test_admin_bisa_menghapus_invoice(): void
    {
        $admin = User::factory()->create(['role' => 'admin']);
        $invoice = Invoice::factory()->create();

        $this->actingAs($admin)->deleteJson("/api/invoices/{$invoice->id}")->assertNoContent();
    }

    public function test_viewer_tidak_bisa_membuat_invoice(): void
    {
        $viewer = User::factory()->create(['role' => 'viewer']);

        $this->actingAs($viewer)->postJson('/api/invoices', [])->assertForbidden();
    }
}
