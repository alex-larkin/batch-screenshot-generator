# Written by Claude (Claude Opus 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Tests for bsg.fsutil.atomic_write_bytes (Dropbox-style transient locks)."""

import os

import pytest

from bsg import fsutil


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    sleeps = []
    monkeypatch.setattr(fsutil, "_sleep", sleeps.append)
    return sleeps


def _flaky_replace(monkeypatch, failures, exc_factory):
    real = os.replace
    calls = []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) <= failures:
            raise exc_factory()
        return real(src, dst)

    monkeypatch.setattr(fsutil.os, "replace", replace)
    return calls


def test_writes_atomically_and_creates_folder(tmp_path):
    dest = tmp_path / "sub" / "f.bin"
    fsutil.atomic_write_bytes(dest, b"abc")
    assert dest.read_bytes() == b"abc"
    assert not list(dest.parent.glob("*.tmp"))


def test_retries_permission_error_then_succeeds(tmp_path, monkeypatch, no_sleep):
    calls = _flaky_replace(monkeypatch, 3, lambda: PermissionError(13, "locked"))
    dest = tmp_path / "f.bin"
    fsutil.atomic_write_bytes(dest, b"new", retries=10, delay=0.2)
    assert dest.read_bytes() == b"new" and len(calls) == 4
    assert no_sleep == [0.2, 0.2, 0.2]
    assert not list(tmp_path.glob("*.tmp"))


def test_retries_sharing_violation_winerror_32(tmp_path, monkeypatch):
    def sharing():
        e = OSError(22, "in use by another process")
        e.winerror = 32
        return e

    _flaky_replace(monkeypatch, 2, sharing)
    fsutil.atomic_write_bytes(tmp_path / "f.bin", b"x")
    assert (tmp_path / "f.bin").read_bytes() == b"x"


def test_gives_up_after_retries_and_cleans_temp(tmp_path, monkeypatch):
    dest = tmp_path / "f.bin"
    dest.write_bytes(b"old")
    calls = _flaky_replace(monkeypatch, 99, lambda: PermissionError(13, "locked"))
    with pytest.raises(PermissionError):
        fsutil.atomic_write_bytes(dest, b"new", retries=4)
    assert len(calls) == 5
    assert dest.read_bytes() == b"old"
    assert not list(tmp_path.glob("*.tmp"))


def test_other_os_errors_are_not_retried(tmp_path, monkeypatch):
    calls = _flaky_replace(monkeypatch, 99, lambda: FileNotFoundError(2, "gone"))
    with pytest.raises(FileNotFoundError):
        fsutil.atomic_write_bytes(tmp_path / "f.bin", b"x")
    assert len(calls) == 1
    assert not list(tmp_path.glob("*.tmp"))
