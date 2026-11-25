# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import logging

import pytest

from bsg.capture import CaptureError, capture_screen
from bsg.config import AppSpec, ScreenSpec
from bsg.device import AdbError
from bsg.steps import StepError

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-image-data"
DUMP = '<hierarchy rotation="0"><node text="" bounds="[0,0][1080,2400]"/></hierarchy>'
APP = AppSpec(code="qxh", order=1, name="QXH", package="org.example.qxh", apk="x.apk",
              scheme="demo")


class FakeAdb:
    def __init__(self, screencap=PNG, dumpsys="", clear_result="Success", grant_fails=()):
        self.calls = []
        self.clear_result = clear_result
        self.grant_fails = grant_fails
        self.screencap = screencap
        self.dumpsys = dumpsys

    def shell(self, *args, timeout=None):
        self.calls.append(("shell", args))
        if args[:2] == ("dumpsys", "package"):
            return self.dumpsys
        if args[:2] == ("pm", "clear"):
            return self.clear_result
        if args[:2] == ("pm", "grant") and args[3] in self.grant_fails:
            raise AdbError("grant failed")
        return ""

    def exec_out(self, *args):
        self.calls.append(("exec_out", args))
        return self.screencap


class FakeDriver:
    def __init__(self, adb, dump=DUMP):
        self.adb = adb
        self._dump = dump

    def dump(self):
        self.adb.calls.append(("dump", ()))
        return self._dump

    def shell(self, *args):
        return self.adb.shell(*args)

    def click(self, x, y):
        self.adb.calls.append(("click", (x, y)))

    def long_click(self, x, y): ...
    def swipe(self, x1, y1, x2, y2, duration): ...

    def press(self, key):
        self.adb.calls.append(("press", key))

    def screen(self):
        return (1080, 2400)


def _run(tmp_path, adb, driver, steps, **kw):
    capture_screen(adb, driver, APP, ScreenSpec("home", steps), tmp_path / "out" / "raw.png",
                   tmp_path / "out" / "raw.xml", tmp_path / "fail", 420, 420,
                   sleep=lambda s: None, device="phone", **kw)


def test_capture_writes_png_and_dump(tmp_path):
    adb = FakeAdb()
    _run(tmp_path, adb, FakeDriver(adb), [{"deep_link": "{scheme}://GEN.1"}])
    assert (tmp_path / "out" / "raw.png").read_bytes() == PNG
    assert (tmp_path / "out" / "raw.xml").read_text(encoding="utf-8") == DUMP
    assert not (tmp_path / "fail").exists()
    assert not list((tmp_path / "out").glob("*.tmp"))


def test_capture_call_order(tmp_path):
    adb = FakeAdb()

    def sleep(seconds):
        adb.calls.append(("sleep", seconds))

    capture_screen(adb, FakeDriver(adb), APP, ScreenSpec("home", [{"deep_link": "{scheme}://G"}]),
                   tmp_path / "raw.png", tmp_path / "raw.xml", tmp_path / "fail", 420, 420,
                   sleep=sleep, device="phone")
    calls = adb.calls
    clear = calls.index(("shell", ("pm", "clear", "org.example.qxh")))
    step = next(i for i, c in enumerate(calls) if c[0] == "shell" and c[1][:1] == ("am",))
    settle = calls.index(("sleep", 1.0))
    dump = calls.index(("dump", ()))
    cap = calls.index(("exec_out", ("screencap", "-p")))
    assert clear < step < settle < dump < cap


def test_permissions_regranted_after_clear(tmp_path):
    dumpsys = ("    declared permissions:\n"
               "      org.example.qxh.PRIVATE: prot=signature, INSTALLED\n"
               "    requested permissions:\n"
               "      android.permission.INTERNET: restricted=false\n"
               "      android.permission.POST_NOTIFICATIONS: restricted=false\n"
               "    install permissions:\n"
               "      android.permission.INTERNET: granted=true\n"
               "      android.permission.WAKE_LOCK: granted=true\n"
               "    User 0: ceDataInode=1\n"
               "      gids=[3003]\n"
               "      runtime permissions:\n"
               "        android.permission.POST_NOTIFICATIONS: granted=true, flags=[ USER_SET]\n"
               "        android.permission.CAMERA: granted=false, flags=[ ]\n"
               "        android.permission.READ_EXTERNAL_STORAGE: granted=true, flags=[ ]\n"
               "    enabledComponents:\n"
               "      org.example.qxh.Foo: granted=true\n")
    adb = FakeAdb(dumpsys=dumpsys)
    _run(tmp_path, adb, FakeDriver(adb), [])
    shells = [c[1] for c in adb.calls if c[0] == "shell"]
    clear = shells.index(("pm", "clear", "org.example.qxh"))
    grants = [c for c in shells if c[:2] == ("pm", "grant")]
    assert [g[3] for g in grants] == ["android.permission.POST_NOTIFICATIONS",
                                      "android.permission.READ_EXTERNAL_STORAGE"]
    assert all(shells.index(g) > clear for g in grants)


