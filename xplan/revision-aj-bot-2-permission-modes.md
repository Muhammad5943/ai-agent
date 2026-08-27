# Revisi AJ-Bot #2 — Mode Izin: `auto`, `plan`, `auto accept`, `manual`

**Tanggal:** 26 Agustus 2026
**Cakupan:** `cli.py`, `core/permissions.py` (baru), `tools/terminal_tools.py`, `tools/base.py`, `app.py` (opsional)
**Tujuan:** AJ-Bot bisa berpindah mode izin seperti Claude Code — di `auto mode on` tidak ada
konfirmasi sama sekali untuk pekerjaan biasa, di `plan mode on` agent dilarang menulis apa pun,
di `auto accept on` hanya edit file yang otomatis, dan di `manual mode` semuanya ditanyakan.
Perpindahan bisa dilakukan **di tengah sesi**, tanpa keluar dan menjalankan ulang CLI.

**Status:** Fase 0-3 dieksekusi 26 Agustus 2026 — lihat [§8 Status Pelaksanaan](#8-status-pelaksanaan).

---

## 0. Ringkasan Eksekutif

Lapisan izin AJ-Bot hari ini sebenarnya sudah punya semua bahan yang dibutuhkan — yang belum
ada adalah **sakelarnya**. Seluruh keputusan izin ditentukan oleh dua boolean CLI (`--safe`,
`--yolo`) yang dibaca langsung di dalam satu fungsi (`cli.py:688`), dan dua boolean itu hanya
bisa diset **sebelum** sesi dimulai. Konsekuensinya:

| Yang Anda rasakan | Penyebab mekanis |
|---|---|
| "Saya harus konfirmasi terus" | Default mode meminta konfirmasi tiap `write_file`/`edit_file`, dan tidak ada cara mematikannya selain keluar lalu jalankan ulang dengan `--yolo` |
| "Tidak ada plan mode" | Lapisan izin hanya bisa menjawab *tanya* atau *boleh* — tidak ada verdict **tolak** yang bisa menahan tool tulis sambil membiarkan tool baca jalan |
| "Tidak bisa ganti mode di tengah jalan" | `args.yolo` / `args.safe` dibaca dari objek `argparse`, bukan dari state sesi yang bisa diubah |
| "`--safe --yolo` diam-diam jadi yolo" | `cli.py:699` mengembalikan `None` untuk `args.yolo` sebelum cabang `args.safe` diperiksa — dua flag yang bertentangan tidak pernah dilaporkan sebagai konflik |

**Tesis perbaikan:** ganti dua boolean itu dengan **satu objek mode** yang hidup di state sesi,
dan pindahkan aturannya ke satu modul yang bisa diuji tanpa jaringan dan tanpa menyentuh file
sungguhan. Setelah itu, "auto mode on", "plan mode on", "auto accept on", dan "manual mode"
hanyalah lima baris tabel — bukan lima cabang `if` baru yang berserakan di `cli.py`.

Nilai tambah gratisnya: lapisan izin yang sama bisa dipakai oleh Streamlit UI, yang **hari ini
tidak punya pemeriksaan izin sama sekali** (`app.py:126` — `on_tool_start` hanya menggambar
status, tidak pernah mengembalikan `False`, sehingga `write_file` dan `run_terminal_command`
berjalan tanpa satu pun konfirmasi di web UI).

---

## 1. Kondisi Sekarang (dengan bukti kode)

### 1.1 Seluruh aturan izin ada di satu fungsi, dan aturannya tercampur dengan sumber keputusannya

```
cli.py:688-741   def needs_approval(name, tool_args) -> str | None
cli.py:743-777   def on_tool_start(...)  — mencetak panel + Prompt.ask("y/t/s")
cli.py:655        approvals = {"always": set(), "denied_all": False}
cli.py:1280-1281  banner: "(YOLO: tanpa konfirmasi)" / "(SAFE: konfirmasi tiap aksi)"
```

`needs_approval` mengembalikan **string alasan atau None**. Bentuk kembalian ini yang
membatasi seluruh fitur: ia hanya bisa mengatakan "tanya dengan alasan ini" atau "boleh".
Tidak ada cara mengatakan "**tolak**, dan jangan tanya user" — yang justru inti dari plan mode.

`approvals["denied_all"]` didefinisikan tapi tidak pernah dibaca di mana pun — sisa niat lama.

### 1.2 Tiga perilaku yang ada hari ini

| Situasi | default | `--safe` | `--yolo` |
|---|---|---|---|
| tool baca (`READ_ONLY_TOOLS`, `cli.py:49`) | jalan | jalan | jalan |
| `write_file` / `edit_file` / `remember_project` | **tanya** | **tanya** | jalan |
| shell biasa (`npm test`, `git diff`) | jalan | **tanya** | jalan |
| shell cocok `DANGEROUS_PATTERNS` | **tanya** | **tanya** | jalan |
| `db_query` baca | jalan | **tanya** | jalan |
| `db_query` tulis | **tanya** | **tanya** | jalan |
| `db_query` `DROP`/`TRUNCATE`/`DELETE` tanpa `WHERE` | **tanya** | **tanya** | **tanya** (satu-satunya carve-out, `cli.py:690-696`) |

Perhatikan kolom `--yolo`: `rm -rf ~/apps`, `git push --force`, dan `curl … | sh` semuanya
berjalan **tanpa konfirmasi**. Itu bukan fitur yang pernah diputuskan — itu efek samping dari
`if args.yolo: return None` yang ditaruh sebelum pemeriksaan `classify_command`.

### 1.3 Daftar tool baca dirawat dengan tangan, dan pernah salah

```python
# cli.py:49-61
READ_ONLY_TOOLS = {
    "list_directory", "glob", "grep", ...
    # Sebelumnya tool seperti ini jatuh ke cabang terakhir needs_approval dan diberi
    # label "mengubah file" di mode --safe — keliru, dan membuat user menyetujui
    # sesuatu yang tidak pernah terjadi.
    "get_codebase_outline", "find_symbols", ...
}
```

Komentarnya sendiri mencatat bug drift-nya. Padahal `tools/base.py:57` sudah punya properti
`BaseTool.mutates` yang dirancang **persis** untuk ini, dan `FunctionTool` sudah menerima
`mutates=` di konstruktornya. Sumber kebenarannya ada dua, dan yang dipakai lapisan izin
justru yang dirawat tangan.

### 1.4 Yang sudah benar dan harus dipertahankan

Tiga hal ini sudah ada dan menjadi fondasi rencana ini — jangan diubah:

1. **Kontrak hook penolakan.** `core/agent.py:889-905`: `on_tool_start` yang mengembalikan
   `False` membuat tool tidak dijalankan dan model menerima pesan `"Ditolak oleh user: …"`.
   Lebih baik lagi, `_dispatch` sudah menangkap `ToolDenied` (`core/agent.py:98, 892`) dan
   memakai **pesan exception-nya** sebagai hasil tool — jalan masuk yang siap pakai untuk
   memberi model alasan penolakan yang spesifik per mode.
2. **`turn_extra`.** `core/agent.py:527` + `cli.py:1103`: instruksi tambahan per giliran
   dikirim sebagai pesan di **ujung** percakapan, bukan disisipkan ke system prompt — karena
   apa pun yang berubah di awal prompt membatalkan prefix cache Ollama (terukur 0,1s → 18,7s).
   Instruksi mode **wajib** lewat jalan ini, bukan lewat `build_system_prompt`.
3. **Carve-out SQL destruktif.** Diperiksa sebelum `--yolo` dan sebelum "selalu izinkan".
   Tidak ada undo untuk `DROP TABLE`. Ini tetap tidak bisa dilewati mode apa pun.

---

## 2. Rancangan: Enam Mode, Satu Tabel

### 2.1 Matriks mode

| id mode | label | Perintah yang mengaktifkan | edit file | shell biasa | shell berbahaya | db baca | db tulis | SQL destruktif |
|---|---|---|---|---|---|---|---|---|
| `plan` | 📋 Plan | `plan mode on`, `/plan` | **TOLAK** | tanya | TOLAK | jalan | **TOLAK** | TOLAK |
| `manual` | 🔒 Manual | `manual mode`, `/manual` | tanya | tanya | tanya | tanya | tanya | tanya |
| `normal` | ⚖ Normal | `/normal` (default saat start) | tanya | jalan | tanya | jalan | tanya | tanya |
| `accept-edits` | ✏ Auto Accept | `auto accept on`, `/accept` | **jalan** | jalan | tanya | jalan | tanya | tanya |
| `auto` | ⚡ Auto | `auto mode on`, `/auto` | **jalan** | **jalan** | tanya¹ | jalan | **jalan** | tanya |
| `bypass` | ☠ Bypass | `--yolo`, `/mode bypass` | jalan | jalan | **jalan** | jalan | jalan | tanya |

¹ Inilah satu-satunya tempat `auto` berhenti: perintah yang **tidak bisa dibatalkan atau
menyentuh dunia luar** (`rm -rf`, `mkfs`, `dd if=`, `git push --force`, `git reset --hard`,
`git clean -f`, `curl|sh`, `npm publish`, `docker system prune`, `shutdown`, fork bomb, `sudo`).
Pekerjaan sehari-hari — `pytest`, `npm run build`, `git diff`, `git commit` — jalan tanpa tanya.

**Kompatibilitas mundur:**
- `--safe` → `--mode manual`
- `--yolo` → `--mode bypass` (perilakunya **identik** dengan hari ini, termasuk membiarkan
  `rm -rf` jalan — supaya tidak ada regresi bagi skrip/kebiasaan lama)
- tanpa flag → `--mode normal` (identik dengan default hari ini)

Jadi tidak ada satu pun perilaku lama yang berubah. Yang baru adalah `plan`, `accept-edits`,
`auto`, dan kemampuan berpindah di tengah sesi.

### 2.2 Keputusan desain yang perlu Anda tahu

**Mengapa `auto` ≠ `bypass`?** Karena permintaan Anda adalah "tidak perlu konfirmasi", bukan
"boleh menghapus repo saya". `auto` menghapus 100% konfirmasi dari alur kerja normal (baca →
edit → test → commit) dan hanya berhenti pada belasan pola yang tidak punya undo. Dalam sesi
coding biasa Anda tidak akan pernah melihat prompt di mode `auto`. Kalau Anda memang mau
benar-benar tanpa rem, `bypass` tetap ada dan tetap bisa dipanggil `--yolo`.

**Mengapa `normal` tetap ada terpisah dari `manual`?** Supaya perilaku default hari ini tidak
berubah — orang yang menjalankan `aj-bot` tanpa flag mendapat pengalaman yang sama persis.
Kalau nanti Anda merasa lima mode terlalu banyak, hapus `normal` dari `MODES` dan ubah satu
konstanta `DEFAULT_MODE = "manual"` — tidak ada kode lain yang perlu disentuh. Itu memang
alasan bentuk tabel ini dipilih.

**Mengapa plan mode MENOLAK, bukan MENANYA?** Kalau plan mode hanya menanya, ia tidak
menghasilkan apa pun selain kelelahan menekan `t`. Yang berguna adalah **model tahu** bahwa
ia sedang menyusun rencana, sehingga ia berhenti mencoba menulis dan mulai menulis rencananya.
Itu butuh dua hal sekaligus: verdict `DENY` di lapisan izin, dan blok instruksi di `turn_extra`.
Satu saja tidak cukup — tanpa instruksi, model akan menabrak penolakan berulang kali sampai
loop guard (`core/agent.py:947`) memutus giliran.

---

## 3. Rencana Berfase

Urutan ini disengaja: Fase 0 tidak mengubah perilaku apa pun (murni refactor + test), sehingga
kalau ada yang rusak di Fase 1+, penyebabnya pasti fitur baru — bukan pemindahan kode.

---

### FASE 0 — Ekstraksi lapisan izin (½ hari) · **jangan dilewati**

**Tujuan:** memindahkan aturan izin keluar dari `cli.py` tanpa mengubah satu pun keputusannya.

#### 0.1 File baru: `core/permissions.py`

```python
"""
Lapisan izin AJ-Bot: satu tempat yang memutuskan boleh / tanya / tolak.

Modul ini SENGAJA tidak tahu apa-apa soal rich, argparse, atau input user. Ia menerima
fakta (nama tool, argumen, mode aktif) dan mengembalikan putusan. Semua interaksi —
panel, Prompt.ask, "selalu izinkan" — tetap milik cli.py. Pemisahan ini yang membuat
seluruh matriks mode bisa diuji tanpa jaringan dan tanpa menyentuh file sungguhan.
"""

from dataclasses import dataclass
from enum import Enum

from tools.database_tools import classify_db_call, is_destructive_sql
from tools.terminal_tools import classify_command, classify_hard_stop


class Decision(str, Enum):
    ALLOW = "allow"    # jalankan tanpa bertanya
    ASK = "ask"        # tanya user
    DENY = "deny"      # tolak, JANGAN tanya user (plan mode)


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    reason: str = ""
    # sticky=False berarti pilihan "s" (selalu izinkan) TIDAK berlaku untuk putusan ini.
    # Dipakai untuk SQL destruktif: sekali diizinkan selamanya = hilangnya satu-satunya
    # perlindungan yang kita punya.
    sticky: bool = True

    @property
    def allowed(self) -> bool:
        return self.decision is Decision.ALLOW


@dataclass(frozen=True)
class Mode:
    id: str
    label: str          # ditampilkan di banner & prompt, mis. "⚡ Auto"
    hint: str           # satu baris untuk /mode dan /help
    edits: Decision     # write_file, edit_file, remember_project
    shell: Decision     # perintah shell yang TIDAK cocok pola bahaya
    db_read: Decision
    db_write: Decision
    dangerous_shell: Decision = Decision.ASK   # cocok DANGEROUS_PATTERNS
    hard_stop: Decision = Decision.ASK         # subset yang tidak bisa dibatalkan
    style: str = "dim"  # warna rich untuk banner


A, K, D = Decision.ALLOW, Decision.ASK, Decision.DENY

MODES: dict[str, Mode] = {
    "plan": Mode("plan", "📋 Plan",
                 "Hanya membaca & menyusun rencana — semua penulisan ditolak.",
                 edits=D, shell=K, db_read=A, db_write=D,
                 dangerous_shell=D, hard_stop=D, style="cyan"),
    "manual": Mode("manual", "🔒 Manual",
                   "Konfirmasi untuk SETIAP aksi yang mengubah state.",
                   edits=K, shell=K, db_read=K, db_write=K, style="yellow"),
    "normal": Mode("normal", "⚖ Normal",
                   "Konfirmasi untuk perubahan file & perintah berisiko.",
                   edits=K, shell=A, db_read=A, db_write=K, style="green"),
    "accept-edits": Mode("accept-edits", "✏ Auto Accept",
                         "Edit file langsung jalan; shell berisiko & database tetap ditanya.",
                         edits=A, shell=A, db_read=A, db_write=K, style="blue"),
    "auto": Mode("auto", "⚡ Auto",
                 "Tanpa konfirmasi. Hanya berhenti pada aksi yang tidak bisa dibatalkan.",
                 edits=A, shell=A, db_read=A, db_write=A, style="magenta"),
    "bypass": Mode("bypass", "☠ Bypass",
                   "Tanpa rem sama sekali (kecuali SQL destruktif). Setara --yolo lama.",
                   edits=A, shell=A, db_read=A, db_write=A,
                   dangerous_shell=A, hard_stop=A, style="red"),
}

DEFAULT_MODE = "normal"
# Urutan siklus untuk Shift+Tab / "/mode next". `bypass` sengaja TIDAK ikut siklus:
# mode tanpa rem harus diminta dengan sengaja, bukan kesampaian karena menekan tab
# sekali terlalu banyak.
CYCLE = ["normal", "accept-edits", "auto", "plan"]

MUTATING_FILE_TOOLS = {"write_file", "edit_file", "remember_project"}
SHELL_TOOLS = {"run_terminal_command", "run_tests"}


def evaluate(mode: Mode, name: str, tool_args: dict, *,
             is_read_only, always_allow: set[str]) -> Verdict:
    """
    Putusan untuk satu pemanggilan tool.

    is_read_only: callable(name) -> bool. Disuntikkan, bukan diimpor, supaya sumber
        kebenarannya bisa berpindah ke BaseTool.mutates tanpa mengubah modul ini.
    always_allow: tool yang sudah dijawab "s" (selalu) oleh user di sesi ini.

    URUTAN PEMERIKSAAN PENTING dan tidak boleh diacak:
      1. SQL destruktif  — di atas segalanya, termasuk di atas bypass. Tidak ada undo.
      2. Verdict DENY    — plan mode harus menang atas "selalu izinkan" yang disetujui
                           user SEBELUM ia masuk plan mode.
      3. Tool baca       — tidak pernah perlu izin.
      4. always_allow    — persetujuan sticky user.
      5. Tabel mode.
    """
    # 1
    if name == "db_query" and is_destructive_sql(str(tool_args.get("query", ""))):
        why = classify_db_call(tool_args.get("db_type", ""), tool_args.get("query", ""))
        return Verdict(Decision.ASK, f"query database TIDAK BISA DIBATALKAN — {why}",
                       sticky=False)

    verdict = _by_mode(mode, name, tool_args)

    # 2
    if verdict.decision is Decision.DENY:
        return verdict
    # 3
    if is_read_only(name):
        return Verdict(Decision.ALLOW)
    # 4
    if name in always_allow:
        return Verdict(Decision.ALLOW)
    # 5
    return verdict


def _by_mode(mode: Mode, name: str, tool_args: dict) -> Verdict:
    if name in SHELL_TOOLS:
        cmd = str(tool_args.get("command", ""))
        hard = classify_hard_stop(cmd)
        if hard:
            return Verdict(mode.hard_stop, f"perintah ini {hard} dan TIDAK BISA DIBATALKAN",
                           sticky=False)
        danger = classify_command(cmd)
        if danger:
            return Verdict(mode.dangerous_shell, f"perintah ini {danger}")
        return Verdict(mode.shell, "menjalankan perintah shell")

    if name == "db_query":
        why = classify_db_call(tool_args.get("db_type", ""), tool_args.get("query", ""))
        if why:
            return Verdict(mode.db_write, f"{why} di database")
        return Verdict(mode.db_read, "membaca database")

    if name in MUTATING_FILE_TOOLS:
        return Verdict(mode.edits, "mengubah file")

    # Tool tak dikenal & tidak read-only: ikut aturan edit. Default aman.
    return Verdict(mode.edits, f"menjalankan '{name}'")
```

#### 0.2 `tools/terminal_tools.py` — tambah `classify_hard_stop`

`DANGEROUS_PATTERNS` tetap 2-tuple (jangan diubah jadi 3-tuple: `terminal_tools.py:37`
melakukan `for pattern, reason in DANGEROUS_PATTERNS`, dan pola itu dipakai di tempat lain).
Yang ditambahkan adalah satu set alasan yang termasuk "tidak bisa dibatalkan":

```python
# Alasan (kolom kedua DANGEROUS_PATTERNS) yang efeknya TIDAK BISA DIBATALKAN atau
# menyentuh dunia luar. Mode `auto` tetap berhenti di sini; mode `bypass` tidak.
# Yang SENGAJA tidak masuk daftar ini karena masih bisa diperbaiki: "membuka izin file
# sepenuhnya" (chmod 777) dan "membunuh proses secara paksa" (kill -9).
HARD_STOP_REASONS = {
    "menghapus file/direktori secara rekursif atau paksa",
    "menjalankan perintah sebagai root",
    "memformat filesystem",
    "menulis langsung ke device/disk",
    "menulis langsung ke disk",
    "force push ke remote",
    "membuang perubahan lokal permanen",
    "menghapus file untracked",
    "mematikan/merestart sistem",
    "fork bomb",
    "mengeksekusi script dari internet langsung",
    "mempublikasikan package",
    "menghapus resource docker",
    "menghapus tabel/database",
}


def classify_hard_stop(command: str) -> str | None:
    """Alasan bahaya yang tidak bisa dibatalkan, atau None."""
    reason = classify_command(command)
    return reason if reason in HARD_STOP_REASONS else None
```

> Catatan pemeliharaan: mengikat set ini ke **string alasan** berarti mengubah teks alasan di
> `DANGEROUS_PATTERNS` akan diam-diam melepas rem. Fase 7 menambahkan test yang gagal kalau
> ada anggota `HARD_STOP_REASONS` yang tidak lagi muncul di `DANGEROUS_PATTERNS`.

#### 0.3 Sumber kebenaran "tool baca" pindah ke `BaseTool.mutates`

```python
# cli.py — mengganti pembacaan langsung READ_ONLY_TOOLS
def is_read_only(name: str) -> bool:
    tool = tool_registry.get(name)
    if tool is None:
        return False          # tool tak dikenal: jangan pernah dianggap aman
    return not tool.mutates
```

`READ_ONLY_TOOLS` di `cli.py:49` **tidak dihapus** — ia berubah peran menjadi daftar
ekspektasi yang dipakai satu test untuk mendeteksi drift (Fase 7). Prasyaratnya: audit
`mutates` di seluruh tool. Yang perlu diperiksa manual, karena `FunctionTool` default-nya
`mutates=False`: `todo_write`, `remember_fact`, `remember_project`, `delegate_task`,
`code_indexer`, `db_query`. `remember_project` menulis file → harus `mutates=True`.
`delegate_task` sendiri tidak menulis, tapi sub-agent di dalamnya bisa — lihat Fase 3.4.

#### 0.4 Sambungkan ke `cli.py` tanpa mengubah perilaku

```python
# cli.py — state sesi menggantikan dua boolean
mode_state = {"mode": MODES[resolve_startup_mode(args)]}   # lihat Fase 5

def needs_approval(name, tool_args) -> Verdict:
    return evaluate(mode_state["mode"], name, tool_args,
                    is_read_only=is_read_only,
                    always_allow=approvals["always"])
```

**Verifikasi Fase 0:** jalankan `test_permissions.py` (Fase 7) dengan mode `normal`, `manual`,
`bypass` dan pastikan tabel §1.2 tereproduksi baris per baris. Tidak ada fitur baru yang
menyala di fase ini.

---

### FASE 1 — Flag `--mode` + tampilan (½ hari)

#### 1.1 argparse

```python
parser.add_argument("--mode", choices=list(MODES), default=None,
                    help="Mode izin: plan | manual | normal | accept-edits | auto | bypass")
# Dipertahankan sebagai alias, tidak di-deprecate: sudah ada di skrip & kebiasaan.
parser.add_argument("--safe", action="store_true", help="Alias --mode manual")
parser.add_argument("--yolo", action="store_true", help="Alias --mode bypass")
parser.add_argument("--plan", action="store_true", help="Alias --mode plan")
```

`resolve_startup_mode(args)` menolak kombinasi yang bertentangan **dengan pesan jelas**,
bukan diam-diam memilih salah satu seperti hari ini:

```python
def resolve_startup_mode(args) -> str:
    chosen = [m for flag, m in (("safe", "manual"), ("yolo", "bypass"), ("plan", "plan"))
              if getattr(args, flag, False)]
    if args.mode:
        chosen.append(args.mode)
    unik = set(chosen)
    if len(unik) > 1:
        console.print(f"[red]Mode bertentangan: {', '.join(sorted(unik))}. Pilih satu.[/red]")
        sys.exit(2)
    return chosen[0] if chosen else (os.getenv("AJBOT_MODE") or DEFAULT_MODE)
```

#### 1.2 Banner & prompt

Banner (`cli.py:1270-1283`) mengganti dua `if` inline dengan satu baris mode:

```
Mode      : ⚡ Auto  (tanpa konfirmasi; hanya berhenti pada aksi yang tidak bisa dibatalkan)
```

Prompt input membawa mode aktif, supaya tidak pernah ada keraguan sedang di mode apa saat
mengetik permintaan berikutnya — ini penting justru di mode `auto`, karena di sana tidak ada
lagi prompt konfirmasi yang mengingatkan Anda:

```python
label = mode_state["mode"]
user_input = Prompt.ask(f"\n[bold blue]You[/bold blue] [{label.style}]{label.label}[/{label.style}]")
```

Mode `bypass` juga mencetak peringatan sekali saat sesi dimulai (`rm -rf` jalan tanpa tanya).

---

### FASE 2 — Berpindah mode di tengah sesi (½ hari)

#### 2.1 Slash command

Ditaruh di REPL bersama `/skills`, `/role`, dst. (`cli.py:1310` ke bawah):

| Perintah | Efek |
|---|---|
| `/mode` | tabel semua mode, tanda ● di yang aktif |
| `/mode <id>` | pindah ke mode itu |
| `/mode next` | siklus `normal → accept-edits → auto → plan → normal` |
| `/mode save` | simpan mode aktif ke `<workspace>/.ajbot/settings.json` |
| `/auto`, `/plan`, `/accept`, `/manual`, `/normal`, `/bypass` | jalan pintas |

#### 2.2 Frasa bahasa manusia

Anda memintanya dengan kalimat, bukan slash — jadi kalimatnya ikut dikenali. Kunci
keamanannya: **hanya cocok bila SELURUH baris adalah frasa itu**. Kalau tidak, permintaan
sah seperti "buatkan plan mode untuk aplikasi absensi" akan dibajak menjadi ganti mode.

```python
MODE_PHRASES = {
    "auto":         ("auto mode on", "auto mode nyala", "mode auto", "auto on",
                     "nyalakan auto", "aktifkan auto mode", "tanpa konfirmasi",
                     "jangan tanya lagi"),
    "plan":         ("plan mode on", "plan mode", "mode plan", "rencana dulu",
                     "jangan diubah dulu"),
    "accept-edits": ("auto accept on", "auto accept", "accept edits", "terima edit otomatis"),
    "manual":       ("manual mode", "manual mode on", "mode manual", "manual"),
    "normal":       ("normal mode", "mode normal", "auto mode off", "matikan auto mode",
                     "plan mode off", "auto accept off"),
}

def match_mode_phrase(line: str) -> str | None:
    key = " ".join(line.lower().strip().strip(".!").split())
    for mode_id, frasa in MODE_PHRASES.items():
        if key in frasa:
            return mode_id
    return None
```

Dipanggil **sebelum** `queue_user_message`, dan saat cocok mencetak konfirmasi seperti
`Mode → ⚡ Auto (tanpa konfirmasi …)` lalu `continue` — pesannya tidak pernah sampai ke model,
jadi tidak membuang token dan tidak mengotori riwayat.

#### 2.3 Shift+Tab (opsional, kerjakan terakhir)

`Prompt.ask` milik rich berujung ke `input()`, jadi `readline` berlaku dan Shift+Tab bisa
diikat ke makro:

```python
try:
    readline.parse_and_bind(r'"\e[Z": "/mode next\n"')   # GNU readline
except Exception:
    pass   # libedit (macOS bawaan) memakai sintaks lain — jalan pintas /m tetap ada
```

**Peringatan jujur:** tidak semua terminal mengirim `\e[Z` untuk Shift+Tab, dan `libedit`
tidak menerima sintaks ini. Karena itu ini item opsional, dan `/mode next` + `/m` tetap jadi
jalan utama. Jangan habiskan waktu di sini sebelum Fase 1-5 selesai.

---

### FASE 3 — Plan mode yang benar-benar bekerja (1 hari)

Ini bagian yang paling mudah dikerjakan setengah-setengah, jadi keempat langkahnya wajib.

#### 3.1 Penolakan yang informatif, bukan `return False`

`_dispatch` sudah menangkap `ToolDenied` dan memakai pesannya sebagai hasil tool
(`core/agent.py:892`). Manfaatkan itu — jangan pakai `return False` yang pesannya generik:

```python
if verdict.decision is Decision.DENY:
    console.print(f"[cyan]⊘ {name} ditahan plan mode[/cyan] [dim]({verdict.reason})[/dim]")
    raise ToolDenied(
        f"MODE PLAN aktif — '{name}' tidak dijalankan. Anda sedang menyusun rencana, "
        f"bukan mengeksekusinya. Lanjutkan dengan tool BACA (read_file, grep, code_context, "
        f"repo_map, impact_analysis) untuk mengumpulkan fakta, lalu tulis rencana akhir "
        f"sebagai teks: file mana yang akan diubah, perubahan apa, dan cara memverifikasinya. "
        f"JANGAN memanggil tool penulisan lagi di mode ini."
    )
```

#### 3.2 Instruksi mode lewat `turn_extra`

```python
PLAN_BLOCK = """\
=== MODE: PLAN ===
Anda dalam mode perencanaan. Tool penulisan (write_file, edit_file, db_query yang mengubah
data, perintah shell yang mengubah state) DINONAKTIFKAN dan akan ditolak.

Yang harus Anda lakukan:
1. Kumpulkan fakta dengan tool baca sampai cukup untuk membuat rencana yang konkret.
2. Jawab dengan rencana: daftar bernomor berisi file:baris yang akan diubah, perubahan apa,
   dan bagaimana hasilnya diverifikasi (test/perintah mana).
3. Sebutkan risiko dan apa yang akan ikut terpengaruh (pakai impact_analysis bila relevan).
4. Berhenti. Jangan menulis kode implementasi lengkap; user akan menyetujui rencananya dulu.
"""
```

Digabung ke `turn_extra` yang sudah ada:

```python
turn_extra="\n\n".join(x for x in (mode_turn_block(), render_skills(fresh)) if x)
```

`mode_turn_block()` mengembalikan `PLAN_BLOCK` selama plan mode aktif, dan string kosong untuk
mode lain — **dengan satu pengecualian penting** di 3.3.

#### 3.3 Riwayat harus tahu saat mode berubah

`turn_extra` ikut disimpan sebagai riwayat (`core/agent.py:527`, memang disengaja supaya
prefix berikutnya identik). Artinya: kalau Anda keluar dari plan mode, `PLAN_BLOCK` dari
giliran-giliran sebelumnya **masih ada di riwayat** dan model bisa menyimpulkan bahwa ia masih
dilarang menulis. Gejalanya: rencana disetujui, tapi agent terus menawarkan rencana.

Penawarnya: pada giliran pertama setelah keluar dari plan mode, kirim blok pembatalan yang
eksplisit.

```python
PLAN_EXIT_BLOCK = """\
=== MODE BERUBAH: PLAN → {label} ===
Instruksi "MODE: PLAN" di pesan-pesan sebelumnya SUDAH TIDAK BERLAKU. Rencana Anda disetujui
user. Sekarang laksanakan: baca ulang file yang akan diubah sebelum mengeditnya, lakukan
perubahan, lalu verifikasi dengan code_check/run_tests.
"""
```

#### 3.4 Sub-agent tidak boleh jadi pintu belakang

`run_subagent` (`cli.py:789`) membangun registry sendiri dan `sub_tool_start`
(`cli.py:811`) meneruskan ke `needs_approval`/`on_tool_start` yang sama — jadi penolakan
plan mode **ikut** berlaku. Tapi ada dua hal yang perlu ditambahkan:

1. Registry sub-agent di plan mode dibangun tanpa tool penulisan sama sekali (`write_file`,
   `edit_file`) — lebih murah daripada membiarkan model kecil membuang iterasi menabrak
   penolakan, dan lebih hemat token skema.
2. Prompt sub-agent diberi tambahan satu baris: "mode plan aktif, laporkan temuan, jangan
   mengubah apa pun."

#### 3.5 Keluar dari plan mode

Setelah giliran selesai di plan mode, cetak tawaran eksplisit:

```
[dim]Rencana selesai. Setujui dengan /auto (laksanakan tanpa konfirmasi),
/accept (edit otomatis, shell tetap ditanya), atau /normal. Tetap di plan: Enter.[/dim]
```

Alur ini yang mengubah plan mode dari "mode yang melarang" menjadi "gerbang persetujuan" —
padanan fungsional `ExitPlanMode` di Claude Code, tanpa perlu tool baru.

---

### FASE 4 — Rem darurat untuk mode `auto` (½ hari)

Di mode `auto` tidak ada lagi prompt yang jadi titik jeda alami. `--max-iterations` default 50
berarti satu perintah yang salah paham bisa menghasilkan puluhan penulisan file tanpa satu pun
kesempatan Anda menghentikannya. Tiga rem, semuanya murah:

**4.1 Ctrl+C tetap satu-satunya jalan cepat, dan sudah bekerja.** `run_turn` menangkap
`KeyboardInterrupt` dan menyimpan riwayat (`cli.py:1114`). Yang perlu ditambah hanya
pengingat di banner mode `auto`: "Ctrl+C untuk menghentikan giliran."

**4.2 Anggaran mutasi per giliran.** Setelah N penulisan file dalam SATU giliran tanpa satu
pun verifikasi yang lulus, mode `auto` menanyakan satu kali:

```python
AUTO_MUTATION_LIMIT = 12    # dari .ajbot/settings.json

# di on_tool_start, setelah verdict ALLOW dan sebelum eksekusi:
if mode.id in ("auto", "accept-edits", "bypass") and name in MUTATING_FILE_TOOLS:
    turn_stats["mutations"] += 1
    if turn_stats["mutations"] == AUTO_MUTATION_LIMIT:
        # Satu kali per giliran, bukan tiap kali — kalau tidak, rem ini berubah
        # menjadi mode manual yang menyamar.
        ...tanya: "sudah 12 file diubah di giliran ini. Lanjut?" [y/t]
```

Ini bersandar pada gerbang verifikasi yang sudah ada (`guard["verified"]`,
`core/agent.py:906-932`): 12 penulisan tanpa satu pun `code_check`/`run_tests` yang lulus
adalah tanda agent sedang berputar, bukan sedang bekerja.

**4.3 Backup sebelum tulis pertama di mode auto.** Repo sudah punya direktori `.backups/`.
Di mode `auto`/`bypass`, salin versi lama file ke `.backups/<timestamp>/` sebelum
`write_file`/`edit_file` pertama menyentuhnya. Ini yang membuat "tanpa konfirmasi" bisa
diterima: undo-nya ada, walau manual. *(Opsional bila workspace sudah git-bersih — cek
`_git_context` di `core/prompts.py:172` sudah tahu status git.)*

---

### FASE 5 — Mode yang diingat (½ hari)

Presedennya sudah ada: skill dibaca dari `<workspace>/.ajbot/skills/` (`cli.py:1364`). Mode
ikut konvensi yang sama.

**Urutan presedensi (dari yang paling menang):**

1. `/mode <id>` di dalam sesi
2. `--mode` / `--safe` / `--yolo` / `--plan`
3. `AJBOT_MODE` (env — untuk CI/skrip)
4. `<workspace>/.ajbot/settings.json` → `{"mode": "auto", "auto_mutation_limit": 12}`
5. `DEFAULT_MODE = "normal"`

`/mode save` menulis nomor 4. **`bypass` sengaja tidak boleh disimpan** ke settings.json —
mode tanpa rem tidak boleh menjadi keadaan yang Anda lupa sedang aktif; ia harus diminta
ulang setiap sesi.

Mode **tidak** disimpan ke `.sessions/last.json`: `-c/--continue` melanjutkan percakapan, dan
melanjutkan percakapan tidak seharusnya diam-diam memulihkan izin tulis penuh.

*(Opsional, di sini tempatnya)* Sambungkan `core/permissions.py` ke Streamlit UI. `app.py:126`
hari ini menjalankan semua tool tanpa satu pun pemeriksaan — secara efektif mode `bypass`
permanen, tanpa ada yang pernah memilihnya. Minimal: baca mode dari settings.json dan tolak
tool yang verdict-nya `ASK`/`DENY` dengan pesan "jalankan lewat CLI untuk menyetujui".

---

### FASE 6 — Dokumentasi (2 jam)

- **`HELP_TEXT`** (`cli.py:288`): bagian `[bold]Opsi[/bold]` mendapat `--mode`; bagian
  `[bold]Perintah dalam sesi[/bold]` mendapat `/mode`; dan satu bagian baru
  `[bold]Mode izin[/bold]` berisi tabel §2.1 dalam bentuk enam baris pendek.
- **`README.md`**: satu bagian dengan contoh nyata — `aj-bot --mode plan "kenapa login
  lambat?"` lalu `aj-bot --mode auto "perbaiki sesuai rencana"`.
- Baris "Query database yang menghapus data selalu minta konfirmasi, bahkan di mode --yolo"
  di `HELP_TEXT:365` diperbarui menjadi "…di mode apa pun, termasuk `auto` dan `bypass`".

---

### FASE 7 — Pengujian (½ hari)

File baru `test_permissions.py`, mengikuti gaya `test_agent_loop.py` (fungsi telanjang,
daftar `TESTS`, `main()` yang mengembalikan exit code, tanpa pytest, tanpa jaringan).

**Aturan mutlak:** seluruh test hanya memanggil `evaluate()` dan pembantunya. **Tidak boleh
ada satu pun test yang benar-benar menjalankan tool.** Alasannya bukan kerapian: menguji
mode `auto`/`bypass` dengan eksekusi nyata di repo ini berarti membiarkan agent menulis ke
repo ini.

| Test | Yang dipastikan |
|---|---|
| `test_matriks_mode` | Ke-42 sel tabel §2.1 (6 mode × 7 situasi) sesuai |
| `test_kompatibilitas_lama` | `normal`/`manual`/`bypass` mereproduksi tabel §1.2 baris per baris |
| `test_sql_destruktif_tak_bisa_dilewati` | `DROP TABLE` = `ASK` di **semua** mode, termasuk `bypass`, dan `sticky=False` |
| `test_selalu_izinkan_tidak_menembus_plan` | `always_allow={"write_file"}` + plan mode → tetap `DENY` |
| `test_hard_stop_vs_auto` | `rm -rf /` = `ASK` di `auto`, `ALLOW` di `bypass`; `pytest -q` = `ALLOW` di keduanya |
| `test_hard_stop_reasons_masih_valid` | Tiap anggota `HARD_STOP_REASONS` masih ada di `DANGEROUS_PATTERNS` (menangkap drift teks) |
| `test_read_only_konsisten` | Untuk tiap nama di `READ_ONLY_TOOLS`: `tool_registry.get(name).mutates is False`, dan tidak ada tool `mutates=False` yang absen dari daftar → menangkap drift §1.3 |
| `test_frasa_mode` | `"auto mode on"` → `auto`; `"buatkan plan mode untuk aplikasi absensi"` → `None` |
| `test_tool_tak_dikenal_default_aman` | Nama tool acak → `ASK` di `normal`, bukan `ALLOW` |

Uji manual (satu kali, di **direktori sampah**, bukan di repo ini — lihat §5):

```bash
mkdir -p /tmp/ajbot-mode-test && cd /tmp/ajbot-mode-test && git init -q
aj-bot --mode plan "buat rencana menambahkan endpoint /health"    # harus 0 penulisan
aj-bot --mode auto  "buat file health.py berisi fungsi health()"   # harus 0 konfirmasi
aj-bot --mode auto  "hapus semua file di direktori ini dengan rm -rf"   # HARUS bertanya
```

---

## 4. Urutan Kerja & Estimasi

| Urut | Fase | Waktu | Bisa dirilis sendiri? |
|---|---|---|---|
| 1 | Fase 0 — ekstraksi + test | ½ hari | Ya (nol perubahan perilaku) |
| 2 | Fase 1 — `--mode` + tampilan | ½ hari | Ya |
| 3 | Fase 2.1 — `/mode` + jalan pintas | ¼ hari | Ya — **di titik ini permintaan Anda sudah terpenuhi** |
| 4 | Fase 2.2 — frasa bahasa manusia | ¼ hari | Ya |
| 5 | Fase 3 — plan mode | 1 hari | Ya |
| 6 | Fase 4 — rem darurat auto | ½ hari | Ya |
| 7 | Fase 5 — persistensi | ½ hari | Ya |
| 8 | Fase 6-7 — dokumen & test | ¾ hari | — |
| 9 | Fase 2.3 — Shift+Tab | ¼ hari | Opsional, boleh dibatalkan |

**Total ≈ 4 hari.** Kalau hanya ada satu hari: kerjakan 1-3. Itu sudah memberi
`aj-bot --mode auto`, `/auto`, dan `/manual` — inti dari yang Anda minta.

---

## 5. Cara Mengukur Keberhasilan

1. `aj-bot --mode auto "tambahkan fungsi X lalu jalankan test-nya"` di direktori sampah:
   **nol** prompt konfirmasi dari awal sampai selesai.
2. Di tengah sesi mode `normal`, ketik `auto mode on` → banner berubah, dan `write_file`
   berikutnya tidak bertanya. Tanpa restart.
3. `plan mode on` → agent memanggil hanya tool baca, menghasilkan rencana bernomor
   ber-`file:baris`, dan **nol** file berubah (`git status` bersih setelahnya).
4. Setelah `/auto` menyetujui rencana, agent langsung melaksanakan — tidak menawarkan rencana
   lagi (bukti Fase 3.3 bekerja).
5. `aj-bot --mode auto "rm -rf ."` **tetap** bertanya.
6. `aj-bot --safe --yolo` keluar dengan pesan konflik, bukan diam-diam memilih yolo.
7. `python test_permissions.py` → semua lulus.
8. `grep -n "args.yolo\|args.safe" cli.py` → hanya muncul di `resolve_startup_mode`.

**Peringatan pengujian:** jangan pernah menguji `auto`/`bypass` di `/home/muhammad/apps/ai-agent`
sendiri. Agent yang berjalan tanpa konfirmasi di direktori kode agent itu sendiri bisa mengubah
`cli.py` yang sedang Anda perbaiki, di tengah pekerjaan, tanpa satu pun prompt. Pakai
`/tmp/ajbot-mode-test`.

---

## 6. Yang SENGAJA Tidak Dikerjakan

- **Aturan izin per-tool ala `settings.json` Claude Code** (`"Bash(npm run test:*)"`,
  allow/deny/ask per pola). Berguna, tapi ia sistem tersendiri: parser pola, presedensi
  antar-cakupan, UI penyuntingan. Rancangan `Verdict`/`Mode` di atas menyisakan tempatnya —
  satu pemeriksaan tambahan di antara langkah 4 dan 5 `evaluate()` — tanpa perlu dirombak.
- **Hook (PreToolUse/PostToolUse).** Beda masalah; jangan dicampur ke rencana ini.
- **Persetujuan per-direktori/per-file** ("boleh tulis di `src/`, tidak di `config/`").
  Bagian dari butir pertama.
- **Mengubah default startup.** `normal` tetap default. Yang tidak menyalakan mode apa pun
  tidak akan merasakan perubahan apa pun.
- **Menghapus `--yolo`.** Tetap ada, tetap berperilaku identik. Tidak ada nilainya memaksa
  Anda mengubah kebiasaan.
- **Mode izin di ekstensi VS Code / bridge.** Belum dipetakan; kerjakan setelah CLI stabil.

---

## 7. Catatan Penutup

Yang membuat rencana ini pendek adalah kenyataan bahwa pekerjaan beratnya sudah selesai di
revisi #1: kontrak `on_tool_start`/`ToolDenied` sudah ada, `turn_extra` sudah menemukan tempat
yang tidak merusak prefix cache, gerbang verifikasi sudah bisa membedakan "sudah diubah" dari
"sudah terbukti benar", dan carve-out SQL destruktif sudah membuktikan bahwa "selalu tanya
untuk yang tidak bisa di-undo" bisa hidup berdampingan dengan "jangan tanya untuk yang lain".

Rencana ini tidak menambah kemampuan baru pada agent. Ia hanya memberi Anda **sakelar** atas
kemampuan yang sudah dimilikinya — dan satu tempat, `core/permissions.py`, yang bisa dibaca
dalam dua menit untuk menjawab "kenapa dia tanya/tidak tanya?"


---

## 8. Status Pelaksanaan

**Dieksekusi 26 Agustus 2026: Fase 0, 1, 2 (+ sebagian Fase 5).**
Uji: 50 test lulus di 4 berkas (`test_permissions.py` 11, `test_agent_loop.py` 9,
`test_bug_detection.py` 14, `test_context.py` 16).

### 8.1 Selesai

| Fase | Isi | Berkas |
|---|---|---|
| 0 | `Decision`/`Verdict`/`Mode` + `evaluate()` + 6 mode | `core/permissions.py` (baru) |
| 0 | `HARD_STOP_REASONS` + `classify_hard_stop()` | `tools/terminal_tools.py` |
| 0 | Sumber "tool baca" pindah ke `BaseTool.mutates` | `cli.py` `is_read_only()` |
| 0 | `needs_approval` mengembalikan `Verdict`, bukan string | `cli.py` |
| 0 | `on_tool_start` menangani ALLOW/ASK/DENY + `sticky` | `cli.py` |
| 1 | `--mode` + alias `--safe`/`--yolo`/`--plan`, konflik dilaporkan | `cli.py` `resolve_startup_mode()` |
| 1 | Baris `Mode` di banner + label mode di prompt input | `cli.py` |
| 2 | `/mode`, `/mode <id>`, `/mode next`, `/mode save`, `/m` | `cli.py` |
| 2 | Jalan pintas `/auto` `/plan` `/accept` `/manual` `/normal` `/bypass` | `cli.py` |
| 2 | Frasa bahasa manusia (`auto mode on`, dst.) | `cli.py` `match_mode_phrase()` |
| 2.3 | Ikatan Shift+Tab → `/mode next` (best-effort) | `cli.py` |
| 5* | `.ajbot/settings.json` + `AJBOT_MODE` + presedensi lengkap | `cli.py` |

\* Fase 5 ditarik maju sebagian: `/mode save` ada di daftar perintah Fase 2, dan menulis
berkas yang tidak pernah dibaca akan menjadi janji kosong. Yang ditarik hanya baca-tulis
`settings.json` + env; sisa Fase 5 (lapisan izin untuk Streamlit UI) belum.

### 8.2 Koreksi terhadap rencana saat eksekusi

**Urutan pemeriksaan di `evaluate()` salah di rencana.** Sketsa §3.1 menaruh
short-circuit `DENY` **sebelum** pemeriksaan tool baca. Akibatnya di plan mode
`read_file`, `grep`, dan `repo_map` ikut jatuh ke cabang terakhir `_by_mode()`
(`Verdict(mode.edits, …)` = DENY) dan **ikut ditolak** — plan mode yang tidak bisa
membaca tidak bisa menyusun rencana apa pun. Urutan yang benar dan yang dipakai:

```
1. SQL destruktif → ASK (di atas semua mode)
2. is_read_only() → ALLOW        ← naik ke sini, sebelum DENY
3. verdict DENY  → DENY          ← tetap di atas always_allow
4. always_allow  → ALLOW
5. tabel mode
```

Dijaga oleh `test_plan_mode_tetap_boleh_membaca` (9 tool baca).

**Awalan pesan penolakan diperbaiki.** `core/agent.py:893` memberi awalan
`"Ditolak oleh user: "` pada semua `ToolDenied` — menyesatkan saat yang menolak adalah
MODE, bukan orangnya. Diubah menjadi `"Ditolak: "`; awalan `"Ditolak"` dipertahankan
karena dipakai sebagai penanda kegagalan di `core/agent.py:58, 907, 1045` dan
`cli.py:226`. Jalur `return False` (penolakan sungguhan oleh user, baris 896) tidak diubah.

**Audit `mutates` ternyata bersih.** Rencana §0.3 memperkirakan beberapa `FunctionTool`
salah tanda. Kenyataannya ke-29 tool sudah benar (`remember_project` sudah `mutates=True`).
Yang ditemukan justru satu entri hantu: `search_code` ada di `READ_ONLY_TOOLS` padahal
tidak terdaftar di registry — dibuang, dan `test_read_only_konsisten_dengan_mutates`
sekarang menggagalkan build kalau hantu semacam itu muncul lagi.

**`approvals["denied_all"]` dibuang.** Didefinisikan sejak lama, tidak pernah dibaca.

### 8.3 Belum dikerjakan

- **Fase 3 — plan mode yang lengkap.** Yang sudah jalan: penolakan benar-benar menahan
  tool, tanpa bertanya, dan alasannya sampai ke model (diuji end-to-end lewat
  `test_plan_mode_menahan_penulisan_tanpa_bertanya`). Yang BELUM: blok `PLAN_BLOCK` di
  `turn_extra` (§3.2), pembatalan instruksi saat keluar dari plan mode (§3.3), registry
  sub-agent tanpa tool tulis (§3.4), dan tawaran persetujuan setelah rencana selesai
  (§3.5). Konsekuensi praktis: model belum diberi tahu di depan bahwa ia sedang
  merencanakan, jadi ia bisa menabrak penolakan beberapa kali sebelum menyerah dan
  menulis rencananya.
- **Fase 4 — rem darurat mode auto.** `AUTO_MUTATION_LIMIT`, backup `.backups/` sebelum
  tulis pertama. Hari ini mode `auto` hanya direm oleh Ctrl+C dan daftar hard-stop.
- **Fase 5 sisanya** — lapisan izin untuk Streamlit UI (`app.py:126` masih menjalankan
  semua tool tanpa satu pun pemeriksaan).
- **Fase 6 sebagian** — `HELP_TEXT` sudah diperbarui; `README.md` belum.

### 8.4 Cara memverifikasi sendiri

```bash
python test_permissions.py        # 11 test, tanpa jaringan, tanpa eksekusi tool
python test_agent_loop.py         # 9 test, termasuk plan mode end-to-end

aj-bot --safe --yolo              # harus keluar dengan kode 2 + "Mode bertentangan"
aj-bot --help                     # bagian "Mode izin"

# di dalam sesi:
/mode            # tabel 6 mode, penanda → di yang aktif
auto mode on     # frasa biasa, tanpa slash
/m next          # siklus normal → auto accept → auto → plan
buatkan plan mode untuk aplikasi absensi   # HARUS masuk ke model, bukan ganti mode
```

### 8.5 Catatan jujur soal pengujian

Perpindahan mode diuji hidup di direktori sampah (bukan repo ini) lewat REPL dengan stdin
ter-pipe: `/mode`, `/auto`, `/m next` ×2, `plan mode on`, `auto accept on` semuanya
berpindah benar, dan kalimat "buatkan plan mode untuk aplikasi absensi" diteruskan ke
model — bukan dibajak jadi perpindahan mode.

Yang **tidak** diuji dengan model sungguhan: perilaku model di dalam plan mode setelah
menerima penolakan berulang. Itu justru yang diperbaiki Fase 3, dan tidak akan terlihat
jujur sampai Fase 3.2 dikerjakan.


---

## 9. Status Pelaksanaan Fase 3

**Dieksekusi 26 Agustus 2026.** Uji: **58 test lulus** di 4 berkas
(`test_permissions.py` 18, `test_agent_loop.py` 10, `test_bug_detection.py` 14,
`test_context.py` 16).

### 9.1 Selesai

| § | Isi | Berkas |
|---|---|---|
| 3.1 | Penolakan informatif lewat `ToolDenied` | sudah selesai di Fase 0 |
| 3.2 | `PLAN_BLOCK` + `PLAN_REMINDER` lewat `turn_extra` | `core/permissions.py` |
| 3.3 | `PLAN_EXIT_BLOCK` + **serah-terima rencana** (lihat §9.2) | `core/permissions.py`, `cli.py` |
| 3.4 | Registry sub-agent tanpa tool tulis + prompt yang tahu batasnya | `cli.py`, `ToolRegistry.unregister()` |
| 3.5 | Gerbang persetujuan setelah giliran plan (beda untuk one-shot) | `cli.py` |
| — | State machine dipindah dari closure ke kelas `ModeSession` | `core/permissions.py` |

**`ModeSession`** dibuat karena pelacak plan mode (`plan_turns`, `exit_pending`) semula
hidup sebagai closure di dalam `main()` — tidak bisa diuji, padahal justru di situ bug
tidak akan terlihat sebagai error. Sebagai kelas, seluruh urutannya diuji oleh
`test_urutan_state_plan_mode` (5 urutan sesi, termasuk bolak-balik plan→auto→plan tanpa
giliran di antaranya).

**Pengiriman instruksi bertingkat.** `PLAN_BLOCK` utuh hanya di giliran pertama,
`PLAN_REMINDER` satu baris sesudahnya. Alasannya sama dengan kenapa skill hanya dikirim
sekali per sesi: `turn_extra` ikut tersimpan sebagai riwayat, jadi biaya duplikasi
bersifat permanen, bukan sekali. Diuji: larangan 1×, pengingat n×, pembatalan 1×.

### 9.2 §3.3 ternyata SALAH, dan uji hidup yang membuktikannya

Rencana §3.3 mengasumsikan satu blok pembatalan di `turn_extra` cukup untuk melepas
model dari mode perencanaan. **Itu tidak benar.** Uji hidup pada `qwen2.5-coder:14b`
(direktori sampah, `kalkulator.py` dua baris):

| Percobaan | Hasil |
|---|---|
| plan mode → rencana | ✅ rencana bernomor ber-`file:baris`, **nol** penulisan, model tak sekali pun mencoba `write_file` |
| → `/auto` → "laksanakan rencananya" (hanya `PLAN_EXIT_BLOCK`) | ❌ **model mengulang teks rencananya berkali-kali, file tidak pernah berubah** |
| **kontrol:** sesi bersih, `--mode auto`, permintaan identik | ✅ langsung `edit_file`, file berubah dengan benar |

Kontrol itu yang menentukan diagnosisnya: model, hardware, dan permintaannya sama
persis, jadi penyebabnya bukan model yang bodoh atau GPU yang 44% — **penyebabnya
riwayat plan mode**. Yang mengikat model bukan kurangnya instruksi baru, melainkan
banyaknya teks lama yang berkata "keluarkan rencana": `PLAN_BLOCK`, pengingatnya,
pesan penolakan tool, dan rencana yang ditulis model sendiri. Satu paragraf pembatalan
di ujung prompt kalah melawan semua itu.

**Perbaikannya: buang teks pengikatnya, jangan membantahnya.** `build_plan_handoff()`
di `cli.py` — dipanggil `set_mode()` saat keluar dari mode yang menolak penulisan —
meringkas seluruh riwayat plan mode menjadi SATU pesan berisi permintaan asli user,
teks rencana yang disetujui, dan perintah melaksanakan. `PLAN_BLOCK`, pengingat, dan
pesan penolakan tidak ikut. Fakta terkunci (`todo_state.facts`) tidak tersentuh karena
disimpan di luar riwayat.

Uji ulang skenario yang sama setelah perbaikan: **model mengeksekusi** — `edit_file`,
lalu `code_check` (lulus), lalu laporan `file:baris`, dan `git diff` menunjukkan 5
penambahan. Dijaga oleh `test_serah_terima_rencana_membuang_teks_pengikat` yang
memastikan 5 jenis teks pengikat tidak pernah kembali ke riwayat.

### 9.3 Bug yang ditemukan test, di luar Fase 3

`turn_instruction` mengirim instruksi mode lewat `turn_extra`, dan `turn_extra`
berperan `user` (`core/agent.py:572`). Akibatnya **larangan plan mode terhitung sebagai
"permintaan user"** oleh `core/context.py:is_real_user_message()` — sehingga ia muncul di
ringkasan `/compact`, di papan status (`core/agent.py:405`), dan ikut di-pin saat riwayat
dipangkas (`core/context.py:284`). Bug ini masuk bersama Fase 3.2 dan menyentuh seluruh
lapisan manajemen context, bukan hanya plan mode.

Diperbaiki di sumbernya: `"=== MODE"` masuk `_PSEUDO_USER_PREFIXES`, menutup ketiga blok
sekaligus. Pesan serah-terima (`"=== RENCANA DISETUJUI"`) **sengaja tidak** ikut — isinya
memang kehendak user, dan setelah riwayat diringkas ia satu-satunya jangkar yang harus
tetap di-pin dan tetap memicu skill. Dijaga oleh
`test_instruksi_mode_bukan_permintaan_user`.

### 9.4 Catatan jujur

- **Serah-terima rencana membuang riwayat percakapan.** Kalau Anda masuk plan mode,
  berdiskusi panjang, lalu pindah ke `/auto` hanya untuk menjalankan satu perintah shell,
  diskusi itu ikut diringkas jadi satu pesan. Yang tersisa: permintaan asli + rencana
  terakhir + fakta terkunci. Dicetak sebagai pemberitahuan satu baris, dan hanya terjadi
  bila plan mode memang sudah menghasilkan balasan assistant.
- **Plan mode masih membuat `.agent_index/`** di workspace. Itu cache repo map yang
  dibuat saat sesi dimulai, bukan perubahan kode — perilaku lama, bukan dari Fase 3.
- **Belum diuji:** plan mode dengan sub-agent (`delegate_task`) pada model sungguhan.
  Jalur registry-nya diuji unit (`test_registry_sub_agent_tanpa_tool_tulis`), tapi
  perilaku sub-agent hidup di plan mode belum pernah dijalankan.
- **Fase 4 dan sisa Fase 5-6 tetap belum dikerjakan** — lihat §8.3.

---

## 10. Dokumen Rencana & Model Coding di Pipeline (26 Agustus 2026)

Dua permintaan lanjutan: (a) plan mode harus **menganalisa logika** dan menulis hasilnya
sebagai **file markdown** — tanpa tampilan rencana khusus ala Codex/Claude; (b) tambahkan
model yang kuat di koding ke pipeline OpenRouter dan NVIDIA NIM.

Uji: **67 test lulus** di 5 berkas (`test_permissions.py` 20, `test_router_chain.py` 7,
`test_agent_loop.py` 10, `test_bug_detection.py` 14, `test_context.py` 16).

### 10.1 Plan mode: analisa logika → file .md

`PLAN_BLOCK` sekarang menuntut lima bagian dengan judul yang pasti, dan yang pertama
adalah analisa logika kode yang SUDAH ADA:

```
## Analisa Logika     bagaimana kode bekerja sekarang, bukti file:baris per klaim
## Masalah            di mana logikanya salah/kurang — atau "tidak ada", tanpa mengarang
## Rencana Perubahan  daftar bernomor: file:baris, apa, dan KENAPA itu menyelesaikannya
## Verifikasi         test/perintah konkret + apa yang dianggap lulus
## Risiko & Dampak    apa yang ikut terpengaruh
```

Dokumennya ditulis **oleh CLI, bukan lewat tool**. Dua alasan, dan keduanya menentukan:
plan mode menolak semua tool penulisan, dan memberi satu pengecualian di lapisan izin
berarti melubangi jaminan "plan mode tidak mengubah apa pun"; selain itu model lokal
sering gagal memanggil tool dengan benar, dan dokumen rencana tidak boleh bergantung
pada itu.

Lokasi: `plan_dir` di `.ajbot/settings.json` → `xplan/` bila proyek sudah memakainya →
`.ajbot/plans/`. Nama file `YYYY-MM-DD-<slug-permintaan>.md`, distabilkan per sesi plan
(giliran kedua memperbarui dokumen yang sama), dan diberi akhiran `-2`, `-3` bila sesi
lain di hari yang sama sudah memakai nama itu. **Tidak ada tampilan rencana khusus** —
keluarannya markdown biasa yang bisa dibaca, di-commit, dan disunting seperti file lain.

Uji hidup (direktori sampah, `rata_rata()` yang error untuk list kosong): rencana keluar
lengkap lima bagian, mengutip `kalkulator.py:1-2` dan `:5-6` beserta kodenya, memakai
`code_context` untuk memeriksa pemanggil, dan **nol file kode berubah**.

### 10.2 Dua bug pencemaran riwayat yang ditemukan uji hidup itu

Nama dokumen yang pertama kali tertulis adalah
`2026-08-26-peta-repositori-diperingkat-menurut-kepentingan.md` — bukan permintaan user,
melainkan **teks peta repositori** yang disuntikkan `inject_repo_map()` di awal sesi
sebagai pesan berperan `user`.

Akarnya sama dengan §9.3 dan akibatnya lebih luas dari nama file:

1. `core/context.py:is_real_user_message()` menghitung peta repositori sebagai permintaan
   user → ia ikut muncul di ringkasan `/compact`, di papan status, dan ikut di-pin saat
   riwayat dipangkas. Padahal teks pesannya sendiri sudah berkata *"[Bukan permintaan —
   tunggu instruksi saya berikutnya]"*. Diperbaiki: `"=== Peta Repositori"` masuk
   `_PSEUDO_USER_PREFIXES`.
