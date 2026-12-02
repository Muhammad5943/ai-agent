use actix_web::{delete, get, post, web, HttpResponse, Responder};
use serde::Deserialize;
use serde_json::json;

use crate::repo::{BookingError, BookingRepo, NewBooking};

#[derive(Deserialize)]
pub struct ListQuery {
    room: Option<String>,
}

#[get("/api/bookings")]
pub async fn list_bookings(
    repo: web::Data<BookingRepo>,
    q: web::Query<ListQuery>,
) -> impl Responder {
    HttpResponse::Ok().json(repo.list(q.room.as_deref()))
}

/// BookingRepo sudah punya Mutex di dalamnya; handler memakai state yang sama dengan list.
#[post("/api/bookings")]
pub async fn create_booking(
    repo: web::Data<BookingRepo>,
    body: web::Json<NewBooking>,
) -> impl Responder {
    match repo.create(body.into_inner()) {
        Ok(b) => HttpResponse::Created().json(b),
        Err(BookingError::InvalidRange) => HttpResponse::BadRequest()
            .json(json!({"error": "check_out harus setelah check_in"})),
        Err(BookingError::Overlap(id)) => HttpResponse::Conflict()
            .json(json!({"error": "kamar sudah dipesan", "conflict_with": id})),
    }
}

#[delete("/api/bookings/{id}")]
pub async fn cancel_booking(repo: web::Data<BookingRepo>, id: web::Path<u64>) -> impl Responder {
    if repo.cancel(id.into_inner()) {
        HttpResponse::NoContent().finish()
    } else {
        HttpResponse::NotFound().json(json!({"error": "booking tidak ditemukan"}))
    }
}
