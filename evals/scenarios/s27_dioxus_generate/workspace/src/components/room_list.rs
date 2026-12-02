use dioxus::prelude::*;

use crate::model::Room;
use crate::utils::format_rupiah;

#[component]
pub fn RoomList(rooms: Vec<Room>, on_select: EventHandler<Room>) -> Element {
    if rooms.is_empty() {
        return rsx! { p { class: "empty", "Tidak ada kamar tersedia" } };
    }
    rsx! {
        ul { class: "room-list",
            for room in rooms {
                li { key: "{room.id}",
                    span { class: "name", "{room.name}" }
                    span { class: "price", "{format_rupiah(room.price_per_night)} / malam" }
                    button {
                        onclick: move |_| on_select.call(room.clone()),
                        "Pilih"
                    }
                }
            }
        }
    }
}
