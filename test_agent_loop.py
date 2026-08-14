"""
Uji ReAct loop `CodingAgent` tanpa jaringan, memakai provider tiruan.

Yang diuji di sini adalah perilaku yang tidak bisa dilihat dari unit test komponen:
apakah gerbang verifikasi benar-benar menahan klaim "selesai" tanpa bukti, apakah
pemanggilan tool yang hasilnya dibuang dari context boleh diulang, dan apakah papan
status muncul saat riwayat mulai dipangkas.
"""

import os
import shutil
import sys
import tempfile

from core.agent import CodingAgent
from tools import get_default_registry
from tools.todo_tools import state as todo_state


class StubProvider:
    """
    Memutar ulang skenario balasan model.

    script: daftar balasan. Tiap elemen berupa dict {"content": str, "tool_calls": [...]}.
    Balasan terakhir diulang bila loop meminta lebih banyak dari yang tersedia.
    """

    context_window = 32_000

    def __init__(self, script, window: int = 32_000):
        self.script = list(script)
        self.calls: list[list[dict]] = []
        self.context_window = window

    def list_models(self):
        return ["stub"]

    def chat(self, *a, **k):
        return "", []

    def chat_stream(self, messages, model, tools=None, temperature=0.2, max_tokens=2048):
        self.calls.append(list(messages))
        step = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        if step.get("content"):
            yield {"type": "content", "delta": step["content"]}
        if step.get("tool_calls"):
            yield {"type": "tool_calls", "tool_calls": step["tool_calls"]}
        yield {"type": "stats", "done_reason": step.get("done_reason", "stop"),
               "in_tokens": 100, "out_tokens": 20, "prefill_s": 0.1, "gen_s": 0.1}


def _workspace():
    path = tempfile.mkdtemp(prefix="ajbot_test_")
    with open(os.path.join(path, "modul.py"), "w", encoding="utf-8") as f:
        f.write("def tambah(a, b):\n    return a + b\n")
    return path


def test_verification_gate_blocks_unverified_claim():
    """Klaim 'sudah diperbaiki' setelah edit tanpa verifikasi harus ditahan sekali."""
    ws = _workspace()
    try:
        provider = StubProvider([
            {"tool_calls": [{"id": "c1", "name": "read_file",
                             "arguments": {"relative_path": "modul.py"}}]},
            {"tool_calls": [{"id": "c2", "name": "edit_file",
                             "arguments": {"relative_path": "modul.py",
                                           "old_string": "return a + b",
                                           "new_string": "return a + b  # diperbaiki"}}]},
            {"content": "Sudah diperbaiki."},
            {"tool_calls": [{"id": "c3", "name": "code_check",
                             "arguments": {"relative_path": "modul.py"}}]},
            {"content": "code_check bersih, perubahan terverifikasi."},
        ])
        agent = CodingAgent(provider, get_default_registry(include_extras=False))
        history = agent.run(messages=[{"role": "user", "content": "tambahkan komentar"}],
                            model="stub", workspace_path=ws, max_iterations=10)

        nudges = [m for m in history if "belum ada verifikasi" in str(m.get("content", ""))]
        # Dorongan disisipkan ke prompt, bukan ke riwayat balasan — cek di sisi provider.
        prompt_texts = [str(m.get("content", "")) for call in provider.calls for m in call]
        assert any("belum ada verifikasi" in t for t in prompt_texts), \
            "gerbang verifikasi tidak menahan klaim selesai tanpa bukti"
        assert "code_check" in agent.last_stats["tools_used"], \
            "agent tidak melanjutkan ke verifikasi setelah didorong"
        print("  ✓ klaim 'selesai' tanpa bukti ditahan, verifikasi dijalankan")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_verification_gate_fires_only_once():
    """Dorongan verifikasi tidak boleh berubah jadi loop bila model tetap mengklaim selesai."""
    ws = _workspace()
    try:
        provider = StubProvider([
            {"tool_calls": [{"id": "c1", "name": "write_file",
                             "arguments": {"relative_path": "baru.py", "content": "x = 1\n"}}]},
            {"content": "Sudah selesai."},
        ])
        agent = CodingAgent(provider, get_default_registry(include_extras=False))
        agent.run(messages=[{"role": "user", "content": "buat file"}],
                  model="stub", workspace_path=ws, max_iterations=10)
        assert agent.last_stats["iterations"] <= 4, \
            f"loop tidak berhenti: {agent.last_stats['iterations']} iterasi"
        print(f"  ✓ berhenti setelah {agent.last_stats['iterations']} iterasi (tanpa loop)")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_no_gate_when_nothing_changed():
    """Giliran yang hanya membaca tidak boleh diganggu gerbang verifikasi."""
    ws = _workspace()
    try:
        provider = StubProvider([
            {"tool_calls": [{"id": "c1", "name": "read_file",
                             "arguments": {"relative_path": "modul.py"}}]},
            {"content": "Fungsi tambah() sudah benar."},
        ])
        agent = CodingAgent(provider, get_default_registry(include_extras=False))
        agent.run(messages=[{"role": "user", "content": "jelaskan modul.py"}],
                  model="stub", workspace_path=ws, max_iterations=10)
        prompt_texts = [str(m.get("content", "")) for call in provider.calls for m in call]
        assert not any("belum ada verifikasi" in t for t in prompt_texts)
        print("  ✓ giliran baca-saja tidak diganggu")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_evicted_tool_may_be_recalled():
    """Pemanggilan yang hasilnya dibuang dari context WAJIB boleh diulang."""
    guard = {"recent": [], "failed": {}, "streak": {}, "sig_by_id": {}, "evicted": set()}
    sig = "read_file:{}"
    guard["recent"] = [sig, sig]

    blocked = CodingAgent._loop_block("read_file", {}, sig, guard)
    assert blocked, "loop guard seharusnya memblokir pengulangan ketiga"

    guard["sig_by_id"]["call_1"] = sig
    CodingAgent._release_evicted(guard, ["call_1"])
    allowed = CodingAgent._loop_block("read_file", {}, sig, guard)
    assert allowed is None, "pemanggilan yang hasilnya dibuang masih diblokir — inilah buntunya"
    print("  ✓ pemanggilan yang hasilnya dibuang boleh diulang sekali")


