# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""ProgressModel: pure parsing of --json-progress lines into counts and status text."""

import json

from bsg.gui.progress_model import ProgressModel, format_elapsed


def ev(**kw) -> str:
    return json.dumps(kw)


def test_parser_skips_garbage_lines():
    m = ProgressModel()
    for line in ["", "hello", "{not json", "[1, 2]", "42", '{"no_event": 1}']:
        assert m.feed(line) == []
    assert m.garbage == 6
    assert m.total == 0 and m.done == 0 and not m.finished
    m.feed(ev(event="run_start", captures=1, shots=1))
    assert m.total == 2  # still parsing after garbage


def test_phase_event_sets_busy():
    m = ProgressModel()
    m.feed(ev(event="phase", phase="resolving_apks"))
    assert m.busy and "APK" in m.status_text
    m.feed(ev(event="run_start", captures=2, shots=2))
    m.feed(ev(event="phase", phase="emulator_booting", elapsed_s=12))
    assert m.busy and "12" in m.status_text
    m.feed(ev(event="phase", phase="installing", app="en", device="phone"))
    assert m.busy and "en" in m.status_text and "phone" in m.status_text
    m.feed(ev(event="capture", app="en", device="phone", screen="home", status="ok"))
    assert not m.busy and m.done == 1
    m.feed(ev(event="phase", phase="composing"))
    assert m.busy
    m.feed(ev(event="phase", phase="something_new"))  # unknown phases still show something
    assert m.busy and m.status_text


def test_counts_advance_bar():
    m = ProgressModel()
    m.feed(ev(event="run_start", captures=2, shots=2))
    assert m.total == 4 and m.completed == 0
    m.feed(ev(event="capture", app="a", device="d", screen="s", status="ok"))
    m.feed(ev(event="capture", app="a", device="d", screen="s2", status="failed", error="boom"))
    m.feed(ev(event="shot", set="x", app="a", device="d", nn=1, status="ok", path="p"))
    assert (m.done, m.failed, m.completed) == (2, 1, 3)
    assert "2 of 4" in m.status_text and "1 failed" in m.status_text
    m.feed(ev(event="warning", message="careful"))
    assert m.warnings == 1


def test_changes_carry_log_text():
    m = ProgressModel()
    changes = m.feed(ev(event="capture", app="a", device="d", screen="s", status="failed",
                        error="boom"))
    assert any(c.kind == "log" and "boom" in c.text for c in changes)


def test_run_end_error_shown():
    m = ProgressModel()
    m.feed(ev(event="run_start", captures=1, shots=0))
    changes = m.feed(ev(event="run_end", done=0, failed=0, cancelled=False, exit_code=2,
                        error="bad project.yaml"))
    assert m.finished and m.exit_code == 2 and m.error == "bad project.yaml"
    assert "bad project.yaml" in m.status_text
    assert any(c.kind == "finished" for c in changes)


def test_run_end_cancelled_and_ok():
    m = ProgressModel()
    m.feed(ev(event="run_end", done=1, failed=0, cancelled=True, exit_code=130))
    assert m.finished and m.cancelled and "ancel" in m.status_text and m.done == 1
    ok = ProgressModel()
    ok.feed(ev(event="run_end", done=3, failed=0, cancelled=False, exit_code=0))
    assert ok.finished and not ok.cancelled and ok.error == "" and ok.done == 3


def test_process_exit_without_run_end_marks_failed():
    m = ProgressModel()
    m.feed(ev(event="run_start", captures=1, shots=1))
    changes = m.process_exited(1)
    assert m.finished and m.exit_code == 1 and m.error and m.crashed
    assert any(c.kind == "finished" for c in changes)


def test_process_exit_after_run_end_changes_nothing():
    m = ProgressModel()
    m.feed(ev(event="run_end", done=1, failed=0, cancelled=False, exit_code=0))
    assert m.process_exited(0) == []
    assert not m.crashed and m.error == ""


def test_exactly_one_run_end_counts():
    m = ProgressModel()
    m.feed(ev(event="run_end", done=1, failed=0, cancelled=False, exit_code=0))
    assert m.feed(ev(event="run_end", done=9, failed=9, cancelled=False, exit_code=1)) == []
    assert m.done == 1


def test_malformed_fields_do_not_raise():
    m = ProgressModel()
    m.feed(ev(event="run_start", captures="x", shots=None))
    m.feed(ev(event="run_end", done="many", failed=[], exit_code="?"))
    assert m.garbage == 2


def test_format_elapsed():
    assert format_elapsed(0) == "0:00"
    assert format_elapsed(65) == "1:05"
    assert format_elapsed(3725) == "1:02:05"


def test_counts_do_not_overwrite_phase_text_while_busy():
    m = ProgressModel()
    m.feed(ev(event="phase", phase="emulator_starting"))
    m.feed(ev(event="run_start", captures=1, shots=1))
    assert m.busy and "emulator" in m.status_text.lower()
    m.feed(ev(event="capture", app="a", device="d", screen="s", status="ok"))
    assert "1 of 2" in m.status_text


def test_infinity_is_garbage_not_a_crash():
    m = ProgressModel()
    assert m.feed('{"event": "run_start", "captures": Infinity, "shots": 1}') == []
    assert m.garbage == 1 and m.total == 0


def test_garbage_count_logged_at_run_end():
    m = ProgressModel()
    m.feed("junk")
    m.feed("more junk")
    changes = m.feed(ev(event="run_end", done=0, failed=0, cancelled=False, exit_code=0))
    assert m.garbage == 2
    assert any(c.kind == "log" and "2" in c.text and "unreadable" in c.text for c in changes)
    quiet = ProgressModel()
    changes = quiet.feed(ev(event="run_end", done=0, failed=0, cancelled=False, exit_code=0))
    assert not any("unreadable" in c.text for c in changes)


def test_start_error_replaces_generic_crash_text():
    m = ProgressModel()
    changes = m.process_exited(-1, "no such program")
    assert m.error == "no such program" and m.crashed
    assert not any("unexpectedly" in c.text for c in changes)