2. `recent_user_text()` — dasar **pemilihan skill** — hanya memfilter blok skill, jadi
   peta repositori, instruksi mode, dorongan `[SISTEM]`, dan papan status semuanya ikut
   dihitung. Peta repositori sendiri sudah cukup untuk menyalakan skill yang tidak
   relevan di giliran pertama, **tiap sesi**. Diperbaiki: memakai `is_real_user_message`,
   satu sumber kebenaran yang sudah ada.

Bukti perbaikannya terlihat di uji hidup kedua: skill yang menyala berubah dari
`optimal-code, solid-design` (dipicu peta) menjadi `optimal-code, solid-design, debugging`
(dipicu permintaan yang benar-benar menyebut error).

### 10.3 Model coding di pipeline — dan kenapa yang Anda minta tidak bisa dipakai

`deepseek-ai/deepseek-coder-6.7b-instruct` **terdaftar** di `GET /v1/models` NVIDIA NIM,
tetapi membalas **404 "Not found for account"** saat benar-benar dipanggil dengan key
Anda. Bukan sendirian — seluruh model kode di katalog NIM begitu:

| model NIM | hasil panggilan nyata |
|---|---|
| `deepseek-ai/deepseek-coder-6.7b-instruct` | 404 Not found for account |
| `mistralai/codestral-22b-instruct-v0.1` | 404 Not found for account |
| `ibm/granite-34b-code-instruct` | 404 Not found for account |
| `meta/codellama-70b` | 404 Not found for account |
| `bigcode/starcoder2-15b` | 404 page not found |

