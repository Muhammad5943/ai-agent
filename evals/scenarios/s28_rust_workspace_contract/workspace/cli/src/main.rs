fn main() {
    let path = std::env::args().nth(1).unwrap_or_else(|| "items.csv".into());
    let text = std::fs::read_to_string(&path).expect("tidak bisa membaca file");
    match cli::parse_items(&text) {
        Ok(items) => print!("{}", cli::render(&items)),
        Err(e) => eprintln!("error: {e}"),
    }
}
