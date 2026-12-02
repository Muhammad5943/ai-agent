use gudang::inventory::{Inventory, Item};

fn item(sku: &str, qty: u32, min_qty: u32) -> Item {
    Item { sku: sku.into(), name: sku.to_lowercase(), qty, min_qty }
}

#[test]
fn reorder_list_berdasarkan_min_qty() {
    let inv = Inventory::new(vec![item("A", 1, 5), item("B", 10, 5), item("C", 4, 5)]);
    assert_eq!(inv.reorder_list(), vec!["A".to_string(), "C".to_string()]);
}

#[test]
fn fulfill_gagal_bila_stok_kurang() {
    let mut inv = Inventory::new(vec![item("A", 1, 0)]);
    assert!(inv.fulfill(&[("A".into(), 3)]).is_err());
    assert_eq!(inv.qty("A"), Some(1));
}
