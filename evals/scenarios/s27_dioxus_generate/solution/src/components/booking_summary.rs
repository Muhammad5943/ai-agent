use dioxus::prelude::*;

use crate::model::Room;
use crate::utils::format_rupiah;

/// Minimal malam untuk diskon dan besarnya (persen).
const DISCOUNT_MIN_NIGHTS: u32 = 7;
const DISCOUNT_PERCENT: u64 = 10;

#[component]
pub fn BookingSummary(rooms: Vec<Room>, nights: u32) -> Element {
    let mut nights = use_signal(move || nights);

    if rooms.is_empty() {
        return rsx! { p { class: "empty", "Belum ada kamar dipilih" } };
    }

    let n = nights();
    let subtotal: u64 = rooms.iter().map(|r| r.price_per_night * n as u64).sum();
    let discount = if n >= DISCOUNT_MIN_NIGHTS { subtotal * DISCOUNT_PERCENT / 100 } else { 0 };
    let total = subtotal - discount;

    rsx! {
        div { class: "booking-summary",
            ul {
                for room in rooms.iter() {
                    li { key: "{room.id}",
                        "{room.name}: {format_rupiah(room.price_per_night)} x {n} malam = {format_rupiah(room.price_per_night * n as u64)}"
                    }
                }
            }
            p { "Subtotal: {format_rupiah(subtotal)}" }
            if discount > 0 {
                p { "Diskon {DISCOUNT_PERCENT}%: -{format_rupiah(discount)}" }
            }
            p { class: "total", "Total: {format_rupiah(total)}" }
            button { onclick: move |_| nights += 1, "+1 malam" }
        }
    }
}
