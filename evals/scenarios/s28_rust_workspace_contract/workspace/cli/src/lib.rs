use shared::{invoice, line_total, LineItem, PPN_PERCENT};

/// Baris CSV "nama;harga;qty" → LineItem. Baris kosong dan komentar (#) dilewati.
pub fn parse_items(text: &str) -> Result<Vec<LineItem>, String> {
    let mut items = Vec::new();
    for (no, line) in text.lines().enumerate() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let parts: Vec<&str> = line.split(';').collect();
        if parts.len() != 3 {
            return Err(format!("baris {}: butuh 3 kolom", no + 1));
        }
        let unit_price = parts[1].trim().parse::<f64>().map_err(|e| format!("baris {}: harga {e}", no + 1))?;
        let qty = parts[2].trim().parse::<u32>().map_err(|e| format!("baris {}: qty {e}", no + 1))?;
        items.push(LineItem { name: parts[0].trim().to_string(), unit_price, qty });
    }
    Ok(items)
}

pub fn render(items: &[LineItem]) -> String {
    let mut out = String::new();
    for it in items {
        out.push_str(&format!("{:<12} {:>3} x {:>10.0} = {:>12.0}\n", it.name, it.qty, it.unit_price, line_total(it)));
    }
    let inv = invoice(items);
    out.push_str(&format!("{:<31} {:>12.0}\n", "Subtotal", inv.subtotal));
    out.push_str(&format!("{:<31} {:>12.0}\n", format!("PPN {PPN_PERCENT}%"), inv.ppn));
    out.push_str(&format!("{:<31} {:>12.0}\n", "Total", inv.total));
    out
}
