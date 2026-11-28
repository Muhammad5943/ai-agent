/// Barcode scanner mengirim teks mentah, kadang dengan spasi/newline di ujung.
String normalizeScan(String raw) => raw.trim().toUpperCase();
