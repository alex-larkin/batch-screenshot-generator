# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def sleeper():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        yield proc
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_work_area_height_is_positive_int():
    from bsg.winwindow import work_area_height
    h = work_area_height()
    assert isinstance(h, int) and h > 0


def test_process_tree_includes_self_and_child(sleeper):
    from bsg.winwindow import _process_tree
    tree = _process_tree(os.getpid())
    assert os.getpid() in tree and sleeper.pid in tree


def test_send_to_back_pid_without_windows_returns_zero(sleeper):
    from bsg.winwindow import send_process_windows_to_back
    assert send_process_windows_to_back(sleeper.pid) == 0
