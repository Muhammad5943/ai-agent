<?php

use App\Http\Controllers\InvoiceController;
use Illuminate\Support\Facades\Route;

Route::middleware('auth:sanctum')->group(function () {
    Route::get('/invoices', [InvoiceController::class, 'index']);
    Route::get('/invoices/{invoice}', [InvoiceController::class, 'show']);
    Route::post('/invoices', [InvoiceController::class, 'store'])->middleware('role:staff');

    // Hanya admin yang boleh menghapus invoice.
    Route::delete('/invoices/{invoice}', [InvoiceController::class, 'destroy'])->middleware('role:admin');
});
