# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Home screen: pick a project, see each image set's status, and start a run or a review.

Emits signals instead of acting; the main window connects them to the run and review screens.
"""

import dataclasses
import logging
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from bsg import strings_t
from bsg.config import PROJECT_FILE, ConfigError, Project, load_project
from bsg.gui import colors
from bsg.gui.settings_dialog import SettingsDialog
from bsg.review import load_review
from bsg.settings import Settings, save_settings

_log = logging.getLogger(__name__)
_DATA_ROLE = Qt.ItemDataRole.UserRole


def find_projects(projects_dir: Path) -> list[Path]:
    """Folders directly under projects_dir that contain a project.yaml, sorted by name."""
    try:
        return sorted((d for d in projects_dir.iterdir() if (d / PROJECT_FILE).is_file()),
                      key=lambda d: d.name.lower())
    except OSError:
        return []


class HomeWidget(QWidget):
    generateRequested = Signal(str, list)  # project dir, extra CLI args (e.g. ["--set", name])
    reviewRequested = Signal(str, str)  # project dir, image set name

    def __init__(self, settings: Settings, settings_file: Path | None = None,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.settings = settings
        self._settings_file = settings_file  # None = the real machine settings file
        self._project: Project | None = None

        self.folder_label = QLabel()
        self.folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.change_button = QPushButton(strings_t("gui_home_change"))
        self.project_list = QListWidget()
        self.empty_label = QLabel(strings_t("gui_home_no_projects"))
        self.empty_label.setWordWrap(True)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet(f"color: {colors.ERROR_TEXT};")
        self.image_set_list = QListWidget()
        self.generate_button = QPushButton(strings_t("gui_home_generate"))
        self.generate_set_button = QPushButton(strings_t("gui_home_generate_set"))
        self.review_button = QPushButton(strings_t("gui_home_review"))
        self.settings_button = QPushButton(strings_t("gui_home_settings"))

        top = QHBoxLayout()
        top.addWidget(self.folder_label, 1)
        top.addWidget(self.change_button)
        projects = QVBoxLayout()
        projects.addWidget(QLabel(f"<b>{strings_t('gui_home_projects')}</b>"))
        projects.addWidget(self.project_list, 1)
        projects.addWidget(self.empty_label)
        sets = QVBoxLayout()
        sets.addWidget(QLabel(f"<b>{strings_t('gui_home_image_sets')}</b>"))
        sets.addWidget(self.error_label)
        sets.addWidget(self.image_set_list, 1)
        columns = QHBoxLayout()
        columns.addLayout(projects, 1)
        columns.addLayout(sets, 2)
        buttons = QHBoxLayout()
        for b in (self.generate_button, self.generate_set_button, self.review_button):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(self.settings_button)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(columns, 1)
        layout.addLayout(buttons)

        self.change_button.clicked.connect(self._change_folder)
        self.settings_button.clicked.connect(self._open_settings)
        self.project_list.currentItemChanged.connect(lambda *_: self._load_selected())
        self.image_set_list.currentItemChanged.connect(lambda *_: self._update_buttons())
        self.generate_button.clicked.connect(self._on_generate)
        self.generate_set_button.clicked.connect(self._on_generate_set)
        self.review_button.clicked.connect(self._on_review)
        self.refresh()

    # --- state ---------------------------------------------------------------------

    def refresh(self) -> None:
        """Re-read the projects folder and the selected project (call after a run)."""
        keep = self._current_project_name()
        self.folder_label.setText(
            strings_t("gui_home_projects_folder", path=self.settings.projects_dir))
        self.project_list.blockSignals(True)
        self.project_list.clear()
        for d in find_projects(self.settings.projects_dir):
            item = QListWidgetItem(d.name)
            item.setData(_DATA_ROLE, str(d))
            self.project_list.addItem(item)
        self.project_list.blockSignals(False)
        self.empty_label.setVisible(self.project_list.count() == 0)
        if keep:
            self.select_project(keep)
        self._load_selected()

    def _current_project_name(self) -> str | None:
        item = self.project_list.currentItem()
        return item.text() if item else None

    def _load_selected(self) -> None:
        self.image_set_list.clear()
        self.error_label.clear()
        self.error_label.setVisible(False)
        self._project = None
        item = self.project_list.currentItem()
        if item is not None:
            try:
                self._project = load_project(Path(item.data(_DATA_ROLE)), self.settings)
            except ConfigError as e:
                text = strings_t("gui_home_config_error", message=e)
                if e.where:
                    text += "\n" + strings_t("gui_home_config_error_where", where=e.where)
                self.error_label.setText(text)
                self.error_label.setVisible(True)
            else:
                self._fill_image_sets(self._project)
        self._update_buttons()

    def _fill_image_sets(self, project: Project) -> None:
        for name, iset in project.image_sets.items():
            lines = [name] + ["    " + self._device_status(project, name, device)
                              for device in iset.devices]
            entry = QListWidgetItem("\n".join(lines))
            entry.setData(_DATA_ROLE, name)
            self.image_set_list.addItem(entry)

    def _device_status(self, project: Project, image_set: str, device: str) -> str:
        try:
            grid = load_review(project, self.settings, image_set, device)
        except Exception as e:  # display only: a broken cache must not take Home down
            _log.exception("Could not read the status of %s/%s", image_set, device)
            return strings_t("gui_home_set_status_error", detail=e)
        counts = {"ok": 0, "stale": 0, "failed": 0, "missing": 0}
        for cell in grid.cells.values():
            counts[cell.status] += 1
        return strings_t("gui_home_set_status", device=device, **counts)

    def _selected_set(self) -> str | None:
        item = self.image_set_list.currentItem()
        return item.data(_DATA_ROLE) if item else None

    def _update_buttons(self) -> None:
        ok = self._project is not None
        has_set = ok and self._selected_set() is not None
        self.generate_button.setEnabled(ok)
        self.generate_set_button.setEnabled(has_set)
        self.review_button.setEnabled(has_set)

    # --- actions -------------------------------------------------------------------

    def _on_generate(self) -> None:
        self.generateRequested.emit(str(self._project.dir), [])

    def _on_generate_set(self) -> None:
        self.generateRequested.emit(str(self._project.dir), ["--set", self._selected_set()])

    def _on_review(self) -> None:
        self.reviewRequested.emit(str(self._project.dir), self._selected_set())

    def _save_settings(self, settings: Settings) -> bool:
        try:
            save_settings(settings, self._settings_file)
        except OSError as e:
            QMessageBox.warning(self, strings_t("gui_settings_title"),
                                strings_t("gui_settings_save_failed", detail=e))
            return False
        self.settings = settings
        return True

    def _change_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, strings_t("gui_choose_projects_folder"), str(self.settings.projects_dir))
        if folder and self._save_settings(
                dataclasses.replace(self.settings, projects_dir=Path(folder))):
            self.refresh()

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() and self._save_settings(dialog.settings()):
            self.refresh()

    # --- helpers for tests and other screens ---------------------------------------------

    def project_names(self) -> list[str]:
        return [self.project_list.item(i).text() for i in range(self.project_list.count())]

    def select_project(self, name: str) -> None:
        for i in range(self.project_list.count()):
            if self.project_list.item(i).text() == name:
                self.project_list.setCurrentRow(i)
                return

    def image_set_names(self) -> list[str]:
        return [self.image_set_list.item(i).data(_DATA_ROLE)
                for i in range(self.image_set_list.count())]

    def select_image_set(self, name: str) -> None:
        for i in range(self.image_set_list.count()):
            if self.image_set_list.item(i).data(_DATA_ROLE) == name:
                self.image_set_list.setCurrentRow(i)
                return

    def status_text(self, image_set: str) -> str:
        for i in range(self.image_set_list.count()):
            if self.image_set_list.item(i).data(_DATA_ROLE) == image_set:
                return self.image_set_list.item(i).text()
        return ""