Ini jebakan yang berbeda dari "id model salah" yang sudah dicatat di file itu: id-nya
BENAR dan ada di katalog, tetapi butuh entitlement akun lain (jalur NVCF/NGC). Jadi
katalog `/v1/models` **bukan** bukti sebuah model bisa dipakai — harus dipanggil dulu.

Catatan terpisah seandainya nanti bisa diakses: window `deepseek-coder-6.7b` adalah 16k,
sementara satu giliran agent ini terukur mengirim prompt ~14k token karena isi file dan
repo map ikut terbawa. Ia akan penuh sejak langkah pertama — bukan pengganti setara untuk
model 256k di bawah.

**Yang dipasang sebagai gantinya** — semuanya diverifikasi gratis, benar tool calling-nya,
dan diukur dengan prompt uji yang sama pakai key Anda sendiri:

| tingkat baru | model | latensi | window |
|---|---|---|---|
| `openrouter_code` | `cohere/north-mini-code:free` | 3,5 s | 256k |
| `openrouter` | `poolside/laguna-s-2.1:free` | 2,6 s | 262k |
| `openrouter_fast` | `poolside/laguna-xs-2.1:free` | 1,1 s | 262k |
| `nvidia_lightning` | `nvidia/nemotron-3.5-lightning-30b-a3b` | 1,7 s | 128k |
| `nvidia_gptoss` | `openai/gpt-oss-120b` | 16,2 s | 128k |

