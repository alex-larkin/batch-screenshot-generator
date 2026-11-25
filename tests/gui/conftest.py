# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""GUI test setup: Qt runs headless, and no test may touch the real settings file."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # before any Qt import

import sys  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture()
def fake_command(tmp_path):
    """Make a Worker/RunPanel command_factory that runs a tiny Python script, not the engine.

    Usage: Worker(command_factory=fake_command("print('hi')"))."""
    counter = [0]

    def make(body: str):
        counter[0] += 1
        script = tmp_path / f"fake_child_{counter[0]}.py"
        script.write_text(body, encoding="utf-8")
        return lambda project_dir, args: (sys.executable, [str(script)])

    return make
