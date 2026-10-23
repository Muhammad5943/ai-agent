"""
Regresi dari uji skenario bank.py (23 Okt 2026).

aj-bot diminta memperbaiki modul perhitungan perbankan yang test-nya gagal. Di empat
percobaan ia tidak sekali pun mengedit bank.py. Penyebabnya bukan logika perbankan,
melainkan lima kerusakan di jalur agent:

1. Gemini 3: thought_signature tool call dibuang → 400 di setiap langkah berikutnya,
   lalu request diulang TANPA tools sehingga model tidak bisa mengedit apa pun.
2. Klien OpenAI tanpa timeout → satu request macet menahan agent 10–15 menit.
3. -p nvidia/openrouter tanpa context_window → anggaran riwayat < system prompt,
   setiap hasil read_file langsung dibuang dan agent membaca ulang tanpa akhir.
4. run_tests tidak mengenali test_*.py di root proyek.
5. One-shot keluar dengan kode 0 walau provider gagal total.
"""

import os
import shutil
import tempfile
from types import SimpleNamespace

import pytest
from openai._models import construct_type
from openai.types.chat import ChatCompletionChunk

from core.agent import MAX_EVICTED_REPEATS, CodingAgent
from core.openai_provider import (
    GEMINI_DUMMY_SIGNATURE, HTTP_READ_TIMEOUT_S, OpenAIProvider, needs_plain_retry,
    to_wire_messages,
)
from test_agent_loop import StubProvider
from tools import get_default_registry
from tools.test_runner import RunTestsTool

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
SIG = {"google": {"thought_signature": "EqgCCqUCAWkUfRPH"}}


def _assistant(call: dict) -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [call]}


# ------------------------------------------------- 1. thought_signature Gemini

def test_signature_asli_dikirim_balik_ke_gemini():
    call = {"id": "c1", "name": "run_tests", "arguments": {}, "extra_content": SIG}
    wire = to_wire_messages([_assistant(call)], gemini=True)
    assert wire[0]["tool_calls"][0]["extra_content"] == SIG


def test_tool_call_dari_provider_lain_diberi_signature_pengganti():
    """Riwayat campuran: router pindah dari NIM ke Gemini di giliran berikutnya."""
    call = {"id": "c1", "name": "read_file", "arguments": {"relative_path": "bank.py"}}
    wire = to_wire_messages([_assistant(call)], gemini=True)
    sig = wire[0]["tool_calls"][0]["extra_content"]["google"]["thought_signature"]
    assert sig == GEMINI_DUMMY_SIGNATURE


def test_extra_content_tidak_bocor_ke_provider_lain():
    call = {"id": "c1", "name": "run_tests", "arguments": {}, "extra_content": SIG}
    wire = to_wire_messages([_assistant(call)], gemini=False)
    assert "extra_content" not in wire[0]["tool_calls"][0]
    # Pesan yang sudah berformat wire juga dibersihkan.
    again = to_wire_messages([{"role": "assistant", "content": None, "tool_calls": [
        {**wire[0]["tool_calls"][0], "extra_content": SIG}]}], gemini=False)
    assert "extra_content" not in again[0]["tool_calls"][0]


def _chunk(delta: dict, finish=None) -> ChatCompletionChunk:
    # construct_type, bukan model_validate: begitulah SDK mengurai respons sungguhan —
    # tanpa validasi, sehingga index=None milik Gemini lolos apa adanya.
    return construct_type(type_=ChatCompletionChunk, value={
        "id": "x", "object": "chat.completion.chunk", "created": 0, "model": "gemini-3.6-flash",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    })


class _FakeCompletions:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.requests: list[dict] = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return iter(outcome)


def _provider_with(outcomes, base_url=GEMINI_URL, strict=False):
    p = OpenAIProvider(base_url=base_url, api_key="x", provider_name="Gemini", strict=strict)
    fake = _FakeCompletions(outcomes)
    p.client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    return p, fake


def test_stream_menyimpan_signature_dan_mengirimnya_di_langkah_berikutnya():
    """Skenario run1/run2: langkah kedua setelah run_tests ditolak 400 oleh Gemini."""
    first = [
        _chunk({"role": "assistant", "tool_calls": [{
            "index": 0, "id": "call_1", "type": "function",
            "function": {"name": "run_tests", "arguments": "{}"},
            "extra_content": SIG,
        }]}),
        _chunk({}, finish="tool_calls"),
    ]
    provider, fake = _provider_with([first, [_chunk({"content": "8 passed"}, "stop")]])

    out = list(provider.chat_stream([{"role": "user", "content": "jalankan test"}], "gemini-3.6-flash"))
    calls = next(c["tool_calls"] for c in out if c["type"] == "tool_calls")
    assert calls[0]["extra_content"] == SIG

    history = [{"role": "user", "content": "jalankan test"}, _assistant(calls[0]),
               {"role": "tool", "tool_call_id": "call_1", "content": "8 passed"}]
    list(provider.chat_stream(history, "gemini-3.6-flash", tools=[{"type": "function"}]))
    sent = fake.requests[1]["messages"][1]["tool_calls"][0]
    assert sent["extra_content"] == SIG


