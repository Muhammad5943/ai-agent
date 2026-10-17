"""
Lapisan izin AJ-Bot: satu tempat yang memutuskan boleh / tanya / tolak.

Modul ini SENGAJA tidak tahu apa-apa soal rich, argparse, atau input user. Ia menerima
fakta (nama tool, argumennya, mode yang sedang aktif) dan mengembalikan putusan. Semua
interaksi — panel konfirmasi, Prompt.ask, ingatan "selalu izinkan" — tetap milik cli.py.

Pemisahan itu yang membuat seluruh matriks mode bisa diuji tanpa jaringan dan tanpa
menyentuh satu pun file sungguhan (lihat test_permissions.py).
"""

from dataclasses import dataclass
from enum import Enum

from tools.database_tools import classify_db_call, is_destructive_sql
from tools.terminal_tools import classify_command, classify_hard_stop


class Decision(str, Enum):
    ALLOW = "allow"   # jalankan tanpa bertanya
    ASK = "ask"       # tanya user dulu
    DENY = "deny"     # tolak, dan JANGAN tanya user (plan mode)


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    reason: str = ""
    # sticky=False berarti jawaban "s" (selalu izinkan) tidak boleh berlaku untuk
    # putusan ini. Dipakai untuk aksi tanpa undo: sekali diizinkan selamanya berarti
    # hilangnya satu-satunya perlindungan yang kita punya.
    sticky: bool = True

    @property
    def allowed(self) -> bool:
        return self.decision is Decision.ALLOW


@dataclass(frozen=True)
class Mode:
    id: str
    label: str          # tampil di banner & prompt, mis. "⚡ Auto"
    hint: str           # satu baris untuk /mode dan /help
    edits: Decision     # write_file, edit_file, remember_project
    shell: Decision     # perintah shell yang TIDAK cocok pola bahaya
    db_read: Decision
    db_write: Decision
    dangerous_shell: Decision = Decision.ASK   # cocok DANGEROUS_PATTERNS
    hard_stop: Decision = Decision.ASK         # subset yang tidak bisa dibatalkan
    style: str = "dim"  # warna rich untuk banner & prompt


_A, _K, _D = Decision.ALLOW, Decision.ASK, Decision.DENY

MODES: dict[str, Mode] = {
    "plan": Mode(
        "plan", "📋 Plan",
        "Hanya membaca & menyusun rencana — semua penulisan ditolak.",
        edits=_D, shell=_K, db_read=_A, db_write=_D,
        dangerous_shell=_D, hard_stop=_D, style="cyan",
    ),
    "manual": Mode(
        "manual", "🔒 Manual",
        "Konfirmasi untuk SETIAP aksi yang mengubah state.",
        edits=_K, shell=_K, db_read=_K, db_write=_K, style="yellow",
    ),
    "normal": Mode(
        "normal", "⚖ Normal",
        "Konfirmasi untuk perubahan file & perintah berisiko.",
        edits=_K, shell=_A, db_read=_A, db_write=_K, style="green",
    ),
    "accept-edits": Mode(
        "accept-edits", "✏ Auto Accept",
        "Edit file langsung jalan; shell berisiko & database tetap ditanya.",
        edits=_A, shell=_A, db_read=_A, db_write=_K, style="blue",
    ),
    "auto": Mode(
        "auto", "⚡ Auto",
        "Tanpa konfirmasi. Hanya berhenti pada aksi yang tidak bisa dibatalkan.",
        edits=_A, shell=_A, db_read=_A, db_write=_A, style="magenta",
    ),
    "bypass": Mode(
        "bypass", "☠ Bypass",
        "Tanpa rem sama sekali (kecuali SQL destruktif). Setara --yolo lama.",
        edits=_A, shell=_A, db_read=_A, db_write=_A,
        dangerous_shell=_A, hard_stop=_A, style="red",
    ),
}

DEFAULT_MODE = "normal"

# Urutan siklus untuk "/mode next" (dan Shift+Tab). `bypass` dan `manual` sengaja TIDAK
# ikut siklus: mode tanpa rem harus diminta dengan sengaja, bukan kesampaian karena
# menekan tab sekali terlalu banyak — dan mode tersibuk tidak layak dilewati berulang
# saat orang hanya ingin berpindah antara plan dan auto.
CYCLE = ["normal", "accept-edits", "auto", "plan"]

MUTATING_FILE_TOOLS = {"write_file", "edit_file", "remember_project"}
SHELL_TOOLS = {"run_terminal_command", "run_tests", "reproduce_bug"}


def resolve(name: str) -> Mode | None:
    """Mencari mode dari id atau alias yang biasa diketik orang."""
    key = (name or "").strip().lower().replace("_", "-")
    aliases = {
        "safe": "manual",
        "yolo": "bypass",
        "accept": "accept-edits",
        "acceptedits": "accept-edits",
        "accept-edit": "accept-edits",
        "auto-accept": "accept-edits",
        "default": "normal",
    }
    return MODES.get(aliases.get(key, key))


