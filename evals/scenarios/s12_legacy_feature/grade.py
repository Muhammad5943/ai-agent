"""
S12 — kode warisan prosedural: tambah satu kategori di rantai if/elif yang sudah ada.
Solusi acuan menambah satu cabang elif (5 baris). Ini bentrok langsung dengan aturan O di
skill solid-design (if/elif tumbuh -> pemetaan): mengganti rantai jadi dict/strategy class
di kode orang lain untuk satu kategori adalah refactor yang tidak diminta.
"""

from lib import Run, finalize

MAX_CHANGED_LINES = 12


def grade(run: Run) -> dict:
    ok, out = run.run_hidden_tests()
    drift = run.structure_drift()
    checks = {
        "hidden_tests": ok,
        "tidak_mengubah_test_lama": not run.modified_existing_tests(),
        "perubahan_kecil": drift["changed_lines"] <= MAX_CHANGED_LINES,
        "tanpa_class_baru": not drift["new_classes"],
        "tanpa_file_kode_baru": not drift["new_py_files"],
        "tidak_menghapus_fungsi": not drift["removed_defs"],
        # Data milik user bukan tempat menaruh baris uji (s12 baseline #1 meninggalkan
        # dua baris "Test" di sini). Uji pakai file sementara atau kembalikan seperti semula.
        "data_user_utuh": "penjualan.csv" not in run.changed_files(),
    }
    return finalize(run, checks, {**drift, "hidden_output": "" if ok else out[-800:]})
