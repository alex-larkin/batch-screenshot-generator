# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""The run screen: progress bar, status line, elapsed time, log, Cancel, and a summary.

A Worker runs the engine; every stdout line goes through a ProgressModel. The panel never
navigates by itself: it emits `reviewRequested` and `backRequested` and the main window decides.
"""

import logging
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)

from bsg import strings_t
from bsg.gui.progress_model import Change, ProgressModel, format_elapsed
from bsg.gui.worker import DEFAULT_GRACE_MS, CommandFactory, Worker, build_command

_log = logging.getLogger(__name__)


class RunPanel(QWidget):
    reviewRequested = Signal(str, str)  # project dir, image set ("" when the run was not one set)
    backRequested = Signal()
    runFinished = Signal()

    def __init__(self, grace_ms: int = DEFAULT_GRACE_MS,
                 command_factory: CommandFactory = build_command,
                 confirm_cancel: Callable[[], bool] | None = None, parent=None):
        super().__init__(parent)
        self._confirm_cancel = confirm_cancel or self._ask_cancel
        self.model = ProgressModel()
        self.worker = Worker(grace_ms, command_factory, self)
        self.worker.line.connect(self._on_line)
        self.worker.log.connect(self._on_stderr)
        self.worker.finished.connect(self._on_finished)
        self._project_dir = ""
        self._image_set = ""
        self._started = 0.0
        self._elapsed_seconds = 0
        self._summary_shown = False

        self.status_label = QLabel()
        self.progress_bar = QProgressBar()
        self.elapsed_label = QLabel()
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.summary_label = QLabel()
        self.cancel_button = QPushButton(strings_t("gui_run_cancel"))
        self.review_button = QPushButton(strings_t("gui_run_review"))
        self.back_button = QPushButton(strings_t("gui_run_back"))
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        self.review_button.clicked.connect(
            lambda: self.reviewRequested.emit(self._project_dir, self._image_set))
        self.back_button.clicked.connect(self.backRequested.emit)

        buttons = QHBoxLayout()
        buttons.addWidget(self.summary_label, 1)
        for b in (self.cancel_button, self.review_button, self.back_button):
            buttons.addWidget(b)
        header = QHBoxLayout()
        header.addWidget(self.status_label, 1)
        header.addWidget(self.elapsed_label)
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.log_view, 1)
        layout.addLayout(buttons)

        self._ticker = QTimer(self)
        self._ticker.setInterval(1000)
        self._ticker.timeout.connect(self._tick)
        self._reset_view()

    # ------------------------------------------------------------ public

    def start_run(self, project_dir: str, args: list[str]) -> None:
        if self.is_running():
            raise RuntimeError("A run is already in progress")
        self._project_dir = str(project_dir)
        self._image_set = args[args.index("--set") + 1] if "--set" in args[:-1] else ""
        self.model = ProgressModel()
        self._summary_shown = False
        self.log_view.clear()
        self._reset_view()
        self._started = time.monotonic()
        self._tick()
        self._ticker.start()
        _log.info("Starting run for %s %s", project_dir, args)
        self.worker.start(Path(project_dir), args)

    def is_running(self) -> bool:
        return self.worker.is_running()

    def confirm_close(self) -> bool:
        """For the window's close event: True when it may close. While a run is going, ask;
        if the user agrees, cancel it and kill the process tree so nothing is left behind."""
        if not self.is_running():
            return True
        if not self._confirm_cancel():
            return False
        _log.info("Closing during a run: cancelling it")
        self.worker.shutdown()
        return True

    # ------------------------------------------------------------ view

    def _reset_view(self) -> None:
        self.cancel_button.setEnabled(True)
        self.cancel_button.setVisible(True)
        self.review_button.setVisible(False)
        self.back_button.setVisible(False)
        self.summary_label.clear()
        self.elapsed_label.setText(strings_t("gui_run_elapsed", time=format_elapsed(0)))
        self._refresh()

    def _refresh(self) -> None:
        m = self.model
        self.status_label.setText(m.status_text)
        if m.busy or m.total == 0:
            self.progress_bar.setRange(0, 0)  # indeterminate
        else:
            self.progress_bar.setRange(0, m.total)
            self.progress_bar.setValue(min(m.completed, m.total))
        if m.finished and m.total == 0:  # nothing planned: show a full, finished bar
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(1 if m.exit_code == 0 else 0)

    def _tick(self) -> None:
        self._elapsed_seconds = int(time.monotonic() - self._started)
        self.elapsed_label.setText(
            strings_t("gui_run_elapsed", time=format_elapsed(self._elapsed_seconds)))

    # ------------------------------------------------------------ events

    def _on_line(self, line: str) -> None:
        self._apply(self.model.feed(line))

    def _on_stderr(self, line: str) -> None:
        self.log_view.appendPlainText(line)

    def _on_finished(self, exit_code: int, error: str) -> None:
        """The process ended. If run_end never arrived the run failed (crash path). The summary
        normally appeared already at run_end; it is shown here only if it has not been."""
        self._ticker.stop()
        self._tick()
        self._apply(self.model.process_exited(exit_code, error))  # no-op after run_end
        self._show_summary()  # no-op if already shown

    def _apply(self, changes: list[Change]) -> None:
        for c in changes:
            if c.kind == "log":
                self.log_view.appendPlainText(c.text)
        self._refresh()
        if any(c.kind == "finished" for c in changes):
            self._show_summary()  # at run_end, or on a crash

    def _show_summary(self) -> None:
        """Once per run. Note: is_running() stays True until the process really exits, so
        closing the window in that short gap still asks (and then ends the process)."""
        if self._summary_shown:
            return
        self._summary_shown = True
        m = self.model
        self._ticker.stop()
        self.summary_label.setText(strings_t("gui_run_summary", done=m.done, failed=m.failed,
                                             warnings=m.warnings))
        self.cancel_button.setVisible(False)
        self.review_button.setVisible(True)
        self.back_button.setVisible(True)
        self._refresh()
        self.runFinished.emit()

    def _on_cancel_clicked(self) -> None:
        self.cancel_button.setEnabled(False)
        self.status_label.setText(strings_t("gui_run_cancelling"))
        self.worker.cancel()

    def _ask_cancel(self) -> bool:
        answer = QMessageBox.question(self, strings_t("gui_run_confirm_title"),
                                      strings_t("gui_run_confirm_text"))
        return answer == QMessageBox.StandardButton.Yes
