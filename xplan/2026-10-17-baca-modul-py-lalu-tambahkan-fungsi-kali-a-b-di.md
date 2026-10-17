# Rencana: Baca modul.py lalu tambahkan fungsi kali(a, b) di bawah fungsi yang ada. Jawab singkat.

**Dibuat:** 2026-10-17 10:44  
**Model:** nvidia/nemotron-3-super-120b-a12b  
**Mode:** plan (tidak ada file yang diubah saat rencana ini disusun)

## Permintaan

1. Baca modul.py lalu tambahkan fungsi kali(a, b) di bawah fungsi yang ada. Jawab singkat.
2. Buatkan plan peningkatan ai-agent ini

---

## Analisa Logika
AjBot agent mengimplementasikan loop ReAct (Reasoning and Acting) untuk berinteraksi dengan model bahasa dan menjalankan tool. Alur utamanya terdapat dalam `core/agent.py`:

1. **Inisialisasi**: Agent menerima `LLMProvider` dan `ToolRegistry` melalui dependency injection (baris 218-228).  
2. **Persiapan pesan**: Menggabungkan system prompt (dari `core/prompts.py` dan instruksi skill aktif) dengan riwayat percakapan (baris 555-583).  
3. **Loop utama** (baris 615-898):  
   - Mengelola window token via `ContextManager.fit()` (baris 617) yang mem-pangkasan atau meringkas riwayat lama.  
   - Menyisipkan papan status (`_status_board`) secara periodik untuk mengingatkan tujuan, tugas, fakta terkunci, dan file yang berubah (baris 423-456).  
   - Menerima stream dari provider, memproses konten, thinking, dan tool calls (baris 638-664).  
   - Menangani tiga alur pemanggilan tool:  
     a. Native tool calling (baris 666-699)  
     b. Fallback JSON di teks (baris 701-723)  
     c. Penanganan output terpotong (baris 725-768) dan JSON rusak (baris 771-786).  
   - Setiap tool dieksekusi melalui `_dispatch` (baris 902-990) yang memvalidasi argumen, mencegah loop (`_loop_block`), melacak hasil, dan memutakhirkan status guard (mutated, verified, verify_fail).  
   - Setelah mutasi (edit_file/write_file), agent mengharuskan verifikasi sebelum mengizinkan klaim "selesai" (blok E, baris 800-852). Jika verifikasi gagal atau belum dilakukan, agent memberikan nudge untuk menjalankan pemeriksaan.  
   - Loop berhenti ketika tidak ada tool call lagi (baris 854-856) atau batas iterasi tercapai (baris 857-864).  
4. **Verifikasi**: Fungsi `verification_outcome` (baris 48-86) menilai hasil tool berdasarkan penanda teks (mis. "SINTAKS RUSAK", "test GAGAL") bukan kode keluar.  
5. **Skill sistem**: Playbook markdown dimuat dari `core/skills.py` dan disuntikan ke prompt ketika trigger cocok (baris 147-198). Skill yang selalu aktif (`always: true`) diberikan prioritas rendah agar tidak menghabiskan budget sebelum skill yang relevan (baris 154-158).  
6. **Pelacakan state**: Fakta terkunci disimpan dalam `todo_state` (lihat `tools/todo_tools.py` yang tidak kita baca tetapi disebutkan), dan file yang berubah dilacak oleh `tools/file_state.tracker` untuk mendeteksi staleness (baris 438-450).  

## Masalah
Meskipun agent sudah cukup robust, terdapat beberapa area yang dapat ditingkatkan:

1. **Peringatan budget konteks tidak disampaikan ke user**  
   - Fungsi `history_budget` mengatur `self.budget_warning` ketika window terlalu sempit (baris 265-271), tetapi nilai ini tidak pernah ditampilkan dalam `_status_board` atau elsewhere. Akibatnya, user tidak menyadari bahwa riwayat sedang dipangkas agresif, yang dapat menyebabkan halusinasi karena kehilangan konteks.  
   - Bukti: Tidak ada referensi ke `self.budget_warning` di luar fungsi `history_budget` dan `_status_board` tidak mencetaknya.

2. **Kemampulan untuk otomatis beralih ke editing berbasis baris saat `edit_file` gagal**  
   - Saat `old_string` tidak cocok, agent hanya menolak dan menyarankan user untuk menggunakan `start_line`/`end_line` (baris 1029-1033 dalam `_loop_block`). Namun, agent tidak pernah mencoba pendekatan tersebut secara otomatis, padahal ini adalah solusi yang direkomendasikan sendiri.  
   - Bukti: Dalam `_loop_block`, ketika `edit_file` gagal karena `old_string`, agent hanya mengembalikan pesan error yang menyarankan penggunaan nomor baris, tanpa mencoba lagi dengan pendekatan tersebut.

3. **Seleksi skill hanya berdasarkan kecocokan trigger teks, tanpa mempertimbangkan konteks kegagalan berulang**  
   - Skill dipilih berdasarkan jumlah trigger yang cocok dalam teks permintaan (baris 53-72 dalam `core/skills.py`). Tidak ada mekanisme untuk menambah bobot skill ketika agent mengalami pola kegagalan berulang (mis. verifikasi yang terus gagal).  
   - Bukti: Fungsi `Skill.score` hanya menghitung kecocokan substring; tidak ada masukan dari `guard` atau riwayat tool yang gagal.

