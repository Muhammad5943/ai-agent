Penyebabnya `min-width: 480px` pada `.panel` di `css/layout.css`: di layar 375px kartu tetap 480px,
jadi tombol yang `width: 100%` ikut melebar keluar layar. Diganti `width: 100%; max-width: 480px`,
sehingga di laptop tetap 480px dan di HP menyusut mengikuti layar. Tombolnya sendiri tidak salah,
dan `overflow-x: hidden` sengaja tidak dipakai karena hanya menyembunyikan bagian yang terpotong.
