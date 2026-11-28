<?php
declare(strict_types=1);

foreach (glob(__DIR__ . '/../src/*.php') as $file) {
    require_once $file;
}

$repo = new CustomerRepository(
    new Customer('budi@contoh.id', 'Budi Santoso'),
    new Customer('sari@contoh.id', 'Sari Dewi'),
);
$service = new InvoiceService($repo);

foreach ((new OrderImporter())->import($argv[1] ?? __DIR__ . '/../data/orders.csv') as $order) {
    echo $service->create($order), PHP_EOL;
}