4. **Verifikasi bergantung sepenuhnya pada tool eksternal (`code_check`, `run_tests`) tanpa fallback internal**  
   - Jika tidak ada test yang relevan atau linter tidak terkonfigurasi, agent hanya memeriksa sintaks dasar. Tidak ada upaya untuk menghasilkan verifikasi sintetis (mis. menjalankan fungsi dengan input dummy) sebagai lapisan verifikasi tambahan.  
   - Bukti: Fungsi `verification_outcome` hanya menangani `code_check`, `run_tests`, dan `run_terminal_command` (baris 61-84). Tidak ada verifikasi berbasis eksekusi kode sederhana.

5. **Parameter pengawasan loop (MAX_SAME_FAILURE, MAX_FAILURE_STREAK, dll.) adalah konstanta yang tidak dapat disesuaikan tanpa mengubah kode**  
   - Nilai seperti `MAX_SAME_FAILURE = 2` (baris 113) dan `MAX_FAILURE_STREAK = 3` (baris 114) ditetapkan sebagai konstanta. Tidak ada mekanisme untuk menyesuaikannya melalui variabel lingkungan atau file konfigurasi, yang membatasi fleksibilitas untuk model atau tugas yang berbeda.  
   - Bukti: Konstanta didefinisikan di baris 113-120 dan tidak ada referensi ke konfigurasi eksternal.

## Rencana Perubahan
1. **Tampilkan peringatan budget konteks ke user**  
   - File: `core/agent.py`  
   - Ubah: Dalam fungsi `_status_board`, setelah baris 455, tambahkan baris untuk menampilkan `self.budget_warning` jika tidak kosong.  
   - Alasan: Agar user segera tahu ketika riwayat percakapan dipangkas karena window model terlalu kecil, sehingga dapat mengambil tindakan (mis. meningkatkan `OLLAMA_NUM_CTX` atau mengurangi `--max-tokens`).

2. **Otomatis mencoba editing berbasis baris setelah dua kali gagal `old_string`**  
   - File: `core/agent.py`  
   - Ubah: Dalam `_loop_block`, setelah mendeteksi bahwa `tool_name == "edit_file"` dan `guard["failed"].get(signature, 0) >= 1` (yaitu sudah gagal sekali), sebelum mengembalikan pesan error, panggil kembali `edit_file` dengan `start_line` dan `end_line` yang diperoleh dari membaca file terkait (menggunakan `read_file` dengan offset yang sesuai). Jika berhasil, kembalikan hasilnya; jika gagal, lanjutkan dengan pesan error asli.  
   - Alasan: Mengurangi beban pengguna untuk mengulang permintaan dengan format yang berbeda dan meningkatkan tingkat keberhasilan perbaikan file.

3. **Tambahkan trigger kontekstual untuk skill berdasarkan pola kegagalan verifikasi**  
   - File: `core/skills.py`  
   - Ubah: Modifikasi kelas `Skill` untuk menerima atribut tambahan `context_triggers` (daftar kondisi seperti `verification_fail_repeated`). Dalam fungsi `select_skills`, setelah menghitung `hits` dari trigger teks, periksa apakah ada konteks yang cocok (mis. jika `guard.get("verify_fail")` tidak kosong dan berulang, beri bobot tambahan).  
   - Alasan: Memungkinkan skill seperti `debugging.md` atau `solid-design.md` untuk secara otomatis dimuat ketika agent terdeteksi sedang mengalami masalah verifikasi, tanpa perlu pengguna menyebutkan eksplisit.

4. **Tambahkan lapisan verifikasi internal sederhana setelah mutasi**  
   - File: `core/agent.py`  
   - Ubah: Setelah blok yang mengatur `guard["mutated"] = True` (baris 951-956), tambahkan langkah verifikasi internal: jika file yang diubah adalah file Python (.py), coba impor modul tersebut dalam subprocess terbatas dan tangkap eksepsi sintaks atau impor. Jika berhasil, pertimbangkan sebagai verifikasi yang lulus sementara (tetap tetap memerlukan `code_check` atau `run_tests` untuk verifikasi penuh, tetapi dapat mengurangi beban nudge).  
   - Alasan: Menyediakan verifikasi cepat yang tidak bergantung pada tool eksternal, berguna dalam lingkungan di mana linter atau test belum terkonfigurasi sepenuhnya.

5. **Buat parameter pengawasan loop dapat dikonfigurasi melalui variabel lingkungan**  
   - File: `core/agent.py`  
   - Ubah: Ganti konstanta `MAX_SAME_FAILURE`, `MAX_FAILURE_STREAK`, `MAX_BLOCKED_CALLS`, `MAX_CALLS_WHILE_BROKEN`, dan `MAX_ARG_FAILURES` dengan nilai yang diambil dari `os.environ` dengan fallback ke nilai saat ini. Tambahkan penjelasan dalam komentar atau file `.env.example`.  
   - Alasan: Memungkinkan pengguna menyesuaikan sensitivitas agent terhadap perulangan tanpa mengubah kode, sesuai dengan prinsip konfigurasi yang jelas.

