# Written by Claude (Claude Opus 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Shared fixtures."""

import os

import pytest

from bsg import fsutil


@pytest.fixture()
def locked_replace(monkeypatch):
    """Make the next N os.replace calls fail as a Dropbox lock would (PermissionError).

    Usage: locked_replace(2) -> the first two replaces fail, later ones succeed.
    Retry sleeps are skipped. Returns the list of replace destinations attempted.
    """
    real = os.replace
    state = {"left": 0}
    calls = []
    monkeypatch.setattr(fsutil, "_sleep", lambda s: None)

    def replace(src, dst):
        calls.append(dst)
        if state["left"] > 0:
            state["left"] -= 1
            raise PermissionError(13, "The process cannot access the file", str(dst))
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)

    def arm(n):
        state["left"] = n
        return calls

    return arm
