use serde::{Deserialize, Serialize};

/// Tarif PPN dalam persen.
pub const PPN_PERCENT: u32 = 11;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LineItem {
    pub name: String,
    /// Harga satuan dalam rupiah.
    pub unit_price: i64,
    pub qty: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Invoice {
    pub subtotal: i64,
    pub ppn: i64,
    pub total: i64,
}

pub fn line_total(item: &LineItem) -> i64 {
    item.unit_price * item.qty as i64
}

pub fn invoice(items: &[LineItem]) -> Invoice {
    let subtotal: i64 = items.iter().map(line_total).sum();
    // Dibulatkan ke bawah per invoice (aturan kantor); subtotal tidak pernah negatif.
    let ppn = subtotal * PPN_PERCENT as i64 / 100;
    Invoice { subtotal, ppn, total: subtotal + ppn }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn invoice_sederhana() {
        let items = vec![LineItem { name: "Kopi".into(), unit_price: 20000, qty: 2 }];
        let inv = invoice(&items);
        assert_eq!(inv.subtotal, 40000);
        assert_eq!(inv.total, 44400);
    }
}
