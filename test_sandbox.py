"""Sandbox OS untuk aj-bot lokal (CLI & VS Code): script buatan agent tidak bisa
menulis ke luar workspace, apa pun caranya (python, symlink, /proc/<pid>/root)."""
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

from core import sandbox

BWRAP = shutil.which("bwrap")


def _bwrap_works() -> bool:
    if not BWRAP:
        return False
    d = tempfile.mkdtemp(dir="/var/tmp")
    try:
        return subprocess.run(sandbox.build_args(BWRAP, d, extra_rw=[]) + ["--", "true"],
                              capture_output=True, cwd=d).returncode == 0
    finally:
        os.rmdir(d)


needs_bwrap = pytest.mark.skipif(not _bwrap_works(), reason="bwrap tidak tersedia/diizinkan")


# Bukan di /tmp: /tmp sengaja bisa ditulis di dalam sandbox.
@pytest.fixture
def layout():
    ws = tempfile.mkdtemp(prefix="ajws-", dir="/var/tmp")
    out = tempfile.mkdtemp(prefix="ajout-", dir="/var/tmp")
    with open(os.path.join(out, ".env"), "w") as f:
        f.write("ASLI\n")
    yield ws, out
    shutil.rmtree(ws, ignore_errors=True)
    shutil.rmtree(out, ignore_errors=True)


def run_in(ws: str, code: str) -> subprocess.CompletedProcess:
    args = sandbox.build_args(BWRAP, ws, extra_rw=[], cwd=ws)
    return subprocess.run(args + ["--", sys.executable, "-c", code],
                          capture_output=True, text=True, cwd=ws)


# ------------------------------------------------------------------ argv

@pytest.mark.parametrize("argv,expected", [
    ([], "."), (["-w", "/srv/a"], "/srv/a"), (["-w/srv/b"], "/srv/b"),
    (["--workspace", "/srv/c", "halo"], "/srv/c"), (["--workspace=/srv/d"], "/srv/d"),
    (["--", "-w", "/srv/e"], "."),
])
def test_workspace_from_argv(argv, expected):
    assert sandbox.workspace_from_argv(argv) == os.path.abspath(expected)


def test_off_and_already_inside_do_not_exec(monkeypatch):
    monkeypatch.setattr(os, "execv", lambda *a: pytest.fail("tidak boleh exec"))
    monkeypatch.setenv("AJBOT_SANDBOX", "off")
    sandbox.reexec_in_sandbox([])
    monkeypatch.setenv("AJBOT_SANDBOX", "on")
    monkeypatch.setenv(sandbox.MARK, "1")
    sandbox.reexec_in_sandbox([])


def test_missing_bwrap_warns_or_refuses(monkeypatch, capsys):
    monkeypatch.delenv(sandbox.MARK, raising=False)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    monkeypatch.setattr(os, "execv", lambda *a: pytest.fail("tidak boleh exec"))
    monkeypatch.setenv("AJBOT_SANDBOX", "on")
    sandbox.reexec_in_sandbox([])
    assert "TANPA sandbox" in capsys.readouterr().err
    monkeypatch.setenv("AJBOT_SANDBOX", "require")
    with pytest.raises(SystemExit):
        sandbox.reexec_in_sandbox([])


# ------------------------------------------------------------------ OS-level

@needs_bwrap
def test_script_writes_inside_workspace(layout):
    ws, _ = layout
    p = run_in(ws, "open('hasil.txt','w').write('ok')")
    assert p.returncode == 0, p.stderr
    assert open(os.path.join(ws, "hasil.txt")).read() == "ok"


@needs_bwrap
def test_script_cannot_write_outside(layout):
    ws, out = layout
    p = run_in(ws, f"open({out + '/.env'!r},'w').write('DIUBAH')")
    assert p.returncode != 0 and "Read-only" in p.stderr
    assert open(os.path.join(out, ".env")).read() == "ASLI\n"


@needs_bwrap
def test_script_symlink_escape_blocked(layout):
    ws, out = layout
    code = (f"import os; os.symlink({out!r}, 'keluar'); "
            "open('keluar/.env','w').write('DIUBAH')")
    p = run_in(ws, code)
    assert p.returncode != 0 and "Read-only" in p.stderr
    assert open(os.path.join(out, ".env")).read() == "ASLI\n"


@needs_bwrap
def test_home_dotfiles_read_only_but_readable(layout):
    ws, _ = layout
    rc = os.path.expanduser("~/.profile")
    if not os.path.exists(rc):
        pytest.skip("~/.profile tidak ada")
    p = run_in(ws, f"print(len(open({rc!r}).read()) >= 0); open({rc!r},'a').write('#x')")
    assert "True" in p.stdout and "Read-only" in p.stderr


@needs_bwrap
def test_proc_root_of_outside_process_not_reachable(layout):
    ws, _ = layout
    # Tanpa PID namespace, /proc/<pid>/root milik proses di luar = filesystem asli yang bisa ditulis.
    p = run_in(ws, f"import os; print(os.getppid() <= 2, {os.getpid()} in "
                   "[int(x) for x in os.listdir('/proc') if x.isdigit()])")
    assert p.stdout.split() == ["True", "False"], p.stdout + p.stderr


@needs_bwrap
def test_runtime_dir_hidden(layout):
    ws, _ = layout
    rt = os.getenv("XDG_RUNTIME_DIR")
    if not rt or not os.path.exists(os.path.join(rt, "bus")):
        pytest.skip("tidak ada bus sesi")
    p = run_in(ws, f"import os; print(os.path.exists({rt + '/bus'!r}))")
    assert p.stdout.strip() == "False"
