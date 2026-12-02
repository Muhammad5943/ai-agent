use serde::{Deserialize, Serialize};

/// Tarif PPN dalam persen.
pub const PPN_PERCENT: u32 = 11;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LineItem {
    pub name: String,
    /// Harga satuan dalam rupiah.
    pub unit_price: f64,
    pub qty: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Invoice {
    pub subtotal: f64,
    pub ppn: f64,
    pub total: f64,
}

pub fn line_total(item: &LineItem) -> f64 {
    item.unit_price * item.qty as f64
}

pub fn invoice(items: &[LineItem]) -> Invoice {
    let subtotal: f64 = items.iter().map(line_total).sum();
    let ppn = subtotal * PPN_PERCENT as f64 / 100.0;
    Invoice { subtotal, ppn, total: subtotal + ppn }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn invoice_sederhana() {
        let items = vec![LineItem { name: "Kopi".into(), unit_price: 20000.0, qty: 2 }];
        let inv = invoice(&items);
        assert_eq!(inv.subtotal, 40000.0);
        assert_eq!(inv.total, 44400.0);
    }
}