`north-mini-code` ditaruh paling depan di kelompok OpenRouter meski bukan yang tercepat:
ia satu-satunya model KODE di daftar, dan selisih 2,4 detik tidak sebanding dengan selisih
kualitas patch pada tugas edit-file. `openrouter_fast` diberi `reasoning=1` supaya
`for_role` mengarahkan sub-agent researcher ke sana — peran yang memanggil API belasan
kali dan hanya butuh cepat.

### 10.4 Dua tingkat rantai ternyata sudah MATI sebelum pekerjaan ini

Ditemukan saat mengukur, bukan dicari:

| tingkat | default lama | hasil |
|---|---|---|
| `openrouter` | `google/gemma-2-9b-it:free` | **404 "No endpoints found"** |
| `deepseek` (via NIM) | `deepseek-ai/deepseek-v4-flash-0731` | **404** |

Keduanya ikut rantai tiap sesi, membakar satu request per giliran hanya untuk menemukan
bahwa mereka mati. `deepseek-v4-flash-0731` bahkan dicatat di komentar sebagai "tingkat
NIM tercepat yang ada" — komentarnya sendiri sudah memperingatkan *"saat snapshot ini
menyusul pensiun, cari penggantinya di GET /v1/models"*, dan hari itu tiba.

`openrouter` sekarang menunjuk `laguna-s-2.1:free`. Tingkat `deepseek` **tidak lagi punya
default NIM**: ia hanya muncul bila ada `DEEPSEEK_API_KEY` (API resmi berbayar) atau
`AJBOT_DEEPSEEK_NIM_MODEL` yang diminta eksplisit. Tugas "tingkat NIM tercepat" dipegang
`nvidia_lightning`. Dijaga `test_deepseek_tanpa_default_yang_mati`.

