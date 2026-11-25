# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
from pathlib import Path

import pytest

from bsg.config import DeviceSpec
from bsg.device import EmulatorSession
from bsg.settings import Settings

SDK = Path(r"C:\sdk3")

pytestmark = pytest.mark.emulator


def test_session_boots_and_prepares_phone(tmp_path):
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
