"""
Regression test untuk manajemen context agent.

Test paling penting di berkas ini adalah `test_compact_preserves_tool_pairing`: bug yang
ia jaga (pemangkasan memutus pasangan assistant.tool_calls ↔ tool) tidak memunculkan
error di sisi kita sama sekali — yang terjadi adalah provider membalas HTTP 400, router
menghitungnya sebagai kegagalan kandidat, dan seluruh rantai habis. Dari sisi user itu
terlihat seperti "agent tiba-tiba berhenti menjawab", bukan seperti bug pemangkasan.

Dijalankan tanpa jaringan sama sekali.
"""

import sys

from core.context import (
    ContextManager, build_units, count_tokens, is_real_user_message,
    summarize_tool_result, validate_pairing,
)


def _tool_turn(index: int, size: int = 4000, tool: str = "read_file"):
    """Satu unit percakapan: assistant memanggil tool, lalu hasilnya."""
    call_id = f"call_{index}"
    return [
        {"role": "assistant", "content": "",
         "tool_calls": [{"id": call_id, "name": tool, "arguments": {"relative_path": f"f{index}.py"}}]},
        {"role": "tool", "tool_call_id": call_id, "name": tool,
         "content": f"     1→def f{index}():\n" + ("x" * size)},
    ]


def _build_history(turns: int) -> list[dict]:
    messages = [{"role": "system", "content": "instruksi sistem"},
                {"role": "user", "content": "perbaiki bug di modul pembayaran"}]
    for i in range(turns):
        messages.extend(_tool_turn(i))
    messages.append({"role": "assistant", "content": "selesai"})
    return messages


def test_compact_preserves_tool_pairing():
    """Setiap pesan 'tool' wajib tetap didahului assistant yang memanggilnya."""
    messages = _build_history(40)
    assert validate_pairing(messages) == [], "riwayat uji sendiri sudah rusak"

    manager = ContextManager(budget_tokens=3000)
    fitted, evicted = manager.fit(messages)

    problems = validate_pairing(fitted)
    assert problems == [], f"pemangkasan memutus pasangan tool call: {problems}"
    assert len(fitted) < len(messages), "tidak ada yang dipangkas padahal jauh di atas anggaran"
    assert evicted, "hasil tool dibuang tanpa dilaporkan ke pemanggil"
    print(f"  ✓ pairing utuh setelah {len(messages)} → {len(fitted)} pesan")


def test_compact_respects_budget():
    """Hasil pemangkasan harus benar-benar muat di anggaran."""
    messages = _build_history(60)
    budget = 4000
    fitted, _ = ContextManager(budget_tokens=budget).fit(messages)
    total = sum(count_tokens(str(m.get("content", ""))) for m in fitted)
    assert total <= budget * 1.15, f"masih {total} token, anggaran {budget}"
    print(f"  ✓ {total} token ≤ anggaran {budget}")


def test_system_and_user_never_dropped():
    """System prompt dan permintaan asli user adalah jangkar tugas — tidak boleh hilang."""
    messages = _build_history(50)
    fitted, _ = ContextManager(budget_tokens=2500).fit(messages)

    assert fitted[0]["role"] == "system", "system prompt hilang dari hasil pemangkasan"
    kept_user = [m for m in fitted if is_real_user_message(m)]
    assert kept_user, "permintaan asli user hilang — inilah bentuk 'agent lupa tugasnya'"
    assert "pembayaran" in str(kept_user[0]["content"])
    print("  ✓ system prompt & permintaan user bertahan")


def test_orphan_tool_message_removed():
    """Riwayat yang sudah rusak dari sesi lama harus dibersihkan, bukan diteruskan."""
    messages = [
        {"role": "system", "content": "sistem"},
        {"role": "tool", "tool_call_id": "yatim", "name": "grep", "content": "hasil"},
        {"role": "user", "content": "halo"},
    ]
    fitted, evicted = ContextManager(budget_tokens=100_000).fit(messages)
    assert all(m.get("role") != "tool" for m in fitted), "pesan tool yatim diteruskan ke provider"
    assert "yatim" in evicted
    print("  ✓ pesan tool yatim dibuang")


