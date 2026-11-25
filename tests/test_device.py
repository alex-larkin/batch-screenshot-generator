# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import logging
import subprocess
import tempfile
from pathlib import Path

import pytest

from bsg.config import DeviceSpec
from bsg.device import Adb, AdbError, AdbTimeout, EmulatorSession, prep_commands
from bsg.settings import Settings

ADB = Path("adb.exe")

BASE = [
    ["settings", "put", "global", "window_animation_scale", "0"],
    ["settings", "put", "global", "transition_animation_scale", "0"],
    ["settings", "put", "global", "animator_duration_scale", "0"],
    ["settings", "put", "global", "sysui_demo_allowed", "1"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "exit"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "enter"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "clock",
     "-e", "hhmm", "1000"],
    ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command", "battery",
     "-e", "level", "100", "-e", "plugged", "false"],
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
    for network in ("data", "wifi", "both"):
        net = next(c for c in prep_commands("portrait", False, network)
                   if "network" in c)
        assert net[net.index("slot") - 1:net.index("slot") + 2] == ["-e", "slot", "0"]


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

    def __init__(self):
        self.terminated = False
        self.waits = []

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

    def rotation(self):
        return [c[-1] for c in self.calls if c[-3:-1] == ["system", "user_rotation"]]


PHONE = DeviceSpec("phone", "BSG_Phone_API36", "portrait")
TABLET_P = DeviceSpec("tab", "BSG_Tablet10_API36", "portrait")
TABLET_L = DeviceSpec("tab", "BSG_Tablet10_API36", "landscape")
TAB_SIZE = b"Physical size: 2560x1600\n"


def session(runner, device=PHONE, timeout=300, *, window="normal", avd_home=None,
            work_area=912, back=None, progress=None):
    clock = Clock()
    procs = []

    def popen(args, **popen_kw):
        p = FakeProc()
        p.args = args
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
