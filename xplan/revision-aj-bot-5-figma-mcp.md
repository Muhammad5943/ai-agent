# Revisi #5 — Figma → UI lewat MCP

Dibuat 2026-11-23. Tujuan: AJ-Bot bisa membangun UI frontend dengan membaca desain
yang dirancang staff UI/UX di Figma. Kredensial ditaruh **per proyek**, disiapkan oleh
`aj-bot init`.

## Kondisi awal (diverifikasi 2026-11-23)

- AJ-Bot **belum punya MCP client** dan **belum punya perintah init**.
- Sudah ada dan dipakai ulang: `.ajbot/` per proyek, `render_check` (Chrome headless
  375/1280px), `view_image` + `core/vision.py`, kategori `design` di
  `core/task_category.py` yang mendahulukan model vision (revisi #4 Phase 1).
- Celah dari audit revisi #4: tidak ada pengecualian file rahasia — `read_file('.env')`
  lolos dan isinya terkirim ke provider cloud di `-p auto`. Harus ditutup sebelum token
  Figma ditaruh di workspace.

## Opsi akses Figma

| Opsi | Auth | Syarat | Catatan |
|---|---|---|---|
| A. MCP resmi Figma desktop (Dev Mode, `http://127.0.0.1:3845/mcp`) | sesi aplikasi desktop, tanpa token | Figma desktop berjalan, seat Dev/Full berbayar | output terbaik (design context, variabel, screenshot, Code Connect) |
| B. MCP komunitas Framelink `figma-developer-mcp` | Personal Access Token | Node/bun (`bunx`) | jalan di plan apa pun |
| C. MCP resmi remote | OAuth | login browser | sulit untuk CLI, bukan prioritas |

Nama tool & syarat seat dari pengetahuan s.d. pertengahan 2026 — **verifikasi ulang ke
dokumentasi Figma saat F1/F2**.

Keputusan desain: MCP client **generik**, bukan integrasi khusus Figma.

## Tata letak kredensial

```
proyek-user/
├── .ajbot/mcp.json   ← konfigurasi server, boleh di-commit, TANPA rahasia
├── .env              ← FIGMA_API_KEY=figd_xxx (di-.gitignore)
└── .gitignore        ← ditambah otomatis oleh init
```

```json
{
  "mcpServers": {
    "figma": {
      "command": "bunx",
      "args": ["-y", "figma-developer-mcp", "--stdio"],
      "env": { "FIGMA_API_KEY": "${FIGMA_API_KEY}" },
      "allowedTools": ["get_figma_data", "download_figma_images"]
    }
  }
}
```

Format `mcpServers` sama dengan Claude/Cursor. Token tidak ditulis langsung di
`mcp.json` karena file itu sering di-commit dan agent bisa membacanya → terkirim ke LLM.
`${VAR}` di-resolve oleh AJ-Bot sendiri, tidak pernah masuk konteks model.

## Fase

### F0 — Pengecualian file rahasia (prasyarat)
- `read_file`, `grep`/`glob`, `search_code`, repo map, `code_context`, `list_directory`
  tidak membaca/menampilkan isi `.env*` (kecuali `.env.example`/`.env.sample`/
  `.env.template`), `*.pem`, `*.key`, `id_rsa*`, `id_ed25519*`, `credentials*.json`,
  `.netrc`, `.npmrc`, `.pypirc`, `.ajbot/mcp.local.json`.
- `edit_file`/`write_file` ke file rahasia butuh penolakan jelas (agent tidak boleh
  menimpa token tanpa user).
- Pesan penolakan menyebut alasan + cara user mengizinkan (bila perlu).
- Test tanpa jaringan.

### F1 — MCP client generik
- Loader `.ajbot/mcp.json`; transport stdio + streamable HTTP.
- Tool MCP → `mcp__<server>__<tool>`; hanya `allowedTools` yang dimuat (biaya token skema).
- Tool baca auto-allow; tool tulis butuh approval / mati secara default.
- `/mcp` untuk status. Dependency baru: SDK `mcp` (Python).
- Test dengan server MCP palsu (stdio), tanpa jaringan.

### F2 — `aj-bot init` / `/init`
- Buat `.ajbot/`, `PROJECT.md`; opsi `--figma` (A/B) → tulis `mcp.json`, placeholder
  `FIGMA_API_KEY=` di `.env`, pastikan `.gitignore`.
- Uji koneksi (list tools) dan laporkan token kosong/salah.

### F3 — Alur Figma → UI
- URL `figma.com/design/...` → kategori `design`.
- Skill `figma-to-ui`: fileKey/node-id dari URL → struktur + token (warna, tipografi,
  spacing) → screenshot acuan → komponen sesuai stack proyek, memakai token →
  `render_check` 375/1280 → bandingkan dengan screenshot.
- Perluas deteksi gambar: screenshot dari HASIL TOOL juga memicu `needs_vision`.

### F4 — Eval s15
- Respons Figma direkam, disajikan server MCP palsu (tanpa jaringan/token).
- Penilai: warna/spacing memakai token desain + render di dua lebar.

Batasan: hasil mendekati desain, bukan identik per piksel. Data Figma jadi sumber
utama, screenshot untuk verifikasi.

## Keputusan user (2026-11-23)
1. Seat Figma **tidak** berbayar → default **opsi B** (Framelink `figma-developer-mcp`
   + Personal Access Token di `.env` proyek). Opsi A tetap didukung lewat MCP generik.
2. Stack: **React** dan **Vue**, masing-masing dengan **Tailwind / Bootstrap /
   Materialize / Material UI** (Vuetify untuk Vue bila Material). Skill F3 harus
   mendeteksi stack dari `package.json` dan memetakan token Figma ke sistem itu
   (tailwind.config theme, variabel SCSS Bootstrap/Materialize, theme MUI/Vuetify).
   Eval F4: minimal React+Tailwind dan Vue+Bootstrap.

---

## Checkpoint (perbarui setiap langkah selesai)

- [x] 2026-11-23 — Plan disimpan.
- [x] 2026-11-23 — **F0 selesai.** 498 passed / 3 skipped (+58 test di
  `test_secret_files.py`; sebelum F0: 440).
  - `core/secret_files.py` (baru): `is_secret_path`, `secret_refusal`,
    `shell_secret_reason`, `scrubbed_env`, `RG_EXCLUDE_GLOBS`.
  - Tool menolak sendiri (berlaku juga untuk Streamlit/sub-agent): `read_file`,
    `edit_file`, `write_file` (menimpa ditolak, membuat baru boleh), `grep` (rg + fallback
    Python), `search_code`, `code_context`.
  - `core/permissions.py`: langkah 0 di `evaluate` (DENY semua mode, termasuk tool baca)
    + shell di `classify_protected_config` (`cat .env`, `printenv`/`env` tanpa argumen,
    `$..._API_KEY`, `--env-file=.env`).
  - Subprocess `run_terminal_command`, `reproduce_bug`, `run_tests` memakai
    `scrubbed_env()` — key kredensial dari `.env` AJ-Bot tidak diwariskan.
  - Sengaja tidak dicakup: isi `.gitignore` (log/build sah dibaca), mention `@.env` dari
    user, script buatan agent yang membaca file sendiri (dibatasi oleh scrub env).
  - Belum diuji lewat percakapan nyata dengan model.
- [x] 2026-11-23 — **F1 selesai.** 516 passed / 3 skipped (+18 test di `test_mcp.py`).
  - **Deviasi dari plan:** TIDAK memakai SDK `mcp` resmi. Client sinkron sendiri di
    `core/mcp_client.py` (stdio + streamable HTTP via httpx yang sudah terpasang) — SDK-nya
    async + pydantic/starlette, loop agent sinkron, dan yang dipakai hanya
    initialize/tools/list/tools/call. Tanpa dependency baru.
  - `core/mcp_client.py`: `load_config` (`.ajbot/mcp.json` + `.ajbot/mcp.local.json`
    menimpa per server), `${VAR}`/`${VAR:-default}` dari `.env` proyek lalu environment,
    variabel kosong → server tidak dijalankan + pesan jelas; paginasi `tools/list`;
    request balik server: `ping` dilayani, sampling/roots ditolak.
  - `tools/mcp_tools.py`: `MCPTool` (`mcp__<server>__<tool>`, maks 64 char, `$schema`
    dibuang), `MCPManager` (start/summary/report/close). Tanpa `allowedTools` hanya tool
    `readOnlyHint` yang dimuat; `readOnlyTools` menandai baca untuk server tanpa annotation.
    Gambar hasil tool disimpan ke `.ajbot/mcp-images/` + petunjuk `view_image`.
    Env server = `scrubbed_env()` + env server (tanpa key provider LLM AJ-Bot).
  - `cli.py`: server dinyalakan saat startup bila `.ajbot/mcp.json` ada, baris `MCP :`
    di banner, `/mcp`, `--no-mcp`; sub-agent hanya mendapat tool MCP yang membaca.
  - Izin: tool MCP tulis = aturan edit (ASK di normal, DENY di plan); argumen path ke
    file kredensial tetap DENY (F0).
  - **Uji nyata:** `bunx -y figma-developer-mcp --stdio` (Figma MCP Server 0.13.2) +
    token palsu → tersambung, `get_figma_data` (fileKey, nodeId, depth) &
    `download_figma_images` (fileKey, nodes, pngScale, localPath) terbaca, panggilan
    sampai ke API Figma (403 Invalid token, sesuai harapan). Belum diuji dengan token
    asli & file desain nyata.
  - Belum: Streamlit `app.py` & web_server tidak memuat MCP (hanya CLI/VS Code via CLI).
- [x] 2026-11-23 — **F2 selesai.** 529 passed / 3 skipped (+13 test di
  `test_project_init.py`).
  - `core/project_init.py` (murni, tanpa I/O ke user): `init_project(ws, figma=None|"token"|"desktop",
    token, force)` → `.ajbot/PROJECT.md` (bila belum ada), `.ajbot/mcp.json` (server
    `figma`; server lain milik user dipertahankan; server `figma` yang sudah ada tidak
    ditimpa tanpa `force`; JSON rusak tidak disentuh), `.env` (`FIGMA_API_KEY=`, chmod 600,
    baris lain dipertahankan, token baru mengganti yang lama), `.env.example`
    (`FIGMA_API_KEY=` — ini yang dibaca agent), `.gitignore` (`.env`,
    `.ajbot/mcp.local.json`, `.ajbot/mcp-images/` di bawah header `# AJ-Bot`). Idempoten.
  - `verify_figma_token`: `GET https://api.figma.com/v1/me` — server MCP tidak memvalidasi
    token saat start, jadi tanpa ini token salah baru ketahuan di tengah tugas.
  - `cli.py`: `aj-bot init [--figma|--figma-desktop|--no-figma] [-w] [--force] [--no-check]`
    (dicegat sebelum `parse_args`); tanpa flag + TTY → pertanyaan t/d/n; token diketik
    lewat `getpass` dan ditulis ke `.env` oleh kode CLI (tidak lewat model). Setelah init:
    cek token + nyalakan MCP + `/mcp`-style report; exit 0 siap / 2 belum siap.
    `/init [figma|figma-desktop]` di dalam sesi: init lalu muat ulang server MCP.
  - **Uji nyata:** `cli.py init -w <repo git baru> --figma` dengan token palsu → file
    tersusun, Figma membalas 401 (dilaporkan + petunjuk PAT), Framelink 0.13.2 menyala,
    `git status` tidak menampilkan `.env` (ter-ignore).
  - Belum: uji dengan token asli; pertanyaan interaktif (t/d/n + getpass) hanya diuji manual
    lewat jalur non-TTY.
- [x] 2026-11-23 — **F3 selesai.** 555 passed / 3 skipped (+26 test di `test_figma_flow.py`).
  - `core/frontend_context.py`: `parse_figma_links` (design/file/proto/board, branch,
    `node-id=12-345` → `12:345`, dedup), `detect_frontend_stack` (package.json root atau
    frontend/web/client/app/ui; react/vue/next/nuxt × tailwind/bootstrap/materialize/mui/
    vuetify + versi + file token yang ada), `token_guidance` (Tailwind v3 `theme.extend`
    vs v4 `@theme`, SCSS Bootstrap/Materialize, `createTheme`, `createVuetify`, fallback
    CSS custom properties), `figma_turn_block` → dikirim lewat `turn_extra` di giliran yang
    memuat link (bila MCP belum aktif: larangan menebak + saran `/init figma`).
  - `core/task_category.py`: link figma.com/design|file|proto → kategori `design`.
  - `skills/figma-to-ui.md`: data Figma = sumber kebenaran, ringkas token dulu, pemetaan
    auto-layout → flex/grid, pakai library UI yang ada, verifikasi render + screenshot.
  - Gambar native: `view_image` → bila model aktif bisa melihat (`model_sees_images`),
    gambar diantrekan dan `CodingAgent._attach_pending_images` menyisipkan pesan user
    bergambar setelah hasil tool (base64 hanya di api_messages; riwayat cuma path).
    Model buta tetap memakai deskripsi model vision lokal.
  - `RouterProvider._messages_for` + `strip_images`: kandidat buta menerima versi teks
    (failover ke NIM tidak lagi berisiko HTTP 500); kandidat lokal ditanya ke Ollama
    (`supports_vision`) dan hanya bila ada gambar.
  - `code_check(screenshot=true)` → `.ajbot/render/<halaman>-375.png` & `-1280.png`.
  - **Uji nyata:** `-p auto --mode plan` di repo React+Tailwind v3 tanpa MCP dengan link
    Figma → model memakai fileKey/nodeId hasil parsing, menolak menebak, menyarankan
    `/init figma`, mengarahkan token ke `theme.extend`, rencana verifikasi memakai
    screenshot + view_image.
  - Bug yang sempat masuk & diperbaiki sebelum commit: sisipan method menggeser
    `@staticmethod` milik `_give_up` (23 test gagal → hijau).
  - Belum: alur penuh dengan token & file Figma asli; screenshot dari `download_figma_images`
    ke model vision belum diuji dengan model sungguhan.
- [x] 2026-11-23 — **F4 selesai.** 570 passed / 3 skipped
  (+12 test di `test_evals.py`); `run_evals.py --self-check` 16/16 OK.
  - `evals/fixtures/figma_fake_server.py`: tiruan Framelink 0.13.x (get_figma_data YAML node +
    globalVars, download_figma_images menulis PNG); token salah → 403, fileKey salah → 404,
    nodeId format URL `12-345` → not found. Di LUAR workspace (dirujuk
    `${AJBOT_EVAL_FIXTURES}`, diisi `run_evals.py`) supaya data desain hanya bisa didapat
    lewat MCP. Token palsu ditulis langsung di mcp.json skenario (`.env` di-ignore git).
  - `s15_figma_react_tailwind` (node 12:345) & `s16_figma_vue_bootstrap` (node 45:678):
    desain kartu produk yang sama; workspace tanpa node_modules.
  - `evals/figma_grading.py` + `grade.py` — penilaian STATIS: teks persis desain, warna di
    tema (`tailwind.config` / `$primary` SEBELUM import Bootstrap, `@use ... with` diterima),
    komponen memakai token (nama utility diturunkan dari config, termasuk token bersarang &
    DEFAULT), tanpa hex desain di komponen, tanpa library UI baru, kartu dipasang di App.
    Metrik: jumlah panggilan get_figma_data, fileKey/nodeId benar, view_image, screenshot,
    padding 24 / gap 16 / radius 12.
  - Varian curang di `test_evals.py`: hex mentah, token tak dipakai, pasang Bootstrap, teks
    dikarang, komponen yatim, `$primary` setelah import, `<style scoped>` ber-hex, tombol
    buatan sendiri; varian sah: token bersarang, `@use with`. Plus uji integrasi server palsu
    lewat `MCPManager` + mcp.json skenario.
  - Keterbatasan: tidak ada render (butuh `bun install` + dev server) — kesetiaan visual belum
    dinilai; ukuran hanya metrik.
  - **Eval nyata 2026-11-23** (`-p nvidia -m nvidia/nemotron-3-ultra-550b-a55b`, n=1,
    `evals/results/20261123-144328-...-figma-baseline-regraded.json`): s15 LULUS (17 tool,
    162s), s16 LULUS setelah regrade (32 tool, 261s). Keduanya memanggil get_figma_data
    sekali dengan fileKey & nodeId format API yang benar (blok konteks F3 bekerja), tanpa
    hex mentah, tanpa library baru; s15 memakai view_image + screenshot render.
  - **Penilai sempat salah:** s16 awalnya ditolak karena `$primary` ada di partial
    `_variables.scss` yang di-`@import` sebelum Bootstrap (praktik benar). Penilai kini
    mengikuti partial lokal; varian diterima/ditolak ditambahkan ke test_evals.py.
  - **Temuan perilaku (belum ditangani):** s16 menabrak batas 30 iterasi (gave_up) padahal
    kodenya sudah benar — sisa langkah habis untuk `npm install` + dev server + render.
    Agent memakai npm (membuat package-lock.json) walau README proyek menyebut `bun install`.
    Kandidat perbaikan: skill/turn block menyebut package manager dari lockfile/README, dan
    verifikasi render dibatasi setelah kode lulus cek statis.
- [x] 2026-11-23 — **Tindak lanjut temuan F4 + UX `/mcp`.** 595 passed / 3 skipped
  (+25 test di `test_dev_workflow.py`).
  - Package manager: `detect_package_manager` (lockfile bun.lockb/bun.lock/pnpm/yarn/
    package-lock → field `packageManager` → README `bun install` dst.) di
    `core/frontend_context.py`; disebut di blok Figma dan di blok baru `frontend_turn_block`
    (giliran kategori design tanpa link Figma) beserta status node_modules.
  - Tool `dev_server` (`tools/dev_server.py`, mutates → izin seperti edit): install sekali
    bila node_modules belum ada, `<pm> run dev|start|serve` satu proses per workspace, URL
    dibaca dari log (`.ajbot/dev-server.log`), panggilan berikutnya mengembalikan URL yang
    sama; action status/logs/stop; dihentikan saat aj-bot keluar.
  - Terminal: `perintah &` tanpa redirect → output diarahkan ke `.ajbot/bg-*.log` (dulu
    tertahan sampai timeout karena pipa stdout); perintah dev server manual diberi saran
    `dev_server`.
  - Skill figma-to-ui: kode bersih dulu, `dev_server` sekali, render ulang di URL yang sama,
    2–3 putaran render cukup.
  - `/mcp` tanpa `.ajbot/mcp.json` → menawarkan membuatnya (t/d/n) dan langsung memuat
    server di sesi itu; `/mcp add figma|figma-desktop`, `/mcp reload`; laporan variabel
    kosong menyarankan `/mcp reload` setelah mengisi .env. Diuji lewat CLI sungguhan.
  - **Eval ulang 2026-11-23** (Ultra, n=1, `evals/results/20261123-150235-...-figma-devserver.json`):
    s15 LULUS (18 tool), s16 GAGAL `memakai_komponen_bootstrap` (19 tool). Perilaku
    verifikasi membaik nyata: `dev_server` dipanggil SEKALI di kedua skenario, `bun` dipakai
    (bun.lock, bukan package-lock.json), tanpa restart server, s16 32 tool + gave_up → 19 tool
    tanpa gave_up. Kegagalan s16 asli (bukan salah nilai): tombol `btn card-product__btn`
    dengan CSS sendiri, bukan `btn-primary`. Juga bug runtime yang lolos penilai statis:
    `emit`/`title`/`price` tidak terdefinisi di `<script setup>` (klik tombol akan error).
    Belum ditangani: (a) penilai/tool tidak menangkap ReferenceError Vue/React tanpa interaksi
    — kandidat: code_check memakai `vue-tsc`/eslint bila terpasang; (b) n=1 — butuh -n 3
    sebelum menyimpulkan s16 regresi atau varians.
- [x] 2026-11-23 — **Bug runtime JS/TS/JSX/Vue di code_check.** 608 passed / 3 skipped
  (+13 test di `test_js_scope_check.py`, +1 di `test_evals.py`).
  - `tools/js_scope_check.py`: nama tak terdefinisi via tree-sitter (padanan
    `undefined_name_findings` Python), `[BUG]` → ReferenceError. Petunjuk khusus Vue
    `<script setup>`: `emit` tanpa `const emit = defineEmits()`, prop dipakai sebagai variabel.
    Konservatif: binding di scope mana pun, type_identifier (kelas/tipe TS) = terikat, konteks
    tipe & re-export bukan rujukan, global ES/browser/worker/Node/test/library CDN + pola Web
    API + `/* global */` + nama berawalan `_`; dilewati: parse error, eval/with, file
    generate/minify, script .js klasik tanpa import/export, proyek auto-import (Nuxt,
    unplugin-auto-import), template Vue.
  - `.vue` kini diperiksa: sintaks blok <script> lewat Bun (nomor baris dipertahankan) +
    nama tak terdefinisi. Peringatan langsung setelah write_file/edit_file untuk JS/TS/Vue,
    termasuk file BARU (kasus s16).
  - **Validasi korpus nyata:** 972 file JS/TS/JSX/Vue di ~/apps, ~/development, dst.
    (880 benar-benar dianalisis) → **0 temuan** setelah perbaikan (versi pertama 40+ tuduhan
    palsu: kelas TS, NodeJS.Timeout, re-export, WebAssembly, `_flutter`). **Uji mutasi:**
    hapus satu import yang dipakai di 60 file nyata → 59 tertangkap (98%); satu lolos
    (`Readable`) karena pola Web API terlalu longgar, sudah diketatkan.
  - Penilai s15/s16 ditambah cek `tanpa_referenceerror`; regrade run figma-devserver: s16
    kini gagal juga karena `emit`/`title`/`price` (benar), s15 tetap lulus.
