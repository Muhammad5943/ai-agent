---
name: figma-to-ui
description: Membangun UI frontend dari desain Figma lewat MCP — ambil data node, petakan token ke stack proyek (React/Vue × Tailwind/Bootstrap/Materialize/MUI/Vuetify), tulis komponen, lalu verifikasi render terhadap frame acuan
triggers: figma, figma.com, desain figma, design figma, dari figma, sesuai figma, mockup figma, frame figma, slicing, slicing desain, implementasi desain, design to code, desain ke kode
always: false
---

Data Figma adalah **sumber kebenaran**, screenshot hanya untuk memeriksa. Angka (warna, ukuran
huruf, jarak, radius) diambil dari data node, bukan diperkirakan dari gambar. Model yang
"melihat" screenshot lalu menebak `padding: 20px` hampir selalu meleset dari 24px di desain.

## 1. Ambil desain, jangan menebak
- Blok "KONTEKS FIGMA" di giliran ini sudah berisi fileKey & nodeId hasil parsing link. Pakai
  persis (nodeId memakai titik dua, `12:345`).
- Kalau blok itu bilang **MCP Figma belum aktif**: BERHENTI. Jangan menulis UI dari nama file atau
  imajinasi. Minta user menjalankan `/init figma` atau melampirkan screenshot.
- `get_figma_data(fileKey, nodeId)` mengembalikan struktur node + `globalVars` (fills, layout,
  textStyles, effects). Kalau hasilnya terlalu besar, ambil frame yang lebih spesifik atau pakai
  `depth` kecil dulu untuk melihat anak-anaknya, lalu ambil per bagian.
- Gambar/ikon/ilustrasi: `download_figma_images` ke folder aset proyek (mis. `public/assets` atau
  `src/assets`). Tool ini MENULIS file, jadi user akan dimintai izin. Untuk acuan visual, ekspor
  frame utama ke `.ajbot/figma-ref/` lalu `view_image`.

## 2. Ringkas desainnya sebelum menulis kode
Tulis daftar pendek di jawaban (bukan file): komponen apa saja, dan token yang dipakai berulang:
- warna (nama peran: primary, surface, text, border, danger) → hex dari data
- tipografi: family, size, weight, line-height per gaya teks
- spacing: gap & padding auto-layout (biasanya kelipatan 4/8)
- radius, shadow, lebar konten maksimum, breakpoint bila ada frame mobile & desktop
Nilai yang muncul sekali boleh literal; yang berulang WAJIB jadi token.

## 3. Petakan ke stack proyek
Blok konteks menyebut stack & file tema yang SUDAH ada. Aturan:
- Pakai library UI yang sudah terpasang. Jangan menambah Tailwind ke proyek Bootstrap, atau MUI ke
  proyek Vuetify. Dependency baru butuh persetujuan user.
- Token masuk ke tempat token stack itu (lihat baris "Token:" di blok konteks): tailwind.config /
  `@theme`, variabel SCSS Bootstrap/Materialize, `createTheme` MUI, `createVuetify` theme.
- Auto-layout Figma → flex/grid: `layoutMode: HORIZONTAL` = `flex-row`, `VERTICAL` = `flex-col`,
  `itemSpacing` = `gap`, `padding*` = padding, `primaryAxisAlignItems` = justify,
  `counterAxisAlignItems` = align-items. Lebar `FILL` = `flex-1`/`w-full`, `HUG` = auto, `FIXED`
  = ukuran tetap (pertimbangkan max-width supaya tetap responsif).
- Teks: pakai elemen semantik (h1–h3, p, button, label, a) — bukan div semua.
- React: komponen fungsi, props untuk variasi (varian tombol dari Figma = prop `variant`).
  Vue: SFC `<script setup>`, props + slot. Ikuti gaya file yang sudah ada (TS/JS, struktur folder).

## 4. Verifikasi, jangan hanya membaca ulang kode
0. Selesaikan kode dulu sampai `code_check` statis bersih — render tidak memperbaiki salah ketik.
1. Proyek ber-build (Vite/Next/Nuxt): `dev_server` SEKALI. Ia memakai package manager proyek
   (lihat blok konteks — jangan npm di proyek bun), menginstal dependency bila perlu, dan
   memberi URL. Jangan `npm run dev &` sendiri, jangan menyalakan ulang setelah edit: dev
   server memuat ulang perubahan otomatis. Lalu `code_check(render_url=URL, screenshot=true)`;
   untuk HTML biasa `code_check(paths=[...], render=true, screenshot=true)`. Laporan render
   menunjukkan luapan/terpotong di 375px dan 1280px.
2. `view_image` screenshot hasil render dan frame acuan Figma; bandingkan susunan, urutan,
   warna, dan jarak. Sebutkan selisih yang tersisa secara spesifik ("gap kartu 16px, desain 24px").
3. Perbaiki di token/komponen, render ulang (URL yang sama). Selesai bila struktur & token cocok
   dan render bersih — dua sampai tiga putaran render sudah cukup; sisa selisih kecil dilaporkan,
   bukan dikejar sampai batas iterasi habis.

Laporan akhir: komponen yang dibuat, token yang ditambahkan (di file mana), dan selisih yang
sengaja dibiarkan beserta alasannya (mis. font berlisensi tidak tersedia → fallback).
