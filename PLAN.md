# Planning Fitur Tambahan AI Agent

Berikut adalah beberapa ide fitur tambahan yang bisa dikembangkan untuk proyek AI Agent ini:

## 1. Peningkatan Dukungan LLM Provider

*   **Manajemen API Key yang Lebih Baik:**
    *   Validasi API key saat input (misalnya, cek format atau coba koneksi awal).
    *   Dukungan untuk menyimpan API key di tempat yang lebih aman (misalnya, menggunakan *secret manager* atau *keyring* sistem operasi).
    *   Antarmuka di UI (Streamlit) untuk mengelola API key (tambah, edit, hapus) tanpa harus mengedit file `.env` secara manual.
*   **Dukungan Model yang Lebih Dinamis:**
    *   Mengambil daftar model yang tersedia secara *real-time* dari API NVIDIA NIM dan OpenRouter, daripada menggunakan daftar statis di `core/config.py`.
    *   Menampilkan informasi model (konteks, harga, dll.) di UI.
*   **Penanganan Error yang Lebih Robust:**
    *   Menampilkan pesan error yang lebih informatif di UI (misalnya, membedakan antara *rate limit*, API key tidak valid, model tidak ditemukan, dll.).
    *   Opsi untuk *retry* otomatis dengan *exponential backoff* untuk error sementara.

## 2. Peningkatan Kemampuan Agentik

*   **Manajemen Riwayat Percakapan:**
    *   Menyimpan riwayat percakapan (per sesi atau global) agar agent bisa "mengingat" konteks sebelumnya.
    *   Fitur untuk membersihkan atau mengunduh riwayat percakapan.
*   **Manajemen Tools yang Lebih Baik:**
    *   Antarmuka di UI untuk mengaktifkan/menonaktifkan tools tertentu.
    *   Menampilkan log eksekusi tools di UI (input, output, durasi).
*   **Dukungan Multi-Agent (Sederhana):**
    *   Kemampuan untuk mendefinisikan beberapa "persona" atau "peran" agent (misalnya, *Coder*, *Researcher*, *Writer*) dan beralih di antara mereka.

## 3. Peningkatan Antarmuka Pengguna (UI)

*   **Tema Gelap/Terang:**
    *   Tambahkan opsi untuk beralih antara tema gelap dan terang di Streamlit.
*   **Penyesuaian Parameter Model:**
    *   Tambahkan *slider* atau input di UI untuk mengatur parameter model seperti *temperature*, *top_p*, *max_tokens*, dll.
*   **Tampilan Kode yang Lebih Baik:**
    *   Gunakan komponen `st.code` dengan *syntax highlighting* yang lebih baik untuk menampilkan output kode dari agent.

## 4. Fitur Utilitas

*   **Ekspor/Impor Konfigurasi:**
    *   Kemampuan untuk mengekspor pengaturan (API key, model default, dll.) ke file dan mengimpornya kembali.
*   **Log dan Debugging:**
    *   Tambahkan *logging* yang lebih detail untuk membantu *debugging* masalah.
    *   Tampilkan log di UI atau simpan ke file.

---

**Langkah Selanjutnya:**

1.  Prioritaskan fitur mana yang paling penting untuk Anda.
2.  Pilih satu fitur untuk diimplementasikan terlebih dahulu.
3.  Kita bisa mulai merancang dan mengimplementasikan fitur tersebut secara bertahap.
