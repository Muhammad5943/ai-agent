# Memori Proyek (AJ-Bot)

Catatan yang dikumpulkan AJ-Bot selama bekerja di repositori ini. Isinya ikut dikirim ke model di awal setiap sesi, jadi jaga tetap ringkas. Silakan edit atau hapus baris yang sudah tidak berlaku.

## Jebakan & pelajaran
- Paket RAB/media (openpyxl, matplotlib, reportlab, plotly, moviepy, pydub, librosa) terpasang di .venv/ — env yang dipakai launcher aj-bot. venv/ adalah env lama yang tertinggal, python3 sistem tidak punya paket ini. Jalankan script dengan .venv/bin/python.  _(diperbarui 2026-11-22)_
- Video: ffmpeg binary ADA di PATH tapi terminal agent DITOLAK sistem saat menjalankannya langsung; moviepy/cv2/imageio belum terpasang — edit video via script Python butuh user tambah dependency, atau saya tuliskan perintah ffmpeg untuk user jalankan sendiri.  _(dicatat 2026-11-22)_
- Semua paket RAB/media kini terpasang di venv/bin/python: openpyxl, matplotlib, reportlab, plotly, moviepy 2.1.2, pydub, soundfile, librosa. ffmpeg binary ada tapi tetap DITOLAK dijalankan langsung dari terminal agent — edit video/audio via script Python dengan venv/bin/python.  _(dicatat 2026-11-22)_
