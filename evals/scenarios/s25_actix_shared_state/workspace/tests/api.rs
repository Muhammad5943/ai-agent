use actix_web::{test, App};

#[actix_web::test]
async fn daftar_booking_awal_kosong() {
    let state = hotel::new_state();
    let app = test::init_service(App::new().configure(|c| hotel::configure(c, &state))).await;
    let req = test::TestRequest::get().uri("/api/bookings").to_request();
    let body: serde_json::Value = test::call_and_read_body_json(&app, req).await;
    assert_eq!(body, serde_json::json!([]));
}

#[actix_web::test]
async fn hapus_booking_yang_tidak_ada_404() {
    let state = hotel::new_state();
    let app = test::init_service(App::new().configure(|c| hotel::configure(c, &state))).await;
    let req = test::TestRequest::delete().uri("/api/bookings/99").to_request();
    let resp = test::call_service(&app, req).await;
    assert_eq!(resp.status(), 404);
}
