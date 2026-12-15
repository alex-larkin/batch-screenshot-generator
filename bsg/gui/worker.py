# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Runs `python -m bsg generate --json-progress` as a child process for the GUI.

stdout lines become the `line` signal (the engine's JSON events), stderr lines the `log`
signal. `cancel()` asks the engine to stop after its current job (`cancel` on its stdin), closes
its stdin, and hard-kills the whole process tree if it has not exited after the grace period.
`finished(exit_code, error)` is emitted exactly once per start; `error` is empty unless the
process could not be started.
"""

import logging
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from bsg import strings_t
from bsg.winwindow import NO_CONSOLE

_log = logging.getLogger(__name__)

DEFAULT_GRACE_MS = 15000
TASKKILL_TIMEOUT_S = 10
_REPO_ROOT = str(Path(__file__).resolve().parents[2])  # folder holding the bsg package

CommandFactory = Callable[[Path, list[str]], tuple[str, list[str]]]


def build_command(project_dir: Path, args: list[str]) -> tuple[str, list[str]]:
    return sys.executable, ["-m", "bsg", "generate", str(project_dir), "--json-progress", *args]


class Worker(QObject):
    line = Signal(str)  # one stdout line (an engine event)
    log = Signal(str)  # one stderr line
    finished = Signal(int, str)  # exit code, error text ("" unless it could not start)

    def __init__(self, grace_ms: int = DEFAULT_GRACE_MS,
                 command_factory: CommandFactory = build_command, parent=None):
        super().__init__(parent)
        self._grace_ms = grace_ms
        self._command_factory = command_factory
        self._process: QProcess | None = None
        self._buffers = {"out": b"", "err": b""}
        self._emitted = True  # no run in progress yet
        self._grace = QTimer(self)
        self._grace.setSingleShot(True)
        self._grace.timeout.connect(self._grace_expired)

    # ------------------------------------------------------------ control

    def start(self, project_dir: Path, args: list[str]) -> None:
        if self.is_running():
            raise RuntimeError("Worker is already running")
        program, arguments = self._command_factory(Path(project_dir), list(args))
        if self._process is not None:  # it finished earlier (not running, checked above): free it
            self._process.deleteLater()
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        env = QProcessEnvironment.systemEnvironment()
        existing = env.value("PYTHONPATH", "")
        env.insert("PYTHONPATH", _REPO_ROOT + (os.pathsep + existing if existing else ""))
        env.insert("PYTHONIOENCODING", "utf-8")
        process.setProcessEnvironment(env)
        process.readyReadStandardOutput.connect(lambda: self._read("out"))
        process.readyReadStandardError.connect(lambda: self._read("err"))
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        self._process = process
        self._buffers = {"out": b"", "err": b""}
        self._emitted = False
        _log.info("Starting worker: %s %s", program, arguments)
        process.start(program, arguments)

    def is_running(self) -> bool:
        return (self._process is not None
                and self._process.state() != QProcess.ProcessState.NotRunning)

    def pid(self) -> int:
        return int(self._process.processId()) if self._process is not None else 0

    def cancel(self) -> None:
        """Graceful cancel; hard kill if the process is still alive after the grace period."""
        process = self._process
        if not self.is_running() or process is None:
            return
        _log.info("Cancel requested; grace period %d ms", self._grace_ms)
        if process.state() == QProcess.ProcessState.Running:
            process.write(b"cancel\n")
        process.closeWriteChannel()  # EOF: the child's stdin reader ends quietly
        self._grace.start(self._grace_ms)

    def kill_tree(self) -> None:
        """Kill the process and everything it started (taskkill /T /F)."""
        process = self._process
        if not self.is_running() or process is None:
            return
        pid = int(process.processId())
        self._grace.stop()
        process.closeWriteChannel()
        if pid:
            try:
                result = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                                        capture_output=True, timeout=TASKKILL_TIMEOUT_S,
                                        check=False, creationflags=NO_CONSOLE)
                _log.info("taskkill /PID %d /T /F exited %d", pid, result.returncode)
            except (OSError, subprocess.TimeoutExpired) as e:
                _log.warning("taskkill failed (%s); killing the process only", e)
        if process.state() != QProcess.ProcessState.NotRunning:
            process.kill()  # also covers taskkill being unavailable
        process.waitForFinished(5000)

    def shutdown(self) -> None:
        """For closing the window: cancel, then make sure nothing is left running."""
        if not self.is_running():
            return
        self.cancel()
        self.kill_tree()

    # ------------------------------------------------------------ plumbing

    def _grace_expired(self) -> None:
        if self.is_running():
            _log.warning("Worker ignored cancel for %d ms; killing the process tree",
                         self._grace_ms)
            self.kill_tree()

    def _read(self, which: str) -> None:
        process = self._process
        if process is None:
            return
        data = (process.readAllStandardOutput() if which == "out"
                else process.readAllStandardError())
        self._buffers[which] += bytes(data)
        *complete, self._buffers[which] = self._buffers[which].split(b"\n")
        for raw in complete:
            self._emit_line(which, raw)

    def _emit_line(self, which: str, raw: bytes) -> None:
        text = raw.decode("utf-8", errors="replace").rstrip("\r")
        (self.line if which == "out" else self.log).emit(text)

    def _flush(self) -> None:
        for which in ("out", "err"):
            self._read(which)
            rest, self._buffers[which] = self._buffers[which], b""
            if rest:
                self._emit_line(which, rest)

    def _on_finished(self, exit_code: int, _status) -> None:
        self._grace.stop()
        self._flush()
        self._emit_finished(exit_code, "")

    def _on_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart and self._process is not None:
            detail = self._process.errorString()
            _log.error("Worker failed to start: %s", detail)
            self._emit_finished(-1, strings_t("gui_run_failed_to_start", detail=detail))

    def _emit_finished(self, exit_code: int, error: str) -> None:
        if self._emitted:
            return
        self._emitted = True
        _log.info("Worker finished: exit code %d", exit_code)
        self.finished.emit(exit_code, error)
