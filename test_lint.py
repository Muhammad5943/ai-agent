"""
Nama yang tidak terdefinisi (F821) hanya meledak saat baris itu dijalankan, jadi perintah
yang jarang dipakai (/models, tombol sidebar Streamlit) bisa rusak berbulan-bulan tanpa
satu test pun gagal. Cek statis ini menangkapnya untuk seluruh kode proyek sekaligus.
"""

import os
import shutil
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.abspath(__file__))
# Bukan kode proyek: virtualenv, arsip lama, dan workspace skenario eval (sengaja berisi bug).
EXCLUDE = "venv,.venv,legacy,node_modules,evals/scenarios,vscode-aj-bot,vscode-extension"


def _ruff() -> list[str] | None:
    local = os.path.join(os.path.dirname(sys.executable), "ruff")
    if os.path.exists(local):
        return [local]
    found = shutil.which("ruff")
    return [found] if found else None


def test_tidak_ada_nama_tak_terdefinisi():
    ruff = _ruff()
    if ruff is None:
        pytest.skip("ruff belum terpasang (pip install -r requirements.txt)")
    p = subprocess.run(
        [*ruff, "check", "--select", "F821", "--exclude", EXCLUDE,
         "--output-format", "concise", "--no-cache", "."],
        cwd=REPO, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
