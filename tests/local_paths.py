# Written by Claude (Claude Opus 5.5) on 15 Dec, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Machine-specific paths for the tests that use a real SDK or real APKs.

Nothing here is hard-coded, so the tests run (or skip) on any machine:
- SDK: the BSG_TEST_SDK environment variable, else `sdk_root` from this machine's
  settings file (only if that file already exists; reading it never creates it).
- APK_FOLDER: the BSG_TEST_APK_FOLDER environment variable: a folder holding the
  published QXH app (org.jawca.panatawabiblia.qxh-14.7.2.apk). Unset -> those tests skip.

Set a variable once for your Windows account with, for example:
    [Environment]::SetEnvironmentVariable('BSG_TEST_APK_FOLDER', '<folder>', 'User')
"""

import os
from pathlib import Path

from bsg.settings import Settings, SettingsError, load_settings, settings_path, tool_path


def _sdk() -> Path | None:
    env = os.environ.get("BSG_TEST_SDK")
    if env:
        return Path(env)
    if not settings_path().is_file():
        return None
    try:
        return load_settings().sdk_root
    except SettingsError:
        return None


def _apk_folder() -> Path | None:
    env = os.environ.get("BSG_TEST_APK_FOLDER")
    return Path(env) if env else None


SDK = _sdk()
APK_FOLDER = _apk_folder()
QXH_PACKAGE = "org.jawca.panatawabiblia.qxh"
QXH_APK = APK_FOLDER / f"{QXH_PACKAGE}-14.7.2.apk" if APK_FOLDER else None


def has_adb() -> bool:
    return SDK is not None and (SDK / "platform-tools" / "adb.exe").is_file()


def aapt2() -> Path | None:
    """The newest aapt2.exe in the SDK's build-tools, or None."""
    if SDK is None:
        return None
    try:
        return tool_path(Settings(sdk_root=SDK, projects_dir=Path(".")), "aapt2")
    except (SettingsError, OSError):
        return None


SKIP_NO_SDK = "Android SDK not found (set BSG_TEST_SDK or sdk_root in the settings file)"
SKIP_NO_APK = "QXH APK not found (set BSG_TEST_APK_FOLDER)"
