# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import logging
from pathlib import Path

import pytest

from bsg.config import DeviceSpec
from bsg.device import EmulatorSession, parse_demo_mobile_state, prep_commands
from bsg.settings import Settings

SDK = Path(r"C:\sdk3")

pytestmark = pytest.mark.emulator


def _boot_and_check(tmp_path):
    if not (SDK / "platform-tools" / "adb.exe").is_file():
        pytest.skip("Android SDK not found at C:/sdk3")
    settings = Settings(sdk_root=SDK, projects_dir=tmp_path)
    dev = DeviceSpec("phone", "BSG_Phone_API36", "portrait")
    with EmulatorSession(settings, dev) as sess:
        assert sess.screen == (1080, 2400)
        assert sess.density == 420
        assert sess.adb.shell(
            "settings", "get", "secure", "immersive_mode_confirmations"
        ) == "confirmed"


def test_session_boots_and_prepares_phone(tmp_path):
    _boot_and_check(tmp_path)


def test_session_boots_when_parent_runs_qt_offscreen(tmp_path, monkeypatch):
    """The headless GUI tests set QT_QPA_PLATFORM=offscreen; passed on to the emulator's
    own Qt it made qemu exit seconds after starting. The session must strip it."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _boot_and_check(tmp_path)


def test_none_network_hides_the_network_icons(tmp_path):
    """Task 7c: with `none` the session sets icon_blacklist (it persists on the AVD's
    userdata, so the engine sets or clears it on every prep) and skips the 4G check."""
    if not (SDK / "platform-tools" / "adb.exe").is_file():
        pytest.skip("Android SDK not found at C:/sdk3")
    settings = Settings(sdk_root=SDK, projects_dir=tmp_path)
    dev = DeviceSpec("phone", "BSG_Phone_API36", "portrait")
    with EmulatorSession(settings, dev, network="none", data_type="4g") as sess:
        assert sess.warnings == []
        assert sess.adb.shell("settings", "get", "secure", "icon_blacklist") == (
            "mobile,satellite,wifi,airplane")


def _mobile_state(sess):
    dump = sess.adb.shell("dumpsys", "activity", "service", "com.android.systemui")
    return parse_demo_mobile_state(dump, "0")


def _assert_4g_showing(state):
    assert state is not None, "no DemoMobileConnectionLog[0] in the SystemUI dump"
    assert (state.get("isInService"), state.get("primaryLevel"),
            state.get("icon.showExclamation")) == ("true", "4", "false"), state


def test_session_ends_with_a_healthy_4g_icon_also_after_a_systemui_restart(tmp_path):
    """Task 7b: the session verifies (and if needed repairs) the demo 4G icon. Then the
    repair path itself runs on the real AVD: root, kill SystemUI, re-send, healthy again."""
    if not (SDK / "platform-tools" / "adb.exe").is_file():
        pytest.skip("Android SDK not found at C:/sdk3")
    settings = Settings(sdk_root=SDK, projects_dir=tmp_path)
    dev = DeviceSpec("phone", "BSG_Phone_API36", "portrait")
    with EmulatorSession(settings, dev, network="data", data_type="4g") as sess:
        assert sess.warnings == []
        _assert_4g_showing(_mobile_state(sess))
        # The session itself is done here. This deliberate, test-only restart exercises the
        # repair path on the real AVD (it is the second "SystemUI restarted" line in the log).
        logging.getLogger(__name__).info("Test: forcing a SystemUI restart to exercise the repair")
        assert sess._restart_systemui()
        _assert_4g_showing(sess._resend_until_healthy(
            prep_commands("portrait", False, "data", "4g")))
        _assert_4g_showing(_mobile_state(sess))
