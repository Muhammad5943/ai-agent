use actix_web::{test, App};
use serde_json::{json, Value};

async fn post(body: Value) -> (u16, Value) {
    let app = test::init_service(App::new().configure(backend::configure)).await;
    let req = test::TestRequest::post().uri("/api/invoice").set_json(body).to_request();
    let resp = test::call_service(&app, req).await;
    let status = resp.status().as_u16();
    let body: Value = serde_json::from_slice(&test::read_body(resp).await).unwrap_or(Value::Null);
    (status, body)
}

#[actix_web::test]
async fn api_mengembalikan_angka_bulat() {
    let (status, body) = post(json!({"items": [{"name": "Kemeja", "unit_price": 19999, "qty": 3}]})).await;
    assert_eq!(status, 200);
    for (k, v) in [("subtotal", 59_997), ("ppn", 6_599), ("total", 66_596)] {
        assert_eq!(body[k].as_i64(), Some(v), "{k}: {body}");
        assert!(body[k].is_i64() || body[k].is_u64(), "{k} harus integer di JSON: {body}");
    }
}

#[actix_web::test]
async fn validasi_tetap_jalan() {
    assert_eq!(post(json!({"items": [{"name": "Teh", "unit_price": 5000, "qty": 0}]})).await.0, 400);
    assert_eq!(post(json!({"items": [{"name": "Retur", "unit_price": -5000, "qty": 1}]})).await.0, 400);
}