def test_pseudo_user_messages_not_pinned():
    """Blok skill & dorongan sistem berperan 'user' tetapi bukan permintaan asli."""
    assert is_real_user_message({"role": "user", "content": "tolong perbaiki ini"})
    assert not is_real_user_message({"role": "user", "content": "## Skill aktif\n..."})
    assert not is_real_user_message({"role": "user", "content": "[SISTEM] lanjutkan"})
    assert not is_real_user_message({"role": "user", "content": "[HASIL TOOL 'grep']:\n..."})
    print("  ✓ pesan pseudo-user dikenali")


def test_summarizer_keeps_locations():
    """Ringkasan grep harus mempertahankan file:baris — itu isinya yang berguna."""
    raw = "\n".join(f"src/mod{i}.py:{i * 3}: def handler():" for i in range(60))
    short = summarize_tool_result("grep", raw)
    assert len(short) < len(raw)
    assert "src/mod0.py:0" in short
    assert "60 kecocokan" in short

    source = "\n".join([f"     {i}→def fungsi_{i}():" for i in range(1, 80)])
    short_read = summarize_tool_result("read_file", source)
    assert "fungsi_1" in short_read and len(short_read) < len(source)
    print("  ✓ ringkasan mempertahankan lokasi & nama simbol")


def test_units_group_multi_tool_calls():
    """Satu assistant dengan beberapa tool call membentuk SATU unit yang tidak terpisah."""
    messages = [
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "a", "name": "grep", "arguments": {}},
            {"id": "b", "name": "glob", "arguments": {}},
        ]},
        {"role": "tool", "tool_call_id": "a", "name": "grep", "content": "x"},
        {"role": "tool", "tool_call_id": "b", "name": "glob", "content": "y"},
    ]
    units = build_units(messages)
    assert len(units) == 1 and len(units[0].messages) == 3
    print("  ✓ unit tool call jamak tidak terpecah")


def test_history_budget_below_window():
    """Anggaran riwayat harus selalu lebih kecil dari window model."""
    from core.agent import CodingAgent
    from tools import get_default_registry

    class TinyProvider:
        context_window = 8192

        def list_models(self):
            return []

        def chat(self, *a, **k):
            return "", []

        def chat_stream(self, *a, **k):
            yield {"type": "content", "delta": ""}

    agent = CodingAgent.__new__(CodingAgent)
    agent.provider = TinyProvider()
    budget = agent.history_budget(max_tokens=2048, tools_payload=None)
    assert budget < 8192, f"anggaran {budget} melebihi window 8192 — inilah bug aslinya"
    assert budget + 2048 <= 8192, "anggaran + output masih melebihi window"
    print(f"  ✓ anggaran {budget} token aman di window 8192")


def test_sql_classification():
    """Query tulis harus terdeteksi sebelum dijalankan."""
    from tools.database_tools import classify_sql, is_destructive_sql

    assert classify_sql("SELECT * FROM users") is None
    assert classify_sql("  -- komentar\n select 1") is None
    assert classify_sql("WITH x AS (SELECT 1) SELECT * FROM x") is None
    assert classify_sql("DROP TABLE users") is not None
    assert classify_sql("delete from users") is not None
    assert is_destructive_sql("DELETE FROM users"), "DELETE tanpa WHERE harus dianggap merusak"
    assert not is_destructive_sql("DELETE FROM users WHERE id = 1")
    assert is_destructive_sql("TRUNCATE TABLE orders")
    assert classify_sql("UPDATE users SET a=1 WHERE id=2") is not None
    print("  ✓ klasifikasi SQL benar")


