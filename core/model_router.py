"""
Router multi-provider dengan fallback berjenjang.

Masalah yang diselesaikan: model cloud yang pintar punya kuota gratis harian yang
kecil, sedangkan Ollama lokal tidak terbatas tapi jauh lebih lemah. Router memakai
provider terbaik yang masih punya kuota, dan turun satu tingkat begitu kuotanya
habis — lalu naik lagi sendiri setelah kuota harian direset.

RouterProvider mengimplementasikan LLMProvider, jadi CodingAgent tidak perlu tahu
bahwa providernya jamak: yang berubah hanya objek yang disuntikkan ke agent.

Catatan penting soal kuota: penghitung harian di sini hanya SABUK PENGAMAN supaya
kita tidak menembak API yang sudah pasti menolak. Sumber kebenaran yang sebenarnya
adalah balasan 429 dari provider — angka rpd/rpm gratisan sering berubah tanpa
pengumuman, jadi jangan pernah percaya penghitung lokal lebih dari respons server.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from core.llm_provider import LLMProvider

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None


LEDGER_PATH = os.path.expanduser(os.getenv("AJBOT_QUOTA_FILE", "~/.aj-bot/quota.json"))

# Menunggu selama ini masih lebih cepat daripada jatuh ke model lokal yang harus
# memuat bobot 19 GB dari disk. Lebih lama dari ini, lebih baik pindah provider.
MAX_THROTTLE_WAIT_S = float(os.getenv("AJBOT_MAX_THROTTLE_WAIT", "20"))

# Backoff untuk kegagalan sementara (5xx, timeout, koneksi putus).
BACKOFF_LADDER_S = (30, 120, 600)


# --------------------------------------------------------------- klasifikasi

AUTH = "auth"              # key salah / model tidak ada — percuma dicoba lagi sesi ini
EXHAUSTED = "exhausted"    # kuota harian habis — coba lagi setelah reset
RATE_LIMIT = "rate_limit"  # kena limit per-menit — cukup tunggu sebentar
TRANSIENT = "transient"    # 5xx / timeout / koneksi — backoff bertingkat
BAD_REQUEST = "bad_request"  # 400/413/422 — isi request yang ditolak, bukan providernya

# Penanda bahwa 429 berarti jatah HARIAN, bukan sekadar terlalu cepat. Dibedakan
# karena akibatnya jauh berbeda: yang satu menunggu 60 detik, yang satu menyerah
# sampai besok.
_DAILY_MARKERS = (
    "per day", "per-day", "daily", "rpd", "quota exceeded", "out of credits",
    "insufficient", "free-models-per-day", "exhausted", "daily limit",
    "resource_exhausted", "billing",
)
# Gemini membalas SEMUA 429 dengan "RESOURCE_EXHAUSTED ... Quota exceeded", termasuk
# limit per-menit (RPM / token input per menit). Yang membedakan hanya quotaId-nya,
# mis. 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier'. Tanpa ini satu ledakan
# request menutup tingkat Gemini sampai tengah malam padahal cukup menunggu 60 detik.
_MINUTE_MARKERS = ("perminute", "per minute", "per_minute", "per-minute")
# Penanda request yang terlalu besar untuk window model, untuk exception yang tidak
# membawa status HTTP (sebagian klien membungkus 400 jadi exception biasa).
_BAD_REQUEST_MARKERS = (
    "context_length_exceeded", "maximum context length", "context length exceeded",
    "prompt is too long", "too many tokens",
)


class EmptyResponse(Exception):
    """Provider menjawab tanpa error, tetapi tidak ada isinya."""


def _status_of(exc: Exception) -> int | None:
    for attr in ("status_code", "http_status", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    resp = getattr(exc, "response", None)
    val = getattr(resp, "status_code", None)
    return val if isinstance(val, int) else None


def _retry_after(exc: Exception) -> float | None:
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) or {}
    try:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def classify(exc: Exception) -> str:
    """Menentukan arti sebuah kegagalan provider bagi penjadwalan berikutnya."""
    status = _status_of(exc)
    text = str(exc).lower()

    if status in (401, 403) or "invalid api key" in text or "unauthorized" in text:
        return AUTH
    # Model tidak dikenal: nama model salah ketik atau ditarik dari free tier.
    # Mengulangnya hanya membuang waktu di setiap iterasi ReAct.
    if status == 404 or "model_not_found" in text or "is not a valid model" in text:
        return AUTH
    # 410 Gone: layanan atau modelnya ditarik, bukan gangguan sesaat. GitHub Models
    # memakai ini saat brownout menjelang pensiun. Backoff bertingkat akan terus
    # mengetuk pintu yang sudah dicabut, jadi tingkat itu ditutup saja untuk hari ini.
    if status == 410 or "retirement" in text:
        return AUTH
    if status == 402:
        return EXHAUSTED
    # 400/413/422: yang ditolak adalah ISI request (riwayat tool_calls cacat, prompt
    # melebihi window, parameter tak didukung model ini), bukan kesehatan provider.
    # Dulu jatuh ke TRANSIENT, dan itu berantai: request cacat yang sama gagal di
    # SETIAP tingkat, masing-masing kena cooldown 30 detik, sehingga satu bug format
    # mematikan seluruh rantai sementara — termasuk tingkat yang sehat.
    if status in (400, 413, 422) or any(m in text for m in _BAD_REQUEST_MARKERS):
        return BAD_REQUEST
    if status == 429:
        if any(m in text for m in _MINUTE_MARKERS):
            return RATE_LIMIT
        return EXHAUSTED if any(m in text for m in _DAILY_MARKERS) else RATE_LIMIT
    if any(m in text for m in _DAILY_MARKERS):
        return EXHAUSTED
    return TRANSIENT


# -------------------------------------------------------------------- ledger

def _tz(name: str):
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception as e:
            logging.warning(f"Timezone lookup failed for {name}: {e}")
            pass
    return timezone.utc


def next_reset_ts(tz_name: str, now: float | None = None) -> float:
    """Tengah malam berikutnya di zona waktu provider, sebagai epoch seconds."""
    tz = _tz(tz_name)
    current = datetime.fromtimestamp(now if now is not None else time.time(), tz)
    tomorrow = (current + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return tomorrow.timestamp()


def day_key(tz_name: str, now: float | None = None) -> str:
    tz = _tz(tz_name)
    return datetime.fromtimestamp(now if now is not None else time.time(), tz).strftime("%Y-%m-%d")


class QuotaLedger:
    """
    Catatan pemakaian & kegagalan tiap provider, bertahan antar proses.

    Persisten di disk karena kuota gratis dihitung per hari oleh server, bukan per
    sesi: kalau state hilang setiap kali aj-bot ditutup, kita akan menembak provider
    yang sudah habis berulang kali dan membuang satu request gagal tiap kali mulai.
    """

    def __init__(self, path: str = LEDGER_PATH):
        self.path = path
        self.data: dict = {}
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                self.data = loaded
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            self.data = {}

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp, self.path)
        except OSError as e:
            logging.warning(f"Failed to save quota ledger: {e}")
            pass  # ledger hilang hanya berarti kita lupa pemakaian, bukan alasan gagal

    def entry(self, name: str, tz_name: str, sig: str = "",
              quota_per_model: bool = False) -> dict:
        e = self.data.setdefault(name, {})
        today = day_key(tz_name)
        if e.get("day") != today:
            # Hari baru menurut zona waktu provider: penghitung dan status habis
            # ikut direset. Inilah mekanisme "kuota gratis terisi lagi besok".
            # 'disabled' ikut dilepas — status itu dimaksudkan berlaku satu sesi,
            # tetapi ledger ini persisten, jadi tanpa pelepasan ini satu nama model
            # yang salah ketik akan mengubur providernya selamanya.
            e.update({"day": today, "requests": 0, "exhausted_until": 0.0,
                      "disabled": False, "note": "", "rate_limit_hits": 0})
        if sig and e.get("sig") != sig:
            # Model atau API key-nya berganti: alasan kandidat ini dimatikan sudah
            # tidak berlaku lagi. Tanpa ini, memperbaiki .env tidak berefek apa pun
            # sampai besok. Kuota harian umumnya per AKUN (OpenRouter: 50/hari untuk
            # semua model :free), jadi tidak ikut direset — kecuali provider yang
            # kuotanya per MODEL (Gemini), di mana model baru berarti jatah baru.
            e.update({"sig": sig, "disabled": False, "note": "", "cooldown_until": 0.0})
            if quota_per_model:
                e.update({"requests": 0, "exhausted_until": 0.0, "rate_limit_hits": 0})
        e.setdefault("requests", 0)
        e.setdefault("exhausted_until", 0.0)
        e.setdefault("cooldown_until", 0.0)
        e.setdefault("fails", 0)
        e.setdefault("last_request", 0.0)
        e.setdefault("disabled", False)
        e.setdefault("note", "")
        return e


# ----------------------------------------------------------------- kandidat

@dataclass
class Candidate:
    """Satu tingkat dalam rantai fallback."""

    name: str
    label: str
    model: str
    build: Callable[[], LLMProvider]   # lazy: klien baru dibuat saat benar-benar dipakai
    rpm: int | None = None             # request per menit (None = tak terbatas)
    rpd: int | None = None             # request per hari (None = tak terbatas)
    tz: str = "UTC"                    # zona waktu tempat kuota harian direset
    local: bool = False                # True = tidak menembak internet
    key_tail: str = ""                 # 6 karakter terakhir API key, untuk sidik jari
    context_window: int = 32_000       # token prompt maksimum model ini
    # Kekuatan penalaran relatif (0-3), diisi dari hasil uji analisis kode bertanggal
    # di build_chain — BUKAN dari ukuran atau reputasi model. Yang diukur: apakah
    # model menemukan bug yang sengaja ditanam, dan apakah ia SELESAI menjawab
    # (banyak model reasoning gratis menghabiskan anggaran token di penalaran lalu
    # mengembalikan jawaban kosong — tidak berguna di dalam loop ReAct).
    #   3 = menemukan bug halus dan menutup jawabannya
    #   2 = menemukan bug yang jelas saja
    #   1 = jawabannya sering bocor penalaran atau tidak selesai
    #   0 = tidak bisa diandalkan untuk analisis; hanya jaring pengaman
    reasoning: int = 1
    # Detik untuk satu panggilan tool-calling pada prompt uji yang sama. Dipakai
    # `for_role` mengurutkan peran yang memanggil API belasan kali (researcher).
    # 0 = belum diukur.
    latency_s: float = 0.0
    # True bila provider menghitung kuota harian per model, bukan per akun (Gemini).
    quota_per_model: bool = False
    # Tingkat dengan quota_group yang sama memakai SATU jatah harian di sisi provider,
    # walau model-nya berbeda. Kosong = jatahnya sendiri.
    quota_group: str = ""
    # Kemampuan untuk routing per kategori tugas (revisi #4). `vision` = model ini
    # menerima gambar langsung; diturunkan dari daftar izin `core/vision.py`, bukan
    # ditebak di sini, supaya keputusan "kirim gambar mentah atau deskripsikan dulu"
    # dan keputusan urutan router tidak pernah berbeda pendapat.
    vision: bool = False
    # Model khusus kode (north-mini-code, qwen2.5-coder): bagus menulis patch, lemah
    # untuk teks panjang berbahasa Indonesia dan hitungan seperti RAB.
    code_only: bool = False
    # Jenis jatah: "daily_reset" (Gemini/OpenRouter/Groq), "fixed_credit" (NIM — tidak
    # pulih sendiri), "paid", atau "local". Informasi untuk /quota dan registry.
    quota_type: str = "daily_reset"
    _provider: LLMProvider | None = field(default=None, repr=False, compare=False)

    @property
    def sig(self) -> str:
        """Sidik jari konfigurasi. Berubah bila model atau API key diganti."""
        return f"{self.model}|{self.key_tail}"

    def provider(self) -> LLMProvider:
        if self._provider is None:
            self._provider = self.build()
        return self._provider


# ------------------------------------------------------------------- router

class RouterProvider(LLMProvider):
    """
    Memilih kandidat pertama yang masih sehat, dan turun tingkat saat gagal.

    Aturan failover yang menentukan rasa pakainya:

    1. Sticky per giliran. Setelah satu kandidat dipakai di awal giliran, kandidat
       itu dipertahankan sampai giliran selesai. Satu tugas coding yang dikerjakan
       bergantian oleh tiga model berbeda menghasilkan langkah yang saling
       bertentangan; untuk Ollama, berpindah model juga membuang prefix cache yang
       harganya 7-20 detik sebelum token pertama.

    2. Failover senyap HANYA sebelum ada keluaran. Begitu satu token sudah tercetak
       ke terminal, mengulang ke provider lain berarti jawaban dobel di layar dan
       di riwayat. Setelah itu kegagalan dilaporkan apa adanya dan giliran berhenti.
    """

    def __init__(self, candidates: list[Candidate], ledger: QuotaLedger | None = None,
                 on_event: Callable[[str, str], None] | None = None):
        if not candidates:
            raise ValueError("RouterProvider butuh minimal satu kandidat")
        self.candidates = candidates
        self.ledger = ledger or QuotaLedger()
        self.on_event = on_event
        self._sticky: str | None = None
        self.active: Candidate = candidates[0]
        # Kategori tugas giliran ini (core/task_category.py). None/"general" = urutan
        # rantai apa adanya — perilaku sebelum revisi #4.
        self.category: str | None = None
        self.needs_vision: bool = False
        # Batas output minimum untuk tingkat cloud; 0 = pakai max_tokens pemanggil apa
        # adanya. Model reasoning cloud menghitung token berpikirnya ke max_tokens:
        # pada 4096 (angka yang pas untuk num_ctx Ollama) terukur 13 Oktober 2026
        # nemotron-3.5-lightning dan glm-5.3-flash membalas KOSONG, gemini-3.8-flash
        # dan nemotron-3-super terpotong di tengah kode. Tingkat lokal tidak ikut
        # dinaikkan karena di sana output memakan window yang sama dengan riwayat.
        self.cloud_min_output: int = 0

    def _output_limit(self, cand: Candidate, max_tokens: int) -> int:
        if cand.local:
            return max_tokens
        minimum = self.cloud_min_output
        # Model GLM menghitung reasoning ke dalam anggaran keluaran. Pada batas 4096
        # ia terpotong sebelum tool call atau patch selesai; 16000 memberi ruang yang
        # cukup tanpa memaksa nilai tinggi pada seluruh provider cloud.
        if "glm" in cand.model.lower():
            minimum = max(minimum, 16_000)
        return max(max_tokens, minimum)

    # ------------------------------------------------------------- lifecycle

    @property
    def context_window(self) -> int:
        """
        Window kandidat yang sedang melayani — bukan yang terbesar di rantai.

        Router bisa turun dari Gemini (1M) ke model :free ber-window 32k di tengah
        sesi panjang. Memakai angka terbesar berarti riwayat yang sudah disusun untuk
        1M dikirim ke model 32k, dan sisanya dipotong diam-diam.
        """
        return self.active.context_window

    def begin_turn(self, category: str | None = None, needs_vision: bool = False) -> None:
        """
        Dipanggil sebelum tiap giliran agent — melepas ikatan sticky dan menetapkan
        kategori tugas giliran ini.

        Kategori dipilih SEKALI per giliran, di titik yang sama dengan pelepasan sticky:
        berganti model di tengah giliran membuang prefix cache Ollama dan mencampur
        langkah dari model yang berbeda (lihat aturan sticky di docstring kelas).
        """
        self._sticky = None
        self.category = category
        self.needs_vision = needs_vision

    # Kategori yang mengutamakan model umum berpenalaran kuat, bukan model khusus kode.
    GENERAL_REASONING_CATEGORIES = ("rab", "media")

    def ranked(self) -> list[Candidate]:
        """
        Urutan kandidat untuk kategori giliran ini.

        Semua aturan berupa pengurutan STABIL atas rantai yang sama: tidak ada kandidat
        yang dibuang, dan di dalam satu kelompok urutan rantai bawaan tetap berlaku.
        Kategori yang tidak dikenal atau kategori koding memakai urutan bawaan, karena
        rantai bawaan memang disusun dari uji analisis & penulisan kode.

        - design, atau ada gambar → model vision lebih dulu (gambar dikirim langsung,
          tidak perlu dideskripsikan model lokal).
        - rab, media → model umum berpenalaran >= 3 lebih dulu, model khusus kode di
          belakang. RAB butuh hitungan dan teks bahasa Indonesia yang rapi; model kode
          kecil cenderung lemah di keduanya.
        - Tingkat lokal selalu tetap di belakang (jaring pengaman), sama seperti for_role.
        """
        base = list(self.candidates)
        idx = {id(c): i for i, c in enumerate(base)}
        if self.needs_vision or self.category == "design":
            return sorted(base, key=lambda c: (c.local, not c.vision, idx[id(c)]))
        if self.category in self.GENERAL_REASONING_CATEGORIES:
            return sorted(base, key=lambda c: (c.local, c.code_only, c.reasoning < 3,
                                               idx[id(c)]))
        return base

    # Peran yang pekerjaannya MENILAI atau MENULIS kode. Semuanya butuh model
    # terkuat, bukan tercepat: satu jawaban dangkal dari 'coder' menghasilkan patch
    # yang harus diulang, dan itu jauh lebih mahal daripada menunggu 20 detik.
    # 'coder' dulu tidak ada di daftar ini — akibatnya sub-agent yang MENULIS kode
    # justru diarahkan ke tingkat berpenalaran paling rendah di rantai.
    THINKING_ROLES = ("planner", "reviewer", "coder")

    def for_role(self, role: str) -> "RouterProvider":
        """
        Router turunan dengan urutan kandidat disesuaikan jenis tugas sub-agent.

        Ledger-nya SAMA (kuota dihitung sekali untuk seluruh proses), yang berbeda
        hanya urutan preferensi:

        - planner/reviewer/coder → penalaran tertinggi lebih dulu. Merencanakan,
          mengkritik, dan menulis kode sama-sama gagal diam-diam kalau modelnya
          dangkal: hasilnya tetap keluar, hanya salah.
        - researcher → tercepat lebih dulu, karena peran ini memanggil API belasan
          kali untuk membaca file dan tidak menyimpulkan apa pun.

        Yang TIDAK boleh terjadi pada dua-duanya: tingkat lokal naik ke depan.
        Urutan lama memakai `reasoning` menaik untuk peran non-penalaran, dan karena
        Ollama bernilai 0 ia selalu menang — model 9B lokal mengerjakan SEMUA tugas
        coder dan researcher selama tingkat cloud masih penuh kuota. Sekarang tingkat
        lokal dipaksa ke belakang untuk kedua peran; ia tetap dipakai, tetapi sebagai
        jaring pengaman seperti di rantai utama, bukan sebagai pilihan pertama.
        """
        if role in self.THINKING_ROLES:
            def urutan(c: Candidate) -> tuple:
                return (c.local, -c.reasoning, self.candidates.index(c))
        else:
            def urutan(c: Candidate) -> tuple:
                # latency_s 0 berarti belum diukur — ditaruh setelah yang terukur
                # supaya tebakan tidak mengalahkan angka.
                return (c.local, c.latency_s or 1e6, self.candidates.index(c))

        ordered = sorted(self.candidates, key=urutan)
        sub = RouterProvider(ordered, ledger=self.ledger, on_event=self.on_event)
        sub.cloud_min_output = self.cloud_min_output
        # Gambar di percakapan tetap butuh model vision, apa pun peran sub-agentnya.
        sub.needs_vision = self.needs_vision
        sub.active = self.active if self.active in ordered else ordered[0]
        return sub

    def _emit(self, level: str, msg: str) -> None:
        if self.on_event:
            self.on_event(level, msg)

    @staticmethod
    def _sees_images(cand: Candidate) -> bool:
        """Kandidat cloud: flag `vision`. Lokal: tanya Ollama (gemma4/qwen-vl bisa melihat)."""
        if not cand.local:
            return cand.vision
        try:
            from core.vision import supports_vision
            return supports_vision(cand.model)
        except Exception:
            return False

    def _messages_for(self, cand: Candidate, messages: list[dict]) -> list[dict]:
        # Cek murah dulu: tanpa konten bergambar tidak perlu bertanya ke Ollama.
        if not any(isinstance(m.get("content"), list) for m in messages):
            return messages
        return messages if self._sees_images(cand) else strip_images(messages)

    def _entry(self, cand: Candidate) -> dict:
        return self.ledger.entry(cand.name, cand.tz, cand.sig, cand.quota_per_model)

    # -------------------------------------------------------------- seleksi

    def _blocked_reason(self, cand: Candidate, now: float) -> str | None:
        e = self._entry(cand)
        if e["disabled"]:
            return e.get("note") or "dimatikan untuk sesi ini"
        if e["exhausted_until"] > now:
            eta = _fmt_eta(e["exhausted_until"] - now)
            return f"kuota harian habis, reset dalam {eta} (zona {cand.tz})"
        if e["cooldown_until"] > now:
            return f"cooldown {_fmt_eta(e['cooldown_until'] - now)}"
        if cand.rpd and e["requests"] >= cand.rpd:
            e["exhausted_until"] = next_reset_ts(cand.tz, now)
            self.ledger.save()
            return f"batas {cand.rpd} request/hari tercapai"
        return None

    def _throttle(self, cand: Candidate, now: float) -> bool:
        """Menjaga jarak antar request agar tidak kena limit per-menit.

        Spasinya ADAPTIF: baru diberlakukan setelah provider benar-benar membalas 429
        hari itu. Angka rpm bawaan cuma tebakan konservatif, dan satu giliran agent
        memanggil API belasan kali — memasang jeda 6 detik sejak request pertama
        membebani setiap giliran dengan menit-menit tunggu demi limit yang mungkin
        tidak pernah ada. Harga dari menunggu bukti: satu request terbuang saat 429
        pertama muncul, dan itu ditebus router dengan turun ke tingkat berikutnya.

        Return False bila jedanya terlalu lama sehingga lebih baik pindah kandidat.
        """
        if not cand.rpm:
            return True
        e = self._entry(cand)
        if not e.get("rate_limit_hits"):
            return True
        wait = (60.0 / cand.rpm) - (now - e["last_request"])
        if wait <= 0:
            return True
        if wait > MAX_THROTTLE_WAIT_S:
            return False
        self._emit("dim", f"{cand.label}: menunggu {wait:.0f}s agar tidak kena limit per-menit")
        time.sleep(wait)
        return True

    def _order(self) -> list[Candidate]:
        ranked = self.ranked()
        if not self._sticky:
            return ranked
        head = [c for c in ranked if c.name == self._sticky]
        return head + [c for c in ranked if c.name != self._sticky]

    # ----------------------------------------------------------- pencatatan

    def _siblings(self, cand: Candidate) -> list[Candidate]:
        """Tingkat lain yang berbagi jatah harian dengan `cand`."""
        if not cand.quota_group:
            return []
        return [c for c in self.candidates
                if c is not cand and c.quota_group == cand.quota_group]

    def _record_attempt(self, cand: Candidate) -> None:
        e = self._entry(cand)
        e["requests"] += 1
        e["last_request"] = time.time()
        # Satu request memakan jatah bersama: penghitung tingkat saudaranya ikut naik,
        # kalau tidak, batas rpd lokal mereka mengira masih ada sisa 20 request.
        for sib in self._siblings(cand):
            self._entry(sib)["requests"] += 1
        self.ledger.save()

    def _record_success(self, cand: Candidate) -> None:
        e = self._entry(cand)
        e["fails"] = 0
        e["cooldown_until"] = 0.0
        self.ledger.save()
        self._sticky = cand.name
        self.active = cand

    def _record_failure(self, cand: Candidate, exc: Exception) -> str:
        kind = classify(exc)
        e = self._entry(cand)
        now = time.time()

        if kind == AUTH:
            e["disabled"] = True
            e["note"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        elif kind == EXHAUSTED:
            e["exhausted_until"] = next_reset_ts(cand.tz, now)
            # Jatah bersama habis = tingkat saudaranya juga habis. Tanpa ini router
            # membuang satu request lagi untuk mendengar 429 yang sama.
            for sib in self._siblings(cand):
                self._entry(sib)["exhausted_until"] = e["exhausted_until"]
        elif kind == BAD_REQUEST:
            # Tingkatnya tetap sehat: tidak ada cooldown dan tidak menambah 'fails'.
            # Giliran ini tetap dicoba di tingkat berikutnya, karena sebagian 400
            # memang khas provider (mis. thought_signature Gemini, model tanpa dukungan
            # tools) dan provider lain bisa menerimanya.
            pass
        elif kind == RATE_LIMIT:
            e["cooldown_until"] = now + (_retry_after(exc) or 60.0)
            # Bukti bahwa limit per-menitnya nyata: mulai sekarang jaga jarak.
            e["rate_limit_hits"] = e.get("rate_limit_hits", 0) + 1
        else:
            e["fails"] += 1
            step = BACKOFF_LADDER_S[min(e["fails"] - 1, len(BACKOFF_LADDER_S) - 1)]
            e["cooldown_until"] = now + step
        # "transient" mencakup semua yang tidak dikenali (5xx, timeout, koneksi putus).
        # Tanpa isi error-nya, kegagalan berulang tidak bisa dibedakan dari gangguan
        # sesaat — 400 thought_signature Gemini bersembunyi di balik label ini.
        e["last_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        self.ledger.save()
        return kind

    # ------------------------------------------------------------------ API

    def list_models(self) -> list[str]:
        return [f"{c.label}: {c.model}" for c in self.candidates]

    def chat(self, messages: list[dict], model: str, tools: list[dict] = None,
             temperature: float = 0.2, max_tokens: int = 2048) -> tuple[str, list[dict]]:
        last_err = "tidak ada kandidat yang bisa dipakai"
        for cand in self._order():
            now = time.time()
            reason = self._blocked_reason(cand, now)
            if reason:
                continue
            if not self._throttle(cand, time.time()):
                continue
            self._record_attempt(cand)
            try:
                content, calls = cand.provider().chat(
                    messages=self._messages_for(cand, messages), model=cand.model, tools=tools,
                    temperature=temperature, max_tokens=self._output_limit(cand, max_tokens),
                )
                self._record_success(cand)
                return content, calls
            # Satu handler saja, dan sengaja selebar mungkin: `classify` yang menilai
            # arti kegagalannya, jadi memisahkan tipe exception di sini tidak mengubah
            # apa pun. Versi sebelumnya punya tiga cabang identik, dan cabang tengahnya
            # menyebut `requests.HTTPError` padahal modul `requests` tidak pernah
            # di-import di berkas ini — Python mengevaluasi tuple pada klausa except
            # saat exception TERJADI, sehingga kegagalan provider apa pun yang bukan
            # ConnectionError/TimeoutError berubah menjadi NameError yang lolos keluar
            # dari `chat()`. Persis pada saat fallback paling dibutuhkan, fallback-nya
            # justru tidak pernah berjalan.
            except Exception as e:
                kind = self._record_failure(cand, e)
                last_err = f"{cand.label}: {kind} — {e}"
                self._emit("warn", f"{cand.label} gagal ({kind}), turun ke tingkat berikutnya")
        return f"Error: semua provider gagal. Terakhir: {last_err}", []

    def chat_stream(self, messages: list[dict], model: str, tools: list[dict] = None,
                    temperature: float = 0.2, max_tokens: int = 2048):
        attempted: list[str] = []
        last_err = ""

        for cand in self._order():
            now = time.time()
            reason = self._blocked_reason(cand, now)
            if not reason and not self._throttle(cand, time.time()):
                reason = "limit per-menit"
            if reason:
                attempted.append(f"{cand.label} ({reason})")
                # Tingkat yang dikunci giliran ini terpaksa dilepas (mis. batas harian
                # lokal tercapai). Tanpa alasan ini, "↪ pindah ke" berikutnya terlihat
                # seperti router melanggar kunci per giliran tanpa sebab.
                if cand.name == self._sticky:
                    self._emit("warn", f"{cand.label} dilepas: {reason}")
                continue

            # Hanya diumumkan saat tingkatnya benar-benar berpindah dari pemakaian
            # terakhir — kalau tidak, tiap iterasi ReAct mencetak baris yang sama.
            if self.active.name != cand.name:
                self._emit("info", f"↪ pindah ke {cand.label} · {cand.model}")

            self._record_attempt(cand)
            emitted = False   # ada teks di layar → failover senyap tidak mungkin lagi
            produced = False  # ada isi yang berguna bagi agent (jawaban / tool call)
            try:
                for chunk in cand.provider().chat_stream(
                    messages=self._messages_for(cand, messages), model=cand.model, tools=tools,
                    temperature=temperature, max_tokens=self._output_limit(cand, max_tokens),
                ):
                    kind = chunk.get("type")
                    if kind == "content" and chunk.get("delta"):
                        emitted = produced = True
                    elif kind == "tool_calls" and chunk.get("tool_calls"):
                        produced = True
                    yield chunk

                if not produced:
                    # Giliran tanpa jawaban DAN tanpa tool call tidak bisa dipakai
                    # agent: loop ReAct berhenti di tempat dan user melihat layar
                    # kosong. Ini bentuk kegagalan paling sering pada model reasoning
                    # gratis — penalarannya menghabiskan anggaran token sebelum
                    # jawaban sempat ditulis. Diperlakukan sebagai gagal agar
                    # tingkat berikutnya yang menjawab.
                    raise EmptyResponse(
                        f"{cand.model} tidak menghasilkan jawaban maupun tool call"
                    )

                self._record_success(cand)
                return
            except Exception as e:
                kind = self._record_failure(cand, e)
                last_err = f"{cand.label}: {kind} — {e}"
                if emitted:
                    # Sudah ada teks di layar dan di riwayat. Mengulang ke provider
                    # lain akan menghasilkan jawaban dobel yang saling menimpa, jadi
                    # giliran ini berhenti di sini dan provider berikutnya dipakai
                    # pada giliran selanjutnya.
                    self._emit("warn", f"{cand.label} putus di tengah jawaban ({kind}): {e}")
                    return
                attempted.append(f"{cand.label} ({kind})")
                detail = f": {str(e)[:160]}" if kind in (TRANSIENT, BAD_REQUEST) else ""
                self._emit("warn", f"{cand.label} gagal ({kind}){detail}, turun ke tingkat berikutnya")

        yield {"type": "content", "delta": (
            "Error: tidak ada provider yang bisa dipakai.\n"
            + "\n".join(f"  · {a}" for a in attempted)
            + (f"\nTerakhir: {last_err}" if last_err else "")
        )}

    # ---------------------------------------------------------------- status

    def status_rows(self) -> list[dict]:
        """Ringkasan untuk perintah /quota."""
        now = time.time()
        rows = []
        for cand in self.candidates:
            e = self._entry(cand)
            reason = self._blocked_reason(cand, now)
            rows.append({
                "name": cand.name,
                "label": cand.label,
                "model": cand.model,
                "used": e["requests"],
                "limit": cand.rpd,
                "state": "siap" if reason is None else reason,
                "ready": reason is None,
                "active": cand.name == self.active.name,
                "local": cand.local,
                "vision": cand.vision,
                "code_only": cand.code_only,
                "quota_type": cand.quota_type,
            })
        return rows


def strip_images(messages: list[dict]) -> list[dict]:
    """
    Salinan riwayat tanpa bagian gambar, untuk kandidat yang tidak bisa melihat.

    Gambar mentah ke model teks bukan diabaikan: NIM (nemotron) membalasnya HTTP 500 dan
    giliran user hilang. Dengan gambar dari view_image (revisi #5 F3) yang kini bisa
    berada di tengah giliran, failover ke model buta harus aman.
    """
    if not any(isinstance(m.get("content"), list) for m in messages):
        return messages
    out = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list) and any(
                isinstance(p, dict) and p.get("type") == "image_url" for p in content):
            texts = [p.get("text", "") for p in content
                     if isinstance(p, dict) and p.get("type") == "text"]
            texts.append("[gambar tidak dikirim: model ini tidak bisa melihat gambar — "
                         "pakai deskripsi teks bila ada]")
            m = {**m, "content": "\n".join(t for t in texts if t)}
        out.append(m)
    return out


def _fmt_eta(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s lagi"
    if seconds < 3600:
        return f"{seconds // 60}m lagi"
    return f"{seconds // 3600}j {(seconds % 3600) // 60}m lagi"


# ------------------------------------------------------- rantai bawaan

# Model Gemini yang di sisi Google ditagih ke jatah harian model LAIN. Diukur 23 Okt
# 2026 dari pesan 429-nya: request ke 3.7-flash menolak dengan "limit: 20, model:
# gemini-3.8-flash", dan 3.5-flash dengan "model: gemini-3.6-flash". Empat tingkat
# Gemini karena itu hanya DUA jatah, bukan empat.
SHARED_DAILY_QUOTA = {
    "gemini-3.7-flash": "gemini-3.8-flash",
    "gemini-3.5-flash": "gemini-3.6-flash",
}


# Penanda nama model khusus kode. Sengaja sempit: "-code" (bukan "code") supaya model
# umum yang kebetulan memuat kata itu di tengah nama tidak ikut tertandai.
_CODE_ONLY_MARKERS = ("coder", "-code", "codestral", "devstral")

# Default model lokal bila AJBOT_OLLAMA_MODEL kosong. Dulu qwen2.5-coder:14b-instruct, tapi
# 9 GB tidak muat di VRAM 8 GB (RTX 4060 laptop): eval 28 Nov 2026 timeout 1200 s di s01 dan
# s09. Model 9b ini (6,6 GB) muat dan lulus s01/s09 (gagal s03/s04), lihat xplan rev #3 §13.19.
DEFAULT_OLLAMA_MODEL = "rafw007/qwen35-claude-coder:9b"


def is_code_only(model: str) -> bool:
    name = str(model or "").lower()
    return any(m in name for m in _CODE_ONLY_MARKERS)


def _quota_type(provider_name: str, rpd: int | None) -> str:
    if provider_name == "NVIDIA NIM":
        return "fixed_credit"
    if provider_name == "DeepSeek":
        return "paid"
    return "daily_reset"


def _openai_candidate(name, label, base_url, key, model, provider_name,
                      rpm, rpd, tz, reasoning: int = 1,
                      latency_s: float = 0.0, quota_per_model: bool = False) -> Candidate:
    from core.openai_provider import OpenAIProvider, window_for_model
    from core.vision import cloud_model_sees_images

    window = window_for_model(model)
    return Candidate(
        name=name, label=label, model=model,
        build=lambda: OpenAIProvider(base_url=base_url, api_key=key,
                                     provider_name=provider_name, strict=True,
                                     context_window=window),
        rpm=rpm, rpd=rpd, tz=tz, key_tail=str(key)[-6:],
        context_window=window, reasoning=reasoning, latency_s=latency_s,
        quota_per_model=quota_per_model,
        quota_group=SHARED_DAILY_QUOTA.get(model, model) if quota_per_model else "",
        vision=cloud_model_sees_images(model), code_only=is_code_only(model),
        quota_type=_quota_type(provider_name, rpd),
    )


# Batas bawaan sengaja konservatif — lebih baik pindah provider sedikit lebih awal
# daripada membakar request untuk dijawab 429. Semua bisa ditimpa lewat env.
def _int_env(key: str, default: int | None) -> int | None:
    """Batas dari env; 0 atau negatif berarti 'tak terbatas' (None).

    Normalisasi berlaku untuk nilai default juga — bukan hanya yang datang dari env.
    Tanpa itu, tingkat berkredit seperti NIM (default 0) tercatat sebagai batas nol
    dan ditampilkan '0/0' di /quota, seolah kuotanya sudah habis sejak awal.
    """
    raw = os.getenv(key)
    val = default
    if raw is not None:
        try:
            val = int(raw)
        except ValueError:
            val = default
    return None if val is None or val <= 0 else val


def build_chain(ollama_base_url: str = "http://localhost:11434",
                think: bool = False,
                ollama_model: str | None = None) -> list[Candidate]:
    """
    Menyusun rantai fallback dari env yang tersedia.

    Urutan bawaan: Gemini → GLM-5.3-Flash / DeepSeek V4.1 Flash → Groq
    → OpenRouter → NVIDIA NIM → Ollama lokal.
    Provider tanpa API key otomatis dilewati, jadi menaruh satu key baru di .env sudah
    cukup untuk mengaktifkan tingkat tersebut.

    Yang berubah pada revisi 30 Agustus 2026: urutannya tidak lagi disusun menurut
    LATENSI saja. Latensi hanya mengukur seberapa cepat model membalas, bukan apakah
    balasannya bisa dipakai — dan uji analisis kode (lihat tabel di bawah) menunjukkan
    tiga tingkat teratas lama justru gagal MENYELESAIKAN jawaban pada tugas mencari
    bug. Untuk agent yang tugasnya membaca kode, mencari bug, dan menulis patch, model
    yang menjawab dalam 2 detik tanpa kesimpulan lebih buruk daripada model yang butuh
    6 detik lalu menunjuk barisnya.
    """
    from core.ollama_provider import OllamaProvider

    specs: dict[str, Callable[[], Candidate | None]] = {}

    gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    specs["gemini"] = lambda: gemini_key and _openai_candidate(
        "gemini", "Gemini",
        # Endpoint OpenAI-compatible resmi Google: memakai ini berarti seluruh
        # rantai bisa dilayani satu kelas klien, termasuk tools dan streaming.
        os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
        gemini_key,
        # Google memensiunkan model lama untuk akun baru: 'gemini-2.5-flash' sudah
        # membalas 404 "no longer available to new users". Cek daftar yang berlaku
        # untuk key Anda lewat GET /v1beta/openai/models bila tingkat ini mati.
        os.getenv("AJBOT_GEMINI_MODEL", "gemini-3.8-flash"),
        "Gemini",
        _int_env("AJBOT_GEMINI_RPM", 10), _int_env("AJBOT_GEMINI_RPD", 20),
        os.getenv("AJBOT_GEMINI_TZ", "America/Los_Angeles"),
        reasoning=3, latency_s=2.0, quota_per_model=True,
    )

    # Kuota free tier Gemini dihitung per model, 20 request/hari (bukan 200 seperti
    # tebakan awal), TETAPI 3.7-flash ditagih ke jatah 3.8-flash — lihat
    # SHARED_DAILY_QUOTA. Tingkat ini tetap berguna sebagai cadangan saat 3.8 sendiri
    # gagal (5xx, model sibuk), hanya saja tidak menambah jatah harian.
    # Pada uji parser ekspresi + TTL cache (dinilai otomatis) keduanya satu-satunya
    # model gratis yang lulus dua-duanya; 3.7 sedikit lebih lambat (156 vs 122 detik).
    # Gemini Pro TIDAK bisa dipakai di sini: free tier-nya 'limit: 0'.
    specs["gemini_alt"] = lambda: gemini_key and _openai_candidate(
        "gemini_alt", "Gemini (cadangan)",
        os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
        gemini_key,
        os.getenv("AJBOT_GEMINI_ALT_MODEL", "gemini-3.7-flash"),
        "Gemini",
        _int_env("AJBOT_GEMINI_ALT_RPM", 10), _int_env("AJBOT_GEMINI_ALT_RPD", 20),
        os.getenv("AJBOT_GEMINI_TZ", "America/Los_Angeles"),
        reasoning=3, latency_s=2.0, quota_per_model=True,
    )

    # Tingkat ketiga: jatah harian 3.6-flash terpisah dari 3.8/3.7 — inilah jatah gratis
    # kedua yang sebenarnya.
    specs["gemini_alt2"] = lambda: gemini_key and _openai_candidate(
        "gemini_alt2", "Gemini (cadangan 2)",
        os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
        gemini_key,
        os.getenv("AJBOT_GEMINI_ALT2_MODEL", "gemini-3.6-flash"),
        "Gemini",
        _int_env("AJBOT_GEMINI_ALT2_RPM", 10), _int_env("AJBOT_GEMINI_ALT2_RPD", 20),
        os.getenv("AJBOT_GEMINI_TZ", "America/Los_Angeles"),
        reasoning=3, latency_s=2.0, quota_per_model=True,
    )

    # Tingkat keempat: 3.5-flash ditagih ke jatah 3.6-flash (SHARED_DAILY_QUOTA), jadi
    # sama seperti 3.7 ia cadangan kegagalan, bukan jatah tambahan.
    specs["gemini_alt3"] = lambda: gemini_key and _openai_candidate(
        "gemini_alt3", "Gemini (cadangan 3)",
        os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
        gemini_key,
        os.getenv("AJBOT_GEMINI_ALT3_MODEL", "gemini-3.5-flash"),
        "Gemini",
        _int_env("AJBOT_GEMINI_ALT3_RPM", 10), _int_env("AJBOT_GEMINI_ALT3_RPD", 20),
        os.getenv("AJBOT_GEMINI_TZ", "America/Los_Angeles"),
        reasoning=3, latency_s=2.0, quota_per_model=True,
    )

    # NVIDIA NIM DeepSeek V4.1 Flash untuk reasoning dan coding agentic.
    # Diletakkan tepat setelah Gemini 3.5 sesuai preferensi urutan pengguna.
    specs["nvidia_deepseek_v41"] = lambda: nv_key and _openai_candidate(
        "nvidia_deepseek_v41", "NVIDIA NIM DeepSeek V4.1 Flash",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_DEEPSEEK_V41_MODEL", "deepseek-ai/deepseek-v4.1-flash"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_DEEPSEEK_V41_RPM", 20),
        _int_env("AJBOT_NVIDIA_DEEPSEEK_V41_RPD", 0),
        "UTC", reasoning=3,
    )

    # CATATAN: dulu ada spec "rafw007" di sini yang menaruh Ollama lokal di posisi
    # KEDUA rantai, di atas seluruh tingkat cloud. Dibuang, karena tiga hal sekaligus:
    #
    #   1. Ia memakai `name="ollama"`, sama persis dengan tingkat Ollama di akhir
    #      rantai. Dua kandidat bernama sama berbagi satu entri ledger, dan sticky
    #      per-giliran (`_sticky`) mencocokkan keduanya sekaligus.
    #   2. Kedua lambda menutup variabel `model` YANG SAMA, dan variabel itu ditimpa
    #      lagi di bawah sebelum lambda-nya dipanggil. Late binding: tingkat "rafw007"
    #      justru berjalan dengan model milik tingkat "ollama", bukan miliknya.
    #   3. Yang terpenting: menaruh model lokal 9B di atas semua tingkat cloud berarti
    #      model paling lemah di rantai yang mengerjakan hampir semua giliran. Pada uji
    #      analisis kode 30 Agustus 2026, rafw007/qwen35-claude-coder:9b MENGARANG bug
    #      yang tidak ada ("operator `or` salah") dan melewatkan bug yang sebenarnya.
    #
    # Model lokal mana pun tetap bisa dipilih lewat AJBOT_OLLAMA_MODEL — bedanya
    # sekarang ia dipakai sebagai jaring pengaman di akhir, bukan sebagai pilihan
    # pertama.

    or_key = os.getenv("OPENROUTER_API_KEY")
    OR_URL = "https://openrouter.ai/api/v1"

    # --- tingkat OpenRouter, semuanya model yang KUAT DI KODING ---
    #
    # PENTING soal kuota OpenRouter: batas ':free' berlaku untuk SELURUH akun, bukan
    # per model — 'Rate limit exceeded: free-models-per-day'. Jadi begitu jatah harian
    # habis, KETIGA tingkat laguna/north-mini-code mati bersamaan (terbukti 30 Agustus
    # 2026: ketiganya 429 dalam pengukuran yang sama). Menaruh banyak tingkat
    # OpenRouter berurutan TIDAK menambah ketahanan; yang menolong justru punya tingkat
    # NIM yang sehat di bawahnya.
    #
    # Diukur ulang 30 Agustus 2026 dengan dua prompt: (a) tool calling — system "wajib
    # pakai tool" + permintaan yang memaksa read_file; (b) analisis kode — satu fungsi
    # dengan bug late-binding closure yang sengaja ditanam.
    #
    #   minimax/minimax-m3:free        2,0 detik  tool OK  1M    analisis: TERBAIK
    #   cohere/north-mini-code:free    429 (jatah harian akun habis)   256k
    #   poolside/laguna-s-2.1:free     429 (jatah harian akun habis)   262k
    #   poolside/laguna-xs-2.1:free    429 (jatah harian akun habis)   262k
    #   thinkingmachines/inkling:free  403 "only available on agentic harnesses"
    #
    # minimax-m3 ditaruh PALING DEPAN di kelompok ini, dan ini pembalikan dari revisi
    # sebelumnya yang mengurutkan menurut latensi. Alasannya: pada uji analisis kode ia
    # SATU-SATUNYA model di seluruh rantai — cloud maupun lokal — yang menemukan bug
    # late-binding closure lengkap dengan akibatnya yang benar ("spec rafw007 justru
    # dapat model qwen2.5-coder:14b-instruct"). Itu persis jenis bug yang dicari user
    # dari agent ini, dan tidak ada gunanya dijawab 0,9 detik lebih cepat oleh model
    # yang melewatkannya. Ia juga satu-satunya tingkat OpenRouter yang masih hidup saat
    # jatah ':free' akun habis, sehingga sekaligus jadi tingkat paling tahan kuota.
    specs["openrouter_minimax"] = lambda: or_key and _openai_candidate(
        "openrouter_minimax", "OpenRouter MiniMax-M3",
        OR_URL, or_key,
        os.getenv("AJBOT_OPENROUTER_MINIMAX_MODEL", "minimax/minimax-m3:free"),
        "OpenRouter",
        _int_env("AJBOT_OPENROUTER_RPM", 20), _int_env("AJBOT_OPENROUTER_RPD", 50),
        os.getenv("AJBOT_OPENROUTER_TZ", "UTC"),
        reasoning=3, latency_s=2.0,
    )

    specs["openrouter_code"] = lambda: or_key and _openai_candidate(
        "openrouter_code", "OpenRouter north-mini-code",
        OR_URL, or_key,
        os.getenv("AJBOT_OPENROUTER_CODE_MODEL", "cohere/north-mini-code:free"),
        "OpenRouter",
        _int_env("AJBOT_OPENROUTER_RPM", 20), _int_env("AJBOT_OPENROUTER_RPD", 50),
        os.getenv("AJBOT_OPENROUTER_TZ", "UTC"),
        reasoning=2, latency_s=3.5,
    )

    specs["openrouter"] = lambda: or_key and _openai_candidate(
        "openrouter", "OpenRouter laguna-s",
        OR_URL, or_key,
        # Katalog free tier OpenRouter berubah tanpa pengumuman — kalau model ini
        # ditarik, router menandainya lewat 404 dan pindah sendiri; ganti dengan
        # AJBOT_OPENROUTER_MODEL setelah mengecek GET /v1/models untuk daftar :free
        # yang masih punya endpoint. Cek juga `supported_parameters` memuat "tools":
        # model :free tanpa tool calling tidak bisa dipakai agent ini.
        os.getenv("AJBOT_OPENROUTER_MODEL", "poolside/laguna-s-2.1:free"),
        "OpenRouter",
        _int_env("AJBOT_OPENROUTER_RPM", 20), _int_env("AJBOT_OPENROUTER_RPD", 50),
        os.getenv("AJBOT_OPENROUTER_TZ", "UTC"),
        reasoning=2, latency_s=2.6,
    )

    # Tingkat tercepat yang ada di seluruh rantai (1,1 detik) — itulah gunanya, dan
    # `latency_s` di bawah yang membuat `for_role("researcher")` mengarah ke sini:
    # peran yang memanggil API belasan kali untuk membaca file dan tidak menyimpulkan
    # apa pun. Jangan menaikkannya untuk peran lain: pada uji analisis kode 30 Agustus
    # 2026, varian laguna-xs di NIM butuh 191 detik dan mengulang blok </think> yang
    # sama berkali-kali tanpa pernah menutup jawaban.
    specs["openrouter_fast"] = lambda: or_key and _openai_candidate(
        "openrouter_fast", "OpenRouter laguna-xs",
        OR_URL, or_key,
        os.getenv("AJBOT_OPENROUTER_FAST_MODEL", "poolside/laguna-xs-2.1:free"),
        "OpenRouter",
        _int_env("AJBOT_OPENROUTER_RPM", 20), _int_env("AJBOT_OPENROUTER_RPD", 50),
        os.getenv("AJBOT_OPENROUTER_TZ", "UTC"),
        reasoning=1, latency_s=1.1,
    )

    # Revisi #4 (23 Nov 2026): north-mini-code dan kedua laguna sudah HILANG dari
    # GET /api/v1/models; tingkatnya tetap di rantai atas keputusan user (dilewati lewat
    # 404 → AUTH, ±1 request cepat per hari). Dua tingkat baru diuji agentik lewat
    # evals/run_evals.py (s09 typo + s14 layout UI, n=1,
    # evals/results/20261123-11*-or-candidate.json):
    #
    #   nvidia/nemotron-3-ultra-550b-a55b:free  s09 LULUS (3 tool, 70s) s14 LULUS (8 tool, 40s)
    #   nvidia/nemotron-3.5-super-vl:free       s09 GAGAL — typo benar, tapi menambah file
    #                                           test yang tidak diminta; s14 LULUS (8 tool, 31s)
    #   google/gemma-4-31b-it:free              tak teruji: 429 upstream_provider_shared_pool
    #
    # Ultra di sini model yang SAMA dengan tingkat 'nvidia_ultra', tetapi memakai jatah
    # harian OpenRouter yang terisi ulang, bukan kredit NIM yang tidak pulih.
    specs["openrouter_ultra"] = lambda: or_key and _openai_candidate(
        "openrouter_ultra", "OpenRouter Nemotron-3-Ultra",
        OR_URL, or_key,
        os.getenv("AJBOT_OPENROUTER_ULTRA_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free"),
        "OpenRouter",
        _int_env("AJBOT_OPENROUTER_RPM", 20), _int_env("AJBOT_OPENROUTER_RPD", 50),
        os.getenv("AJBOT_OPENROUTER_TZ", "UTC"),
        reasoning=3,
    )

    # Model vision: menerima gambar langsung (cocok dengan pola "-vl" di core/vision.py),
    # jadi kategori 'design' dan giliran bergambar menariknya ke depan. reasoning=2
    # karena kegagalan s09-nya (ritual berlebihan untuk bug sepele) — untuk kategori
    # koding ia tidak diutamakan.
    specs["openrouter_vl"] = lambda: or_key and _openai_candidate(
        "openrouter_vl", "OpenRouter Nemotron-3.5-Super-VL",
        OR_URL, or_key,
        os.getenv("AJBOT_OPENROUTER_VL_MODEL", "nvidia/nemotron-3.5-super-vl:free"),
        "OpenRouter",
        _int_env("AJBOT_OPENROUTER_RPM", 20), _int_env("AJBOT_OPENROUTER_RPD", 50),
        os.getenv("AJBOT_OPENROUTER_TZ", "UTC"),
        reasoning=2,
    )

    # Groq Free Plan menjalankan gpt-oss-120b dan mendukung function calling.
    # Batas provider saat ini: 30 RPM, 1.000 RPD, 8.000 TPM, 200.000 TPD.
    groq_key = os.getenv("GROQ_API_KEY")
    GROQ_URL = "https://api.groq.com/openai/v1"
    specs["groq_gptoss"] = lambda: groq_key and _openai_candidate(
        "groq_gptoss", "Groq gpt-oss-120b",
        GROQ_URL, groq_key,
        os.getenv("AJBOT_GROQ_GPT_OSS_MODEL", "openai/gpt-oss-120b"),
        "Groq",
        _int_env("AJBOT_GROQ_RPM", 30), _int_env("AJBOT_GROQ_RPD", 1000),
        "UTC", reasoning=3,
    )

    # Groq Qwen3.8-27B — model umum (bukan khusus kode), tool calling native format
    # OpenAI (probe 26 Nov 2026: 0,5 dtk). Output maks 16.384 token.
    # TIDAK di DEFAULT_CHAIN: Free Plan Groq membatasi 8.000 TPM per request (prompt +
    # max_tokens), sedangkan request pertama agent ±18.900 token → selalu 413 "Request
    # too large" (berlaku juga untuk groq_gptoss). Aktifkan lewat AJBOT_CHAIN setelah
    # akun Groq naik ke Developer tier, dan ukur `reasoning` lewat evals dulu.
    specs["groq_qwen"] = lambda: groq_key and _openai_candidate(
        "groq_qwen", "Groq Qwen3.8-27B",
        GROQ_URL, groq_key,
        os.getenv("AJBOT_GROQ_QWEN_MODEL", "qwen/qwen3.8-27b"),
        "Groq",
        _int_env("AJBOT_GROQ_RPM", 30), _int_env("AJBOT_GROQ_RPD", 1000),
        "UTC", reasoning=3, latency_s=0.5,
    )

    gh_key =os.getenv("GITHUB_MODELS_TOKEN") or os.getenv("GITHUB_TOKEN")
    specs["github"] = lambda: gh_key and _openai_candidate(
        "github", "GitHub Models",
        os.getenv("GITHUB_MODELS_BASE_URL", "https://models.github.ai/inference"),
        gh_key,
        os.getenv("AJBOT_GITHUB_MODEL", "gpt-4o"),
        "GitHub Models",
        _int_env("AJBOT_GITHUB_RPM", 10), _int_env("AJBOT_GITHUB_RPD", 100),
        os.getenv("AJBOT_GITHUB_TZ", "UTC"),
        reasoning=2,
    )

    nv_key = os.getenv("NVIDIA_API_KEY")
    NIM_URL = "https://integrate.api.nvidia.com/v1"

    # --- KENAPA TIDAK ADA MODEL "CODER" KHUSUS DI RANTAI NIM ---
    #
    # Diuji 26 Agustus 2026 dengan key user sendiri. Seluruh model kode di katalog NIM
    # TERDAFTAR di GET /v1/models tetapi membalas 404 saat benar-benar dipanggil:
    #
    #   deepseek-ai/deepseek-coder-6.7b-instruct   404 "Not found for account"
    #   mistralai/codestral-22b-instruct-v0.1      404 "Not found for account"
    #   ibm/granite-34b-code-instruct              404 "Not found for account"
    #   meta/codellama-70b                         404 "Not found for account"
    #   bigcode/starcoder2-15b                     404 page not found
    #
    # Ini jebakan baru yang berbeda dari "id model salah": id-nya BENAR dan ada di
    # katalog, tetapi butuh entitlement akun yang lain (jalur NVCF/NGC). Jadi jangan
    # menambahkannya ke rantai hanya karena terlihat di /v1/models — panggil dulu.
    #
    # Catatan terpisah soal deepseek-coder-6.7b seandainya nanti bisa diakses: window-nya
    # 16k. Satu giliran agent ini terukur mengirim prompt ~14k token karena isi file dan
    # repo map ikut terbawa, jadi ia akan penuh sejak langkah pertama — model kode kecil
    # ber-window 16k bukan pengganti yang setara untuk model 256k di atas.

    # GLM-5.2 sebelumnya membalas 410 Gone. NVIDIA NIM kini menyediakan penggantinya,
    # GLM-5.3-Flash; kandidat ini kembali ke rantai tepat setelah Gemini cadangan 3.
    specs["nvidia_glm"] = lambda: nv_key and _openai_candidate(
        "nvidia_glm", "NVIDIA NIM GLM-5.3-Flash",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_GLM_MODEL", "z-ai/glm-5.3-flash"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_GLM_RPM", 20), _int_env("AJBOT_NVIDIA_GLM_RPD", 0),
        "UTC", reasoning=3, latency_s=136.0,
    )

    # TINGKAT NIM UTAMA. Terukur 0,7-0,8 detik untuk tool calling — tercepat di SELURUH
    # rantai, cloud maupun lokal — dan 5,8 detik pada uji analisis kode dengan jawaban
    # rapi yang menunjuk empat bug benar. Kombinasi itu tidak dimiliki tingkat lain.
    #
    # Angka 16,2 detik di catatan revisi sebelumnya sudah tidak berlaku; itulah alasan
    # ia dulu ditaruh di urutan ke-10. Pelajarannya: latensi NIM berubah jauh antar
    # pengukuran, jadi urutan rantai perlu diuji ulang, bukan diwarisi.
    specs["nvidia_gptoss"] = lambda: nv_key and _openai_candidate(
        "nvidia_gptoss", "NVIDIA NIM gpt-oss-120b",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_GPTOSS_MODEL", "openai/gpt-oss-120b"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_GPTOSS_RPM", 20), _int_env("AJBOT_NVIDIA_GPTOSS_RPD", 0),
        "UTC", reasoning=3, latency_s=0.8,
    )

    # Model terbesar yang bisa dipanggil key ini (550B). Terukur 1,3-2,8 detik untuk tool
    # calling dan 28 detik pada uji analisis kode — lambat untuk analisis, tetapi ia
    # menemukan bug duplikat nama dan default yang tidak konsisten, dan yang terpenting
    # ia MENUTUP jawabannya. Ditaruh sesudah gpt-oss karena selisih 22 detik per
    # panggilan analisis, dan dikali 5-10 panggilan per giliran agent.
    specs["nvidia_ultra"] = lambda: nv_key and _openai_candidate(
        "nvidia_ultra", "NVIDIA NIM Nemotron-3-Ultra 550B",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_ULTRA_MODEL", "nvidia/nemotron-3-ultra-550b-a55b"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_ULTRA_RPM", 20), _int_env("AJBOT_NVIDIA_ULTRA_RPD", 0),
        "UTC", reasoning=3, latency_s=2.2,
    )

    # Terukur 2,4 detik untuk tool calling — cepat, dan itu tetap berguna untuk peran
    # researcher. Tetapi pada uji analisis kode 30 Agustus 2026 ia menghabiskan 22 detik
    # menulis "Here's a thinking process:" beserta seluruh penalarannya ke kanal CONTENT
    # (bukan kanal 'reasoning' yang sudah dipisah OpenAIProvider), lalu terpotong sebelum
    # kesimpulan. Karena itu reasoning-nya diturunkan ke 1: ia boleh membaca file, tidak
    # boleh menyimpulkan.
    #
    # Diukur ulang 13 Oktober 2026 dengan batas output 16.000 token: jawabannya selesai
    # dan benar (5/5 bug tanam, 0 bug karangan, 7/7 dan 8/8 pada uji menulis kode). Yang
    # dulu terlihat sebagai "tidak bisa menyimpulkan" adalah anggaran 4096 token yang
    # habis untuk penalaran — pada 4096 ia masih membalas KOSONG di ketiga uji. Naik ke
    # 2, bukan 3, karena lambat: 57-114 detik per jawaban.
    specs["nvidia_lightning"] = lambda: nv_key and _openai_candidate(
        "nvidia_lightning", "NVIDIA NIM Nemotron-3.5 Lightning",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_LIGHTNING_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_LIGHTNING_RPM", 20), _int_env("AJBOT_NVIDIA_LIGHTNING_RPD", 0),
        "UTC", reasoning=2, latency_s=1.8,
    )

    # Terukur 4 detik pada satu percobaan dan 73 detik pada percobaan berikutnya dengan
    # prompt yang sama — ragamnya lebar, jadi jangan mengandalkan angka terbaiknya.
    # Penalarannya dikirim di kanal 'reasoning', yang sudah dibaca OpenAIProvider.
    specs["nvidia_stepfun"] = lambda: nv_key and _openai_candidate(
        "nvidia_stepfun", "NVIDIA NIM Step-3.7",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_STEPFUN_MODEL", "stepfun-ai/step-3.7-flash"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_STEPFUN_RPM", 20), _int_env("AJBOT_NVIDIA_STEPFUN_RPD", 0),
        "UTC", reasoning=2, latency_s=38.0,
    )

    # Model yang SAMA dengan tingkat "openrouter_minimax", lewat jalur berbeda: kalau
    # jatah ':free' OpenRouter habis, kepintaran yang sama masih bisa diambil dari kredit
    # NIM. Bedanya harga waktu — terukur 16-31 detik di NIM versus 2 detik di OpenRouter,
    # jadi ia tetap di bawah, bukan menggantikan.
    specs["nvidia_minimax"] = lambda: nv_key and _openai_candidate(
        "nvidia_minimax", "NVIDIA NIM MiniMax-M3",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_MINIMAX_MODEL", "minimaxai/minimax-m3"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_MINIMAX_RPM", 20), _int_env("AJBOT_NVIDIA_MINIMAX_RPD", 0),
        "UTC", reasoning=3, latency_s=31.0,
    )

    # DeepSeek tidak punya free tier di API resminya, dan per Agustus 2026 tidak ada
    # varian ':free' di OpenRouter. Jalur gratisnya lewat NVIDIA NIM, yang menghosting
    # model DeepSeek memakai kredit gratis akun NIM. Kalau user punya key DeepSeek
    # resmi (berbayar, murah), itu yang dipakai karena kuotanya tidak dibagi dengan
    # tingkat NIM di bawah.
    ds_key = os.getenv("DEEPSEEK_API_KEY")
    specs["deepseek"] = lambda: (
        _openai_candidate(
            "deepseek", "DeepSeek",
            os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"), ds_key,
            os.getenv("AJBOT_DEEPSEEK_MODEL", "deepseek-chat"), "DeepSeek",
            _int_env("AJBOT_DEEPSEEK_RPM", 0), _int_env("AJBOT_DEEPSEEK_RPD", 0),
            os.getenv("AJBOT_DEEPSEEK_TZ", "UTC"), reasoning=2,
        ) if ds_key else (
            # Jalur NIM sekarang HARUS diminta eksplisit lewat AJBOT_DEEPSEEK_NIM_MODEL,
            # dan tidak punya default lagi. Sebabnya: 'deepseek-ai/deepseek-v4-flash-0731'
            # — snapshot bertanggal yang dulu jadi tingkat NIM tercepat — membalas 404 per
            # 26 Agustus 2026, menyusul alias tanpa tanggal dan varian pro yang lebih dulu
            # 410 Gone. Seluruh keluarga DeepSeek di NIM praktis tidak bisa dipanggil dengan
            # key gratis (deepseek-coder-6.7b: 404 "Not found for account").
            #
            # Membiarkan default yang mati bukan netral: tingkat itu tetap ikut rantai,
            # membakar satu request tiap giliran, lalu gagal. Tugas "tingkat NIM tercepat"
            # sekarang dipegang spec "nvidia_lightning" (1,7 detik, terukur).
            _openai_candidate(
                "deepseek", "DeepSeek (via NIM)",
                NIM_URL, nv_key,
                os.getenv("AJBOT_DEEPSEEK_NIM_MODEL"),
                "NVIDIA NIM",
                _int_env("AJBOT_DEEPSEEK_RPM", 20), _int_env("AJBOT_DEEPSEEK_RPD", 0),
                "UTC", reasoning=2,
            ) if (nv_key and os.getenv("AJBOT_DEEPSEEK_NIM_MODEL")) else None
        )
    )

    # Catatan: SEMUA tingkat NIM ('nvidia', 'deepseek (via NIM)', 'nvidia_stepfun',
    # 'nvidia_minimax', 'nvidia_glm') menguras KREDIT AKUN YANG SAMA. Masing-masing
    # dicatat terpisah di ledger, jadi saat kredit habis router membuang satu request
    # untuk menemukannya di setiap tingkat. Itu disengaja — menggabungkan catatannya akan
    # salah begitu salah satu dari mereka diarahkan ke akun lain.
    specs["nvidia"] = lambda: nv_key and _openai_candidate(
        "nvidia", "NVIDIA NIM",
        NIM_URL, nv_key,
        # llama-3.1-nemotron-70b sudah ditarik dari NIM (404). Pengganti ini terukur
        # 2,3-2,7 detik untuk tool calling dan tool call-nya benar.
        #
        # Tetapi reasoning-nya diturunkan ke 1: pada uji analisis kode 30 Agustus 2026 ia
        # menulis 52 detik penuh berisi penalaran mentah berbahasa Inggris ("We need to
        # find bugs. The function defines specs dict, then...") langsung ke kanal content,
        # dan habis anggaran token sebelum sampai ke kesimpulan. Di dalam loop ReAct itu
        # terlihat sebagai giliran yang menggantung. Ia tetap berguna sebagai tingkat
        # pembaca file yang cepat, bukan sebagai tingkat yang menyimpulkan.
        #
        # Diukur ulang 13 Oktober 2026 dengan batas output 16.000 token (lihat
        # RouterProvider.cloud_min_output): 5/5 bug tanam tanpa bug karangan, 7/7 dan
        # 8/8 pada uji menulis kode, 20-37 detik per jawaban, 1,7 detik tool calling —
        # tingkat NIM tercepat yang jawabannya lengkap. Pada 4096 token ia masih
        # terpotong di tengah kode, jadi nilai 3 ini bergantung pada batas yang longgar.
        #
        # 25 November 2026: nemotron-3-super EOL (410 Gone sejak 3 Oktober), tingkat ini
        # dikeluarkan dari DEFAULT_CHAIN. Default diganti ke penerusnya yang hidup,
        # nemotron-3.5-super-vl (tool call benar, 1,2 detik), supaya AJBOT_CHAIN=nvidia
        # tidak menembak model mati. reasoning=2 sama dengan openrouter_vl: model yang
        # sama gagal s09 (typo sepele) di uji kandidat OpenRouter 23 Nov.
        os.getenv("AJBOT_NVIDIA_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_RPM", 20), _int_env("AJBOT_NVIDIA_RPD", 0),
        "UTC", reasoning=2, latency_s=1.2,
    )

    # .strip() bukan hiasan: nilai di .env gampang menyisakan spasi di ujung
    # ("...:9b " pernah benar-benar ada di sana), dan nama model dengan spasi akan
    # dikirim apa adanya ke Ollama.
    model = (ollama_model or os.getenv("AJBOT_OLLAMA_MODEL")
             or DEFAULT_OLLAMA_MODEL).strip()
    # Window Ollama ditentukan num_ctx yang KITA kirim, bukan spesifikasi model — jadi
    # angkanya dibaca dari provider yang sama, bukan ditebak dari nama model.
    _ollama_provider = OllamaProvider(ollama_base_url, think=think)
    # reasoning=0 dan latency_s tinggi bukan penghinaan pada modelnya, melainkan cara
    # `for_role` menjaganya tetap di belakang untuk SEMUA peran. Uji 30 Agustus 2026 pada
    # perangkat ini: qwen2.5-coder:32b 90 detik (menemukan bug late-binding — terbaik di
    # antara model lokal), qwen2.5-coder:14b-instruct 18 detik (menemukan akibatnya),
    # devstral:24b 31 detik (satu bug), rafw007/qwen35-claude-coder:9b 9,6 detik tapi
    # MENGARANG bug, deepseek-r1:14b 109 detik dan jawabannya KOSONG.
    specs["ollama"] = lambda: Candidate(
        name="ollama", label="Ollama (lokal)", model=model,
        build=lambda: _ollama_provider,
        rpm=None, rpd=None, local=True,
        context_window=_ollama_provider.num_ctx, reasoning=0, latency_s=18.0,
        # vision lokal sengaja False: mengeceknya butuh panggilan ke Ollama saat rantai
        # disusun. Gambar untuk model lokal sudah ditangani jalur describe-first di cli.
        code_only=is_code_only(model), quota_type="local",
    )

    # --- URUTAN BAWAAN ---
    #
    # Dua aturan menyusunnya, dengan prioritas jelas:
    #
    # 1. Model yang MENYELESAIKAN jawaban di atas model yang cepat. Ini pembalikan dari
    #    revisi 26 Agustus yang mengurutkan murni menurut latensi. Uji analisis kode 30
    #    Agustus 2026 (satu fungsi dengan bug late-binding closure yang ditanam) memberi
    #    hasil yang tidak terduga dari angka latensi saja — tiga tingkat teratas lama
    #    justru yang paling buruk:
    #
    #      minimax/minimax-m3:free    10,6 dtk  ★ satu-satunya yang menemukan bug
    #                                             late-binding beserta akibatnya
    #      openai/gpt-oss-120b (NIM)   5,8 dtk  ★ 4 bug benar, jawaban rapi & selesai
    #      nemotron-3-ultra-550b      28,4 dtk  ★ 5 bug, bahasa Indonesia, selesai
    #      nemotron-3.5-lightning     22,3 dtk  ✗ bocor "Here's a thinking process",
    #                                             terpotong sebelum kesimpulan
    #      nemotron-3-super-120b      52,1 dtk  ✗ 52 detik penalaran mentah, tak selesai
    #      poolside/laguna-xs (NIM)  191,0 dtk  ✗ mengulang blok </think> tanpa henti
    #
    #    Yang bertanda ✗ tidak dibuang — mereka cepat dan tool calling-nya benar, jadi
    #    tetap berguna untuk membaca file. Mereka hanya diturunkan reasoning-nya supaya
    #    `for_role` tidak pernah menyerahkan tugas menyimpulkan kepada mereka.
    #
    # 2. Groq dan OpenRouter memakai kuota gratis yang terisi ulang; keduanya berada
    #    sebelum tingkat NIM biasa. GLM-5.3-Flash dan DeepSeek V4.1 Flash dimajukan
    #    tepat setelah Gemini, sedangkan gpt-oss-120b NIM diletakkan setelah Groq.
    #
    # Yang DIKELUARKAN dari urutan bawaan, dan alasannya (spec-nya tetap ada supaya bisa
    # dipanggil lagi lewat AJBOT_CHAIN begitu hidup kembali):
    #   github      — GitHub Models sedang dipensiunkan, membalas 410 sejak Agustus 2026
    # Tingkat mati bukan tingkat netral: router tetap menembaknya sekali per hari untuk
    # menemukan bahwa ia mati, dan itu satu giliran agent yang tertahan sia-sia.
    #
    # 'deepseek' tetap ada di urutan supaya key DeepSeek resmi (berbayar) langsung
    # terpakai begitu dipasang; tanpa key itu spec-nya mengembalikan None dan dilewati.
    #
    # Revisi 13 Oktober 2026 — tiga tingkat lagi keluar dari urutan bawaan karena mati:
    #   nvidia_stepfun, nvidia_minimax — keduanya membalas 410 Gone
    #   openrouter_minimax — 'minimax/minimax-m3:free' sudah hilang dari GET /v1/models
    # Revisi 28 Oktober 2026 — nvidia_gptoss diaktifkan lagi lewat endpoint API trial.
    # Revisi 29 Oktober 2026 — dikeluarkan lagi: ID-nya hilang dari /v1/models dan
    # key ini membalas 410. Spec tetap ada untuk override AJBOT_CHAIN bila pulih.
    # Urutan NIM disusun ulang dari pengukuran hari itu (batas output 16.000 token):
    # 'nvidia' (nemotron-3-super) di depan karena jawabannya lengkap dan 3-4x lebih cepat
    # daripada nemotron-3-ultra (20-37 detik lawan 30-134 detik) dengan skor yang sama.
    # Revisi #4: openrouter_ultra masuk setelah Groq (jatah harian sebelum kredit NIM),
    # openrouter_vl setelah kelompok OpenRouter lama — di urutan bawaan ia cadangan,
    # di kategori 'design' ia ditarik ke depan oleh RouterProvider.ranked().
    # Revisi 25 November 2026 — dua tingkat NIM keluar karena membalas 410 Gone:
    #   nvidia              — nemotron-3-super-120b-a12b EOL 3 Oktober 2026
    #   nvidia_deepseek_v41 — deepseek-v4.1-flash EOL 16 November 2026
    # Keduanya hilang dari GET /v1/models. Di -p auto setiap giliran membuang dua request
    # sebelum sampai ke tingkat yang hidup. Spec tetap ada untuk AJBOT_CHAIN.
    DEFAULT_CHAIN = (
        "gemini,gemini_alt,gemini_alt2,gemini_alt3,nvidia_glm,groq_gptoss,"
        "openrouter_ultra,openrouter_code,openrouter,openrouter_fast,openrouter_vl,"
        "nvidia_ultra,deepseek,nvidia_lightning,ollama"
    )
    # Yang dijaga di sini: AJBOT_CHAIN yang ADA tapi tidak menyebut satu nama pun —
    # baik kosong ('AJBOT_CHAIN='), berisi spasi, atau hanya pemisah (',,'). os.getenv
    # mengembalikan nilai itu apa adanya, bukan default-nya, sehingga satu baris salah
    # tulis di .env akan diam-diam memangkas seluruh rantai menjadi Ollama saja — agent
    # jatuh ke model lokal tanpa satu pun pesan yang menjelaskan kenapa. Karena itu yang
    # diperiksa adalah HASIL parsing-nya, bukan sekadar apakah string-nya kosong.
    # Prinsip yang sama sudah dipakai _int_env untuk batas kuota.
    def _urutan(teks: str) -> list[str]:
        return [n.strip() for n in teks.split(",") if n.strip()]

    order = _urutan(os.getenv("AJBOT_CHAIN") or "") or _urutan(DEFAULT_CHAIN)

    chain: list[Candidate] = []
    for name in order:
        factory = specs.get(name)
        if not factory:
            continue
        cand = factory()
        if cand:
            chain.append(cand)

    # Ollama selalu jadi jaring pengaman terakhir: satu-satunya tingkat yang tidak
    # bisa kehabisan kuota. Tanpa ini, habisnya semua kuota gratis = agent mati.
    if not any(c.name == "ollama" for c in chain):
        chain.append(specs["ollama"]())
    return chain


def build_router(ollama_base_url: str = "http://localhost:11434",
                 think: bool = False, ollama_model: str | None = None,
                 on_event: Callable[[str, str], None] | None = None) -> RouterProvider:
    return RouterProvider(
        build_chain(ollama_base_url, think=think, ollama_model=ollama_model),
        on_event=on_event,
    )
