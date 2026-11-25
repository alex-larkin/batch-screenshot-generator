# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""RunPanel: progress bar, status, log, cancel, summary and close handling."""

from bsg.gui.run_panel import RunPanel

WAIT_MS = 20000

SCRIPTED_RUN = """
import json
def ev(**k): print(json.dumps(k), flush=True)
ev(event='phase', phase='resolving_apks')
ev(event='run_start', captures=1, shots=1)
ev(event='phase', phase='emulator_starting')
ev(event='capture', app='en', device='phone', screen='home', status='ok')
ev(event='warning', message='careful')
ev(event='shot', set='onb', app='en', device='phone', nn=1, status='failed', error='nope')
ev(event='run_end', done=1, failed=1, cancelled=False, exit_code=1)
"""

SLEEPER = "import time; time.sleep(60)"


def make_panel(qtbot, fake_command, body, **kw):
    panel = RunPanel(command_factory=fake_command(body), **kw)
    qtbot.addWidget(panel)
    return panel


def _stop(qtbot, panel):
    if panel.is_running():
        panel.worker.kill_tree()
        qtbot.waitUntil(lambda: not panel.is_running(), timeout=WAIT_MS)


def test_panel_shows_progress_and_summary(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, SCRIPTED_RUN)
    with qtbot.waitSignal(panel.runFinished, timeout=WAIT_MS):
        panel.start_run(str(tmp_path), ["--set", "onb"])
    assert panel.progress_bar.maximum() == 2 and panel.progress_bar.value() == 2
    assert panel.model.done == 1 and panel.model.failed == 1 and panel.model.warnings == 1
    text = panel.summary_label.text()
    assert "1 done" in text and "1 failed" in text and "1 warning" in text
    log = panel.log_view.toPlainText()
    assert "nope" in log and "careful" in log
    assert panel.cancel_button.isHidden()
    assert not panel.review_button.isHidden() and not panel.back_button.isHidden()


def test_bar_is_indeterminate_while_busy(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, """
import json, time
print(json.dumps({'event': 'phase', 'phase': 'emulator_starting'}), flush=True)
time.sleep(60)
""")
    panel.start_run(str(tmp_path), [])
    try:
        qtbot.waitUntil(lambda: panel.progress_bar.maximum() == 0 and
                        "emulator" in panel.status_label.text().lower(), timeout=WAIT_MS)
        assert panel.cancel_button.isEnabled()
    finally:
        _stop(qtbot, panel)


def test_review_button_emits_signal(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, SCRIPTED_RUN)
    with qtbot.waitSignal(panel.runFinished, timeout=WAIT_MS):
        panel.start_run(str(tmp_path), ["--set", "onb"])
    with qtbot.waitSignal(panel.reviewRequested, timeout=2000) as sig:
        panel.review_button.click()
    assert sig.args == [str(tmp_path), "onb"]
    with qtbot.waitSignal(panel.backRequested, timeout=2000):
        panel.back_button.click()


def test_worker_crash_marks_run_failed(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, """
import json, sys
print(json.dumps({'event': 'run_start', 'captures': 2, 'shots': 2}), flush=True)
sys.exit(1)
""")
    with qtbot.waitSignal(panel.runFinished, timeout=WAIT_MS):
        panel.start_run(str(tmp_path), [])
    assert panel.model.finished and panel.model.crashed and panel.model.exit_code == 1
    assert panel.model.error
    assert "unexpectedly" in panel.status_label.text()
    assert not panel.review_button.isHidden()


def test_run_end_error_is_shown(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, """
import json, sys
print(json.dumps({'event': 'run_end', 'done': 0, 'failed': 0, 'cancelled': False,
                  'exit_code': 2, 'error': 'bad project.yaml'}), flush=True)
sys.exit(2)
""")
    with qtbot.waitSignal(panel.runFinished, timeout=WAIT_MS):
        panel.start_run(str(tmp_path), [])
    assert "bad project.yaml" in panel.status_label.text()
    assert not panel.model.crashed


def test_stderr_goes_to_log(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, """
import sys
print('engine says hi', file=sys.stderr, flush=True)
""")
    with qtbot.waitSignal(panel.runFinished, timeout=WAIT_MS):
        panel.start_run(str(tmp_path), [])
    assert "engine says hi" in panel.log_view.toPlainText()