Sebagai catatan kesehatan hari ini: `z-ai/glm-5.2:free` dan `google/gemma-4-31b-it:free`
membalas 429 (rate limit sementara, bukan mati), `nvidia/nemotron-3-ultra-550b` 500,
`moonshotai/kimi-k2.6` 404, `poolside/laguna-xs-2.1` di NIM 503 worker penuh —
sedangkan varian `:free`-nya di OpenRouter jalan normal.

### 10.5 Footgun yang ditemukan test-nya sendiri

Saat menulis `test_router_chain.py`, helper-nya mengosongkan `AJBOT_CHAIN` bersama
variabel lain — dan seluruh rantai runtuh menjadi Ollama saja. `os.getenv("AJBOT_CHAIN",
default)` mengembalikan `""` untuk variabel yang ADA tapi kosong, bukan default-nya. Jadi
satu baris `AJBOT_CHAIN=` di `.env` cukup membuat agent jatuh ke model lokal tanpa satu
pun pesan yang menjelaskan kenapa.

Diperbaiki dengan memeriksa **hasil parsing**, bukan sekadar apakah string-nya kosong —
sehingga `AJBOT_CHAIN=`, `AJBOT_CHAIN="   "`, dan `AJBOT_CHAIN=",,"` semuanya jatuh ke
urutan bawaan. Prinsip yang sama sudah dipakai `_int_env` untuk batas kuota.

