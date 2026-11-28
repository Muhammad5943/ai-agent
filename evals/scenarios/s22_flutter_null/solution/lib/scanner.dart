/// Barcode scanner mengirim teks mentah, kadang dengan spasi/newline di ujung.
/// Kode di katalog huruf kecil, jadi hasil scan dinormalkan ke huruf kecil.
String normalizeScan(String raw) => raw.trim().toLowerCase();
