# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""MainWindow wiring: Generate opens the run panel, and closing during a run asks first."""

import pytest

from bsg.gui.app import MainWindow
from bsg.gui.run_panel import RunPanel
from bsg.settings import save_settings

WAIT_MS = 20000


@pytest.fixture()
def window(qtbot, env, cached_apk_reads, tmp_path, fake_command):
    settings_file = tmp_path / "machine" / "settings.yaml"
    save_settings(env.settings, settings_file)
    answers = []
    w = MainWindow(env.settings, settings_file, confirm_cancel=lambda: answers.pop(0))
    w.answers = answers
    w.run_panel.worker._command_factory = fake_command("import time; time.sleep(60)")
    qtbot.addWidget(w)
    return w


def test_generate_shows_run_panel_and_starts(qtbot, window, env):
    assert isinstance(window.run_panel, RunPanel)
    try:
        window.home.generateRequested.emit(str(env.dir), [])
        assert window.stack.currentWidget() is window.run_panel
        qtbot.waitUntil(window.run_panel.is_running, timeout=WAIT_MS)
    finally:
        window.run_panel.worker.kill_tree()


def test_close_during_run_can_be_declined_then_confirmed(qtbot, window, env):
    window.home.generateRequested.emit(str(env.dir), [])
    try:
        qtbot.waitUntil(window.run_panel.is_running, timeout=WAIT_MS)
        window.answers[:] = [False]
        assert window.close() is False  # declined: stays open and running
        assert window.run_panel.is_running()
        window.answers[:] = [True]
        assert window.close() is True
        assert not window.run_panel.is_running()
    finally:
        window.run_panel.worker.kill_tree()