def test_design_review_detects_violations():
    """design_review harus menemukan pelanggaran yang memang ada."""
    import os
    import tempfile
    from tools.design_review import DesignReviewTool

    code = (
        "class Campuran:\n"
        "    def __init__(self):\n"
        "        self.koneksi = 1\n"
        "        self.tampilan = 2\n"
        "    def simpan(self):\n"
        "        return self.koneksi\n"
        "    def muat(self):\n"
        "        return self.koneksi\n"
        "    def gambar(self):\n"
        "        return self.tampilan\n"
        "    def hapus_layar(self):\n"
        "        return self.tampilan\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "contoh.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write(code)
        out = DesignReviewTool().execute(tmp, relative_path="contoh.py")
    assert "SRP" in out, f"pelanggaran SRP yang jelas tidak terdeteksi:\n{out}"
    print("  ✓ design_review menemukan SRP yang dilanggar")


def test_repo_map_ranks_symbols():
    """repo_map harus menghasilkan peta berperingkat dari repo kecil."""
    import os
    import tempfile
    from tools.repo_map import RepoMapTool

    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "inti.py"), "w", encoding="utf-8") as f:
            f.write("class MesinInti:\n    def jalankan(self):\n        return 1\n")
        for i in range(3):
            with open(os.path.join(tmp, f"pemakai{i}.py"), "w", encoding="utf-8") as f:
                f.write("from inti import MesinInti\n\n"
                        f"def pakai{i}():\n    return MesinInti().jalankan()\n")
        out = RepoMapTool().execute(tmp)
    assert "MesinInti" in out, f"simbol inti tidak muncul di peta:\n{out}"
    assert "inti.py" in out
    print("  ✓ repo_map memetakan & memperingkat simbol")


def test_impact_analysis_finds_callers():
    import os
    import tempfile
    from tools.repo_map import ImpactAnalysisTool

    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "inti.py"), "w", encoding="utf-8") as f:
            f.write("def hitung_total(a, b):\n    return a + b\n")
        with open(os.path.join(tmp, "pemakai.py"), "w", encoding="utf-8") as f:
            f.write("from inti import hitung_total\n\ndef laporan():\n    return hitung_total(1, 2)\n")
        out = ImpactAnalysisTool().execute(tmp, target="hitung_total")
    assert "pemakai.py" in out, f"pemanggil tidak ditemukan:\n{out}"
    assert "Risiko" in out
    print("  ✓ impact_analysis menemukan pemanggil & menilai risiko")


def test_repo_map_scan_is_bounded():
    """
    Pemindaian harus berhenti pada batas file DAN batas waktu, lalu MENGATAKANNYA.

    Regresi nyata: `aj-bot` dijalankan dari $HOME memetakan seluruh isi rumah user dan
    sesi tidak pernah sampai ke prompt. Batas yang diam saja sama buruknya — peta yang
    tidak lengkap terbaca seperti peta lengkap.
    """
    import os
    import tempfile
    from tools.repo_map import RepoIndex

    with tempfile.TemporaryDirectory() as tmp:
        for i in range(30):
            sub = os.path.join(tmp, f"paket{i % 5}")
            os.makedirs(sub, exist_ok=True)
            with open(os.path.join(sub, f"m{i}.py"), "w", encoding="utf-8") as f:
                f.write(f"def fungsi_{i}():\n    return {i}\n")

        index = RepoIndex(tmp)
        index.refresh(max_files=7)
        assert len(index.files) == 7, f"batas file tidak dihormati: {len(index.files)}"
        assert index.truncated, "pemindaian dipotong tanpa memberi tahu siapa pun"

        # Batas waktu nol: harus berhenti langsung, bukan memindai semuanya.
        fresh = RepoIndex(tmp)
        fresh.refresh(max_files=10_000, deadline_s=0.0)
        assert fresh.truncated, "batas waktu tidak berpengaruh"
        assert len(fresh.files) < 30
    print("  ✓ pemindaian dibatasi file & waktu, dan pemotongannya dilaporkan")


