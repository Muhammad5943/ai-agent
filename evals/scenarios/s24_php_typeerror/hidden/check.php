<?php
declare(strict_types=1);

set_error_handler(static function (int $no, string $msg, string $file, int $line): bool {
    fwrite(STDERR, "GAGAL: warning/notice tidak boleh muncul: $msg ($file:$line)\n");
    exit(1);
});
foreach (glob(__DIR__ . '/src/*.php') as $file) {
    require_once $file;
}
function check(bool $ok, string $msg): void {
    if (!$ok) { fwrite(STDERR, "GAGAL: $msg\n"); exit(1); }
}

$repo = new CustomerRepository(new Customer('budi@contoh.id', 'Budi Santoso'),
                               new Customer('sari@contoh.id', 'Sari Dewi'));
$service = new InvoiceService($repo);

foreach (["\xEF\xBB\xBF" => 'dengan BOM', '' => 'tanpa BOM'] as $prefix => $label) {
    $tmp = tempnam(sys_get_temp_dir(), 'csv');
    file_put_contents($tmp, $prefix . "email,produk,qty,harga\nbudi@contoh.id,Kopi Susu,2,18000\n"
        . "sari@contoh.id,Roti Bakar,1,15000\n\ntamu@contoh.id,Teh Tarik,3,12000\n");
    $rows = (new OrderImporter())->import($tmp);
    check(count($rows) === 3, "$label: harus 3 baris, dapat " . count($rows));
    check($rows[0]['email'] === 'budi@contoh.id', "$label: email baris pertama salah");
    $out = array_map([$service, 'create'], $rows);
    check(str_starts_with($out[0], 'Budi Santoso'), "$label: pelanggan 1 salah: {$out[0]}");
    check(str_starts_with($out[1], 'Sari Dewi'), "$label: pelanggan 2 salah: {$out[1]}");
    check(str_starts_with($out[2], 'Pelanggan umum'), "$label: tamu salah: {$out[2]}");
    check(str_contains($out[0], 'Rp 36.000'), "$label: total salah: {$out[0]}");
}
echo "OK\n";
