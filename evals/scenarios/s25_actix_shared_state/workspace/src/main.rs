use actix_web::{middleware::Logger, App, HttpServer};

#[actix_web::main]
async fn main() -> std::io::Result<()> {
    let state = hotel::new_state();
    println!("listening on 127.0.0.1:8080");
    HttpServer::new(move || {
        App::new()
            .wrap(Logger::default())
            .configure(|cfg| hotel::configure(cfg, &state))
    })
    .bind(("127.0.0.1", 8080))?
    .run()
    .await
}
