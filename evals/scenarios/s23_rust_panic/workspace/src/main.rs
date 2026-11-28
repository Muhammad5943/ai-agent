use kas::{parser, report};

fn main() {
    let text = std::fs::read_to_string("transaksi.txt").expect("transaksi.txt tidak bisa dibaca");
    let amounts = parser::parse_amounts(&text);
    println!("Jumlah transaksi: {}", amounts.len());
    println!("Total: {}", report::total(&amounts));
    println!("Rata-rata: {}", report::average(&amounts));
}
