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

# Penanda bahwa 429 berarti jatah HARIAN, bukan sekadar terlalu cepat. Dibedakan
# karena akibatnya jauh berbeda: yang satu menunggu 60 detik, yang satu menyerah
# sampai besok.
_DAILY_MARKERS = (
    "per day", "per-day", "daily", "rpd", "quota exceeded", "out of credits",
    "insufficient", "free-models-per-day", "exhausted", "daily limit",
    "resource_exhausted", "billing",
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
    if status == 429:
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

    def entry(self, name: str, tz_name: str, sig: str = "") -> dict:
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
            # sampai besok. Kuota harian TIDAK ikut direset — batasnya per akun,
            # bukan per model.
            e.update({"sig": sig, "disabled": False, "note": "", "cooldown_until": 0.0})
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
    # Kekuatan penalaran relatif (0-3). Bukan tolok ukur resmi — hanya urutan yang
    # dipakai memilih model untuk sub-agent yang tugasnya menuntut penalaran
    # (planner, reviewer) versus yang cuma butuh cepat (researcher).
    reasoning: int = 1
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

    def begin_turn(self) -> None:
        """Dipanggil sebelum tiap giliran agent — melepas ikatan sticky."""
        self._sticky = None

    def for_role(self, role: str) -> "RouterProvider":
        """
        Router turunan dengan urutan kandidat disesuaikan jenis tugas sub-agent.

        Ledger-nya SAMA (kuota dihitung sekali untuk seluruh proses), yang berbeda
        hanya urutan preferensi. Alasannya: model lemah tidak boleh kebagian bagian
        yang menuntut penalaran (merencanakan, mengkritik hasil), sementara pekerjaan
        eksplorasi yang panjang justru harus jatuh ke model tercepat karena ia
        dipanggil berkali-kali.
        """
        want_reasoning = role in ("planner", "reviewer")
        ordered = sorted(
            self.candidates,
            key=lambda c: (
                -c.reasoning if want_reasoning else c.reasoning,
                self.candidates.index(c),
            ),
        )
        sub = RouterProvider(ordered, ledger=self.ledger, on_event=self.on_event)
        sub.active = self.active if self.active in ordered else ordered[0]
        return sub

    def _emit(self, level: str, msg: str) -> None:
        if self.on_event:
            self.on_event(level, msg)

    def _entry(self, cand: Candidate) -> dict:
        return self.ledger.entry(cand.name, cand.tz, cand.sig)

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
        if not self._sticky:
            return list(self.candidates)
        head = [c for c in self.candidates if c.name == self._sticky]
        return head + [c for c in self.candidates if c.name != self._sticky]

    # ----------------------------------------------------------- pencatatan

    def _record_attempt(self, cand: Candidate) -> None:
        e = self._entry(cand)
        e["requests"] += 1
        e["last_request"] = time.time()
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
        elif kind == RATE_LIMIT:
            e["cooldown_until"] = now + (_retry_after(exc) or 60.0)
            # Bukti bahwa limit per-menitnya nyata: mulai sekarang jaga jarak.
            e["rate_limit_hits"] = e.get("rate_limit_hits", 0) + 1
        else:
            e["fails"] += 1
            step = BACKOFF_LADDER_S[min(e["fails"] - 1, len(BACKOFF_LADDER_S) - 1)]
            e["cooldown_until"] = now + step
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
                    messages=messages, model=cand.model, tools=tools,
                    temperature=temperature, max_tokens=max_tokens,
                )
                self._record_success(cand)
                return content, calls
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
            if reason:
                attempted.append(f"{cand.label} ({reason})")
                continue
            if not self._throttle(cand, time.time()):
                attempted.append(f"{cand.label} (limit per-menit)")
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
                    messages=messages, model=cand.model, tools=tools,
                    temperature=temperature, max_tokens=max_tokens,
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
                self._emit("warn", f"{cand.label} gagal ({kind}), turun ke tingkat berikutnya")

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
            })
        return rows