def test_tool_call_paralel_gemini_tanpa_index_tidak_digabung():
    """
    Bentuk chunk asli Gemini (ditangkap 23 Okt 2026): tiap call paralel utuh dalam satu
    potongan, index=None, id berbeda, hanya call pertama yang membawa signature. Dulu
    ketiganya menyatu jadi satu call berargumen '{"fact":"a"}{"fact":"b"}...' dan langkah
    berikutnya dibalas 400 "invalid argument".
    """
    def part(i, fact, sig=None):
        call = {"index": None, "id": f"call_{i}", "type": "function",
                "function": {"name": "remember_fact", "arguments": f'{{"fact":"{fact}"}}'}}
        if sig:
            call["extra_content"] = sig
        return _chunk({"tool_calls": [call]})

    stream = [part(1, "a", SIG), part(2, "b"), part(3, "c"), _chunk({}, finish="tool_calls")]
    provider, fake = _provider_with([stream, [_chunk({"content": "ok"}, "stop")]])
    out = list(provider.chat_stream([{"role": "user", "content": "x"}], "gemini-3.5-flash"))
    calls = next(c["tool_calls"] for c in out if c["type"] == "tool_calls")

    assert [c["id"] for c in calls] == ["call_1", "call_2", "call_3"]
    assert [c["arguments"] for c in calls] == [{"fact": "a"}, {"fact": "b"}, {"fact": "c"}]

    history = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "", "tool_calls": calls}]
    list(provider.chat_stream(history, "gemini-3.5-flash"))
    sent = fake.requests[1]["messages"][1]["tool_calls"]
    assert sent[0]["extra_content"] == SIG
    assert all(s["extra_content"]["google"]["thought_signature"] == GEMINI_DUMMY_SIGNATURE
               for s in sent[1:])


def test_stream_openai_dengan_index_tetap_dirangkai_per_potongan():
    """Provider yang mengikuti spesifikasi memecah argumen ke beberapa potongan ber-index."""
    stream = [
        _chunk({"tool_calls": [{"index": 0, "id": "c0", "type": "function",
                                "function": {"name": "read_file", "arguments": '{"relative_'}}]}),
        _chunk({"tool_calls": [{"index": 0, "function": {"arguments": 'path":"bank.py"}'}}]}),
        _chunk({"tool_calls": [{"index": 1, "id": "c1", "type": "function",
                                "function": {"name": "run_tests", "arguments": "{}"}}]}),
        _chunk({}, finish="tool_calls"),
    ]
    provider, _ = _provider_with([stream], base_url="https://integrate.api.nvidia.com/v1")
    out = list(provider.chat_stream([{"role": "user", "content": "x"}], "m"))
    calls = next(c["tool_calls"] for c in out if c["type"] == "tool_calls")
    assert [(c["id"], c["arguments"]) for c in calls] == [
        ("c0", {"relative_path": "bank.py"}), ("c1", {})]


def test_400_thought_signature_tidak_mengulang_tanpa_tools():
    """Dulu kata '400' saja cukup untuk membuang tools — agent jadi tak bisa mengedit."""
    err = Exception("Error code: 400 - Function call is missing a thought_signature in functionCall parts")
    assert not needs_plain_retry(err)
    assert not needs_plain_retry(Exception("Error code: 400 - invalid request"))
    assert needs_plain_retry(Exception("This model does not support tools"))
    assert needs_plain_retry(Exception("image input is not supported"))

    provider, fake = _provider_with([err], strict=True)
    with pytest.raises(Exception, match="thought_signature"):
        list(provider.chat_stream([{"role": "user", "content": "x"}], "m", tools=[{"type": "function"}]))
    assert len(fake.requests) == 1, "request diulang tanpa tools padahal error-nya bukan soal tools"


# ------------------------------------------------------------- 2. timeout HTTP

def test_klien_punya_timeout_dan_tidak_mengulang_di_bawah_router():
    strict = OpenAIProvider(base_url=GEMINI_URL, api_key="x", strict=True)
    assert strict.client.timeout.read == HTTP_READ_TIMEOUT_S < 600
    assert strict.client.max_retries == 0, "router yang melakukan failover, bukan SDK"
    loose = OpenAIProvider(base_url=GEMINI_URL, api_key="x")
    assert loose.client.max_retries == 1


# ---------------------------------------------- 3. context window & loop baca

