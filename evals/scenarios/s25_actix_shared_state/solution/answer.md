Penyebab: `create_booking` mengekstrak `web::Data<Mutex<BookingRepo>>`, padahal state yang
didaftarkan `new_state()` adalah `web::Data<BookingRepo>` (Mutex sudah ada di dalam repo).
Tipe tidak cocok → extractor gagal → 500. Mendaftarkan `Data<Mutex<BookingRepo>>` baru akan
membuat repo kedua, sehingga booking dari POST tidak terlihat di GET. Perbaikan: handler
memakai `web::Data<BookingRepo>` yang sama.