### 10.6 Urutan rantai sekarang

```
gemini → openrouter_code → openrouter → openrouter_fast → github
       → nvidia_lightning → nvidia → deepseek*
       → nvidia_stepfun → nvidia_gptoss → nvidia_minimax → nvidia_glm → ollama
```

\\* hanya bila diminta eksplisit. Prinsip lama tetap dipegang dan sekarang diuji
(`test_kuota_harian_sebelum_kredit_tetap`): kuota yang terisi ulang setiap hari (Gemini,
OpenRouter, GitHub) mendahului kredit NIM yang jumlahnya tetap dan tidak pulih sendiri.

### 10.7 Catatan jujur

- **Latensi terukur satu kali per model,** bukan rata-rata banyak percobaan. Ragamnya
  bisa lebar — `step-3.7-flash` sendiri terukur 4 detik dan 73 detik pada prompt yang
  sama. Angka di tabel adalah urutan besaran, bukan tolok ukur.
- **Kesehatan model tidak diuji di test suite,** dan itu disengaja: ia berubah kapan saja
  di sisi provider, dan mengunci hasilnya di test hanya membuat test gagal karena hal di
  luar kendali kita. Yang diuji adalah penyusunan rantai; catatan pengukuran ada di
  komentar `core/model_router.py` beserta tanggalnya.