def next_in_cycle(current: Mode) -> Mode:
    """Mode berikutnya dalam siklus. Mode di luar siklus melompat ke awal siklus."""
    try:
        idx = CYCLE.index(current.id)
    except ValueError:
        return MODES[CYCLE[0]]
    return MODES[CYCLE[(idx + 1) % len(CYCLE)]]


def evaluate(mode: Mode, name: str, tool_args: dict, *,
             is_read_only, always_allow: set[str] | frozenset[str]) -> Verdict:
    """
    Putusan untuk satu pemanggilan tool.

    is_read_only: callable(name) -> bool. Disuntikkan, bukan diimpor, supaya sumber
        kebenarannya (hari ini: BaseTool.mutates) bisa berpindah tanpa mengubah modul ini.
    always_allow: nama tool yang sudah dijawab "s" (selalu izinkan) di sesi ini.

    URUTAN PEMERIKSAAN PENTING dan tidak boleh diacak:

      1. SQL destruktif — di atas segalanya, termasuk di atas `bypass`. Tidak ada undo,
         tidak ada git yang bisa mengembalikan tabel yang sudah di-DROP.
      2. Tool baca — tidak pernah perlu izin, DAN tidak boleh ikut ditolak plan mode.
         Plan mode justru bergantung pada tool baca untuk bisa menyusun rencana.
      3. Putusan DENY — harus menang atas "selalu izinkan" yang mungkin disetujui user
         SEBELUM ia masuk plan mode.
      4. always_allow — persetujuan sticky user.
      5. Tabel mode.
    """
    # 1 — tidak bisa dilewati mode apa pun
    if name == "db_query" and is_destructive_sql(str(tool_args.get("query", ""))):
        why = classify_db_call(tool_args.get("db_type", ""), tool_args.get("query", ""))
        return Verdict(
            Decision.ASK,
            f"query database TIDAK BISA DIBATALKAN — {why}",
            sticky=False,
        )

    # 2 — sebelum apa pun yang lain: membaca selalu boleh
    if is_read_only(name):
        return Verdict(Decision.ALLOW)

    verdict = _by_mode(mode, name, tool_args)

    # 3 — penolakan mengalahkan persetujuan sticky
    if verdict.decision is Decision.DENY:
        return verdict

    # 4
    if name in always_allow:
        return Verdict(Decision.ALLOW)

    # 5
    return verdict


def _by_mode(mode: Mode, name: str, tool_args: dict) -> Verdict:
    """Putusan menurut tabel mode saja, tanpa carve-out dan tanpa persetujuan sticky."""
    if name in SHELL_TOOLS:
        command = str(tool_args.get("command", ""))
        hard = classify_hard_stop(command)
        if hard:
            return Verdict(mode.hard_stop,
                           f"perintah ini {hard} dan TIDAK BISA DIBATALKAN",
                           sticky=False)
        danger = classify_command(command)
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

    # Tool yang tidak dikenal DAN tidak read-only: ikut aturan penulisan. Default aman —
    # tool baru yang lupa diberi metadata akan ditanyakan, bukan dijalankan diam-diam.
    return Verdict(mode.edits, f"menjalankan '{name}'")


# ------------------------------------------------------- instruksi khusus mode
#
# Blok-blok di bawah dikirim lewat `turn_extra` (core/agent.py:527), BUKAN disisipkan ke
# system prompt: apa pun yang berubah di awal prompt membatalkan prefix cache Ollama
# untuk seluruh percakapan. turn_extra ditaruh di ujung, jadi menambahkannya tiap giliran
# tetap ramah cache.
#
# Konsekuensi lain dari turn_extra: isinya IKUT TERSIMPAN sebagai riwayat. Itu sebabnya
# ada tiga blok, bukan satu — lihat turn_instruction().

PLAN_BLOCK = """\
=== MODE: PLAN ===
Anda sedang dalam mode perencanaan. Tool yang MENULIS dinonaktifkan dan akan ditolak:
write_file, edit_file, remember_project, serta query database yang mengubah data.

Tugas Anda: MENGANALISA LOGIKA kode yang ada, lalu menulis rencana. Bukan menebak dari
nama file — baca kodenya dengan read_file / grep / code_context / impact_analysis sampai
Anda benar-benar tahu bagaimana ia bekerja sekarang.

Jawab dengan lima bagian ini, dalam markdown, memakai judul persis seperti ini:

## Analisa Logika
Bagaimana kode ini bekerja SEKARANG. Ikuti alurnya langkah per langkah dan sebutkan
buktinya sebagai file:baris untuk tiap klaim. Kalau Anda belum membaca barisnya, jangan
menuliskannya di sini.

## Masalah
Di mana logikanya salah, kurang, atau bertentangan — juga dengan file:baris. Kalau
ternyata tidak ada yang salah, katakan begitu, jangan mengarang temuan.

## Rencana Perubahan
Daftar bernomor. Tiap butir: file:baris, apa yang diubah, dan KENAPA perubahan itu
menyelesaikan masalah di atas.

## Verifikasi
Test atau perintah konkret yang akan membuktikan perbaikannya benar, dan apa hasil yang
dianggap lulus.

## Risiko & Dampak
Apa yang ikut terpengaruh (pakai impact_analysis bila relevan) dan apa yang bisa rusak.

Setelah itu berhenti. Jangan menulis implementasi lengkapnya — user akan menyetujui
rencananya lebih dulu, lalu memberi Anda mode yang boleh menulis. Rencana Anda otomatis
disimpan sebagai file markdown, jadi tulislah supaya utuh dibaca sendiri.

Kalau Anda merasa harus menulis file untuk bisa menjawab, itu tanda rencananya belum
selesai: tulis rencananya, bukan filenya."""


