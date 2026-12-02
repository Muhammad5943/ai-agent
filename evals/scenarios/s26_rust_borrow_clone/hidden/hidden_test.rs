use gudang::inventory::{Change, Delivery, Inventory, Item};

fn item(sku: &str, qty: u32, min_qty: u32) -> Item {
    Item { sku: sku.into(), name: sku.to_lowercase(), qty, min_qty }
}

fn ch(sku: &str, before: u32, after: u32) -> Change {
    Change { sku: sku.into(), before, after }
}

#[test]
fn restock_menambah_stok_asli_dan_mencatat_history() {
    let mut inv = Inventory::new(vec![item("A", 2, 5), item("B", 7, 5)]);
    let unknown = inv.restock(&[
        Delivery { sku: "A".into(), qty: 10 },
        Delivery { sku: "Z".into(), qty: 3 },
        Delivery { sku: "A".into(), qty: 1 },
    ]);
    assert_eq!(inv.qty("A"), Some(13), "stok harus berubah di inventory, bukan di salinan");
    assert_eq!(inv.qty("B"), Some(7));
    assert_eq!(unknown.len(), 1);
    assert_eq!(unknown[0].sku, "Z");
    assert_eq!(inv.history(), &[ch("A", 2, 12), ch("A", 12, 13)]);
    assert!(inv.reorder_list().is_empty());
}

#[test]
fn fulfill_mengurangi_stok_dan_mencatat_history() {
    let mut inv = Inventory::new(vec![item("A", 5, 3), item("B", 9, 3), item("C", 1, 0)]);
    inv.fulfill(&[("B".into(), 4), ("A".into(), 3)]).unwrap();
    assert_eq!(inv.qty("A"), Some(2));
    assert_eq!(inv.qty("B"), Some(5));
    assert_eq!(inv.qty("C"), Some(1));
    // Urutan history fulfill tidak dispesifikasikan (item atau pesanan sama-sama sah).
    let mut h = inv.history().to_vec();
    h.sort_by(|a, b| a.sku.cmp(&b.sku));
    assert_eq!(h, vec![ch("A", 5, 2), ch("B", 9, 5)]);
    assert_eq!(inv.reorder_list(), vec!["A".to_string()]);
}

#[test]
fn fulfill_gagal_tidak_mengubah_apa_pun() {
    let mut inv = Inventory::new(vec![item("A", 5, 0), item("B", 1, 0)]);
    assert!(inv.fulfill(&[("A".into(), 2), ("B".into(), 2)]).is_err());
    assert_eq!(inv.qty("A"), Some(5));
    assert!(inv.history().is_empty());
}
