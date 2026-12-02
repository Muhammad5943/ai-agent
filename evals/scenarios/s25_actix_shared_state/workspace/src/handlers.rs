use std::sync::Mutex;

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

/// Dipisah dari list karena butuh akses tulis ke repo.
#[post("/api/bookings")]
pub async fn create_booking(
    repo: web::Data<Mutex<BookingRepo>>,
    body: web::Json<NewBooking>,
) -> impl Responder {
    let repo = repo.lock().unwrap();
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