@pytest.mark.parametrize("name,model", [
    ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
    ("openrouter", "qwen/qwen-2.5-coder-32b-instruct"),
])
def test_cli_mengisi_context_window_model(monkeypatch, name, model):
    import cli
    monkeypatch.setenv("NVIDIA_API_KEY", "x")
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    provider, chosen = cli.build_provider(name, model)
    assert chosen == model
    assert provider.context_window == 128_000, "jatuh ke default 32k — bug run4"


@pytest.fixture
def ws():
    path = tempfile.mkdtemp(prefix="ajbot_bank_")
    with open(os.path.join(path, "bank.py"), "w", encoding="utf-8") as f:
        f.write("def bunga(p, r):\n    return p * r\n" * 40)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_read_file_tidak_diulang_tanpa_akhir_saat_hasilnya_terus_dibuang(ws):
    """Skenario run4: 17x read_file bank.py, 0x edit_file."""
    provider = StubProvider([
        {"tool_calls": [{"id": "r", "name": "read_file",
                         "arguments": {"relative_path": "bank.py"}}]},
    ], window=24_000)
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    history = agent.run(messages=[{"role": "user", "content": "perbaiki bank.py"}],
                        model="stub", workspace_path=ws, max_iterations=15, max_tokens=16_000)

    reads = [m for m in history if m.get("role") == "tool" and m.get("name") == "read_file"]
    executed = [m for m in reads if not str(m.get("content", "")).startswith("Error")]
    # Jalur normal masih mengizinkan satu baca ulang di antara dua eviction (verifikasi),
    # jadi batasnya bukan angka persis — yang penting terbatas, jauh di bawah 15 iterasi.
    assert len(executed) <= 2 * (MAX_EVICTED_REPEATS + 1), f"read_file dijalankan {len(executed)}x"
    assert "terlalu sempit" in reads[-1]["content"], "pengulangan tidak pernah dihentikan"
    assert agent.budget_warning, "window yang terlalu sempit harus dilaporkan"


def test_peringatan_bila_system_prompt_menghabiskan_anggaran(ws):
    provider = StubProvider([{"content": "selesai"}], window=128_000)
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    agent.run(messages=[{"role": "user", "content": "halo"}], model="stub",
              workspace_path=ws, max_iterations=2, context_budget=4_735)
    assert "system prompt" in agent.budget_warning


def test_batas_ulang_dibuka_lagi_setelah_file_diedit():
    sig = 'read_file:{"relative_path": "bank.py"}'
    guard = {"recent": [], "failed": {}, "streak": {}, "sig_by_id": {}, "evicted": set(),
             "evicted_repeats": {sig: MAX_EVICTED_REPEATS + 1}}
    args = {"relative_path": "bank.py"}
    assert CodingAgent._loop_block("read_file", args, sig, guard)
    CodingAgent._release_mutated(guard, "bank.py", "edit_file:{}")
    assert CodingAgent._loop_block("read_file", args, sig, guard) is None


# ------------------------------------------------------ 4. run_tests proyek datar

BANK_PY = "def angsuran(p, n):\n    return p / (n - 1)\n"
TEST_PY = "from bank import angsuran\n\ndef test_angsuran():\n    assert angsuran(1200, 12) == 100\n"


@pytest.fixture
def flat_project():
    path = tempfile.mkdtemp(prefix="ajbot_flat_")
    for name, body in (("bank.py", BANK_PY), ("test_bank.py", TEST_PY)):
        with open(os.path.join(path, name), "w", encoding="utf-8") as f:
            f.write(body)
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.mark.parametrize("kwargs", [{}, {"command": "pytest"}, {"command": "pytest test_bank.py"}])
def test_run_tests_mengenali_test_di_root_dan_meringkasnya(flat_project, kwargs):
    out = RunTestsTool().execute(flat_project, **kwargs)
    assert "tidak bisa menebak" not in out
    assert "Ringkasan: 1 failed" in out, out
    assert "test_angsuran" in out


def test_perintah_custom_lain_tetap_dijalankan_apa_adanya(flat_project):
    out = RunTestsTool().execute(flat_project, command="python3 -m pytest -x -q")
    assert "Perintah: bash -lc python3 -m pytest -x -q" in out


# ------------------------------------------------------ 5. exit code one-shot

def test_error_provider_dikenali_sebagai_giliran_gagal():
    import cli
    assert cli.gagal_karena_provider([
        {"role": "user", "content": "perbaiki"},
        {"role": "assistant", "content": "Error API: Error code: 404 - Function not found"},
    ])
    assert cli.gagal_karena_provider([
        {"role": "assistant", "content": "Error: tidak ada provider yang bisa dipakai.\n  · Gemini"},
    ])
    assert not cli.gagal_karena_provider([
        {"role": "assistant", "content": "Semua test lulus. Error di fungsi transfer sudah diperbaiki."},
    ])
    assert not cli.gagal_karena_provider([])


