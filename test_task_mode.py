"""
Klasifikasi mode tugas (revisi #3 §2, xplan/revision-aj-bot-3-ketelitian-tradeoff.md).

Gerbang ketelitian berikutnya bergantung pada mode ini, jadi salah kelas = gerbang yang
salah pasang. Prinsip yang diuji: perilaku bug-fix lama tidak bergeser, analyze
dimenangkan atas generate (karena mode naik sendiri saat agent mengedit), dan mode
hanya pernah naik.
"""

import pytest

from core.agent import CodingAgent, classify_task, classify_text, escalate_mode
from test_agent_loop import StubProvider
from tools import get_default_registry


@pytest.mark.parametrize("text,mode", [
    # fix — termasuk semua kasus test_deteksi_permintaan_bugfix
    ("project ini ngebug", "fix"),
    ("tolong perbaiki error di login", "fix"),
    ("cargo test gagal terus", "fix"),
    ("benerin fungsi hitung_pajak dong", "fix"),
    ("sebutkan bug di modul ini lalu perbaiki", "fix"),
    ("fix the failing test in test_api.py", "fix"),
    # analyze
    ("sebutkan bug di file ini", "analyze"),
    ("kenapa error?", "analyze"),
    ("kenapa sync() lambat", "analyze"),
    ("jelasin alur login di auth.py", "analyze"),
    ("tolong dianalisa modul pembayaran", "analyze"),
    ("gimana cara kerja router ini", "analyze"),
    ("review perubahan di cli.py", "analyze"),
    ("explain how the cache works", "analyze"),
    ("bandingkan pendekatan A dan B", "analyze"),
    # refactor
    ("refactor modul ini supaya lebih modular", "refactor"),
    ("pisahkan class User ke file sendiri", "refactor"),
    ("tolong rapikan fungsi ini", "refactor"),
    ("percepat fungsi dedup ini", "refactor"),
    ("merefactor service layer", "refactor"),
    ("buat kode ini jadi lebih rapi, refactor saja", "refactor"),
    # generate
    ("buat aplikasi toko online", "generate"),
    ("buatkan fungsi parse_duration", "generate"),
    ("tambahkan cache Redis untuk fungsi ini", "generate"),
    ("tambahin endpoint /health", "generate"),
    ("implementasikan login dengan JWT", "generate"),
    ("add a CLI flag --verbose", "generate"),
    # chat
    ("halo", "chat"),
    ("terima kasih", "chat"),
    ("lanjutkan", "chat"),
])
def test_klasifikasi_mode(text, mode):
    assert classify_text(text) == mode


def test_is_bugfix_request_tetap_pembungkus_mode_fix():
    for text in ("project ini ngebug", "kenapa error?", "buat aplikasi toko online"):
        msgs = [{"role": "user", "content": text}]
        assert CodingAgent._is_bugfix_request(msgs) is (classify_task(msgs) == "fix")


def test_mode_memakai_pesan_user_terakhir_dan_konten_multimodal():
    msgs = [
        {"role": "user", "content": "perbaiki bug login"},
        {"role": "assistant", "content": "sudah"},
        {"role": "user", "content": [{"type": "text", "text": "jelaskan perubahannya"}]},
    ]
    assert classify_task(msgs) == "analyze"
    assert classify_task([]) == "chat"


@pytest.mark.parametrize("mode,text,expected", [
    ("analyze", "kenapa error di login?", "fix"),
    ("analyze", "jelaskan modul ini", "generate"),
    ("chat", "halo", "generate"),
    ("fix", "perbaiki", "fix"),
    ("generate", "buat fungsi", "generate"),
    ("refactor", "rapikan", "refactor"),
])
def test_eskalasi_hanya_naik(mode, text, expected):
    assert escalate_mode(mode, text) == expected


def test_run_melaporkan_mode_dan_eskalasi(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    script = [
        {"tool_calls": [
            {"id": "r1", "name": "read_file", "arguments": {"relative_path": "a.py"}},
            {"id": "e1", "name": "edit_file", "arguments": {
                "relative_path": "a.py", "old_string": "x = 1", "new_string": "x = 2"}}]},
        {"content": "Selesai mengubah x."},
    ]
    agent = CodingAgent(StubProvider(script), get_default_registry(include_extras=False))
    agent.run([{"role": "user", "content": "jelaskan isi a.py"}], "stub", str(tmp_path))
    assert agent.last_stats["task_mode_initial"] == "analyze"
    assert agent.last_stats["task_mode"] == "generate"
    # klasifikasi awal analyze → gerbang bug-fix tidak ikut menyala
    assert agent.last_stats["bugfix"] is False
