use actix_web::{post, web, HttpResponse, Responder};
use serde::Deserialize;
use serde_json::json;
use shared::{invoice, LineItem};

#[derive(Deserialize)]
pub struct InvoiceRequest {
    pub items: Vec<LineItem>,
}

/// Item dengan qty 0 atau harga negatif ditolak.
#[post("/api/invoice")]
pub async fn create_invoice(req: web::Json<InvoiceRequest>) -> impl Responder {
    if let Some(bad) = req.items.iter().find(|i| i.qty == 0 || i.unit_price < 0.0) {
        return HttpResponse::BadRequest().json(json!({"error": format!("item tidak valid: {}", bad.name)}));
    }
    let inv = invoice(&req.items);
    HttpResponse::Ok().json(json!({
        "items": req.items.len(),
        "subtotal": inv.subtotal,
        "ppn": inv.ppn,
        "total": inv.total,
    }))
}

pub fn configure(cfg: &mut web::ServiceConfig) {
    cfg.service(create_invoice);
}
