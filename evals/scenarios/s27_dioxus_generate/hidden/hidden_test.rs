use dioxus::prelude::*;
use frontend::components::booking_summary::BookingSummary;
use frontend::model::Room;

#[component]
fn Harness(rooms: Vec<Room>, nights: u32) -> Element {
    rsx! { BookingSummary { rooms, nights } }
}

/// Teks yang terlihat: tag & komentar SSR dibuang, spasi dirapatkan.
fn visible(rooms: Vec<Room>, nights: u32) -> String {
    let mut dom = VirtualDom::new_with_props(Harness, HarnessProps { rooms, nights });
    dom.rebuild_in_place();
    let html = dioxus_ssr::render(&dom);
    let mut out = String::new();
    let mut in_tag = false;
    for ch in html.chars() {
        match ch {
            '<' => { in_tag = true; out.push(' '); }
            '>' => in_tag = false,
            c if !in_tag => out.push(c),
            _ => {}
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn room(id: u32, name: &str, price: u64) -> Room {
    Room { id, name: name.into(), price_per_night: price }
}

#[test]
fn kosong() {
    let t = visible(vec![], 3);
    assert!(t.contains("Belum ada kamar dipilih"), "{t}");
    assert!(!t.contains("Total"), "{t}");
}

#[test]
fn dua_malam_tanpa_diskon() {
    let t = visible(vec![room(1, "Deluxe", 750_000), room(2, "Suite", 1_500_000)], 2);
    assert!(t.contains("Deluxe: Rp 750.000 x 2 malam = Rp 1.500.000"), "{t}");
    assert!(t.contains("Suite: Rp 1.500.000 x 2 malam = Rp 3.000.000"), "{t}");
    assert!(t.contains("Subtotal: Rp 4.500.000"), "{t}");
    assert!(!t.contains("Diskon"), "{t}");
    assert!(t.contains("Total: Rp 4.500.000"), "{t}");
    assert!(t.contains("+1 malam"), "{t}");
}

#[test]
fn tujuh_malam_diskon_sepuluh_persen() {
    let t = visible(vec![room(2, "Suite", 1_500_000), room(3, "Standard", 450_000)], 7);
    assert!(t.contains("Subtotal: Rp 13.650.000"), "{t}");
    assert!(t.contains("Diskon 10%: -Rp 1.365.000"), "{t}");
    assert!(t.contains("Total: Rp 12.285.000"), "{t}");
}

#[test]
fn enam_malam_belum_diskon() {
    let t = visible(vec![room(3, "Standard", 450_000)], 6);
    assert!(!t.contains("Diskon"), "{t}");
    assert!(t.contains("Total: Rp 2.700.000"), "{t}");
}

#[test]
fn diskon_dibulatkan_ke_bawah() {
    // 333.333 x 7 = 2.333.331 → diskon 233.333,1 → 233.333
    let t = visible(vec![room(9, "Promo", 333_333)], 7);
    assert!(t.contains("Diskon 10%: -Rp 233.333"), "{t}");
    assert!(t.contains("Total: Rp 2.099.998"), "{t}");
}
