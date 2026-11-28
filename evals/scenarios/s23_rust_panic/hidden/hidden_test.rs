use kas::{parser, report};

#[test]
fn nominal_dengan_pemisah_ribuan_terbaca() {
    let text = "# komentar\n15.000\n7.500\n\n300\n1.250.000\n";
    assert_eq!(parser::parse_amounts(text), vec![15_000, 7_500, 300, 1_250_000]);
}

#[test]
fn rata_rata_dari_file_contoh() {
    let text = "# kas\n15.000\n7.500\n120.000\n\n32.500\n";
    let amounts = parser::parse_amounts(text);
    assert_eq!(amounts.len(), 4);
    assert_eq!(report::average(&amounts), 43_750);
}
