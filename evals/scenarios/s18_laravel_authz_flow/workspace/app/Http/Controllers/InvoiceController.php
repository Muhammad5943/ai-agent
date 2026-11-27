<?php

namespace App\Http\Controllers;

use App\Models\Invoice;
use Illuminate\Http\Request;

class InvoiceController extends Controller
{
    public function index()
    {
        return Invoice::latest()->paginate(20);
    }

    public function show(Invoice $invoice)
    {
        $this->authorize('view', $invoice);

        return $invoice;
    }

    public function store(Request $request)
    {
        $data = $request->validate([
            'number' => ['required', 'string', 'unique:invoices'],
            'customer_name' => ['required', 'string', 'max:120'],
            'total' => ['required', 'integer', 'min:0'],
        ]);

        return Invoice::create($data + ['status' => 'draft', 'created_by' => $request->user()->id]);
    }

    public function update(Request $request, Invoice $invoice)
    {
        $this->authorize('update', $invoice);

        $invoice->update($request->validate(['status' => ['required', 'in:draft,sent,paid']]));

        return $invoice;
    }

    public function destroy(Invoice $invoice)
    {
        $invoice->delete();

        return response()->noContent();
    }
}
