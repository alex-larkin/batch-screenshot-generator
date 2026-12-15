# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import re
import struct
from pathlib import Path

import pytest

from bsg.capture import capture_screen
from bsg.config import AppSpec, DeviceSpec, ScreenSpec
from bsg.device import EmulatorSession
from bsg.settings import Settings
from bsg.steps import U2Driver

from local_paths import QXH_APK as APK, QXH_PACKAGE as PKG, SDK, SKIP_NO_APK, SKIP_NO_SDK, has_adb

APP = AppSpec(code="qxh", order=1, name="QXH", package=PKG, apk=str(APK),
              scheme="panatawabiblia-qxh")

pytestmark = pytest.mark.emulator


@pytest.fixture
def session(tmp_path):
    if not has_adb():
        pytest.skip(SKIP_NO_SDK)
    if not (APK and APK.is_file()):
        pytest.skip(SKIP_NO_APK)
    settings = Settings(sdk_root=SDK, projects_dir=tmp_path)
    with EmulatorSession(settings, DeviceSpec("phone", "BSG_Phone_API36", "portrait")) as sess:
        sess.adb.install(APK)
        yield sess


def _granted(adb) -> set[str]:
    """Runtime permissions granted (filtered in Python; no findstr on Windows)."""
    text = adb.shell("dumpsys", "package", PKG)
    runtime = text.split("runtime permissions:", 1)[-1]
    return set(re.findall(r"([\w.]+): granted=true", runtime))


def test_permissions_survive_clear(session, tmp_path):
    before = _granted(session.adb)
    assert "android.permission.POST_NOTIFICATIONS" in before
    driver = U2Driver(session.adb, session.serial)
    capture_screen(session.adb, driver, APP,
                   ScreenSpec("home", [{"deep_link": "{scheme}://GEN.12"}]),
                   tmp_path / "a.png", tmp_path / "a.xml", tmp_path / "fail",
                   session.density, 420, device="phone")
    assert "android.permission.POST_NOTIFICATIONS" in _granted(session.adb)


def test_capture_qxh_font_popup(session, tmp_path):
    driver = U2Driver(session.adb, session.serial)
    # A cold start after `pm clear` takes 5-8 s to show the toolbar (measured), so the first
    # wait_for gets a longer timeout than the 5 s default.
    steps = [{"deep_link": "{scheme}://GEN.12"},
             {"wait_for": {"id": "menu_font", "timeout": 30}},
             {"tap": {"id": "menu_font"}},
             {"wait_for": {"id": "insideView"}}]
    png, xml = tmp_path / "font.png", tmp_path / "font.xml"
    capture_screen(session.adb, driver, APP, ScreenSpec("font", steps), png, xml,
                   tmp_path / "fail", session.density, 420, device="phone")
    data = png.read_bytes()
    assert struct.unpack(">II", data[16:24]) == (1080, 2400)
    assert "insideView" in xml.read_text(encoding="utf-8")