# ------------------------------------------- 6. tidak mengakali angka test

def test_aturan_anti_konstanta_koreksi_ada_di_prompt_dan_kegagalan_test(flat_project):
    """
    Skenario run5: rumus anuitas sudah benar (8.884.878,87) tetapi test salah ketik
    mengharapkan ,82 — agent menambahkan `- 0.05` ke rumus agar test lulus.
    """
    from core.prompts import build_system_prompt

    assert "konstanta koreksi" in build_system_prompt(flat_project)
    out = RunTestsTool().execute(flat_project)
    assert "konstanta koreksi" in out


# ------------------------------------ 7. gerbang verifikasi & test yang keliru

INSTALLMENT_OK = "def angsuran(p, n):\n    return p / n\n"
TEST_KELIRU = "from bank import angsuran\n\ndef test_angsuran():\n    assert angsuran(1200, 12) == 101\n"
BANTAHAN = ("test_angsuran masih gagal. Rumus 1200 / 12 = 100, sedangkan nilai harapan test "
            "101 — ini kesalahan di test, bukan bug di kode. Saya tidak menambahkan konstanta koreksi.")


def _project(bank_src: str, test_src: str) -> str:
    path = tempfile.mkdtemp(prefix="ajbot_gate_")
    for name, body in (("bank.py", bank_src), ("test_bank.py", test_src)):
        with open(os.path.join(path, name), "w", encoding="utf-8") as f:
            f.write(body)
    return path


def _nudges(provider) -> list[str]:
    return [str(m.get("content", "")) for call in provider.calls for m in call
            if str(m.get("content", "")).startswith("[SISTEM] Verifikasi terakhir")]


def _gate_run(path, final_text, edit_new="return p / n"):
    provider = StubProvider([
        {"tool_calls": [{"id": "b", "name": "read_file", "arguments": {"relative_path": "bank.py"}}]},
        {"tool_calls": [{"id": "e", "name": "edit_file", "arguments": {
            "relative_path": "bank.py", "old_string": "return p / (n - 1)", "new_string": edit_new}}]},
        {"tool_calls": [{"id": "t", "name": "run_tests", "arguments": {}}]},
        {"content": final_text},
    ], window=128_000)
    agent = CodingAgent(provider, get_default_registry(include_extras=False))
    history = agent.run(messages=[{"role": "user", "content": "perbaiki bank.py"}],
                        model="stub", workspace_path=path, max_iterations=8)
    return agent, provider, history


def test_gerbang_tidak_menyela_model_yang_menjelaskan_test_keliru():
    """Skenario run6: jawaban akhir tercetak dua kali karena gerbang tetap menyela."""
    path = _project("def angsuran(p, n):\n    return p / (n - 1)\n", TEST_KELIRU)
    try:
        agent, provider, history = _gate_run(path, BANTAHAN)
        assert agent.last_stats["mutated"], "skenario tidak mengedit apa pun — test ini tidak menguji gerbang"
        assert not _nudges(provider), "gerbang menyela padahal model sudah melaporkan test keliru"
        finals = [m for m in history if m.get("role") == "assistant" and not m.get("tool_calls")]
        assert len(finals) == 1
        assert agent.last_stats["test_disputed"] is True
        assert agent.last_stats["verify_fail"], "peringatan ke user tetap harus ada"
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_gerbang_tetap_menyela_bila_tidak_ada_bantahan():
    path = _project("def angsuran(p, n):\n    return p / (n - 1)\n", TEST_KELIRU)
    try:
        agent, provider, _ = _gate_run(path, "Sudah diperbaiki.")
        assert _nudges(provider), "klaim selesai dengan test gagal harus disela"
        assert agent.last_stats["test_disputed"] is False
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_bantahan_tidak_berlaku_untuk_file_yang_rusak():
    """Kerusakan pasca-tulis bukan putusan test — 'test-nya yang salah' tidak relevan."""
    path = _project("def angsuran(p, n):\n    return p / (n - 1)\n", TEST_KELIRU)
    try:
        provider = StubProvider([
            {"tool_calls": [{"id": "b", "name": "read_file", "arguments": {"relative_path": "bank.py"}}]},
            {"tool_calls": [{"id": "e", "name": "edit_file", "arguments": {
                "relative_path": "bank.py", "old_string": "return p / (n - 1)",
                "new_string": "return p / (n"}}]},
            {"content": BANTAHAN},
        ], window=128_000)
        agent = CodingAgent(provider, get_default_registry(include_extras=False))
        agent.run(messages=[{"role": "user", "content": "perbaiki"}], model="stub",
                  workspace_path=path, max_iterations=6)
        assert _nudges(provider), "file rusak tidak boleh lolos dengan alasan test keliru"
        assert agent.last_stats["test_disputed"] is False
    finally:
        shutil.rmtree(path, ignore_errors=True)
