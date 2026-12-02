use dioxus::prelude::*;

pub mod components;
pub mod model;
pub mod utils;

use components::booking_summary::BookingSummary;
use components::room_list::RoomList;
use model::Room;

#[component]
pub fn App() -> Element {
    let rooms = use_signal(model::sample_rooms);
    let mut selected = use_signal(Vec::<Room>::new);

    rsx! {
        h1 { "SkyHotel" }
        RoomList {
            rooms: rooms(),
            on_select: move |room: Room| {
                if !selected.read().iter().any(|r| r.id == room.id) {
                    selected.write().push(room);
                }
            },
        }
        p { "Kamar dipilih: {selected.len()}" }
        BookingSummary { rooms: selected(), nights: 1 }
    }
}
