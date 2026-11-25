# Written by Claude (Claude Opus 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Atomic file writes that survive the short locks Dropbox and virus scanners take."""

import logging
import os
import time
from pathlib import Path

_log = logging.getLogger(__name__)
_sleep = time.sleep  # replaced in tests
_LOCK_WINERRORS = (5, 32)  # ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION


def _is_lock(e: OSError) -> bool:
    return isinstance(e, PermissionError) or getattr(e, "winerror", None) in _LOCK_WINERRORS


def atomic_write_bytes(path: Path, data: bytes, retries: int = 10, delay: float = 0.2) -> None:
    """Write `data` to `path` via a temp file in the same folder and os.replace, so readers
    never see a half-written file. A lock error (PermissionError, WinError 5 or 32) is
    retried up to `retries` times, `delay` seconds apart; any other error is raised at once.
    The temp file is removed if the write finally fails."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        for attempt in range(retries + 1):
            try:
                tmp.write_bytes(data)
                os.replace(tmp, path)
                return
            except OSError as e:
                if not _is_lock(e) or attempt == retries:
                    raise
                _log.info("Retrying locked write of %s (%s)", path, e)
                _sleep(delay)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError as e:
            _log.warning("Could not remove temp file %s: %s", tmp, e)