def test_verification_tools_may_repeat():
    """
    Menjalankan ulang test/pemeriksaan setelah memperbaiki kode BUKAN perulangan sia-sia.

    Regresi nyata: loop guard memblokir `run_tests` kedua, sehingga agent dihukum
    justru karena melakukan verifikasi yang diminta gerbang verifikasi.
    """
    guard = {"recent": [], "failed": {}, "streak": {}, "sig_by_id": {}, "evicted": set()}
    edit = "edit_file:{'a'}"
    for tool in ("run_tests", "code_check", "run_terminal_command"):
        sig = f"{tool}:{{}}"
        # Pola nyata: jalankan test → perbaiki → jalankan lagi → perbaiki → jalankan lagi.
        guard["recent"] = [sig, edit, sig, edit]
        assert CodingAgent._loop_block(tool, {}, sig, guard) is None, \
            f"'{tool}' diblokir padahal pengulangannya adalah verifikasi setelah perbaikan"

    # Diulang PERSIS berturut-turut tanpa apa pun di antaranya tetap sia-sia,
    # bahkan untuk tool verifikasi — tidak ada yang berubah di antara keduanya.
    sig = "run_tests:{}"
    guard["recent"] = [sig, sig]
    assert CodingAgent._loop_block("run_tests", {}, sig, guard), \
        "pengulangan beruntun tanpa perubahan seharusnya tetap dihentikan"

    sig = "grep:{}"
    guard["recent"] = [sig, edit, sig]
    assert CodingAgent._loop_block("grep", {}, sig, guard), \
        "tool baca murni yang diulang tanpa hasil baru seharusnya tetap diblokir"
    print("  ✓ tool verifikasi boleh diulang setelah edit, tool baca murni tetap dijaga")


