# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Dialog for the machine settings (sdk_root, projects_dir, emulator_window, status_bar_network).

Other settings (timeouts, APK overrides, data type) are kept untouched; edit the file for those.
"""

import dataclasses
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget)

from bsg import strings_t
from bsg.settings import EMULATOR_WINDOW_MODES, STATUS_BAR_NETWORKS, Settings


def adb_path(sdk_root: Path) -> Path:
    return sdk_root / "platform-tools" / "adb.exe"


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent: QWidget | None = None):
        super().__init__(parent)
        self._original = settings
        self._result = settings
        self.setWindowTitle(strings_t("gui_settings_title"))
        self.setMinimumWidth(560)

        self.sdk_edit = QLineEdit(str(settings.sdk_root) if settings.sdk_root else "")
        self.projects_edit = QLineEdit(str(settings.projects_dir))
        self.window_combo = self._combo(EMULATOR_WINDOW_MODES, "gui_window_",
                                        settings.emulator_window)
        self.network_combo = self._combo(STATUS_BAR_NETWORKS, "gui_network_",
                                         settings.status_bar_network)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #b00020;")
        self.error_label.setVisible(False)

        form = QFormLayout()
        form.addRow(strings_t("gui_settings_sdk_root"),
                    self._with_browse(self.sdk_edit, "gui_settings_choose_sdk"))
        form.addRow(strings_t("gui_settings_projects_dir"),
                    self._with_browse(self.projects_edit, "gui_settings_choose_projects"))
        form.addRow(strings_t("gui_settings_emulator_window"), self.window_combo)
        form.addRow(strings_t("gui_settings_status_bar_network"), self.network_combo)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.error_label)
        layout.addWidget(buttons)

    @staticmethod
    def _combo(values, id_prefix: str, current: str) -> QComboBox:
        box = QComboBox()
        for v in values:
            box.addItem(strings_t(id_prefix + v), v)
        box.setCurrentIndex(max(box.findData(current), 0))
        return box

    def _with_browse(self, edit: QLineEdit, title_id: str) -> QWidget:
        button = QPushButton(strings_t("gui_settings_browse"))
        button.clicked.connect(lambda: self._browse(edit, title_id))
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(edit, 1)
        h.addWidget(button)
        return row

    def _browse(self, edit: QLineEdit, title_id: str) -> None:
        folder = QFileDialog.getExistingDirectory(self, strings_t(title_id), edit.text())
        if folder:
            edit.setText(str(Path(folder)))

    def accept(self) -> None:
        sdk_text = self.sdk_edit.text().strip()
        sdk_root = Path(sdk_text) if sdk_text else None
        if sdk_root is not None and not adb_path(sdk_root).is_file():
            self.error_label.setText(strings_t("gui_settings_no_adb", path=adb_path(sdk_root)))
            self.error_label.setVisible(True)
            return
        self.error_label.setVisible(False)
        projects_text = self.projects_edit.text().strip()
        self._result = dataclasses.replace(
            self._original,
            sdk_root=sdk_root,
            projects_dir=Path(projects_text) if projects_text else self._original.projects_dir,
            emulator_window=self.window_combo.currentData(),
            status_bar_network=self.network_combo.currentData(),
        )
        super().accept()

    def settings(self) -> Settings:
        """The edited settings (the original, unchanged, until the dialog is accepted)."""
        return self._result
