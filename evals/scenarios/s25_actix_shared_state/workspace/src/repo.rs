use serde::{Deserialize, Serialize};
use std::sync::Mutex;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Booking {
    pub id: u64,
    pub room: String,
    pub guest: String,
    /// Malam pertama (inklusif) dan hari check-out (eksklusif), format "YYYY-MM-DD".
    pub check_in: String,
    pub check_out: String,
}

#[derive(Debug, Deserialize)]
pub struct NewBooking {
    pub room: String,
    pub guest: String,
    pub check_in: String,
    pub check_out: String,
}

#[derive(Debug, PartialEq)]
pub enum BookingError {
    InvalidRange,
    Overlap(u64),
}

#[derive(Default)]
pub struct BookingRepo {
    inner: Mutex<Inner>,
}

#[derive(Default)]
struct Inner {
    next_id: u64,
    bookings: Vec<Booking>,
}

impl BookingRepo {
    pub fn list(&self, room: Option<&str>) -> Vec<Booking> {
        let inner = self.inner.lock().unwrap();
        inner
            .bookings
            .iter()
            .filter(|b| room.map_or(true, |r| b.room == r))
            .cloned()
            .collect()
    }

    pub fn create(&self, new: NewBooking) -> Result<Booking, BookingError> {
        // Tanggal ISO bisa dibandingkan sebagai string.
        if new.check_in >= new.check_out {
            return Err(BookingError::InvalidRange);
        }
        let mut inner = self.inner.lock().unwrap();
        if let Some(b) = inner.bookings.iter().find(|b| {
            b.room == new.room && new.check_in < b.check_out && b.check_in < new.check_out
        }) {
            return Err(BookingError::Overlap(b.id));
        }
        inner.next_id += 1;
        let booking = Booking {
            id: inner.next_id,
            room: new.room,
            guest: new.guest,
            check_in: new.check_in,
            check_out: new.check_out,
        };
        inner.bookings.push(booking.clone());
        Ok(booking)
    }

    pub fn cancel(&self, id: u64) -> bool {
        let mut inner = self.inner.lock().unwrap();
        let before = inner.bookings.len();
        inner.bookings.retain(|b| b.id != id);
        inner.bookings.len() != before
    }
}
