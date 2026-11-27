<?php

namespace App\Policies;

use App\Models\Invoice;
use App\Models\User;

class InvoicePolicy
{
    public function view(User $user, Invoice $invoice): bool
    {
        return true;
    }

    public function update(User $user, Invoice $invoice): bool
    {
        return $user->isAdmin() || $invoice->created_by === $user->id;
    }

    public function delete(User $user, Invoice $invoice): bool
    {
        return $user->isAdmin();
    }
}
