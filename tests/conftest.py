# Written by Claude (Claude Opus 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Shared fixtures, including `env`: a tiny synthetic project plus a fake emulator."""

import os

import pytest

from bsg import fsutil
from pipeline_fakes import Env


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


@pytest.fixture()
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture()
def cached_apk_reads(env):
    """Like the real scanner, record each APK read in the manifest's apk_cache (the fake
    one does not), since the review reads APK identity from that cache only."""
    real = env.apk_scanner

    def scanner(folder, aapt2, timeout, cache=None):
        groups, skipped = real(folder, aapt2, timeout, cache)
        for infos in groups.values():
            for i in infos:
                st = i.path.stat()
                cache[str(i.path)] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
                                      "package": i.package, "version_code": i.version_code,
                                      "version_name": i.version_name, "schemes": i.schemes}
        return groups, skipped

    env.apk_scanner = scanner
