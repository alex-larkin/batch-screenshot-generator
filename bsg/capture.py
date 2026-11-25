# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Capture one screen: reset the app, run its steps, then save the PNG and the UI dump."""

import logging
import re
import time
from pathlib import Path

from bsg import strings_t
from bsg.config import AppSpec, ScreenSpec
from bsg.device import Adb, AdbError
from bsg.fsutil import atomic_write_bytes
from bsg.steps import Driver, run_steps

_log = logging.getLogger(__name__)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_GRANTED = re.compile(r"^\s*([\w.]+): granted=true\b")


class CaptureError(Exception):
    """Capturing a screen failed. Message is translated; the cause is chained."""


def _granted_permissions(adb: Adb, package: str) -> list[str]:
    """Runtime permissions currently granted, read from the dumpsys "runtime permissions:"
    section only (install-time permissions also say granted=true but cannot be pm-granted).
    Filtered in Python; no findstr on Windows.

    Finding (Android 16 emulator, QXH 14.7.2 installed with `install -g`): `pm clear`
    DOES revoke the runtime permissions. Before: POST_NOTIFICATIONS, READ_EXTERNAL_STORAGE
    and WRITE_EXTERNAL_STORAGE granted; after: all three revoked (install-time permissions
    such as INTERNET stay). So capture_screen re-grants them after every clear."""
    text = adb.shell("dumpsys", "package", package)
    found: list[str] = []
    in_runtime = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.endswith(":"):  # any section header ends the previous section
            in_runtime = stripped == "runtime permissions:"
            continue
        m = _GRANTED.match(line)
        if in_runtime and m and m.group(1) not in found:
            found.append(m.group(1))
    return found


def _save_failure_files(adb: Adb, driver: Driver, device: str, package: str, screen: str,
                        failures_dir: Path) -> None:
    """Best effort: never raises, so it cannot mask the error being reported.
    Named <device>-<package>-<screen> so the phone and tablet failures do not overwrite each other."""
    try:
        stem = f"{device}-{package}-{screen}"
        atomic_write_bytes(failures_dir / f"{stem}.png", adb.exec_out("screencap", "-p"))
        atomic_write_bytes(failures_dir / f"{stem}.xml", driver.dump().encode("utf-8"))
    except Exception:
        _log.warning("Could not save failure files for %s / %s on %s", package, screen, device,
                     exc_info=True)


def capture_screen(adb: Adb, driver: Driver, app: AppSpec, screen: ScreenSpec,
                   raw_png: Path, dump_xml: Path, failures_dir: Path,
                   density: int, ref_density: int, settle_s: float = 1.0, *,
                   device: str, sleep=time.sleep) -> None:
    """Reset the app, run `screen.steps`, wait `settle_s`, then write the dump and screenshot.
    `device` is the project's device name (used to name the failure files)."""
    _log.info("Starting capture of %s / %s", app.code, screen.name)
    try:
        granted = _granted_permissions(adb, app.package)
        cleared = adb.shell("pm", "clear", app.package)
        if "Success" not in cleared:
            raise CaptureError(strings_t(
                "error_capture_failed", app=app.code, screen=screen.name,
                detail=strings_t("error_capture_clear_failed",
                                 package=app.package, output=cleared.strip())))
        for perm in granted:
            try:
                adb.shell("pm", "grant", app.package, perm)
            except AdbError:
                _log.warning("Could not re-grant %s to %s", perm, app.package, exc_info=True)
        run_steps(driver, screen.steps, app, density, ref_density, sleep=sleep)
        sleep(settle_s)
        xml = driver.dump()
        png = adb.exec_out("screencap", "-p")
        if not png.startswith(_PNG_SIGNATURE):
            raise CaptureError(strings_t(
                "error_capture_failed", app=app.code, screen=screen.name,
                detail=strings_t("error_capture_not_png")))
        atomic_write_bytes(dump_xml, xml.encode("utf-8"))
        atomic_write_bytes(raw_png, png)
    except Exception as exc:
        _log.error("Failed capture of %s / %s: %s", app.code, screen.name, exc)
        _save_failure_files(adb, driver, device, app.package, screen.name, failures_dir)
        if isinstance(exc, CaptureError):
            raise
        raise CaptureError(strings_t(
            "error_capture_failed", app=app.code, screen=screen.name, detail=str(exc))) from exc
    _log.info("Completed capture of %s / %s", app.code, screen.name)
