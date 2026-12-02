#[test]
fn cli_mencetak_angka_yang_sama_dengan_api() {
    let items = cli::parse_items("# contoh\nKemeja;19999;3\n").unwrap();
    let out = cli::render(&items);
    let last = |label: &str| -> String {
        out.lines().find(|l| l.trim_start().starts_with(label)).unwrap_or("")
            .split_whitespace().last().unwrap_or("").to_string()
    };
    assert_eq!(last("Subtotal"), "59997", "{out}");
    assert_eq!(last("PPN"), "6599", "{out}");
    assert_eq!(last("Total"), "66596", "{out}");
}

#[test]
fn cli_menolak_baris_rusak() {
    assert!(cli::parse_items("Kemeja;abc;3\n").is_err());
    assert!(cli::parse_items("Kemeja;19999\n").is_err());
}