def test_pagerank_handles_dangling_nodes():
    """
    Simpul tanpa keluaran tidak boleh disebar lewat loop per-simpul (O(n²)).

    Itu penyebab pemetaan $HOME tidak pernah selesai — traceback menunjuk persis ke
    baris penyebarannya. Hasil numeriknya harus tetap sama: bobot tersebar merata.
    """
    import os
    import tempfile
    from tools.repo_map import RepoIndex

    with tempfile.TemporaryDirectory() as tmp:
        # Semua file berdiri sendiri: tidak ada yang menyebut simbol file lain.
        for i in range(25):
            with open(os.path.join(tmp, f"sendiri{i}.py"), "w", encoding="utf-8") as f:
                f.write(f"def unik_{i}():\n    return {i}\n")
        index = RepoIndex(tmp)
        index.refresh()
        ranks = index.rank_files()

    assert len(ranks) == 25
    total = sum(ranks.values())
    assert abs(total - 1.0) < 0.01, f"bobot PageRank bocor: total {total}"
    spread = max(ranks.values()) - min(ranks.values())
    assert spread < 1e-6, f"tanpa sisi apa pun, semua file harus setara (selisih {spread})"
    print("  ✓ simpul menganggur ditangani sebagai skalar, bobot tetap utuh")


def test_project_root_detection():
    """Direktori yang bukan akar proyek tidak boleh dipetakan otomatis."""
    import os
    import tempfile
    from tools.repo_map import looks_like_project

    assert not looks_like_project(os.path.expanduser("~")), \
        "$HOME dianggap proyek — inilah yang membuat sesi menggantung"
    assert not looks_like_project("/")

    with tempfile.TemporaryDirectory() as tmp:
        assert not looks_like_project(tmp), "direktori kosong seharusnya bukan proyek"
        os.makedirs(os.path.join(tmp, ".git"))
        assert looks_like_project(tmp), "direktori dengan .git seharusnya dikenali"
    assert looks_like_project(os.path.dirname(os.path.abspath(__file__)))
    print("  ✓ akar proyek dikenali, $HOME ditolak")


def test_pytest_output_parsing():
    """Keluaran pytest harus diringkas jadi kegagalan yang bisa ditindaklanjuti."""
    from tools.test_runner import PytestParser

    output = (
        "____________________ test_hitung ____________________\n"
        "\n"
        "    def test_hitung():\n"
        ">       assert hitung(2) == 5\n"
        "E       assert 4 == 5\n"
        "\n"
        "test_math.py:12: AssertionError\n"
        "=========== 1 failed, 3 passed in 0.42s ===========\n"
    )
    parser = PytestParser(output, "/tmp")
    failures = parser.failures()
    assert len(failures) == 1
    assert failures[0].name == "test_hitung"
    assert "assert 4 == 5" in failures[0].assertion
    assert failures[0].location == "test_math.py:12"
    assert "1 failed" in parser.summary()
    print("  ✓ keluaran pytest terurai jadi laporan terstruktur")


TESTS = [
    test_compact_preserves_tool_pairing,
    test_compact_respects_budget,
    test_system_and_user_never_dropped,
    test_orphan_tool_message_removed,
    test_pseudo_user_messages_not_pinned,
    test_summarizer_keeps_locations,
    test_units_group_multi_tool_calls,
    test_history_budget_below_window,
    test_sql_classification,
    test_design_review_detects_violations,
    test_repo_map_ranks_symbols,
    test_impact_analysis_finds_callers,
    test_repo_map_scan_is_bounded,
    test_pagerank_handles_dangling_nodes,
    test_project_root_detection,
    test_pytest_output_parsing,
]


def main() -> int:
    print("=== Pengujian manajemen context & tool baru AJ-Bot ===")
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
            print(f"  ✗ ERROR: {type(e).__name__}: {e}")
    print(f"\n=== {len(TESTS) - gagal}/{len(TESTS)} lulus ===")
    return 1 if gagal else 0


if __name__ == "__main__":
    sys.exit(main())