CANCELLABLE = """
import json, sys
def ev(**k): print(json.dumps(k), flush=True)
ev(event='run_start', captures=3, shots=3)
for line in sys.stdin:
    if line.strip() == 'cancel':
        ev(event='run_end', done=0, failed=0, cancelled=True, exit_code=130)
        sys.exit(130)
"""


def test_cancel_button_asks_child_to_stop(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, CANCELLABLE)
    panel.start_run(str(tmp_path), [])
    try:
        qtbot.waitUntil(lambda: panel.model.total == 6, timeout=WAIT_MS)
        with qtbot.waitSignal(panel.runFinished, timeout=WAIT_MS):
            panel.cancel_button.click()
        assert panel.model.cancelled and panel.model.exit_code == 130
        assert "ancel" in panel.status_label.text()
    finally:
        _stop(qtbot, panel)


def _never_asked() -> bool:
    raise AssertionError("should not have asked")


def test_close_while_idle_needs_no_confirmation(qtbot, fake_command):
    panel = make_panel(qtbot, fake_command, "pass", confirm_cancel=_never_asked)
    assert panel.confirm_close() is True


def test_close_while_running_declined_keeps_running(qtbot, tmp_path, fake_command):
    asked = []
    panel = make_panel(qtbot, fake_command, SLEEPER,
                       confirm_cancel=lambda: asked.append(1) or False)
    panel.start_run(str(tmp_path), [])
    try:
        qtbot.waitUntil(panel.is_running, timeout=WAIT_MS)
        assert panel.confirm_close() is False
        assert asked == [1] and panel.is_running()
    finally:
        _stop(qtbot, panel)


def test_close_while_running_confirmed_cancels_and_kills(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, SLEEPER, confirm_cancel=lambda: True)
    panel.start_run(str(tmp_path), [])
    try:
        qtbot.waitUntil(panel.is_running, timeout=WAIT_MS)
        assert panel.confirm_close() is True
        assert not panel.is_running()
    finally:
        _stop(qtbot, panel)


def test_summary_appears_at_run_end_before_process_exits(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, """
import json, time
print(json.dumps({'event': 'run_end', 'done': 2, 'failed': 0, 'cancelled': False,
                  'exit_code': 0}), flush=True)
time.sleep(60)  # lingers after run_end
""")
    fired = []
    panel.runFinished.connect(lambda: fired.append(1))
    panel.start_run(str(tmp_path), [])
    try:
        qtbot.waitUntil(lambda: not panel.review_button.isHidden(), timeout=WAIT_MS)
        assert panel.is_running()  # still counts as running until the process exits
        assert "2 done" in panel.summary_label.text()
    finally:
        _stop(qtbot, panel)
    qtbot.wait(200)
    assert fired == [1]  # the process exit afterwards did not fire it again


def test_summary_fires_once_on_normal_exit(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, SCRIPTED_RUN)
    fired = []
    panel.runFinished.connect(lambda: fired.append(1))
    with qtbot.waitSignal(panel.runFinished, timeout=WAIT_MS):
        panel.start_run(str(tmp_path), [])
    qtbot.waitUntil(lambda: not panel.is_running(), timeout=WAIT_MS)
    qtbot.wait(200)
    assert fired == [1]


def test_failed_to_start_logs_real_error(qtbot, tmp_path):
    panel = RunPanel(command_factory=lambda d, a: (str(tmp_path / "missing.exe"), []))
    qtbot.addWidget(panel)
    with qtbot.waitSignal(panel.runFinished, timeout=WAIT_MS):
        panel.start_run(str(tmp_path), [])
    log = panel.log_view.toPlainText()
    assert "Could not start" in log and "unexpectedly" not in log
    assert not panel.review_button.isHidden()


def test_garbage_lines_noted_in_log(qtbot, tmp_path, fake_command):
    panel = make_panel(qtbot, fake_command, """
import json
print('not json', flush=True)
print(json.dumps({'event': 'run_end', 'done': 0, 'failed': 0, 'cancelled': False,
                  'exit_code': 0}), flush=True)
""")
    with qtbot.waitSignal(panel.runFinished, timeout=WAIT_MS):
        panel.start_run(str(tmp_path), [])
    assert "1 unreadable" in panel.log_view.toPlainText()
