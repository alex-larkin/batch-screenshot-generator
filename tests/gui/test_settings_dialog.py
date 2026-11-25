# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Settings dialog: edits the machine settings and validates the SDK folder."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog

from bsg.gui.settings_dialog import SettingsDialog
from bsg.settings import Settings


@pytest.fixture()
def dialog(qtbot, tmp_path):
    d = SettingsDialog(Settings(sdk_root=None, projects_dir=tmp_path / "p"))
    qtbot.addWidget(d)
    return d


def test_settings_dialog_validates_sdk_root(dialog, tmp_path):
    bad = tmp_path / "sdk"
    bad.mkdir()
    dialog.sdk_edit.setText(str(bad))
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.error_label.isVisibleTo(dialog) and "adb.exe" in dialog.error_label.text()

    (bad / "platform-tools").mkdir()
    (bad / "platform-tools" / "adb.exe").write_bytes(b"")
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.settings().sdk_root == Path(bad)


def test_empty_sdk_root_is_allowed(dialog):
    dialog.sdk_edit.setText("  ")
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.settings().sdk_root is None


def test_combos_edit_the_modes_and_projects_dir(dialog, tmp_path):
    dialog.projects_edit.setText(str(tmp_path / "elsewhere"))
    dialog.window_combo.setCurrentIndex(dialog.window_combo.findData("hidden"))
    dialog.network_combo.setCurrentIndex(dialog.network_combo.findData("both"))
    dialog.accept()
    s = dialog.settings()
    assert s.projects_dir == tmp_path / "elsewhere"
    assert s.emulator_window == "hidden" and s.status_bar_network == "both"


def test_other_settings_are_kept(qtbot, tmp_path):
    original = Settings(sdk_root=None, projects_dir=tmp_path, boot_timeout_s=99,
                        status_bar_data_type="lte", apk_folder_overrides={"a": tmp_path})
    d = SettingsDialog(original)
    qtbot.addWidget(d)
    d.accept()
    s = d.settings()
    assert (s.boot_timeout_s, s.status_bar_data_type, s.apk_folder_overrides) == (
        99, "lte", {"a": tmp_path})