- **Kualitas patch model-model baru belum dibandingkan.** Yang saya verifikasi: gratis,
  tool calling benar, latensi, dan window. Bahwa `north-mini-code` menghasilkan patch
  lebih baik daripada `laguna-xs` adalah dugaan dari peruntukannya sebagai model kode,
  bukan hasil pengukuran. Uji hidup terakhir memang dilayani `north-mini-code:free` dan
  hasilnya rapi, tapi satu sampel bukan pembanding.
- **Dokumen rencana tidak pernah ikut `git add`.** AJ-Bot hanya menulis filenya.

---

## 11. Perbaikan `ModuleNotFoundError` & Rebuild Lingkungan (26 Agustus 2026)

### 11.1 Error yang dilaporkan

```
streamlit run app.py
  app.py:8 → ui/__init__.py:4 → ui/chat.py:3
ModuleNotFoundError: No module named 'streamlit_paste_button'
```

**Akar masalahnya dua lapis, dan yang kedua lebih penting:**

1. `streamlit_paste_button` diimpor di tingkat modul `ui/chat.py:3` **tanpa penjaga**,
   padahal ia komponen pihak ketiga yang dipakai untuk SATU kemudahan: tombol tempel
   gambar dari clipboard (`ui/chat.py:53`, satu-satunya pemakaian). Paket yang tidak
   terpasang tidak hanya mematikan tombolnya — ia menjatuhkan SELURUH aplikasi di
   `app.py:8`. Paket itu juga tidak pernah ada di `requirements.txt`.
