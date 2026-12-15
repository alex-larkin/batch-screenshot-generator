# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Application entry point and the main window.

MainWindow holds a QStackedWidget. Page 0 is Home. Later screens (the run panel, the review
grid) are added with `add_page` and shown with `show_page`; they connect to the signals
Home forwards (generateRequested, reviewRequested). Generate shows the run panel; closing the
window during a run asks to cancel it.
"""

import logging
import sys
from pathlib import Path

from PySide6.QtGui import QCloseEvent, QIcon
from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox, QStackedWidget, QWidget

from bsg import strings_t
from bsg.gui.home import HomeWidget
from bsg.gui.review_grid import ReviewPanel
from bsg.gui.run_panel import RunPanel
from bsg.settings import Settings, SettingsError, load_settings
from bsg.shortcut import ICON_FILE


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings, settings_file: Path | None = None,
                 confirm_cancel=None):
        super().__init__()
        self.setWindowTitle(strings_t("gui_window_title"))
        self.resize(900, 600)
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.home = HomeWidget(settings, settings_file)
        self.stack.addWidget(self.home)
        # Generate and Regenerate selected open the run panel; Review (from Home or from the run
        # panel) opens the grid, which reloads itself when a run finishes.
        self.run_panel = RunPanel(confirm_cancel=confirm_cancel)
        self.add_page(self.run_panel)
        self.review_panel = ReviewPanel(settings)
        self.add_page(self.review_panel)
        self.home.generateRequested.connect(self._start_run)
        self.run_panel.backRequested.connect(self.show_home)
        self.home.reviewRequested.connect(self._open_review)
        self.run_panel.reviewRequested.connect(self._open_review)
        self.review_panel.runRequested.connect(self._start_run)
        self.review_panel.backRequested.connect(self.show_home)
        self.run_panel.runFinished.connect(self.review_panel.reload)

    def _open_review(self, project_dir: str, image_set: str) -> None:
        self.review_panel.settings = self.home.settings  # Home may have changed the settings
        self.review_panel.open(project_dir, image_set)
        self.show_page(self.review_panel)

    def _start_run(self, project_dir: str, args: list) -> None:
        self.show_page(self.run_panel)
        if not self.run_panel.is_running():  # one run at a time: else just show the current one
            self.run_panel.start_run(project_dir, args)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.run_panel.confirm_close():
            event.accept()
        else:
            event.ignore()

    def add_page(self, page: QWidget) -> int:
        return self.stack.addWidget(page)

    def show_page(self, page: QWidget) -> None:
        self.stack.setCurrentWidget(page)

    def show_home(self) -> None:
        self.home.refresh()
        self.stack.setCurrentWidget(self.home)


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(ICON_FILE)))
    try:
        settings = load_settings()
    except SettingsError as e:
        QMessageBox.critical(None, strings_t("gui_window_title"), str(e))
        return 2
    window = MainWindow(settings)
    window.show()
    return app.exec()