def _fmt_eta(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s lagi"
    if seconds < 3600:
        return f"{seconds // 60}m lagi"
    return f"{seconds // 3600}j {(seconds % 3600) // 60}m lagi"


# ------------------------------------------------------- rantai bawaan

def _openai_candidate(name, label, base_url, key, model, provider_name,
                      rpm, rpd, tz, reasoning: int = 1) -> Candidate:
    from core.openai_provider import OpenAIProvider, window_for_model

    window = window_for_model(model)
    return Candidate(
        name=name, label=label, model=model,
        build=lambda: OpenAIProvider(base_url=base_url, api_key=key,
                                     provider_name=provider_name, strict=True,
                                     context_window=window),
        rpm=rpm, rpd=rpd, tz=tz, key_tail=str(key)[-6:],
        context_window=window, reasoning=reasoning,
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

    Urutan bawaan: Gemini → OpenRouter (model :free) → GitHub Models → lima tingkat
    NVIDIA NIM (nemotron → deepseek → step → minimax → glm, diurutkan menurut latensi
    terukur) → Ollama lokal. Provider tanpa API key otomatis dilewati, jadi menaruh satu
    key baru di .env sudah cukup untuk mengaktifkan tingkat tersebut.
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
        os.getenv("AJBOT_GEMINI_MODEL", "gemini-3.6-flash"),
        "Gemini",
        _int_env("AJBOT_GEMINI_RPM", 10), _int_env("AJBOT_GEMINI_RPD", 200),
        os.getenv("AJBOT_GEMINI_TZ", "America/Los_Angeles"),
        reasoning=3,
    )

    or_key = os.getenv("OPENROUTER_API_KEY")
    OR_URL = "https://openrouter.ai/api/v1"

    # --- tiga tingkat OpenRouter, semuanya model yang KUAT DI KODING ---
    #
    # Diukur 26 Agustus 2026 dengan prompt uji yang sama (system "wajib pakai tool" +
    # satu permintaan yang memaksa read_file), memakai key user sendiri. Yang dicatat
    # bukan reputasi model, melainkan tiga fakta yang menentukan apakah ia bisa dipakai
    # agent: gratis, benar tool calling-nya, dan berapa lama menjawabnya.
    #
    #   poolside/laguna-xs-2.1:free    1,1 detik   tool call BENAR   262k
    #   poolside/laguna-s-2.1:free     2,6 detik   tool call BENAR   262k
    #   cohere/north-mini-code:free    3,5 detik   tool call BENAR   256k
    #   nvidia/nemotron-3-super:free   7,0 detik   tool call BENAR   262k
    #   z-ai/glm-5.2:free              429 (rate limit sementara)    256k
    #   google/gemma-4-31b-it:free     429 (rate limit sementara)    262k
    #   google/gemma-2-9b-it:free      404 "No endpoints found"  <-- default LAMA, MATI
    #
    # Default lama menunjuk model yang sudah tidak punya endpoint sama sekali, jadi
    # tingkat OpenRouter membuang satu request tiap giliran hanya untuk menemukan
    # bahwa ia mati. Itu diperbaiki di sini.
    #
    # north-mini-code ditaruh paling depan meski bukan yang tercepat: ia satu-satunya
    # di daftar yang memang model KODE, dan selisih 0,9 detik tidak sebanding dengan
    # selisih kualitas patch pada tugas edit-file.
    specs["openrouter_code"] = lambda: or_key and _openai_candidate(
        "openrouter_code", "OpenRouter north-mini-code",
        OR_URL, or_key,
        os.getenv("AJBOT_OPENROUTER_CODE_MODEL", "cohere/north-mini-code:free"),
        "OpenRouter",
        _int_env("AJBOT_OPENROUTER_RPM", 20), _int_env("AJBOT_OPENROUTER_RPD", 50),
        os.getenv("AJBOT_OPENROUTER_TZ", "UTC"),
        reasoning=2,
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
        reasoning=2,
    )

    # Tingkat tercepat yang ada di seluruh rantai (1,1 detik). Diberi reasoning=1 supaya
    # `for_role` mengarahkan sub-agent researcher ke sini — peran yang memanggil API
    # belasan kali dan tidak butuh penalaran, hanya kecepatan.
    specs["openrouter_fast"] = lambda: or_key and _openai_candidate(
        "openrouter_fast", "OpenRouter laguna-xs",
        OR_URL, or_key,
        os.getenv("AJBOT_OPENROUTER_FAST_MODEL", "poolside/laguna-xs-2.1:free"),
        "OpenRouter",
        _int_env("AJBOT_OPENROUTER_RPM", 20), _int_env("AJBOT_OPENROUTER_RPD", 50),
        os.getenv("AJBOT_OPENROUTER_TZ", "UTC"),
        reasoning=1,
    )

    gh_key = os.getenv("GITHUB_MODELS_TOKEN") or os.getenv("GITHUB_TOKEN")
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

    # Nama model NIM tidak bisa ditebak dari nama dagangnya: 'z-ai/glm4.7' membalas 404
    # karena tidak ada di katalog — id yang benar 'z-ai/glm-5.2'. Bila tingkat ini mati,
    # cocokkan dulu dengan GET /v1/models sebelum menduga kuota yang habis.
    #
    # Tool calling-nya benar, tetapi lambat luar biasa: terukur 258 dan 276 detik untuk
    # satu panggilan pada prompt uji yang sama, tanpa token penalaran sama sekali. Satu
    # giliran agent memanggil API 5-10 kali, jadi menaruhnya di atas rantai berarti satu
    # perintah bisa setengah jam. Karena itu ia jadi tingkat cloud terakhir — masih dipakai
    # saat semua yang lebih cepat habis, dan bisa dinaikkan lewat AJBOT_CHAIN bila memang
    # kepintarannya yang dibutuhkan.
    specs["nvidia_glm"] = lambda: nv_key and _openai_candidate(
        "nvidia_glm", "NVIDIA NIM GLM-5.2",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_GLM_MODEL", "z-ai/glm-5.2"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_GLM_RPM", 20), _int_env("AJBOT_NVIDIA_GLM_RPD", 0),
        "UTC", reasoning=3,
    )

    # Pengganti tingkat tercepat NIM setelah deepseek-v4-flash-0731 mati (lihat catatan
    # di spec "deepseek" di bawah). Terukur 1,7 detik dengan tool calling yang benar —
    # satu-satunya kandidat NIM yang mendekati kecepatan tingkat OpenRouter.
    specs["nvidia_lightning"] = lambda: nv_key and _openai_candidate(
        "nvidia_lightning", "NVIDIA NIM Nemotron-3.5 Lightning",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_LIGHTNING_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_LIGHTNING_RPM", 20), _int_env("AJBOT_NVIDIA_LIGHTNING_RPD", 0),
        "UTC", reasoning=2,
    )

    # Terukur 16,2 detik dengan tool calling yang benar. Bukan tingkat cepat, tetapi
    # jauh di atas glm-5.2 (258 detik) sebagai jaring cloud terakhir sebelum Ollama.
    specs["nvidia_gptoss"] = lambda: nv_key and _openai_candidate(
        "nvidia_gptoss", "NVIDIA NIM gpt-oss-120b",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_GPTOSS_MODEL", "openai/gpt-oss-120b"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_GPTOSS_RPM", 20), _int_env("AJBOT_NVIDIA_GPTOSS_RPD", 0),
        "UTC", reasoning=2,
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
        "UTC", reasoning=2,
    )

    # Terukur 16 dan 17 detik — konsisten, dan tool calling-nya benar.
    specs["nvidia_minimax"] = lambda: nv_key and _openai_candidate(
        "nvidia_minimax", "NVIDIA NIM MiniMax-M3",
        NIM_URL, nv_key,
        os.getenv("AJBOT_NVIDIA_MINIMAX_MODEL", "minimaxai/minimax-m3"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_MINIMAX_RPM", 20), _int_env("AJBOT_NVIDIA_MINIMAX_RPD", 0),
        "UTC", reasoning=2,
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
        # 2,7 detik pada prompt uji dan tool calling-nya benar — bandingkan
        # meta/llama-3.3-70b-instruct yang butuh 366 detik untuk prompt yang sama.
        os.getenv("AJBOT_NVIDIA_MODEL", "nvidia/nemotron-3-super-120b-a12b"),
        "NVIDIA NIM",
        _int_env("AJBOT_NVIDIA_RPM", 20), _int_env("AJBOT_NVIDIA_RPD", 0),
        "UTC", reasoning=2,
    )

    model = ollama_model or os.getenv("AJBOT_OLLAMA_MODEL", "qwen2.5-coder:14b-instruct")
    # Window Ollama ditentukan num_ctx yang KITA kirim, bukan spesifikasi model — jadi
    # angkanya dibaca dari provider yang sama, bukan ditebak dari nama model.
    _ollama_provider = OllamaProvider(ollama_base_url, think=think)
    specs["ollama"] = lambda: Candidate(
        name="ollama", label="Ollama (lokal)", model=model,
        build=lambda: _ollama_provider,
        rpm=None, rpd=None, local=True,
        context_window=_ollama_provider.num_ctx, reasoning=0,
    )

    # Urutan bawaan mendahulukan kuota yang TERISI ULANG SETIAP HARI (Gemini,
    # OpenRouter, GitHub) di atas kredit NVIDIA NIM yang jumlahnya tetap dan tidak
    # pulih sendiri. Membakar kredit NIM lebih dulu berarti kehilangan tingkat cerdas
    # itu selamanya, sementara kuota harian yang tidak terpakai hangus percuma.
    # Di dalam tiap kelompok, urutannya menurut LATENSI TERUKUR pada prompt uji yang
    # sama — bukan menurut ukuran atau reputasi model. Semuanya sudah diverifikasi benar
    # tool calling-nya; yang membedakan hanya waktu tunggu, dan satu giliran agent
    # mengalikannya 5-10 kali. Pengukuran 26 Agustus 2026:
    #
    #   OpenRouter (kuota harian, semuanya model kuat di koding):
    #     north-mini-code:free      3,5 detik   256k   <- model KODE, ditaruh paling depan
    #     laguna-s-2.1:free         2,6 detik   262k
    #     laguna-xs-2.1:free        1,1 detik   262k   <- tercepat di seluruh rantai
    #   NVIDIA NIM (kredit tetap, tidak pulih sendiri):
    #     nemotron-3.5-lightning    1,7 detik
    #     nemotron-3-super          1,3-7 detik
    #     step-3.7-flash            4-73 detik  (ragamnya lebar)
    #     gpt-oss-120b              16,2 detik
    #     minimax-m3                16-17 detik
    #     glm-5.2                   258-276 detik
    #
    # 'deepseek' tetap ada di urutan supaya key DeepSeek resmi (berbayar) langsung
    # terpakai begitu dipasang; tanpa key itu spec-nya mengembalikan None dan dilewati.
    DEFAULT_CHAIN = (
        "gemini,openrouter_code,openrouter,openrouter_fast,github,"
        "nvidia_lightning,nvidia,deepseek,"
        "nvidia_stepfun,nvidia_gptoss,nvidia_minimax,nvidia_glm,ollama"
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