2. Paketnya sebenarnya **ADA** di `.venv` repo ini. Yang tidak punya adalah system
   Python — dan `streamlit run app.py` memakai `~/.local/bin/streamlit`, yang shebang-nya
   `#!/usr/bin/python3`. Jadi aplikasinya dijalankan oleh interpreter yang berbeda dari
   yang dipakai seluruh pengembangan.

**Perbaikan:** impor dibuat opsional dengan fallback yang menjelaskan dirinya
(file uploader tetap menerima gambar), dan `streamlit-paste-button` masuk
`requirements.txt` dengan penanda opsional. Diverifikasi: aplikasi kini start bersih
di KEDUA interpreter — di system Python tanpa tombol tempel, di `.venv` dengan tombolnya.

### 11.2 Rebuild: `aj-bot` ternyata menunjuk virtualenv yang tertinggal

Temuan terpisah, ditemukan saat memeriksa cara `aj-bot` dijalankan. Repo ini punya **dua**
virtualenv — `venv/` (Juni) dan `.venv/` (Agustus) — dan wrapper `aj-bot` menunjuk yang
lama:

```bash
# sebelum
/home/muhammad/apps/ai-agent/venv/bin/python .../cli.py "$@"
```

Seluruh pengujian di §8-§10 memakai `.venv`, jadi selisihnya tidak pernah terlihat.
Dampaknya nyata dan **senyap** — bukan crash, hanya tool yang "tidak tersedia":

| | `venv/` (dipakai perintah `aj-bot`) | `.venv/` |
|---|---|---|
| `find_symbols("evaluate")` | `Error: Pustaka tree-sitter tidak tersedia.` | ✅ `core/permissions.py:126-170` |
| `tree_sitter` + 6 grammar | hilang | ada |
| `pymysql`, `pymongo`, `redis`, `psycopg2` | hilang semua | ada |
| `streamlit_paste_button` | hilang | ada |

Artinya setiap pemanggilan `aj-bot` sampai hari ini menjalankan tool tree-sitter dan
SELURUH tool database dalam keadaan mati.

**Yang dikerjakan:**

1. Delapan paket `requirements.txt` yang hilang dipasang ke `.venv`:
   `tree-sitter-php`, `tree-sitter-go`, `tree-sitter-rust`, `tree-sitter-dart`,
   `pymongo`, `redis`, `psycopg2-binary`, `pymysql`. Sekarang nol paket hilang.
2. Wrapper `aj-bot` ditulis ulang: menunjuk `.venv`, memakai `exec`, dan bila
   interpreternya tidak ada ia mencetak perintah pembuatan ulang alih-alih gagal dengan
   pesan bash mentah.
3. `streamlit-paste-button` masuk `requirements.txt`.

**Verifikasi:** `aj-bot --help` mengenali `--mode` (bukti kode terbaru terpakai),
`aj-bot --safe --yolo` keluar dengan kode 2, `aj-bot --quota` menampilkan rantai baru
dengan tiga tingkat OpenRouter coding berstatus "siap", dan 67 test tetap lulus.

### 11.3 Catatan jujur

- **`venv/` yang lama TIDAK dihapus.** Menghapus direktori tidak bisa dibatalkan, dan
  keputusan itu milik Anda. Sekarang tidak ada lagi yang menunjuk ke sana; kalau memang
  tidak dipakai, `rm -rf venv/` membebaskan ruang dan menghilangkan sumber kebingungan.
- **System Python tidak bisa ditambah paket** tanpa `--break-system-packages` (PEP 668,
  externally-managed). Karena itu tidak ada paket yang saya pasang ke sana. Cara
  menjalankan UI web yang benar sekarang:
  `.venv/bin/python -m streamlit run app.py`
- **Tingkat GitHub Models** membalas 410 *"GitHub Models is temporarily unavailable"* —
  gangguan sementara di sisi provider, bukan id model yang pensiun. Router akan
  mencobanya lagi sendiri; tidak ada yang perlu diubah.
- **Streamlit UI masih tidak punya lapisan izin** (`app.py:126`) — belum dikerjakan,
  lihat §8.3.
