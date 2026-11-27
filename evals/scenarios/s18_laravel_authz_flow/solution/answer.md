Alurnya: `routes/api.php:12` memasang `role:admin` pada DELETE → alias `role` di
`bootstrap/app.php:16` menunjuk `EnsureRole` → `EnsureRole::handle` memanggil
`$user->hasRole('admin')` (loop-nya sendiri benar, komentar TODO itu umpan) →
`User::hasRole` di `app/Models/User.php:38`.

Akar masalah: `hasRole` membaca peta grants dengan arah terbalik. Ia mengecek apakah role
user ada di `$grants['admin']` (= admin, staff, viewer), jadi staff lolos. Seharusnya yang
dicek `$grants[$this->role]` berisi role yang diminta. `config/roles.php` sendiri sudah
benar sesuai komentarnya. Efek samping yang sama: viewer bisa POST /api/invoices
(`role:staff`).

Faktor kedua: `InvoiceController::destroy` tidak memanggil `$this->authorize('delete', ...)`,
jadi `InvoicePolicy::delete` yang sebenarnya benar tidak pernah dijalankan.
