# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Run log and project lock.

The run log is a file handler on the `bsg` logger, so every module's Starting/Completed
lines land in it. The project lock stops two runs (or two people on a shared Dropbox
folder) from working on the same project at once.
"""

import ctypes
import getpass
import json
import logging
import os
import socket
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from bsg import strings_t

LOCK_FILE = "project.lock"
_log = logging.getLogger(__name__)
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_handler: logging.FileHandler | None = None


class LockError(Exception):
    """The project is locked by another run. The message is already translated."""


def start_run_log(project_dir: Path) -> logging.Logger:
    """Attach logs/run-YYYYMMDD-HHMMSS.log to the `bsg` logger and return that logger."""
    global _handler
    stop_run_log()
    logs = Path(project_dir) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"run-{datetime.now():%Y%m%d-%H%M%S}.log"
    _handler = logging.FileHandler(path, encoding="utf-8")
    _handler.setFormatter(logging.Formatter(_FORMAT))
    logger = logging.getLogger("bsg")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(_handler)
    return logger


def stop_run_log() -> None:
    """Detach and close the run log handler, if any."""
    global _handler
    if _handler is not None:
        logging.getLogger("bsg").removeHandler(_handler)
        _handler.close()
        _handler = None


def pid_alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False  # no such process (or none we may even query: treat as gone)
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code)):
            return True
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def _read_lock(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _unlink_if_held_by(path: Path, expected: dict) -> bool:
    """Delete the lock only if it still holds `expected` (same pid and started)."""
    now = _read_lock(path)
    if now.get("pid") == expected.get("pid") and now.get("started") == expected.get("started"):
        path.unlink(missing_ok=True)
        return True
    return False


@contextmanager
def project_lock(project_dir: Path, force: bool = False):
    """Hold <project_dir>/project.lock for the duration of the block.

    The lock is only ever deleted after re-reading it and confirming it is still the one we
    saw (stale replacement) or the one we wrote (release), so a lock that another holder
    took in the meantime is never removed.
    """
    path = Path(project_dir) / LOCK_FILE
    me = {"user": getpass.getuser(), "machine": socket.gethostname(), "pid": os.getpid(),
          "started": datetime.now().isoformat(timespec="microseconds")}
    for _attempt in range(3):
        try:
            with open(path, "x", encoding="utf-8") as f:
                json.dump(me, f)
            break
        except FileExistsError:
            held = _read_lock(path)
            same = held.get("user") == me["user"] and held.get("machine") == me["machine"]
            pid = held.get("pid")
            stale = same and isinstance(pid, int) and not pid_alive(pid)
            if not (force or stale):
                raise LockError(strings_t(
                    "error_project_locked", user=held.get("user", "?"),
                    machine=held.get("machine", "?"), started=held.get("started", "?")))
            if not held:  # unreadable or half-written lock: nothing to compare against
                path.unlink(missing_ok=True)
            else:
                _unlink_if_held_by(path, held)  # changed under us -> leave it, loop re-decides
    else:
        raise LockError(strings_t("error_project_locked", user="?", machine="?", started="?"))
    try:
        yield
    finally:
        try:
            _unlink_if_held_by(path, me)
        except OSError as e:  # e.g. Dropbox holding the file: never turn this into a crash
            _log.warning("Could not release the project lock %s: %s", path, e)
