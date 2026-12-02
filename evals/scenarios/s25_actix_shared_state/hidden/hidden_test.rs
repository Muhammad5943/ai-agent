use actix_web::{test, App};
use serde_json::{json, Value};

macro_rules! app {
    () => {{
        let state = hotel::new_state();
        test::init_service(App::new().configure(move |c| hotel::configure(c, &state))).await
    }};
}

fn booking(room: &str, guest: &str, cin: &str, cout: &str) -> Value {
    json!({"room": room, "guest": guest, "check_in": cin, "check_out": cout})
}

#[actix_web::test]
async fn booking_baru_201_dan_terlihat_di_daftar() {
    let app = app!();
    let req = test::TestRequest::post().uri("/api/bookings")
        .set_json(booking("101", "Sari", "2026-12-10", "2026-12-12")).to_request();
    let resp = test::call_service(&app, req).await;
    assert_eq!(resp.status(), 201);
    let created: Value = test::read_body_json(resp).await;

    let req = test::TestRequest::get().uri("/api/bookings").to_request();
    let list: Value = test::call_and_read_body_json(&app, req).await;
    assert_eq!(list.as_array().unwrap().len(), 1, "booking yang dibuat harus ada di daftar: {list}");
    assert_eq!(list[0]["id"], created["id"]);
}

#[actix_web::test]
async fn bentrok_ditolak_409_lintas_request() {
    let app = app!();
    for (guest, cin, cout, status) in [
        ("A", "2026-12-10", "2026-12-12", 201),
        ("B", "2026-12-11", "2026-12-13", 409),
        ("C", "2026-12-12", "2026-12-14", 201),
    ] {
        let req = test::TestRequest::post().uri("/api/bookings")
            .set_json(booking("101", guest, cin, cout)).to_request();
        assert_eq!(test::call_service(&app, req).await.status(), status, "tamu {guest}");
    }
}

#[actix_web::test]
async fn booking_bisa_dibatalkan() {
    let app = app!();
    let req = test::TestRequest::post().uri("/api/bookings")
        .set_json(booking("202", "Budi", "2026-12-01", "2026-12-03")).to_request();
    let created: Value = test::call_and_read_body_json(&app, req).await;
    let id = created["id"].as_u64().expect("id");
    let req = test::TestRequest::delete().uri(&format!("/api/bookings/{id}")).to_request();
    assert_eq!(test::call_service(&app, req).await.status(), 204);
    let req = test::TestRequest::get().uri("/api/bookings?room=202").to_request();
    let list: Value = test::call_and_read_body_json(&app, req).await;
    assert_eq!(list, json!([]));
}

#[actix_web::test]
async fn rentang_terbalik_400() {
    let app = app!();
    let req = test::TestRequest::post().uri("/api/bookings")
        .set_json(booking("101", "X", "2026-12-12", "2026-12-10")).to_request();
    assert_eq!(test::call_service(&app, req).await.status(), 400);
}
