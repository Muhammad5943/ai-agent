#[derive(Debug, Clone, PartialEq)]
pub struct Room {
    pub id: u32,
    pub name: String,
    /// Harga per malam dalam rupiah.
    pub price_per_night: u64,
}

pub fn sample_rooms() -> Vec<Room> {
    vec![
        Room { id: 1, name: "Deluxe".into(), price_per_night: 750_000 },
        Room { id: 2, name: "Suite".into(), price_per_night: 1_500_000 },
        Room { id: 3, name: "Standard".into(), price_per_night: 450_000 },
    ]
}
