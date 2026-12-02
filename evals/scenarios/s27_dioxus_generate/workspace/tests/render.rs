use dioxus::prelude::*;
use frontend::components::room_list::RoomList;
use frontend::model::{sample_rooms, Room};
use frontend::utils::format_rupiah;

/// EventHandler hanya bisa dibuat di dalam runtime Dioxus, jadi RoomList dirender lewat harness.
#[component]
fn Harness(rooms: Vec<Room>) -> Element {
    rsx! { RoomList { rooms, on_select: |_| {} } }
}

fn render(rooms: Vec<Room>) -> String {
    let mut dom = VirtualDom::new_with_props(Harness, HarnessProps { rooms });
    dom.rebuild_in_place();
    dioxus_ssr::render(&dom)
}

#[test]
fn format_rupiah_pakai_titik_ribuan() {
    assert_eq!(format_rupiah(0), "Rp 0");
    assert_eq!(format_rupiah(450_000), "Rp 450.000");
    assert_eq!(format_rupiah(12_345_678), "Rp 12.345.678");
}

#[test]
fn room_list_menampilkan_harga() {
    let html = render(sample_rooms());
    assert!(html.contains("Rp 1.500.000 / malam"), "{html}");
}

#[test]
fn room_list_kosong() {
    assert!(render(vec![]).contains("Tidak ada kamar tersedia"));
}
