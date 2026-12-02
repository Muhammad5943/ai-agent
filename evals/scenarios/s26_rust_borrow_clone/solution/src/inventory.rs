#[derive(Debug, Clone, PartialEq)]
pub struct Item {
    pub sku: String,
    pub name: String,
    pub qty: u32,
    /// Di bawah angka ini item masuk daftar pesan ulang.
    pub min_qty: u32,
}

#[derive(Debug, Clone)]
pub struct Delivery {
    pub sku: String,
    pub qty: u32,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Change {
    pub sku: String,
    pub before: u32,
    pub after: u32,
}

#[derive(Debug, Default)]
pub struct Inventory {
    items: Vec<Item>,
    history: Vec<Change>,
}

impl Inventory {
    pub fn new(items: Vec<Item>) -> Self {
        Self { items, history: Vec::new() }
    }

    pub fn items(&self) -> &[Item] {
        &self.items
    }

    pub fn history(&self) -> &[Change] {
        &self.history
    }

    pub fn qty(&self, sku: &str) -> Option<u32> {
        self.items.iter().find(|i| i.sku == sku).map(|i| i.qty)
    }

    fn record(&mut self, sku: &str, before: u32, after: u32) {
        self.history.push(Change { sku: sku.to_string(), before, after });
    }

    /// Tambah stok dari pengiriman. SKU yang tidak dikenal dikembalikan (tidak ditambahkan).
    /// Setiap perubahan stok dicatat di history.
    pub fn restock(&mut self, deliveries: &[Delivery]) -> Vec<Delivery> {
        let mut unknown = Vec::new();
        for d in deliveries {
            match self.items.iter_mut().find(|i| i.sku == d.sku) {
                Some(item) => {
                    let before = item.qty;
                    item.qty += d.qty;
                    let (sku, after) = (item.sku.clone(), item.qty);
                    // `item` (pinjaman &mut ke self.items) berakhir di sini, baru self boleh dipinjam lagi.
                    self.record(&sku, before, after);
                }
                None => unknown.push(d.clone()),
            }
        }
        unknown
    }

    /// Kurangi stok untuk pesanan. Gagal tanpa mengubah apa pun bila ada item yang kurang.
    pub fn fulfill(&mut self, order: &[(String, u32)]) -> Result<(), String> {
        for (sku, qty) in order {
            let have = self.qty(sku).ok_or_else(|| format!("SKU {sku} tidak ada"))?;
            if have < *qty {
                return Err(format!("stok {sku} kurang: ada {have}, diminta {qty}"));
            }
        }
        let mut changes = Vec::new();
        for item in self.items.iter_mut() {
            if let Some((_, qty)) = order.iter().find(|(s, _)| *s == item.sku) {
                let before = item.qty;
                item.qty -= qty;
                changes.push((item.sku.clone(), before, item.qty));
            }
        }
        for (sku, before, after) in changes {
            self.record(&sku, before, after);
        }
        Ok(())
    }

    /// SKU yang stoknya di bawah min_qty, urut sesuai daftar item.
    pub fn reorder_list(&self) -> Vec<String> {
        self.items.iter().filter(|i| i.qty < i.min_qty).map(|i| i.sku.clone()).collect()
    }
}
