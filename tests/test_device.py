# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import logging
import subprocess
import tempfile
from pathlib import Path

import pytest

from bsg.config import DeviceSpec
from bsg.device import (Adb, AdbError, AdbTimeout, EmulatorExited, EmulatorSession,
                        parse_demo_mobile_state, prep_commands)
from bsg.settings import Settings

ADB = Path("adb.exe")

BASE = [
    ["settings", "put", "global", "window_animation_scale", "0"],
    ["settings", "put", "global", "transition_animation_scale", "0"],
    ["settings", "put", "global", "animator_duration_scale", "0"],
    ["settings", "put", "global", "sysui_demo_allowed", "1"],
    ["cmd", "connectivity", "airplane-mode", "disable"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "exit"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "enter"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "clock",
     "-e", "hhmm", "1000"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "battery",
     "-e", "level", "100", "-e", "plugged", "false"],
    ["settings", "delete", "secure", "icon_blacklist"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "network",
     "-e", "wifi", "hide", "-e", "mobile", "show", "-e", "slot", "0",
     "-e", "datatype", "4g", "-e", "level", "4", "-e", "fully", "true"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command",
     "notifications", "-e", "visible", "false"],
    ["settings", "put", "secure", "immersive_mode_confirmations", "confirmed"],
    ["settings", "put", "system", "font_scale", "1.0"],
    ["settings", "put", "system", "accelerometer_rotation", "0"],
]


def _rot(r):
    return ["settings", "put", "system", "user_rotation", r]


def test_prep_commands_exact():
    assert prep_commands("portrait", False) == BASE + [_rot("0")]
    assert prep_commands("portrait", True) == BASE + [_rot("1")]
    assert prep_commands("landscape", True) == BASE + [_rot("0")]
    assert prep_commands("landscape", False) == BASE + [_rot("1")]


def _net(*args):
    return ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "network",
            *args]


def test_prep_commands_network_variants():
    i = BASE.index(_net("-e", "wifi", "hide", "-e", "mobile", "show", "-e", "slot", "0",
                        "-e", "datatype", "4g", "-e", "level", "4", "-e", "fully", "true"))
    def with_net(cmd):
        return BASE[:i] + [cmd] + BASE[i + 1:] + [_rot("0")]
    assert prep_commands("portrait", False, network="wifi") == with_net(
        _net("-e", "wifi", "show", "-e", "level", "4", "-e", "fully", "true",
             "-e", "mobile", "hide", "-e", "slot", "0"))
    assert prep_commands("portrait", False, network="both", data_type="lte") == with_net(
        _net("-e", "wifi", "show", "-e", "level", "4", "-e", "fully", "true",
             "-e", "mobile", "show", "-e", "slot", "0", "-e", "datatype", "lte",
             "-e", "level", "4", "-e", "fully", "true"))
    assert prep_commands("portrait", False, network="data", data_type="5g") == with_net(
        _net("-e", "wifi", "hide", "-e", "mobile", "show", "-e", "slot", "0",
             "-e", "datatype", "5g", "-e", "level", "4", "-e", "fully", "true"))


def test_mobile_icon_always_targets_slot_zero():
    """A slot-less `mobile show` is ignored on Android 16 (the real SIM icon, with a
    "3G" badge and live bars, appears instead of the demo one)."""
    for network in ("data", "wifi", "both", "none", "4g_overlay"):
        net = next(c for c in prep_commands("portrait", False, network)
                   if "network" in c)
        assert net[net.index("slot") - 1:net.index("slot") + 2] == ["-e", "slot", "0"]


BLACKLIST_PUT = ["settings", "put", "secure", "icon_blacklist", "mobile,satellite,wifi,airplane"]
BLACKLIST_DELETE = ["settings", "delete", "secure", "icon_blacklist"]
AIRPLANE_ON = ["cmd", "connectivity", "airplane-mode", "enable"]
AIRPLANE_OFF = ["cmd", "connectivity", "airplane-mode", "disable"]


def test_prep_commands_none_hides_the_network_icons():
    """Task 7c: `none` hides the mobile, satellite, Wi-Fi and airplane slots with the
    persistent icon_blacklist setting, and hides both demo icons for older Androids."""
    cmds = prep_commands("portrait", False, network="none", data_type="lte")
    assert BLACKLIST_PUT in cmds and BLACKLIST_DELETE not in cmds
    net = [c for c in cmds if "network" in c]
    assert net == [_net("-e", "wifi", "hide", "-e", "mobile", "hide", "-e", "slot", "0")]
    assert cmds.index(BLACKLIST_PUT) == cmds.index(net[0]) - 1
    # everything else is the same as for `data`, apart from airplane mode
    data = prep_commands("portrait", False, network="data")
    rest = [c for c in cmds if c not in (BLACKLIST_PUT, net[0], AIRPLANE_ON)]
    assert rest == [c for c in data
                    if c not in (BLACKLIST_DELETE, AIRPLANE_OFF) and "network" not in c]


def test_hidden_network_icons_turn_airplane_mode_on():
    """15 Dec: with the mobile icon hidden, demo mode's satellite repository shows a
    "satellite available" icon about 10 s later, in demo views that ignore icon_blacklist.
    Real airplane mode is the only thing that suppresses it (its own icon is blacklisted).
    The setting persists on the AVD, so every other choice turns it off again."""
    for network in ("none", "4g_overlay"):
        cmds = prep_commands("portrait", False, network=network)
        assert AIRPLANE_ON in cmds and AIRPLANE_OFF not in cmds
        assert cmds.index(AIRPLANE_ON) < cmds.index(
            ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "enter"])
    for network in ("data", "wifi", "both"):
        cmds = prep_commands("portrait", False, network=network)
        assert AIRPLANE_OFF in cmds and AIRPLANE_ON not in cmds


def test_4g_overlay_captures_exactly_like_none():
    """The 4G icon is added at compose time, so the capture (and its fingerprint) is the
    same as for `none`."""
    for orientation in ("portrait", "landscape"):
        assert (prep_commands(orientation, False, "4g_overlay", "lte")
                == prep_commands(orientation, False, "none", "lte"))


def test_prep_commands_other_networks_first_clear_a_leftover_blacklist():
    for network in ("data", "wifi", "both"):
        cmds = prep_commands("portrait", False, network=network)
        assert BLACKLIST_PUT not in cmds and cmds.count(BLACKLIST_DELETE) == 1
        net = next(i for i, c in enumerate(cmds) if "network" in c)
        assert cmds[net - 1] == BLACKLIST_DELETE


