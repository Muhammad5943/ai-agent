use actix_web::{test, App};
use serde_json::json;

#[actix_web::test]
async fn qty_nol_ditolak() {
    let app = test::init_service(App::new().configure(backend::configure)).await;
    let req = test::TestRequest::post().uri("/api/invoice")
        .set_json(json!({"items": [{"name": "Teh", "unit_price": 5000, "qty": 0}]}))
        .to_request();
    assert_eq!(test::call_service(&app, req).await.status(), 400);
}
