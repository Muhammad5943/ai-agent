"""
Tulisan lewat symlink / hard link tidak boleh mendarat di luar workspace.

Celah yang ditutup (8 Nov 2026): pemeriksaan path hanya membaca TEKS path, sehingga
`ln -s ~/.hermes x` lalu write_file('x/.env') — atau `echo > x/.env` — lolos sebagai
"di dalam proyek" padahal menulis ke ~/.hermes/.env. Membaca lewat symlink tetap boleh.
"""

import os

import pytest

from core.shell_policy import classify_shell
from tools.file_tools import resolve_path, resolve_write_path


@pytest.fixture
def layout(tmp_path):
    ws = tmp_path / "proyek"
    outside = tmp_path / "rahasia"
    ws.mkdir()
    outside.mkdir()
    (outside / ".env").write_text("TOKEN=x\n")
    (ws / "src").mkdir()
    (ws / "src" / "app.py").write_text("print(1)\n")
    os.symlink(outside, ws / "keluar")                       # symlink ke luar
    os.symlink(ws / "src", ws / "alias_src")                  # symlink di dalam
    return ws, outside


# ------------------------------------------------------------------ tool file

def test_write_through_symlink_to_outside_is_refused(layout):
    ws, _ = layout
    with pytest.raises(ValueError, match="symlink"):
        resolve_write_path(str(ws), "keluar/.env")
    with pytest.raises(ValueError, match="symlink"):
        resolve_write_path(str(ws), "keluar/baru.txt")        # file baru pun tidak


def test_read_through_symlink_still_allowed(layout):
    ws, outside = layout
    assert resolve_path(str(ws), "keluar/.env") == str(ws / "keluar" / ".env")


def test_symlink_inside_workspace_is_fine(layout):
    ws, _ = layout
    assert resolve_write_path(str(ws), "alias_src/app.py") == str(ws / "alias_src" / "app.py")
    assert resolve_write_path(str(ws), "src/baru.py") == str(ws / "src" / "baru.py")


def test_hard_link_is_refused(layout):
    ws, outside = layout
    os.link(outside / ".env", ws / "hard.env")
    with pytest.raises(ValueError, match="hard link"):
        resolve_write_path(str(ws), "hard.env")


def test_write_file_tool_reports_error(layout):
    from tools.file_tools import WriteFileTool
    ws, outside = layout
    out = WriteFileTool().execute(str(ws), relative_path="keluar/pwn.txt", content="x")
    assert "symlink" in out
    assert not (outside / "pwn.txt").exists()


# ------------------------------------------------------------------ shell

@pytest.mark.parametrize("command", [
    "ln -s ~/.hermes x",
    "ln -sf /etc/passwd x",
    "ln -s ../rahasia link",
    "ln ~/.bashrc x",                         # hard link
    "cp -s ~/.ssh/id_rsa .",
    "cp -l ~/.bashrc .",
    "cp -t ~/luar src/app.py",                # tujuan lewat -t, bukan argumen terakhir
    "ln -s -t . ~/.zshrc",
])
def test_links_to_outside_refused(layout, command):
    ws, _ = layout
    assert classify_shell(command, str(ws)) is not None, command


@pytest.mark.parametrize("command", [
    "echo x > keluar/.env",
    "cp src/app.py keluar/",
    "touch keluar/a",
    "mv src/app.py keluar/app.py",
])
def test_writes_through_existing_symlink_refused(layout, command):
    ws, _ = layout
    assert classify_shell(command, str(ws)) is not None, command


@pytest.mark.parametrize("command", [
    "ln -s src/app.py main.py",
    "ln -s ../src/app.py src/x.py",
    "ln -sf app.py src/link.py",
    "cp ~/.bashrc ./contoh-bashrc",           # salinan biasa dari luar: boleh
    "cat keluar/.env",                        # membaca lewat symlink: boleh
    "cp -r src backup",
    "echo x > src/out.txt",
])
def test_allowed_commands(layout, command):
    ws, _ = layout
    assert classify_shell(command, str(ws)) is None, command