def test_demo_mode_is_reset_before_entering():
    cmds = [c[-1] for c in prep_commands("portrait", False) if c[:2] == ["am", "broadcast"]]
    assert cmds[:2] == ["exit", "enter"]


class FakeRunner:
    def __init__(self, stdout=b"", returncode=0, stderr=b"", exc=None):
        self.calls = []
        self.stdout, self.returncode, self.stderr, self.exc = stdout, returncode, stderr, exc

    def __call__(self, args, timeout):
        self.calls.append((list(args), timeout))
        if self.exc:
            raise self.exc
        return subprocess.CompletedProcess(args, self.returncode, self.stdout, self.stderr)


def test_adb_timeout_raises_adbtimeout():
    r = FakeRunner(exc=subprocess.TimeoutExpired(["adb"], 5))
    with pytest.raises(AdbTimeout):
        Adb(ADB, "emulator-5554", r, 5).shell("wm", "size")
    assert issubclass(AdbTimeout, AdbError)


def test_adb_builds_serial_args():
    r = FakeRunner(stdout=b"Physical size: 1080x2400\r\n")
    out = Adb(ADB, "emulator-5554", r, 7).shell("wm", "size")
    assert r.calls == [([str(ADB), "-s", "emulator-5554", "shell", "wm", "size"], 7)]
    assert out == "Physical size: 1080x2400"


def test_adb_nonzero_exit_raises_with_stderr():
    r = FakeRunner(returncode=1, stderr=b"boom")
    with pytest.raises(AdbError, match="boom"):
        Adb(ADB, "s", r, 5).shell("x")


def test_exec_out_install_devices():
    r = FakeRunner(stdout=b"\x89PNG")
    adb = Adb(ADB, "s", r, 5)
    assert adb.exec_out("screencap", "-p") == b"\x89PNG"
    assert r.calls[0][0] == [str(ADB), "-s", "s", "exec-out", "screencap", "-p"]
    adb.install(Path("a b.apk"))
    assert r.calls[1][0] == [str(ADB), "-s", "s", "install", "-r", "-g", "a b.apk"]
    r2 = FakeRunner(stdout=b"List of devices attached\r\nemulator-5554\tdevice\r\n"
                           b"emulator-5556\toffline\r\n\r\n")
    assert Adb(ADB, "s", r2, 5).devices() == ["emulator-5554", "emulator-5556"]
    assert r2.calls[0][0] == [str(ADB), "devices"]


class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeProc:
    pid = 4242

    def __init__(self, exit_after=None, code=1):
        self.terminated = False
        self.waits = []
        self.exit_after, self.code, self.polls = exit_after, code, 0

    def poll(self):
        """None while running; `code` once poll() has been called `exit_after` times."""
        self.polls += 1
        if self.exit_after is not None and self.polls > self.exit_after:
            return self.code
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        self.waits.append(timeout)


class Scripted:
    """Fake adb. devices: serial -> avd name. boot: outcomes of successive getprop polls
    (b"1", b"0" or "raise"); the last one repeats."""

    def __init__(self, devices, size=b"Physical size: 1080x2400\n",
                 density=b"Physical density: 420\n", boot=(b"1",),
                 kill_fails=False, fail_on=None):
        self.devices = dict(devices)
        self.size, self.density = size, density
        self.boot, self.kill_fails, self.fail_on = list(boot), kill_fails, fail_on
        self.calls, self.timeouts = [], []
        self.polls = 0

    def __call__(self, args, timeout):
        a = [str(x) for x in args]
        self.calls.append(a)
        self.timeouts.append(timeout)
        out, code = b"", 0
        if a[0] == "taskkill":
            pass
        elif a[1:] == ["devices"]:
            out = ("List of devices attached\n" + "".join(
                f"{s}\tdevice\n" for s in self.devices)).encode()
        elif a[1] == "-s":
            s, rest = a[2], a[3:]
            if self.fail_on and self.fail_on in " ".join(rest):
                code = 1
            elif rest[:2] == ["emu", "avd"]:
                out = (self.devices.get(s, "") + "\r\nOK\r\n").encode()
            elif rest[:2] == ["emu", "kill"]:
                code = 1 if self.kill_fails else 0
            elif rest == ["shell", "wm", "size"]:
                out = self.size
            elif rest == ["shell", "wm", "density"]:
                out = self.density
            elif rest == ["shell", "getprop", "sys.boot_completed"]:
                o = self.boot[min(self.polls, len(self.boot) - 1)]
                self.polls += 1
                if o == "raise":
                    raise subprocess.TimeoutExpired(a, timeout)
                out = o
        return subprocess.CompletedProcess(a, code, out, b"err")

    def kills(self):
        return [c[2] for c in self.calls if c[3:5] == ["emu", "kill"]]

    def count(self, *needle):
        """How many adb calls had `needle` as their argv after `-s <serial>`."""
        return sum(1 for c in self.calls if c[3:3 + len(needle)] == list(needle))

    def rotation(self):
        return [c[-1] for c in self.calls if c[-3:-1] == ["system", "user_rotation"]]


PHONE = DeviceSpec("phone", "BSG_Phone_API36", "portrait")
TABLET_P = DeviceSpec("tab", "BSG_Tablet10_API36", "portrait")
TABLET_L = DeviceSpec("tab", "BSG_Tablet10_API36", "landscape")
TAB_SIZE = b"Physical size: 2560x1600\n"


def session(runner, device=PHONE, timeout=300, *, window="normal", avd_home=None,
            work_area=912, back=None, progress=None, exit_after=None):
    clock = Clock()
    procs = []

    def popen(args, **popen_kw):
        p = FakeProc(exit_after)
        p.args = args
        p.kwargs = popen_kw
        procs.append(p)
        return p

    s = Settings(sdk_root=Path("C:/none"), projects_dir=Path("."), boot_timeout_s=timeout,
                 emulator_window=window)
    sess = EmulatorSession(s, device, runner, adb_path=ADB, emulator_path=Path("emu.exe"),
                           popen=popen, sleep=clock.sleep, clock=clock.monotonic,
                           avd_home=avd_home or Path(tempfile.mkdtemp()),
                           work_area_height=lambda: work_area,
                           send_to_back=back or (lambda pid: 1), progress=progress)
    return sess, procs