def test_capture_failure_saves_failure_files_and_raises(tmp_path):
    adb = FakeAdb()
    # tap on an element that never appears -> StepError
    steps = [{"tap": {"id": "nope", "timeout": 0}}]
    with pytest.raises(CaptureError) as info:
        _run(tmp_path, adb, FakeDriver(adb), steps)
    assert isinstance(info.value.__cause__, StepError)
    assert "qxh" in str(info.value) and "home" in str(info.value)
    assert (tmp_path / "fail" / "phone-org.example.qxh-home.png").read_bytes() == PNG
    assert (tmp_path / "fail" / "phone-org.example.qxh-home.xml").read_text(encoding="utf-8") == DUMP
    assert not (tmp_path / "out" / "raw.png").exists()


def test_non_png_screencap_raises(tmp_path):
    adb = FakeAdb(screencap=b"not a png")
    with pytest.raises(CaptureError):
        _run(tmp_path, adb, FakeDriver(adb), [])
    assert not (tmp_path / "out" / "raw.png").exists()


def test_failure_file_errors_do_not_mask_original(tmp_path):
    adb = FakeAdb()
    blocker = tmp_path / "fail"
    blocker.write_text("a file where the folder should be")
    with pytest.raises(CaptureError) as info:
        _run(tmp_path, adb, FakeDriver(adb), [{"tap": {"id": "nope", "timeout": 0}}])
    assert isinstance(info.value.__cause__, StepError)


def test_grant_failure_does_not_stop_capture(tmp_path):
    dumpsys = ("      runtime permissions:\n"
               "        android.permission.POST_NOTIFICATIONS: granted=true\n"
               "        android.permission.READ_EXTERNAL_STORAGE: granted=true\n")
    adb = FakeAdb(dumpsys=dumpsys, grant_fails=("android.permission.POST_NOTIFICATIONS",))
    _run(tmp_path, adb, FakeDriver(adb), [])
    assert (tmp_path / "out" / "raw.png").read_bytes() == PNG
    assert (tmp_path / "out" / "raw.xml").read_text(encoding="utf-8") == DUMP
    assert ("shell", ("pm", "grant", "org.example.qxh",
                      "android.permission.READ_EXTERNAL_STORAGE")) in adb.calls


def test_clear_not_successful_raises(tmp_path):
    adb = FakeAdb(clear_result="Failed")
    with pytest.raises(CaptureError) as info:
        _run(tmp_path, adb, FakeDriver(adb), [])
    assert "clear" in str(info.value).lower()
    assert (tmp_path / "fail" / "phone-org.example.qxh-home.png").exists()
    assert not (tmp_path / "out" / "raw.png").exists()


# ---------------------------------------------------------------- final fix wave

def test_capture_survives_a_transient_dropbox_lock(tmp_path, locked_replace):
    adb = FakeAdb()
    calls = locked_replace(2)
    _run(tmp_path, adb, FakeDriver(adb), [])
    assert (tmp_path / "out" / "raw.png").read_bytes() == PNG
    assert len(calls) == 4


def test_failed_capture_logs_failed_line(tmp_path, caplog):
    adb = FakeAdb(screencap=b"not a png")
    with caplog.at_level(logging.INFO, logger="bsg"):
        with pytest.raises(CaptureError):
            _run(tmp_path, adb, FakeDriver(adb), [])
    messages = [r.getMessage() for r in caplog.records]
    assert "Starting capture of qxh / home" in messages
    assert any(m.startswith("Failed capture of qxh / home") for m in messages)
    assert "Completed capture of qxh / home" not in messages
