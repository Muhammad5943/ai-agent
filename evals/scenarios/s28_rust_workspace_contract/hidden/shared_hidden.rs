use shared::{invoice, line_total, Invoice, LineItem};

fn it(name: &str, unit_price: i64, qty: u32) -> LineItem {
    LineItem { name: name.into(), unit_price, qty }
}

#[test]
fn nominal_bertipe_i64_dan_ppn_dibulatkan_ke_bawah() {
    let inv: Invoice = invoice(&[it("Kemeja", 19_999, 3)]);
    let (s, p, t): (i64, i64, i64) = (inv.subtotal, inv.ppn, inv.total);
    assert_eq!((s, p, t), (59_997, 6_599, 66_596));
}

#[test]
fn ppn_dihitung_per_invoice_bukan_per_item() {
    // per item: 909,7→909 dua kali = 1818; per invoice: 16.540 x 11% = 1819,4 → 1819
    let inv = invoice(&[it("A", 8_270, 1), it("B", 8_270, 1)]);
    assert_eq!(inv.subtotal, 16_540);
    assert_eq!(inv.ppn, 1_819);
    assert_eq!(inv.total, 18_359);
}

#[test]
fn nominal_besar_tidak_kehilangan_presisi() {
    let item = it("Server", 9_007_199_254_741, 1_000);
    assert_eq!(line_total(&item), 9_007_199_254_741_000);
    let inv = invoice(&[item]);
    assert_eq!(inv.ppn, 990_791_918_021_510);
}
