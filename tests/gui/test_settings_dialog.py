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


def test_none_network_is_listed_first_and_disables_the_data_type(qtbot, tmp_path):
    d = SettingsDialog(Settings(sdk_root=None, projects_dir=tmp_path, status_bar_network="data",
                                status_bar_data_type="lte"))
    qtbot.addWidget(d)
    assert d.network_combo.itemData(0) == "4g_overlay"
    assert d.network_combo.itemData(1) == "none"
    assert "hide" in d.network_combo.itemText(1).lower()
    assert d.data_type_edit.text() == "lte" and d.data_type_edit.isEnabled()
    d.network_combo.setCurrentIndex(d.network_combo.findData("none"))
    assert not d.data_type_edit.isEnabled()
    d.network_combo.setCurrentIndex(d.network_combo.findData("both"))
    assert d.data_type_edit.isEnabled()
    d.network_combo.setCurrentIndex(d.network_combo.findData("none"))
    d.accept()
    s = d.settings()
    assert (s.status_bar_network, s.status_bar_data_type) == ("none", "lte")


def test_dialog_opens_with_the_4g_overlay_and_a_disabled_data_type(dialog):
    assert dialog.network_combo.currentData() == "4g_overlay"  # the default
    assert "4G" in dialog.network_combo.currentText()
    assert not dialog.data_type_edit.isEnabled()  # the added icon is always 4G


def test_offline_note_shows_for_the_choices_that_capture_in_airplane_mode(dialog):
    """Alex, 15 Dec: the GUI must say that the 4G icon (and `none`) cannot be used for
    shots that need the internet, since those captures run in airplane mode."""
    for network, offline in (("4g_overlay", True), ("none", True), ("data", False),
                             ("wifi", False), ("both", False)):
        dialog.network_combo.setCurrentIndex(dialog.network_combo.findData(network))
        assert dialog.offline_note.isVisibleTo(dialog) is offline, network
    dialog.network_combo.setCurrentIndex(dialog.network_combo.findData("4g_overlay"))
    text = dialog.offline_note.text().lower()
    assert "airplane mode" in text and "internet" in text


def test_data_type_is_edited_and_blank_keeps_the_old_value(qtbot, tmp_path):
    d = SettingsDialog(Settings(sdk_root=None, projects_dir=tmp_path, status_bar_network="data"))
    qtbot.addWidget(d)
    d.data_type_edit.setText(" 5g ")
    d.accept()
    assert d.settings().status_bar_data_type == "5g"
    d = SettingsDialog(Settings(sdk_root=None, projects_dir=tmp_path, status_bar_network="data",
                                status_bar_data_type="lte"))
    qtbot.addWidget(d)
    d.data_type_edit.setText("  ")
    d.accept()
    assert d.settings().status_bar_data_type == "lte"


def test_other_settings_are_kept(qtbot, tmp_path):
    original = Settings(sdk_root=None, projects_dir=tmp_path, boot_timeout_s=99,
                        status_bar_data_type="lte", apk_folder_overrides={"a": tmp_path})
    d = SettingsDialog(original)
    qtbot.addWidget(d)
    d.accept()
    s = d.settings()
    assert (s.boot_timeout_s, s.status_bar_data_type, s.apk_folder_overrides) == (
        99, "lte", {"a": tmp_path})
