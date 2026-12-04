"""Uji pemilihan skill: skill yang relevan tidak boleh kalah dari skill `always`."""

from core.skills import Skill, select_skills


def _skill(name: str, size: int, triggers: str = "", always: bool = False) -> Skill:
    return Skill(name, "", [t for t in triggers.split(",") if t], always, "x" * size, "")


def test_skill_ber_trigger_didahulukan_dari_always():
    skills = [_skill("umum-a", 600, always=True), _skill("umum-b", 600, always=True),
              _skill("khusus", 500, "database")]
    dropped: list[Skill] = []
    chosen = select_skills(skills, "cek database", budget=1200, dropped=dropped)
    assert [s.name for s in chosen] == ["khusus", "umum-a"]
    assert [s.name for s in dropped] == ["umum-b"]


def test_skill_terkirim_tidak_memakan_anggaran():
    skills = [_skill("umum-a", 600, always=True), _skill("umum-b", 600, always=True),
              _skill("khusus", 500, "database")]
    dropped: list[Skill] = []
    chosen = select_skills(skills, "cek database", budget=1200,
                           already_sent={"khusus", "umum-a"}, dropped=dropped)
    assert {s.name for s in chosen} == {"khusus", "umum-a", "umum-b"}
    assert dropped == []


def test_skill_pertama_tetap_masuk_meski_melebihi_anggaran():
    chosen = select_skills([_skill("besar", 5000, "bug")], "ada bug", budget=1000)
    assert [s.name for s in chosen] == ["besar"]


def test_skill_paksa_paling_depan():
    skills = [_skill("khusus", 500, "database"), _skill("paksa", 900)]
    chosen = select_skills(skills, "cek database", forced={"paksa"}, budget=1000)
    assert [s.name for s in chosen] == ["paksa"]


def test_min_hits_menahan_skill_bertrigger_umum(tmp_path):
    from core.skills import _load_dir, select_skills
    (tmp_path / "be.md").write_text(
        "---\nname: be\ntriggers: api, checkout, kuota\nmin_hits: 2\n---\nisi\n", encoding="utf-8")
    sk = list(_load_dir(str(tmp_path)).values())
    assert not select_skills(sk, "data dari API baru formatnya beda")
    assert [s.name for s in select_skills(sk, "kupon di checkout dengan kuota")] == ["be"]


def test_backend_architecture_hanya_untuk_skenario_backend():
    import os
    from core.skills import load_skills, select_skills
    sk = load_skills()
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evals", "scenarios")
    kena = {n for n in os.listdir(root)
            if os.path.isfile(os.path.join(root, n, "prompt.txt"))
            and "backend-architecture" in [s.name for s in select_skills(
                sk, open(os.path.join(root, n, "prompt.txt"), encoding="utf-8").read())]}
    assert {"s17_express_idempotency", "s20_laravel_coupon_plan"} <= kena
    # s03 ("Data dari API"), s11 ("transaksi"), s14 ("checkout terpotong" di UI), s05 (Redis)
    assert not kena & {"s03_contract_callers", "s11_legacy_bugfix", "s14_ui_layout_bug",
                       "s05_overengineering", "s06_performance"}


def test_code_review_hanya_untuk_review_dan_cari_bug():
    import os
    from core.skills import load_skills, select_skills
    sk = load_skills()
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evals", "scenarios")
    kena = {n for n in os.listdir(root)
            if os.path.isfile(os.path.join(root, n, "prompt.txt"))
            and "code-review" in [s.name for s in select_skills(
                sk, open(os.path.join(root, n, "prompt.txt"), encoding="utf-8").read())]}
    # s31 (review RAB): prinsip nol-tuduhan-palsu skill ini berlaku juga untuk review RAB.
    assert kena == {"s08_find_bugs_decoy", "s19_express_review", "s31_rab_review"}


def test_rab_hanya_untuk_permintaan_rab():
    """Revisi #10 F2: skill RAB tidak boleh ikut di permintaan koding (termasuk POS yang
    punya 'harga satuan produk'), dan tidak satu pun skenario eval koding memicunya."""
    import os
    from core.skills import load_skills, select_skills
    sk = load_skills()

    def kena(text):
        return "rab" in [s.name for s in select_skills(sk, text)]

    assert kena("buatkan RAB rumah tipe 36 dalam excel")
    assert kena("hitung analisa harga satuan pekerjaan plesteran 1:4")
    assert kena("tolong cek volume beton sloof dan ring balok")
    assert kena("review AHSP ini, koefisiennya benar?")
    assert not kena("tambahkan kolom harga satuan di tabel produk laravel")
    assert not kena("rekap absen karyawan per bulan ke excel")
    assert not kena("fix bug pondasi arsitektur service layer")
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evals", "scenarios")
    for n in os.listdir(root):
        p = os.path.join(root, n, "prompt.txt")
        if os.path.isfile(p) and not n.startswith(("s30", "s31")):
            assert not kena(open(p, encoding="utf-8").read()), n


def _skill_per_skenario(nama_skill: str) -> set[str]:
    import os
    from core.skills import load_skills, select_skills
    sk = load_skills()
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evals", "scenarios")
    return {n for n in os.listdir(root)
            if os.path.isfile(os.path.join(root, n, "prompt.txt"))
            and nama_skill in [s.name for s in select_skills(
                sk, open(os.path.join(root, n, "prompt.txt"), encoding="utf-8").read())]}


def test_code_generation_untuk_permintaan_membuat_kode():
    """Maintenance 2026-12-04: complex-code-generation + modular-code digabung. Skill lama
    hanya aktif di 2 skenario generate; yang baru wajib menjangkau generate lintas bahasa
    dan tidak ikut di bug-fix murni, review, atau permintaan non-koding."""
    from core.skills import load_skills, select_skills
    kena = _skill_per_skenario("code-generation")
    assert {"s04_generate_edge_cases", "s13_ui_generate_form", "s15_figma_react_tailwind",
            "s16_figma_vue_bootstrap", "s27_dioxus_generate", "s29_rust_cli_generate"} <= kena
    assert not kena & {"s01_symptom_patch", "s08_find_bugs_decoy", "s09_trivial_typo",
                       "s19_express_review", "s30_rab_generate", "s31_rab_review"}
    sk = load_skills()
    for teks in ("buatkan RAB rumah tipe 36", "buat logo kafe", "potong video ini 10 detik"):
        assert "code-generation" not in [s.name for s in select_skills(sk, teks)], teks


def test_skill_koding_tidak_saling_bertentangan():
    """Skill lama memberi batas berbeda-beda (nesting 2 vs 3, fungsi 30 vs 60 baris).
    Satu sumber angka saja, dan skill yang sudah digabung tidak boleh muncul lagi."""
    from core.skills import load_skills
    sk = {s.name: s for s in load_skills()}
    assert "complex-code-generation" not in sk and "modular-code" not in sk
    for nama in ("code-generation", "optimal-code", "solid-design"):
        body = sk[nama].body
        assert "Maksimal 2 tingkat" not in body and "30-40 baris" not in body, nama
    # skill always tetap muat bersama debugging (≈10k) di anggaran default
    always = sum(len(s.body) for s in sk.values() if s.always)
    assert always <= 10_000