def test_session_reuses_running_emulator_and_does_not_kill_it():
    r = Scripted({"emulator-5554": "BSG_Phone_API36"})
    sess, procs = session(r)
    with sess:
        assert sess.serial == "emulator-5554"
        assert sess.density == 420
        assert sess.screen == (1080, 2400)
    assert procs == [] and r.kills() == []


def test_other_avd_running_starts_new_on_next_port_and_kills_only_it():
    r = Scripted({"emulator-5554": "BSG_Tablet10_API36"})
    sess, procs = session(r)
    with sess:
        assert sess.serial == "emulator-5556"
        assert procs[0].args == [
            "emu.exe", "-avd", "BSG_Phone_API36", "-no-snapshot-save",
            "-no-boot-anim", "-port", "5556"]
    assert r.kills() == ["emulator-5556"]


def test_port_skips_all_busy_ports():
    r = Scripted({"emulator-5554": "X", "emulator-5556": "Y"})
    sess, procs = session(r)
    with sess:
        assert sess.serial == "emulator-5558"
    assert r.kills() == ["emulator-5558"]


def test_boot_timeout_raises_and_kills_started_emulator():
    r = Scripted({}, boot=(b"0",))
    sess, procs = session(r, timeout=10)
    with pytest.raises(AdbTimeout):
        sess.__enter__()
    assert r.kills() == ["emulator-5554"]


def test_boot_wait_for_device_gets_remaining_budget():
    r = Scripted({}, boot=(b"1",))
    sess, _ = session(r, timeout=120)
    with sess:
        pass
    wait = [t for c, t in zip(r.calls, r.timeouts) if "wait-for-device" in c]
    assert wait and wait[0] <= 120


def test_kill_failure_falls_back_to_taskkill_tree_and_wait():
    r = Scripted({}, boot=(b"0",), kill_fails=True)
    sess, procs = session(r, timeout=4)
    with pytest.raises(AdbTimeout):
        sess.__enter__()
    tk = [c for c in r.calls if c[0] == "taskkill"]
    assert tk == [["taskkill", "/PID", "4242", "/T", "/F"]]
    assert procs[0].waits == [10]


def test_exit_never_raises_when_everything_fails(caplog):
    r = Scripted({}, kill_fails=True)
    sess, procs = session(r)
    sess.__enter__()

    def boom(*a, **k):
        raise OSError("no taskkill")

    sess.runner = boom
    sess.adb.runner = boom
    with caplog.at_level(logging.WARNING):
        sess.__exit__(None, None, None)
    assert caplog.records


def test_transient_poll_failure_does_not_abort_boot():
    r = Scripted({}, boot=("raise", b"", b"1"))
    sess, _ = session(r)
    with sess:
        assert sess.screen == (1080, 2400)
    assert r.kills() == ["emulator-5554"]


def test_prepare_failure_kills_started_emulator():
    r = Scripted({}, fail_on="font_scale")
    sess, _ = session(r)
    with pytest.raises(AdbError):
        sess.__enter__()
    assert r.kills() == ["emulator-5554"]


def test_prepare_failure_on_reused_emulator_does_not_kill():
    r = Scripted({"emulator-5554": "BSG_Phone_API36"}, fail_on="font_scale")
    sess, _ = session(r)
    with pytest.raises(AdbError):
        sess.__enter__()
    assert r.kills() == []


def test_reuse_waits_for_boot_before_reading_size():
    r = Scripted({"emulator-5554": "BSG_Phone_API36"}, boot=(b"0", b"1"))
    sess, _ = session(r)
    with sess:
        pass
    idx = lambda needle: next(i for i, c in enumerate(r.calls) if needle in c)
    assert idx("sys.boot_completed") < idx("size")


def test_tablet_portrait_screen_and_rotation():
    r = Scripted({"emulator-5554": "BSG_Tablet10_API36"}, size=TAB_SIZE,
                 density=b"Physical density: 320\n")
    sess, _ = session(r, TABLET_P)
    with sess:
        assert sess.screen == (1600, 2560)
        assert sess.density == 320
    assert r.rotation() == ["1"]


def test_tablet_landscape_screen_and_rotation():
    r = Scripted({"emulator-5554": "BSG_Tablet10_API36"}, size=TAB_SIZE)
    sess, _ = session(r, TABLET_L)
    with sess:
        assert sess.screen == (2560, 1600)
    assert r.rotation() == ["0"]


def test_override_size_and_density_preferred():
    r = Scripted({"emulator-5554": "BSG_Phone_API36"},
                 size=b"Physical size: 1080x2400\nOverride size: 720x1600\n",
                 density=b"Physical density: 420\nOverride density: 280\n")
    sess, _ = session(r)
    with sess:
        assert sess.screen == (720, 1600) and sess.density == 280


def _pair(caplog):
    msgs = [x.getMessage() for x in caplog.records]
    return (sum(m.startswith("Starting") for m in msgs),
            sum(m.startswith("Completed") for m in msgs))


def test_starting_completed_logged_on_reuse_and_failure(caplog):
    with caplog.at_level(logging.INFO):
        r = Scripted({"emulator-5554": "BSG_Phone_API36"})
        with session(r)[0]:
            pass
        assert _pair(caplog) == (1, 1)
        caplog.clear()
        r = Scripted({"emulator-5554": "BSG_Phone_API36"}, fail_on="font_scale")
        with pytest.raises(AdbError):
            session(r)[0].__enter__()
        assert _pair(caplog) == (1, 1)


def test_install_uses_long_timeout():
    r = FakeRunner()
    Adb(ADB, "s", r, 60).install(Path("a.apk"))
    assert r.calls[0][1] == 300


# --- emulator window placement (Task 11b) ---

def _ini(tmp_path, avd=PHONE.avd):
    return tmp_path / f"{avd}.avd" / "emulator-user.ini"


def test_hidden_adds_no_window_and_writes_no_ini(tmp_path):
    calls = []
    sess, procs = session(Scripted({}), window="hidden", avd_home=tmp_path,
                          back=lambda pid: calls.append(pid) or 1)
    with sess:
        pass
    assert "-no-window" in procs[0].args
    assert not _ini(tmp_path).exists()
    assert calls == []