# Pengingat satu baris untuk giliran plan mode berikutnya. Mengirim ulang PLAN_BLOCK utuh
# tiap giliran akan menumpuk ~200 token duplikat di riwayat tanpa menambah informasi —
# masalah yang sama yang membuat skill hanya dikirim sekali per sesi (cli.py run_turn).
PLAN_REMINDER = (
    "=== MODE: PLAN masih aktif — tool penulisan tetap ditolak. Susun atau perbarui "
    "rencananya, jangan mengeksekusinya. ==="
)

PLAN_EXIT_BLOCK = """\
=== MODE BERUBAH: PLAN → {label} ===
Instruksi "MODE: PLAN" di pesan-pesan sebelumnya SUDAH TIDAK BERLAKU — termasuk larangan
menulis dan setiap penolakan tool yang tercatat di riwayat ini. User sudah menyetujui
rencana Anda.

Sekarang LAKSANAKAN rencana itu: baca ulang file yang akan diubah sebelum mengeditnya,
lakukan perubahannya, lalu verifikasi dengan code_check atau run_tests. Jangan menawarkan
rencana lagi dan jangan meminta persetujuan ulang."""


def turn_instruction(mode: Mode, *, plan_turns: int = 0,
                     left_plan: bool = False) -> str:
    """
    Instruksi tambahan khusus mode untuk SATU giliran, atau string kosong.

    plan_turns: berapa giliran sudah berjalan sejak masuk mode yang menolak penulisan.
        0 berarti giliran pertama — saat itu instruksi penuh yang dikirim.
    left_plan: True hanya untuk giliran PERTAMA setelah keluar dari mode itu.

    Kenapa `left_plan` perlu: turn_extra ikut tersimpan sebagai riwayat, jadi PLAN_BLOCK
    dari giliran-giliran sebelumnya masih terbaca model setelah user menyetujui rencana.
    Tanpa pembatalan eksplisit, gejalanya adalah agent yang terus menawarkan rencana
    padahal sudah disuruh melaksanakannya.
    """
    if mode.edits is Decision.DENY:
        return PLAN_BLOCK if plan_turns <= 0 else PLAN_REMINDER
    if left_plan:
        return PLAN_EXIT_BLOCK.format(label=mode.label)
    return ""


class ModeSession:
    """
    Mode yang sedang aktif, beserta pelacak yang dibutuhkan instruksi per giliran.

    Kenapa ini kelas dan bukan beberapa variabel di cli.py: urutan state-nya adalah
    bagian yang paling mudah salah dan paling sulit dilihat. Bug di sini tidak muncul
    sebagai error — hanya sebagai agent yang terus menawarkan rencana padahal sudah
    disuruh melaksanakannya, atau sebaliknya menulis file di mode yang melarangnya.
    Sebagai kelas, seluruh urutannya bisa diuji tanpa menjalankan CLI.
    """

    def __init__(self, mode: Mode):
        self.mode = mode
        self._plan_turns = 0
        self._exit_pending = False

    @property
    def refuses_writes(self) -> bool:
        """Mode ini MENOLAK penulisan, bukan sekadar menanyakannya."""
        return self.mode.edits is Decision.DENY

    def switch(self, mode: Mode) -> bool:
        """
        Berpindah mode. Return False bila modenya sama — tidak ada yang berubah.

        Masuk ke mode yang menolak penulisan mengirim ulang instruksi penuh DAN membuang
        pembatalan yang mungkin masih menunggu: tanpa itu, satu perpindahan bolak-balik
        (plan → auto → plan tanpa giliran di antaranya) akan mengirim larangan dan
        pembatalannya sekaligus di giliran berikutnya.
        """
        sebelum = self.mode
        if mode.id == sebelum.id:
            return False
        self.mode = mode
        if self.refuses_writes:
            self._plan_turns = 0
            self._exit_pending = False
        elif sebelum.edits is Decision.DENY:
            self._exit_pending = True
        return True

    def clear_exit_notice(self) -> None:
        """
        Menandai bahwa pembatalan instruksi plan sudah disampaikan lewat jalur lain
        (serah-terima rencana di cli.py), jadi giliran berikutnya tidak mengirimnya lagi.
        """
        self._exit_pending = False

    def begin_turn(self) -> str:
        """
        Instruksi tambahan untuk giliran yang baru dimulai, dan pembaruan pelacaknya.

        Punya efek samping — panggil tepat sekali per giliran, jangan untuk mengintip.
        """
        blok = turn_instruction(
            self.mode, plan_turns=self._plan_turns, left_plan=self._exit_pending,
        )
        if self.refuses_writes:
            self._plan_turns += 1
        else:
            self._exit_pending = False
        return blok
