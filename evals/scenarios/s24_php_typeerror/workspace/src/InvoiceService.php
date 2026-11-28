<?php
declare(strict_types=1);

final class InvoiceService
{
    public function __construct(private CustomerRepository $customers)
    {
    }

    /** @param array<string, string|null> $order */
    public function create(array $order): string
    {
        $customer = $this->customers->find($order['email']);
        $name = $customer?->name ?? 'Pelanggan umum';
        $total = (int) $order['qty'] * (int) $order['harga'];
        return sprintf('%s — %s x%d = Rp %s', $name, $order['produk'], (int) $order['qty'],
            number_format($total, 0, ',', '.'));
    }
}