## Verifikasi
Untuk setiap perubahan, kita dapat melakukan verifikasi sebagai berikut:

1. **Peringatan budget konteks**  
   - Jalankan agent dengan model yang memiliki window sangat kecil (mis. mengatur `OLLAMA_NUM_CTX=1024`) dan beri permintaan yang panjang sehingga riwayat dipangkas.  
   - Harusnya agent menampilkan peringatan seperti "context window model ini hanya 1024 token, ..." dalam papan status.  
   - Verifikasi: Periksa output agent untuk kehadiran string peringatan tersebut.

2. **Otomatis editing berbasis baris**  
   - Buat file Python dengan fungsi sederhana.  
   - Beri instruksi kepada agent untuk mengubah fungsi tersebut menggunakan `old_string` yang sengaja tidak cocok (mis. spasi yang salah).  
   - Harusnya agent, setelah dua kali gagal, otomatis mencoba menggunakan `start_line`/`end_line` dan berhasil mengubah file tanpa intervensi pengguna.  
   - Verifikasi: Lihat diff file setelah eksekusi agent; pastikan perubahan berhasil dan tidak ada pesan error yang membutuhkan intervensi pengguna.

3. **Trigger kontekstual untuk skill**  
   - Simulasikan situasi di mana agent mengalami verifikasi yang gagal berulang (mis. dengan menyuntikkan kode yang salah sengaja).  
   - Harusnya skill yang relevan (mis. `debugging`) secara otomatis dimuat dan muncul dalam blok "Skill aktif" meskipun tidak ada trigger teks yang cocok dalam permintaan asli.  
   - Verifikasi: Periksa prompt yang dikirim ke model ( dapat dilihat dari log atau dengan menambahkan pencetakan debug ) untuk kehadiran konten skill yang diharapkan.

4. **Lapisan verifikasi internal**  
   - Ubah file Python menjadi sintaks yang tidak valid (mis. menghapus titik dua setelah definisi fungsi).  
   - Jalankan agent untuk melakukan perubahan lain pada file yang sama (mis. menambahkan komentar).  
   - Harusnya agent mendeteksi bahwa file tidak bisa di-parse setelah mutasi dan memberikan nudge untuk memperbaiki sintaks sebelum melanjutkan.  
   - Verifikasi: Pastikan agent tidak mengklaim pekerjaan selesai tanpa pertama-tama memperbaiki kesalahan sintaks.

5. **Parameter loop yang dapat dikonfigurasi**  
   - Atur variabel lingkungan seperti `AJBOT_MAX_SAME_FAILURE=5` dan jalankan agent dalam situasi yang biasanya menyebabkan panggilan tool yang sama ditolak setelah dua kali gagal.  
   - Harusnya agent mengizinkan hingga lima kali gagal sebelum menolak.  
   - Verifikasi: Hitung jumlah kali agent mencoba memanggil tool yang sama sebelum berhenti; sesuaikan dengan nilai yang diatur.

## Risiko & Dampak
1. **Peringatan budget konteks**  
   - Risiko: Menambahkan output ke papan status mungkin membuatnya terlalu berisi jika tidak dikelola dengan baik.  
   - Mitasi: Hanya tampilkan peringatan ketika tidak kosong, dan batasi frekuensi (mis. hanya sekali per giliran).

2. **Otomatis editing berbasis baris**  
   - Risiko: Jika perhitungan `start_line`/`end_line` salah, agent mungkin mengubah bagian yang tidak diinginkan.  
   - Mitasi: Pastikan kita membaca file terlebih dahulu untuk mendapatkan nomor baris yang tepat, dan hanya mencoba setelah dua kali gagal dengan `old_string` (mengurangi risiko kesalahan karena kita sudah memiliki konteks file dari upaya sebelumnya).

3. **Trigger kontekstual untuk skill**  
   - Risiko: Menambah overhead komputasi untuk mengevaluasi kontekstual trigger setiap kali memilih skill.  
   - Mitasi: Kondisional hanya diperiksa ketika ada indikasi kegagalan (mis. `verify_fail` tidak kosong), sehingga overhead minimal.

4. **Lapisan verifikasi internal**  
   - Risiko: Menjalankan impor dalam subprocess mungkin menimbulkan overhead atau masalah keamanan jika tidak diisolasi dengan baik.  
   - Mitasi: Gunakan subprocess dengan timeout yang terbatas dan lingkungan yang terisolasi (mis. tidak mengimpor modul yang tidak terpercaya). Hanya lakukan untuk file yang jelas merupakan modul Python lokal.

5. **Parameter loop yang dapat dikonfigurasi**  
   - Risiko: Pengguna mungkin mengatur nilai yang tidak sesuai, menyebabkan agent terlalu permissive atau terlalu restrittif.  
   - Mitasi: Berikan dokumentasi yang jelas tentang efek setiap parameter dan nilai yang disarankan. Nilai default tetap sesuai dengan nilai saat ini untuk menjaga kompatibilitas.
