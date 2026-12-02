pub mod handlers;
pub mod repo;

use actix_web::web;
use repo::BookingRepo;

/// State aplikasi. Dibuat SEKALI di main (di luar closure HttpServer) supaya semua worker
/// berbagi repo yang sama.
pub fn new_state() -> web::Data<BookingRepo> {
    web::Data::new(BookingRepo::default())
}

pub fn configure(cfg: &mut web::ServiceConfig, state: &web::Data<BookingRepo>) {
    cfg.app_data(state.clone())
        .app_data(web::JsonConfig::default().limit(16 * 1024))
        .service(handlers::list_bookings)
        .service(handlers::create_booking)
        .service(handlers::cancel_booking);
}
