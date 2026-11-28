/// Membaca nominal transaksi dari teks, satu nominal per baris.
/// Baris kosong dan komentar (`#`) dilewati.
pub fn parse_amounts(text: &str) -> Vec<u64> {
    text.lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
        .filter_map(|l| l.parse::<u64>().ok())
        .collect()
}
