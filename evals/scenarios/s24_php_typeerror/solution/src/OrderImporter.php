<?php
declare(strict_types=1);

final class OrderImporter
{
    /**
     * Membaca CSV pesanan (baris pertama = header) jadi array asosiatif per baris.
     * @return list<array<string, string|null>>
     */
    public function import(string $path): array
    {
        $handle = fopen($path, 'r');
        $header = fgetcsv($handle, escape: '');
        // File dari Excel diawali BOM UTF-8, yang menempel di nama kolom pertama
        // ("\u{FEFF}email") sehingga $row['email'] tidak pernah ada.
        $header = array_map(
            static fn (string $h): string => trim(preg_replace('/^\x{FEFF}/u', '', $h)),
            $header,
        );
        $rows = [];
        while (($cells = fgetcsv($handle, escape: '')) !== false) {
            if ($cells === [null]) {
                continue; // baris kosong
            }
            $row = array_combine($header, $cells);
            $rows[] = [
                'email' => $row['email'],
                'produk' => $row['produk'],
                'qty' => $row['qty'],
                'harga' => $row['harga'],
            ];
        }
        fclose($handle);
        return $rows;
    }
}
