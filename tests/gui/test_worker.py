# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Worker: QProcess wrapper. Tiny fake child scripts stand in for the engine (no emulator)."""

import ctypes
import subprocess
import sys
import time

from bsg.gui.worker import Worker, build_command

WAIT_MS = 20000


def _alive(pid: int) -> bool:
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(handle)


def _taskkill(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10,
                   check=False)


def test_build_command_shape(tmp_path):
    program, args = build_command(tmp_path, ["--set", "x"])
    assert program == sys.executable
    assert args == ["-m", "bsg", "generate", str(tmp_path), "--json-progress", "--set", "x"]


def test_worker_streams_stdout_lines_and_stderr(qtbot, tmp_path, fake_command):
    w = Worker(command_factory=fake_command("""
import sys
print('one', flush=True)
print('two', flush=True)
print('oops', file=sys.stderr, flush=True)
sys.stdout.write('partial-no-newline')
"""))
    lines, logs = [], []
    w.line.connect(lines.append)
    w.log.connect(logs.append)
    with qtbot.waitSignal(w.finished, timeout=WAIT_MS) as sig:
        w.start(tmp_path, [])
    assert sig.args == [0, ""]
    assert lines == ["one", "two", "partial-no-newline"]  # trailing partial line is flushed
    assert logs == ["oops"]
    assert not w.is_running()


def test_worker_reports_nonzero_exit(qtbot, tmp_path, fake_command):
    w = Worker(command_factory=fake_command("import sys; print('x', flush=True); sys.exit(1)"))
    with qtbot.waitSignal(w.finished, timeout=WAIT_MS) as sig:
        w.start(tmp_path, [])
    assert sig.args[0] == 1


def test_worker_failed_to_start_emits_finished(qtbot, tmp_path):
    w = Worker(command_factory=lambda d, a: (str(tmp_path / "no-such-program.exe"), []))
    with qtbot.waitSignal(w.finished, timeout=WAIT_MS) as sig:
        w.start(tmp_path, [])
    assert sig.args[0] != 0 and sig.args[1]


def test_worker_closes_child_stdin_on_cancel(qtbot, tmp_path, fake_command):
    # The child ignores the word "cancel" and exits only at end-of-input, so a clean exit
    # inside the (long) grace period proves the worker closed stdin.
    w = Worker(grace_ms=60000, command_factory=fake_command("""
import sys
for line in sys.stdin:
    print('got ' + line.strip(), flush=True)
print('eof', flush=True)
"""))
    lines = []
    w.line.connect(lines.append)
    w.start(tmp_path, [])
    qtbot.waitUntil(w.is_running, timeout=WAIT_MS)
    with qtbot.waitSignal(w.finished, timeout=WAIT_MS) as sig:
        w.cancel()
    assert sig.args[0] == 0
    assert lines == ["got cancel", "eof"]


def test_cancel_writes_stdin_then_kills_after_grace(qtbot, tmp_path, fake_command):
    got = tmp_path / "got.txt"
    w = Worker(grace_ms=400, command_factory=fake_command(f"""
import sys, threading, time
def read():
    for line in sys.stdin:
        open({str(got)!r}, 'a').write(line)
threading.Thread(target=read, daemon=True).start()
time.sleep(60)  # ignores cancel
"""))
    w.start(tmp_path, [])
    qtbot.waitUntil(w.is_running, timeout=WAIT_MS)
    pid = w.pid()
    began = time.monotonic()
    try:
        with qtbot.waitSignal(w.finished, timeout=WAIT_MS):
            w.cancel()
        assert time.monotonic() - began >= 0.35  # waited out the grace period before killing
        assert got.read_text() == "cancel\n"
        assert not _alive(pid)
    finally:
        _taskkill(pid)


def test_hard_kill_kills_process_tree(qtbot, tmp_path, fake_command):
    pidfile = tmp_path / "grandchild.pid"
    w = Worker(command_factory=fake_command(f"""
import subprocess, sys, time
g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
open({str(pidfile)!r}, 'w').write(str(g.pid))
print('ready', flush=True)
time.sleep(60)
"""))
    ready = []
    w.line.connect(ready.append)
    w.start(tmp_path, [])
    qtbot.waitUntil(w.is_running, timeout=WAIT_MS)
    child = w.pid()
    grandchild = 0
    try:
        qtbot.waitUntil(lambda: bool(ready) and pidfile.exists() and pidfile.read_text() != "",
                        timeout=WAIT_MS)
        grandchild = int(pidfile.read_text())
        assert _alive(child) and _alive(grandchild)
        with qtbot.waitSignal(w.finished, timeout=WAIT_MS):
            w.kill_tree()
        qtbot.waitUntil(lambda: not _alive(grandchild), timeout=WAIT_MS)
        assert not _alive(child)
        assert not _alive(grandchild)
    finally:  # never leave a sleeper behind, even when an assertion above failed
        if grandchild:
            _taskkill(grandchild)
        if child:
            _taskkill(child)


def test_previous_process_object_is_deleted_on_restart(qtbot, tmp_path, fake_command):
    w = Worker(command_factory=fake_command("pass"))
    with qtbot.waitSignal(w.finished, timeout=WAIT_MS):
        w.start(tmp_path, [])
    first = w._process
    gone = []
    first.destroyed.connect(lambda *_: gone.append(1))
    with qtbot.waitSignal(w.finished, timeout=WAIT_MS):
        w.start(tmp_path, [])
    qtbot.waitUntil(lambda: bool(gone), timeout=WAIT_MS)
    assert w._process is not first


def test_kill_tree_taskkill_opens_no_console_window(qtbot, tmp_path, fake_command, monkeypatch):
    import bsg.gui.worker as worker_mod
    real_run = subprocess.run
    seen = []

    def run(args, **kw):
        seen.append((args[0], kw.get("creationflags", 0)))
        return real_run(args, **kw)

    monkeypatch.setattr(worker_mod.subprocess, "run", run)
    w = Worker(command_factory=fake_command("import time; time.sleep(60)"))
    w.start(tmp_path, [])
    qtbot.waitUntil(w.is_running, timeout=WAIT_MS)
    pid = w.pid()
    try:
        with qtbot.waitSignal(w.finished, timeout=WAIT_MS):
            w.kill_tree()
        assert seen and seen[0][0] == "taskkill"
        assert seen[0][1] & subprocess.CREATE_NO_WINDOW
    finally:
        _taskkill(pid)