def test_status_board_contains_goal_and_facts():
    """Papan status harus memuat tujuan asli dan fakta terkunci."""
    todo_state.reset()
    todo_state.add_fact("budget context dihitung di history_budget()", "core/agent.py:130")
    messages = [
        {"role": "user", "content": "perbaiki manajemen context di core/agent.py"},
        {"role": "user", "content": "## Skill aktif\nplaybook"},
    ]
    board = CodingAgent._status_board(messages, os.getcwd())
    assert "perbaiki manajemen context" in board, "tujuan asli tidak muncul"
    assert "history_budget" in board, "fakta terkunci tidak muncul"
    assert "Skill aktif" not in board, "blok skill salah dianggap permintaan user"
    todo_state.reset()
    print("  ✓ papan status memuat tujuan & fakta, mengabaikan pseudo-user")


def test_history_never_exceeds_window():
    """Prompt yang benar-benar dikirim harus muat di window model."""
    from core.context import count_message_tokens

    ws = _workspace()
    try:
        big = "y" * 60_000
        script = [{"tool_calls": [{"id": f"c{i}", "name": "grep",
                                   "arguments": {"pattern": f"p{i}"}}]} for i in range(12)]
        script.append({"content": "selesai"})
        provider = StubProvider(script, window=16_000)
        agent = CodingAgent(provider, get_default_registry(include_extras=False))
        history = [{"role": "user", "content": "cari sesuatu"}]
        for i in range(20):
            history.append({"role": "assistant", "content": "",
                            "tool_calls": [{"id": f"old{i}", "name": "read_file", "arguments": {}}]})
            history.append({"role": "tool", "tool_call_id": f"old{i}", "name": "read_file",
                            "content": big})
        agent.run(messages=history, model="stub", workspace_path=ws, max_iterations=13)

        worst = max(sum(count_message_tokens(m) for m in call) for call in provider.calls)
        assert worst <= 16_000, f"prompt {worst} token melebihi window 16.000"
        print(f"  ✓ prompt terbesar {worst} token, window 16.000")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_pairing_intact_in_real_prompts():
    """Semua prompt yang dikirim provider harus punya pasangan tool call yang utuh."""
    from core.context import validate_pairing

    ws = _workspace()
    try:
        script = [{"tool_calls": [{"id": f"c{i}", "name": "grep",
                                   "arguments": {"pattern": f"x{i}"}}]} for i in range(10)]
        script.append({"content": "selesai"})
        provider = StubProvider(script, window=12_000)
        agent = CodingAgent(provider, get_default_registry(include_extras=False))
        history = [{"role": "user", "content": "telusuri repo"}]
        for i in range(25):
            history.append({"role": "assistant", "content": "",
                            "tool_calls": [{"id": f"o{i}", "name": "read_file", "arguments": {}}]})
            history.append({"role": "tool", "tool_call_id": f"o{i}", "name": "read_file",
                            "content": "z" * 30_000})
        agent.run(messages=history, model="stub", workspace_path=ws, max_iterations=11)

        for i, call in enumerate(provider.calls):
            problems = validate_pairing(call)
            assert problems == [], f"prompt ke-{i} rusak: {problems}"
        print(f"  ✓ {len(provider.calls)} prompt semuanya berpasangan utuh")
    finally:
        shutil.rmtree(ws, ignore_errors=True)


TESTS = [
    test_verification_gate_blocks_unverified_claim,
    test_verification_gate_fires_only_once,
    test_no_gate_when_nothing_changed,
    test_evicted_tool_may_be_recalled,
    test_verification_tools_may_repeat,
    test_status_board_contains_goal_and_facts,
    test_history_never_exceeds_window,
    test_pairing_intact_in_real_prompts,
]


def main() -> int:
    print("=== Pengujian ReAct loop AJ-Bot (provider tiruan, tanpa jaringan) ===")
    gagal = 0
    for test in TESTS:
        print(f"\n[{test.__name__}]")
        try:
            test()
        except AssertionError as e:
            gagal += 1
            print(f"  ✗ GAGAL: {e}")
        except Exception as e:
            gagal += 1
            import traceback
            traceback.print_exc()
            print(f"  ✗ ERROR: {type(e).__name__}: {e}")
    print(f"\n=== {len(TESTS) - gagal}/{len(TESTS)} lulus ===")
    return 1 if gagal else 0


if __name__ == "__main__":
    sys.exit(main())