@pytest.mark.parametrize("mode", ["normal", "background"])
def test_visible_modes_omit_no_window_and_write_ini(tmp_path, mode):
    _ini(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    sess, procs = session(Scripted({}), window=mode, avd_home=tmp_path)
    with sess:
        pass
    assert "-no-window" not in procs[0].args
    lines = _ini(tmp_path).read_text(encoding="utf-8").splitlines()
    assert "window.x = 0" in lines
    assert "window.y = 114" in lines
    assert "window.scale = 0.285" in lines


def test_ini_preserves_other_keys_and_replaces_ours(tmp_path):
    ini = _ini(tmp_path)
    ini.parent.mkdir(parents=True)
    ini.write_text("window.x = 5\nwindow.y = 6\nwindow.scale = 1.0\n"
                   "posture = 1\nuuid = abc\n", encoding="utf-8")
    sess, _ = session(Scripted({}), avd_home=tmp_path)
    with sess:
        pass
    lines = ini.read_text(encoding="utf-8").splitlines()
    assert "posture = 1" in lines and "uuid = abc" in lines
    assert sorted(ln.split(" = ")[0] for ln in lines if ln.startswith("window.")) == [
        "window.scale", "window.x", "window.y"]
    assert "window.y = 114" in lines and "window.x = 0" in lines


def test_landscape_device_uses_shorter_side_for_height(tmp_path):
    cfg = tmp_path / f"{TABLET_L.avd}.avd" / "config.ini"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("hw.lcd.width = 2560\nhw.lcd.height = 1600\n", encoding="utf-8")
    sess, _ = session(Scripted({}), device=TABLET_L, avd_home=tmp_path)
    with sess:
        pass
    lines = _ini(tmp_path, TABLET_L.avd).read_text(encoding="utf-8").splitlines()
    assert "window.scale = 0.427" in lines  # 684 / 1600 = 0.4275 (rounded)


def test_scale_has_minimum(tmp_path):
    _ini(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    sess, _ = session(Scripted({}), avd_home=tmp_path, work_area=100)
    with sess:
        pass
    lines = _ini(tmp_path).read_text(encoding="utf-8").splitlines()
    assert "window.scale = 0.1" in lines


def test_avd_home_respects_environment(tmp_path, monkeypatch):
    _ini(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ANDROID_AVD_HOME", str(tmp_path))
    clock = Clock()
    s = Settings(sdk_root=Path("C:/none"), projects_dir=Path("."), emulator_window="normal")
    sess = EmulatorSession(s, PHONE, Scripted({}), adb_path=ADB,
                           emulator_path=Path("emu.exe"), popen=lambda a, **k: FakeProc(),
                           sleep=clock.sleep, clock=clock.monotonic,
                           work_area_height=lambda: 912, send_to_back=lambda pid: 1)
    with sess:
        pass
    assert _ini(tmp_path).exists()


def test_background_sends_during_boot_polling_and_stops_after_first_success():
    results = iter([0, 0, 1])
    calls = []
    runner = Scripted({}, boot=(b"0", b"0", b"0", b"0", b"1"))
    sess, procs = session(
        runner, window="background",
        back=lambda pid: calls.append((pid, runner.polls)) or next(results, 1))
    with sess:
        pass
    assert len(calls) == 3  # two misses, then the hit; never again, not even after boot
    assert all(pid == procs[0].pid for pid, _ in calls)
    assert calls[-1][1] < 5  # the hit happened while still booting


def test_background_no_call_after_boot_once_succeeded():
    calls = []
    sess, _ = session(Scripted({}), window="background",
                      back=lambda pid: calls.append(pid) or 1)
    with sess:
        pass
    assert len(calls) == 1


def test_background_window_never_appears_gets_one_post_boot_attempt():
    calls = []
    runner = Scripted({}, boot=(b"0", b"0", b"1"))
    sess, _ = session(runner, window="background",
                      back=lambda pid: calls.append(runner.polls) or 0)
    with sess:
        pass
    assert len(calls) == 3  # two while booting, then exactly one final attempt
    assert calls[-1] == 3


def test_background_final_attempt_failure_is_one_shot(caplog):
    calls = []

    def boom(pid):
        calls.append(pid)
        raise OSError("nope")
    sess, _ = session(Scripted({}), window="background", back=boom)
    with caplog.at_level(logging.WARNING):
        with sess:
            pass
    assert len(calls) == 1
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("mode", ["normal", "hidden"])
def test_other_modes_never_send_to_back(mode, tmp_path):
    calls = []
    sess, _ = session(Scripted({}), window=mode, avd_home=tmp_path,
                      back=lambda pid: calls.append(pid) or 1)
    with sess:
        pass
    assert calls == []


def test_reused_emulator_gets_no_window_handling(tmp_path):
    calls = []
    sess, procs = session(Scripted({"emulator-5554": PHONE.avd}), window="background",
                          avd_home=tmp_path, back=lambda pid: calls.append(pid) or 1)
    with sess:
        pass
    assert procs == [] and calls == [] and not _ini(tmp_path).exists()


def test_failing_send_to_back_does_not_fail_session(caplog, tmp_path):
    def boom(pid):
        raise OSError("no window")
    sess, _ = session(Scripted({}), window="background", avd_home=tmp_path, back=boom)
    with caplog.at_level(logging.WARNING):
        with sess:
            pass
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_failing_ini_write_does_not_fail_session(caplog, tmp_path):
    (tmp_path / f"{PHONE.avd}.avd").write_text("a file, not a folder")
    sess, _ = session(Scripted({}), window="normal", avd_home=tmp_path)
    with caplog.at_level(logging.WARNING):
        with sess:
            pass
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_missing_avd_folder_is_not_created_and_warns(caplog, tmp_path):
    sess, procs = session(Scripted({}), window="normal", avd_home=tmp_path)
    with caplog.at_level(logging.WARNING):
        with sess:
            pass
    assert not (tmp_path / f"{PHONE.avd}.avd").exists()
    assert any("not found" in r.getMessage() for r in caplog.records)
    assert len(procs) == 1


def test_ini_rewrite_is_lossless_and_matches_bom_key(tmp_path):
    ini = _ini(tmp_path)
    ini.parent.mkdir(parents=True)
    ini.write_bytes(b"\xef\xbb\xbfwindow.x = 5\r\nname = caf\xe9\r\nposture = 1\r\n")
    sess, _ = session(Scripted({}), avd_home=tmp_path)
    with sess:
        pass
    data = ini.read_bytes()
    assert b"name = caf\xe9" in data and b"posture = 1" in data
    assert data.count(b"window.x") == 1
    assert not list(ini.parent.glob("*.tmp"))


def test_session_applies_network_settings_to_prep():
    r = Scripted({"emulator-5554": "BSG_Phone_API36"})
    sess, _ = session(r)
    sess.network, sess.data_type = "wifi", "lte"
    with sess:
        pass
    net = [c for c in r.calls if "network" in c]
    assert len(net) == 1 and net[0][net[0].index("mobile") + 1] == "hide"


def test_session_keyword_args_set_network():
    s = Settings(sdk_root=Path("C:/none"), projects_dir=Path("."))
    sess = EmulatorSession(s, PHONE, network="both", data_type="3g")
    assert (sess.network, sess.data_type) == ("both", "3g")
    sess = EmulatorSession(s, PHONE)
    assert (sess.network, sess.data_type) == ("data", "4g")


# ---------------------------------------------------------------- final fix wave

def test_ini_write_survives_a_transient_dropbox_lock(tmp_path, locked_replace):
    _ini(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    calls = locked_replace(2)
    sess, _ = session(Scripted({}), window="normal", avd_home=tmp_path)
    with sess:
        pass
    assert "window.x = 0" in _ini(tmp_path).read_text(encoding="utf-8").splitlines()
    assert len(calls) == 3


def test_started_emulator_emits_phase_events():
    events = []
    r = Scripted({}, boot=(b"0",) * 8 + (b"1",))  # 8 polls x 2 s of fake time before ready
    sess, _ = session(r, progress=events.append)
    with sess:
        pass
    assert events[0] == {"event": "phase", "phase": "emulator_starting", "device": "phone"}
    assert events[-1] == {"event": "phase", "phase": "emulator_ready", "device": "phone"}
    booting = events[1:-1]
    assert booting and all(e["phase"] == "emulator_booting" and e["device"] == "phone"
                           for e in booting)
    elapsed = [e["elapsed_s"] for e in booting]
    assert elapsed == sorted(elapsed) and elapsed[0] >= 5
    assert all(b - a >= 5 for a, b in zip(elapsed, elapsed[1:]))


def test_reused_emulator_emits_only_ready():
    events = []
    sess, _ = session(Scripted({"emulator-5554": "BSG_Phone_API36"}), progress=events.append)
    with sess:
        pass
    assert events == [{"event": "phase", "phase": "emulator_ready", "device": "phone"}]


def test_wait_for_device_is_sliced_and_reports_each_slice():
    events = []

    class Slow(Scripted):
        slices = 3

        def __call__(self, args, timeout):
            if "wait-for-device" in args and self.slices > 0:
                self.slices -= 1
                self.calls.append([str(x) for x in args])
                self.timeouts.append(timeout)
                self.sess._clock.__self__.t += timeout  # the blocked call used its slice
                raise subprocess.TimeoutExpired(args, timeout)
            return super().__call__(args, timeout)

    r = Slow({}, boot=(b"1",))
    sess, _ = session(r, timeout=300, progress=events.append)
    r.sess = sess
    with sess:
        pass
    booting = [e["elapsed_s"] for e in events if e["phase"] == "emulator_booting"]
    assert booting == [5, 10, 15]
    assert [t for c, t in zip(r.calls, r.timeouts) if "wait-for-device" in c] == [5.0] * 4
    assert events[-1]["phase"] == "emulator_ready"


def test_wait_for_device_overall_timeout_unchanged():
    class Never(Scripted):
        def __call__(self, args, timeout):
            if "wait-for-device" in args:
                self.sess._clock.__self__.t += timeout
                raise subprocess.TimeoutExpired(args, timeout)
            return super().__call__(args, timeout)

    r = Never({})
    sess, _ = session(r, timeout=12)
    r.sess = sess
    with pytest.raises(AdbTimeout):
        sess.__enter__()
    assert r.kills() == ["emulator-5554"]


class NeverBoots(Scripted):
    """wait-for-device never returns: each call uses up its whole slice of fake time."""

    def __call__(self, args, timeout):
        if "wait-for-device" in args:
            self.calls.append([str(x) for x in args])
            self.timeouts.append(timeout)
            self.sess._clock.__self__.t += timeout
            raise subprocess.TimeoutExpired(args, timeout)
        return super().__call__(args, timeout)


def test_boot_deadline_in_wait_for_device_names_the_total_boot_timeout():
    """Not the last slice's own "adb command timed out after 3.66 s" message (fix E3)."""
    r = NeverBoots({})
    sess, _ = session(r, timeout=12)
    r.sess = sess
    with pytest.raises(AdbTimeout) as info:
        sess.__enter__()
    msg = str(info.value)
    assert "BSG_Phone_API36" in msg and "12 s" in msg and "did not finish booting" in msg
    assert "timed out after" not in msg
    assert isinstance(info.value.__cause__, AdbTimeout)  # chained from the slice timeout


def test_emulator_gets_no_qt_environment(monkeypatch):
    """The emulator ships its own Qt; ours (e.g. QT_QPA_PLATFORM=offscreen) kills it (E1)."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("Qt_Scale_Factor", "2")
    monkeypatch.setenv("BSG_TEST_KEEP", "yes")
    sess, procs = session(Scripted({}))
    with sess:
        pass
    env = procs[0].kwargs["env"]
    assert not [k for k in env if k.upper().startswith("QT_")]
    assert env["BSG_TEST_KEEP"] == "yes"
    assert {k.upper() for k in env} >= {"PATH"}
    assert "QT_QPA_PLATFORM" in __import__("os").environ  # ours is untouched


def test_emulator_exit_during_wait_for_device_fails_at_once():
    r = NeverBoots({})
    sess, procs = session(r, timeout=300, exit_after=1)
    r.sess = sess
    with pytest.raises(EmulatorExited) as info:
        sess.__enter__()
    assert isinstance(info.value, AdbError) and not isinstance(info.value, AdbTimeout)
    assert str(info.value) == (
        "The emulator BSG_Phone_API36 closed before it finished starting (exit code 1).")
    assert sess._clock() < 30  # not the whole 300 s boot timeout
    assert r.kills() == ["emulator-5554"]  # cleanup still runs


def test_emulator_exit_during_boot_polling_fails_at_once():
    r = Scripted({}, boot=(b"0",))
    sess, procs = session(r, timeout=300, exit_after=3)
    with pytest.raises(EmulatorExited, match="closed before it finished starting"):
        sess.__enter__()
    assert r.polls <= 4 and sess._clock() < 30


def test_reused_emulator_is_never_polled_for_exit():
    """Only an emulator this session started has a process to check."""
    sess, procs = session(Scripted({"emulator-5554": "BSG_Phone_API36"}, boot=(b"0", b"1")))
    with sess:
        pass
    assert procs == []


def test_session_failure_is_reported_like_other_start_failures():
    from bsg import pipeline
    assert issubclass(EmulatorExited, pipeline.AdbError)


# ------------------------------------------------------------------ no console windows

def test_subprocess_runner_opens_no_console_window(monkeypatch):
    import bsg.device as device
    seen = {}

    def run(args, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(device.subprocess, "run", run)
    device.subprocess_runner(["adb.exe", "devices"], 5)  # also the emulator's taskkill path
    assert seen["creationflags"] & subprocess.CREATE_NO_WINDOW
    assert seen["timeout"] == 5


def test_emulator_popen_opens_no_console_but_keeps_its_process_group():
    r = Scripted({})
    sess, procs = session(r)
    with sess:
        flags = procs[0].kwargs["creationflags"]
    assert flags & subprocess.CREATE_NO_WINDOW
    assert flags & subprocess.CREATE_NEW_PROCESS_GROUP


# ------------------------------------------------- status-bar mobile icon (Task 7b)

GOOD_DUMP = """\
  QSTileLog[3]:
    11-27 14:30:40.001|tile|wifi
  DemoMobileConnectionLog[0]:
    SystemUI StateChangeTableSection START: DemoMobileConnectionLog[0]
    11-27 14:30:40.101|isInService|**false
    11-27 14:30:40.101|primaryLevel|**0
    11-27 14:30:40.101|icon.showExclamation|**true
    11-27 14:30:44.493|isInService|true
    11-27 14:30:44.493|primaryLevel|4
    11-27 14:30:44.493|icon.showExclamation|false
    SystemUI StateChangeTableSection END: DemoMobileConnectionLog[0]
  DemoWifiLog:
    11-27 14:30:44.500|isEnabled|false
"""

STUCK_DUMP = """\
  DemoMobileConnectionLog[0]:
    SystemUI StateChangeTableSection START: DemoMobileConnectionLog[0]
    11-27 14:30:40.101|isInService|**false
    11-27 14:30:40.101|primaryLevel|**0
    11-27 14:30:40.101|icon.showExclamation|**true
    SystemUI StateChangeTableSection END: DemoMobileConnectionLog[0]
"""

OTHER_SLOT_DUMP = """\
  DemoMobileConnectionLog[1]:
    SystemUI StateChangeTableSection START: DemoMobileConnectionLog[1]
    11-27 14:30:44.493|isInService|true
    11-27 14:30:44.493|primaryLevel|4
    11-27 14:30:44.493|icon.showExclamation|false
    SystemUI StateChangeTableSection END: DemoMobileConnectionLog[1]
"""


def test_parser_reads_the_last_value_of_each_column():
    assert parse_demo_mobile_state(GOOD_DUMP, "0") == {
        "isInService": "true", "primaryLevel": "4", "icon.showExclamation": "false"}


def test_parser_strips_the_initial_value_marker():
    assert parse_demo_mobile_state(STUCK_DUMP, "0") == {
        "isInService": "false", "primaryLevel": "0", "icon.showExclamation": "true"}


def test_parser_returns_none_without_the_section():
    assert parse_demo_mobile_state("", "0") is None
    assert parse_demo_mobile_state("  DemoWifiLog:\n    11-27 14:30:44.500|isEnabled|false\n",
                                   "0") is None


def test_parser_ignores_other_subids():
    assert parse_demo_mobile_state(OTHER_SLOT_DUMP, "0") is None
    assert parse_demo_mobile_state(OTHER_SLOT_DUMP + STUCK_DUMP, "0")["primaryLevel"] == "0"
    assert parse_demo_mobile_state(OTHER_SLOT_DUMP, "1")["primaryLevel"] == "4"


def test_parser_handles_windows_line_endings():
    assert parse_demo_mobile_state(GOOD_DUMP.replace("\n", "\r\n"), "0")["isInService"] == "true"


class SysUi(Scripted):
    """Fake adb whose SystemUI demo mobile icon is stuck until SystemUI has been restarted
    `heal_after` times (0 = healthy from the start, None = never heals)."""

    def __init__(self, devices=None, heal_after=0, root=b"restarting adbd as root\n",
                 dump_absent=False, pid_never_changes=False, unready_sends=0,
                 stuck_sends=0, sdk=b"36\n", absent_until_sends=0, root_offline=0,
                 root_never=False, **kw):
        super().__init__(devices or {"emulator-5554": "BSG_Phone_API36"}, **kw)
        self.heal_after, self.root_out = heal_after, root
        self.sdk = sdk
        self.absent_until_sends = absent_until_sends  # no demo section until N network sends
        # after `adb root`, adbd is down for the next `root_offline` adb calls (each fails);
        # root_never: adb says it restarts as root, but the shell never becomes root
        self.root_offline, self.root_never = root_offline, root_never
        self.offline_left = 0
        self.rooted = False
        self.dump_absent, self.pid_never_changes = dump_absent, pid_never_changes
        # after a restart, the first `unready_sends` network commands reach a SystemUI that
        # is not listening yet: they are lost and the dump has no demo mobile section
        self.unready_sends = unready_sends
        self.stuck_sends = stuck_sends  # the first N network commands are ignored (no restart)
        self.sends = 0
        self.restarts = 0
        self.pidof_after_kill = 0
        self.sends_since_restart = 0
        # as measured on the real AVD: a demo `exit` sent to a restarted SystemUI resets its
        # demo collectors, and the network command after it is dropped (stuck again)
        self.exit_after_restart = False

    def _done(self, a, timeout, out, code=0):
        self.calls.append(a)
        self.timeouts.append(timeout)
        return subprocess.CompletedProcess(a, code, out, b"")

    def __call__(self, args, timeout):
        a = [str(x) for x in args]
        rest = a[3:] if len(a) > 3 and a[1] == "-s" else None
        if self.fail_on and rest and self.fail_on in " ".join(rest):
            return super().__call__(args, timeout)
        if rest is not None and self.offline_left > 0:
            self.offline_left -= 1
            if rest[:1] == ["wait-for-device"]:  # returns at once: adbd not down yet
                return self._done(a, timeout, b"")
            return self._done(a, timeout, b"", 1)  # "error: device offline"
        if rest == ["shell", "getprop", "ro.build.version.sdk"]:
            return self._done(a, timeout, self.sdk)
        if rest == ["shell", "id", "-u"]:
            return self._done(a, timeout, b"0\n" if self.rooted else b"2000\n")
        if rest == ["shell", "dumpsys", "activity", "service", "com.android.systemui"]:
            healthy = (self.heal_after is not None and self.restarts >= self.heal_after
                       and not self.exit_after_restart and self.sends > self.stuck_sends)
            unready = self.restarts and self.sends_since_restart <= self.unready_sends
            absent = self.dump_absent or self.sends <= self.absent_until_sends
            text = ("" if absent or unready
                    else (GOOD_DUMP if healthy else STUCK_DUMP))
            return self._done(a, timeout, text.encode())
        if rest and "network" in rest:
            self.sends_since_restart += 1
            self.sends += 1
        if rest and rest[-2:] == ["command", "exit"] and self.restarts:
            self.exit_after_restart = True
        if rest == ["root"]:
            if b"restarting" in self.root_out:
                self.offline_left = self.root_offline
                self.rooted = not self.root_never
            elif b"already" in self.root_out:
                self.rooted = True
            return self._done(a, timeout, self.root_out)
        if rest == ["shell", "pidof", "com.android.systemui"]:
            if self.restarts and not self.pid_never_changes:
                self.pidof_after_kill += 1
                if self.pidof_after_kill == 1:  # briefly gone while it restarts
                    return self._done(a, timeout, b"", 1)
                return self._done(a, timeout, f"{200 + self.restarts}\n".encode())
            return self._done(a, timeout, b"100\n")
        if rest and rest[:2] == ["shell", "kill"]:
            self.restarts += 1
            self.pidof_after_kill = 0
            self.sends_since_restart = 0
            self.exit_after_restart = False
        return super().__call__(args, timeout)

    def network_sends(self):
        return sum(1 for c in self.calls if "network" in c)

    def exits(self):
        return sum(1 for c in self.calls if c[-2:] == ["command", "exit"])

    def sends_after_kill(self):
        kill = next(i for i, c in enumerate(self.calls) if c[3:5] == ["shell", "kill"])
        return sum(1 for c in self.calls[kill:] if "network" in c)


WARNING_4G = ("The status bar may not show the 4G icon on phone: the emulator's demo mode "
              "did not accept it.")


def test_healthy_icon_needs_no_repair(caplog):
    r = SysUi(heal_after=0)
    sess, _ = session(r)
    with caplog.at_level(logging.INFO), sess:
        assert sess.warnings == []
    assert r.count("root") == 0 and r.count("shell", "kill") == 0
    assert r.count("shell", "dumpsys", "activity", "service", "com.android.systemui") == 1
    assert r.network_sends() == 1
    assert any("verified" in x.getMessage() for x in caplog.records)


def test_stuck_icon_is_repaired_by_restarting_systemui(caplog):
    r = SysUi(heal_after=1)
    sess, _ = session(r)
    with caplog.at_level(logging.INFO), sess:
        assert sess.warnings == []
        assert sess.screen == (1080, 2400) and sess.density == 420
    assert r.count("root") == 1
    assert [c[5:] for c in r.calls if c[3:5] == ["shell", "kill"]] == [["100"]]
    # prep, two cheap re-sends that do not help, then one re-send after the restart
    assert r.network_sends() == 1 + 2 + 1 and r.sends_after_kill() == 1
    assert r.exits() == 1  # only the first, normal prep
    assert any("repaired" in x.getMessage() for x in caplog.records)
    assert not any(x.levelno >= logging.WARNING for x in caplog.records)


def test_cheap_resend_without_exit_repairs_without_restarting():
    r = SysUi(heal_after=0, stuck_sends=1)
    sess, _ = session(r)
    with sess:
        assert sess.warnings == []
    assert r.network_sends() == 2 and r.exits() == 1
    assert r.count("root") == 0 and r.count("shell", "kill") == 0


def test_resend_after_restart_excludes_demo_exit():
    """Measured on the real AVD: each exit -> enter pair resets SystemUI's demo collectors
    and the network command after it is dropped. The fake breaks the same way."""
    r = SysUi(heal_after=1)
    sess, _ = session(r)
    with sess:
        assert sess.warnings == []
    assert r.exits() == 1
    kill = next(i for i, c in enumerate(r.calls) if c[3:5] == ["shell", "kill"])
    resent = [c for c in r.calls[kill:] if c[3:4] == ["shell"] and "broadcast" in c]
    assert resent and all(c[-1] != "exit" for c in resent)
    assert any(c[-1] == "enter" for c in resent)


def test_resend_loop_stops_once_healthy():
    """Real AVD: after a restart the first enter + network pair is lost, the second sticks.
    Nothing is sent after it is healthy, and SystemUI is never restarted again."""
    r = SysUi(heal_after=1, unready_sends=1)
    sess, _ = session(r)
    with sess:
        assert sess.warnings == []
    assert r.sends_after_kill() == 2
    last_send = max(i for i, c in enumerate(r.calls) if "network" in c)
    dumps_after = [c for c in r.calls[last_send:] if "dumpsys" in c]
    assert len(dumps_after) == 1  # healthy on the first check, then stop
    assert r.count("shell", "kill") == 1 and r.count("root") == 1


def test_still_stuck_after_repair_records_a_warning_and_continues(caplog):
    r = SysUi(heal_after=None)
    sess, _ = session(r)
    with caplog.at_level(logging.INFO), sess:
        assert sess.warnings == [WARNING_4G]
        assert sess.screen == (1080, 2400)
    assert r.count("shell", "kill") == 1  # repaired once only
    assert any(x.levelno == logging.WARNING for x in caplog.records)


def test_restarted_systemui_gets_the_commands_again_until_it_listens(caplog):
    """Seen on the real AVD: seconds after the new SystemUI process appears, the demo
    commands are still lost (no DemoMobileConnectionLog section at all)."""
    r = SysUi(heal_after=1, unready_sends=2)
    sess, _ = session(r)
    with caplog.at_level(logging.INFO), sess:
        assert sess.warnings == []
    assert r.count("shell", "kill") == 1
    assert r.sends_after_kill() == 3  # two lost re-sends and a good one
    assert any("repaired" in x.getMessage() for x in caplog.records)


def test_still_stuck_after_repair_gives_up_within_bounds():
    r = SysUi(heal_after=None)
    sess, _ = session(r)
    with sess:
        assert sess.warnings == [WARNING_4G]
        assert sess._clock() < 120
    assert 4 <= r.network_sends() <= 14 and r.exits() == 1


def test_root_refused_records_a_warning_without_killing():
    r = SysUi(heal_after=None, root=b"adbd cannot run as root in production builds\n")
    sess, _ = session(r)
    with sess:
        assert sess.warnings == [WARNING_4G]
    assert r.count("shell", "kill") == 0


def test_root_command_failing_records_a_warning():
    r = SysUi(heal_after=None, fail_on="root")
    sess, _ = session(r)
    with sess:
        assert sess.warnings == [WARNING_4G]
    assert r.count("shell", "kill") == 0


def test_systemui_that_never_restarts_gives_up_within_bounds():
    r = SysUi(heal_after=None, pid_never_changes=True)
    sess, _ = session(r)
    with sess:
        assert sess.warnings == [WARNING_4G]
        assert sess._clock() < 60
    assert r.sends_after_kill() == 0  # never re-sent into a SystemUI that did not restart


def test_wifi_network_is_not_verified():
    r = SysUi(heal_after=None)
    sess, _ = session(r)
    sess.network = "wifi"
    with sess:
        assert sess.warnings == []
    assert r.count("shell", "dumpsys", "activity", "service", "com.android.systemui") == 0
    assert r.count("root") == 0


def test_none_network_sets_the_blacklist_and_skips_the_4g_check(caplog):
    r = SysUi(heal_after=None)  # a stuck 4G icon would warn, if it were checked
    sess, _ = session(r)
    sess.network = "none"
    with caplog.at_level(logging.INFO), sess:
        assert sess.warnings == []
    assert r.count("shell", *BLACKLIST_PUT) == 1
    assert r.count("shell", *BLACKLIST_DELETE) == 0
    assert r.count("shell", "dumpsys", "activity", "service", "com.android.systemui") == 0
    assert r.count("shell", "getprop", "ro.build.version.sdk") == 0
    assert r.count("root") == 0 and r.count("shell", "kill") == 0
    assert not any(x.levelno >= logging.WARNING for x in caplog.records)
    assert not any("Status bar" in x.getMessage() for x in caplog.records)


def test_data_network_clears_the_blacklist_and_is_still_verified():
    r = SysUi(heal_after=None)
    sess, _ = session(r)
    sess.network = "data"
    with sess:
        assert sess.warnings == [WARNING_4G]
    assert r.count("shell", *BLACKLIST_PUT) == 0
    assert r.count("shell", *BLACKLIST_DELETE) >= 1
    first_delete = next(i for i, c in enumerate(r.calls) if c[4:] == BLACKLIST_DELETE)
    first_net = next(i for i, c in enumerate(r.calls) if "network" in c)
    assert first_delete < first_net
    assert r.count("shell", "dumpsys", "activity", "service", "com.android.systemui") >= 1


def test_both_network_is_verified():
    r = SysUi(heal_after=None)
    sess, _ = session(r)
    sess.network = "both"
    with sess:
        assert sess.warnings == [WARNING_4G]


def test_old_android_skips_verification_with_info(caplog):
    r = SysUi(dump_absent=True, sdk=b"33\n")
    sess, _ = session(r)
    with caplog.at_level(logging.INFO), sess:
        assert sess.warnings == []
    assert r.count("root") == 0 and r.count("shell", "kill") == 0
    assert r.count("shell", "dumpsys", "activity", "service", "com.android.systemui") == 0
    assert any("skipped" in x.getMessage() for x in caplog.records)
    assert not any(x.levelno >= logging.WARNING for x in caplog.records)


def test_absent_section_on_new_android_is_repaired_then_warned():
    """API 34+: no DemoMobileConnectionLog section means SystemUI did not take the demo
    commands (e.g. it had just started), not "other Android version"."""
    r = SysUi(dump_absent=True, sdk=b"36\n")
    sess, _ = session(r)
    with sess:
        assert sess.warnings == [WARNING_4G]
    assert r.count("root") == 1 and r.count("shell", "kill") == 1
    assert r.network_sends() > 1


def test_absent_section_then_healthy_after_a_resend_needs_no_warning():
    r = SysUi(heal_after=0, absent_until_sends=1, sdk=b"36\n")
    sess, _ = session(r)
    with sess:
        assert sess.warnings == []
    assert r.network_sends() == 2 and r.count("root") == 0


def test_root_is_awaited_until_the_shell_really_runs_as_root():
    """adb root returns before adbd goes down; wait-for-device can then return at once and
    the next call would fail. Poll `id -u` until it prints 0 instead."""
    r = SysUi(heal_after=1, root_offline=3)
    sess, _ = session(r)
    with sess:
        assert sess.warnings == []
    root = next(i for i, c in enumerate(r.calls) if c[3:] == ["root"])
    first_pidof = next(i for i, c in enumerate(r.calls) if c[3:5] == ["shell", "pidof"])
    ids = [c for c in r.calls[root:first_pidof] if c[3:] == ["shell", "id", "-u"]]
    assert len(ids) == 4  # three while adbd was down, then "0"
    assert r.count("shell", "kill") == 1


def test_shell_that_never_becomes_root_gives_up_within_bounds():
    r = SysUi(heal_after=None, root_never=True)
    sess, _ = session(r)
    with sess:
        assert sess.warnings == [WARNING_4G]
        assert sess._clock() < 90
    assert r.count("shell", "kill") == 0


def test_verification_adb_calls_all_have_timeouts():
    r = SysUi(heal_after=1)
    sess, _ = session(r)
    with sess:
        pass
    assert all(t is not None and t > 0 for t in r.timeouts)
