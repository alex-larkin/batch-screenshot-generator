# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""adb wrapper and Android emulator session control."""

import logging
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from bsg import strings_t, winwindow
from bsg.config import DeviceSpec
from bsg.fsutil import atomic_write_bytes
from bsg.settings import Settings, tool_path

_log = logging.getLogger(__name__)

BOOT_PROGRESS_INTERVAL_S = 5  # how often emulator_booting phase events are emitted

_DEMO = ["am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command"]


class AdbError(Exception):
    """An adb command failed."""


class AdbTimeout(AdbError):
    """An adb command (or the emulator boot) exceeded its time limit."""


class Runner(Protocol):
    def __call__(self, args: list[str], timeout: float) -> subprocess.CompletedProcess:
        """Run args (no shell) and return a CompletedProcess with bytes stdout."""


def subprocess_runner(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, timeout=timeout)


def _decode(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", errors="replace")


class Adb:
    def __init__(self, adb: Path, serial: str, runner: Runner, timeout: float):
        self.adb = Path(adb)
        self.serial = serial
        self.runner = runner
        self.timeout = timeout

    def _run(self, args: list[str], timeout: float | None = None) -> bytes:
        cmd = [str(self.adb), *args]
        limit = self.timeout if timeout is None else timeout
        try:
            proc = self.runner(cmd, limit)
        except subprocess.TimeoutExpired as e:
            raise AdbTimeout(
                strings_t("error_adb_timeout", cmd=" ".join(cmd), seconds=limit)
            ) from e
        if proc.returncode != 0:
            raise AdbError(strings_t(
                "error_adb_failed", cmd=" ".join(cmd), code=proc.returncode,
                stderr=_decode(proc.stderr).strip()))
        return proc.stdout or b""

    def _serial_run(self, *args: str, timeout: float | None = None) -> bytes:
        return self._run(["-s", self.serial, *args], timeout)

    def shell(self, *args: str, timeout: float | None = None) -> str:
        out = _decode(self._serial_run("shell", *args, timeout=timeout))
        return out.rstrip("\r\n")

    def exec_out(self, *args: str) -> bytes:
        return self._serial_run("exec-out", *args)

    def install(self, apk: Path) -> None:
        self._serial_run("install", "-r", "-g", str(apk), timeout=max(self.timeout, 300))

    def devices(self) -> list[str]:
        lines = _decode(self._run(["devices"])).splitlines()[1:]
        return [ln.split("\t")[0] for ln in lines if "\t" in ln]

    def emu(self, *args: str) -> str:
        return _decode(self._serial_run("emu", *args))

    def wait_for_device(self, timeout: float) -> None:
        self._serial_run("wait-for-device", timeout=timeout)


def _network_args(network: str, data_type: str) -> list[str]:
    """Arguments of the demo-mode `network` command for a status-bar network choice.

    Verified on Android 16 (google_apis): the mobile icon must be addressed with
    `-e slot 0`. Without it the demo command is ignored and the real SIM icon shows
    instead ("3G" badge, bars that drift with the emulated signal). With slot 0 the
    badge is always "4G" (the `datatype` value is not honoured on this Android, but is
    still sent for older ones) and `fully true` makes the bars solid.
    """
    wifi = ["-e", "wifi", "show", "-e", "level", "4", "-e", "fully", "true"]
    mobile = ["-e", "mobile", "show", "-e", "slot", "0", "-e", "datatype", data_type,
              "-e", "level", "4", "-e", "fully", "true"]
    if network == "wifi":
        return [*wifi, "-e", "mobile", "hide", "-e", "slot", "0"]
    if network == "both":
        return [*wifi, *mobile]
    if network == "data":
        return ["-e", "wifi", "hide", *mobile]
    raise ValueError(network)


def prep_commands(orientation: str, natural_landscape: bool, network: str = "data",
                  data_type: str = "4g") -> list[list[str]]:
    """The `adb shell` commands that put a device in screenshot-ready state."""
    rotation = "0" if (orientation == "landscape") == natural_landscape else "1"
    return [
        ["settings", "put", "global", "window_animation_scale", "0"],
        ["settings", "put", "global", "transition_animation_scale", "0"],
        ["settings", "put", "global", "animator_duration_scale", "0"],
        ["settings", "put", "global", "sysui_demo_allowed", "1"],
        [*_DEMO, "exit"],  # drop any stale demo icons (e.g. a duplicate mobile icon)
        [*_DEMO, "enter"],
        [*_DEMO, "clock", "-e", "hhmm", "1000"],
        [*_DEMO, "battery", "-e", "level", "100", "-e", "plugged", "false"],
        [*_DEMO, "network", *_network_args(network, data_type)],
        [*_DEMO, "notifications", "-e", "visible", "false"],
        ["settings", "put", "secure", "immersive_mode_confirmations", "confirmed"],
        ["settings", "put", "system", "font_scale", "1.0"],
        ["settings", "put", "system", "accelerometer_rotation", "0"],
        ["settings", "put", "system", "user_rotation", rotation],
    ]


_DEFAULT_PHONE_HEIGHT_PX = 2400
_MAX_WINDOW_FRACTION = 0.75
_MIN_WINDOW_SCALE = 0.1


def _avd_home() -> Path:
    env = os.environ.get("ANDROID_AVD_HOME")
    return Path(env) if env else Path(os.environ.get("USERPROFILE", "~")).expanduser() / ".android" / "avd"


def _read_ini(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            key, sep, value = line.partition("=")
            if sep:
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def _window_height_px(avd_dir: Path, orientation: str) -> int:
    """Pixel height of the emulator screen as shown: longer side in portrait, shorter in landscape."""
    cfg = _read_ini(avd_dir / "config.ini")
    try:
        sides = (int(cfg["hw.lcd.width"]), int(cfg["hw.lcd.height"]))
    except (KeyError, ValueError):
        return _DEFAULT_PHONE_HEIGHT_PX
    return min(sides) if orientation == "landscape" else max(sides)


def _parse_size(text: str, label: str) -> tuple[int, int] | None:
    m = re.search(rf"{label} size:\s*(\d+)x(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _parse_density(text: str) -> int:
    for label in ("Override", "Physical"):
        m = re.search(rf"{label} density:\s*(\d+)", text)
        if m:
            return int(m.group(1))
    raise AdbError(strings_t("error_device_parse", what="wm density", text=text))


class EmulatorSession:
    """Finds or boots the emulator for a device, prepares it, and cleans up."""

    def __init__(self, settings: Settings, device: DeviceSpec,
                 runner: Runner = subprocess_runner, *,
                 adb_path: Path | None = None, emulator_path: Path | None = None,
                 popen=subprocess.Popen, sleep=time.sleep, clock=time.monotonic,
                 avd_home: Path | None = None, network: str = "data", data_type: str = "4g",
                 work_area_height=winwindow.work_area_height,
                 send_to_back=winwindow.send_process_windows_to_back,
                 progress: Callable[[dict], None] | None = None):
        self.settings = settings
        self._progress = progress
        self.device = device
        self.network = network
        self.data_type = data_type
        self.runner = runner
        self._adb_path = adb_path
        self._emulator_path = emulator_path
        self._popen = popen
        self._sleep = sleep
        self._clock = clock
        self._avd_home = avd_home
        self._work_area_height = work_area_height
        self._send_to_back = send_to_back
        self._window_done = False
        self.adb: Adb = None  # type: ignore[assignment]
        self.serial: str = ""
        self.density: int = 0
        self.screen: tuple[int, int] = (0, 0)
        self._started = False
        self._proc = None
        self._open = False

    def _phase(self, phase: str, **extra) -> None:
        """Report a phase to the progress hook, if any (never raises into the session)."""
        if self._progress is None:
            return
        try:
            self._progress({"event": "phase", "phase": phase, "device": self.device.name,
                            **extra})
        except Exception as e:  # a broken listener must not break the session
            _log.warning("Phase event %s failed: %s", phase, e)

    def _adb_for(self, serial: str) -> Adb:
        adb_path = self._adb_path or tool_path(self.settings, "adb")
        return Adb(adb_path, serial, self.runner, self.settings.adb_timeout_s)

    def _find_running(self, running: list[str]) -> str | None:
        for serial in running:
            if not serial.startswith("emulator-"):
                continue
            try:
                name = self._adb_for(serial).emu("avd", "name").splitlines()
            except AdbError:
                continue
            if name and name[0].strip() == self.device.avd:
                return serial
        return None

    def __enter__(self) -> "EmulatorSession":
        _log.info("Starting emulator session for %s", self.device.avd)
        self._open = True
        try:
            running = self._adb_for("").devices()
            serial = self._find_running(running)
            if serial is None:
                serial = self._start(running)
            self.serial = serial
            self.adb = self._adb_for(serial)
            self._wait_for_boot()
            self._prepare()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _start(self, running: list[str]) -> str:
        port = 5554
        while f"emulator-{port}" in running:
            port += 2
            if port > 5584:
                raise AdbError(strings_t("error_emulator_no_port"))
        emulator = self._emulator_path or tool_path(self.settings, "emulator")
        args = [str(emulator), "-avd", self.device.avd, "-no-snapshot-save",
                "-no-boot-anim", "-port", str(port)]
        if self.settings.emulator_window == "hidden":
            args.append("-no-window")
        else:
            self._place_window()
        self._proc = self._popen(
            args,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        self._started = True
        self._phase("emulator_starting")
        return f"emulator-{port}"

    def _place_window(self) -> None:
        """Write window.x/y/scale into the AVD's emulator-user.ini (best effort)."""
        try:
            avd_dir = (self._avd_home or _avd_home()) / f"{self.device.avd}.avd"
            if not avd_dir.is_dir():
                _log.warning("AVD folder not found, window placement skipped: %s", avd_dir)
                return
            work_h = self._work_area_height()
            height = _window_height_px(avd_dir, self.device.orientation)
            scale = max(_MIN_WINDOW_SCALE,
                        round(work_h * _MAX_WINDOW_FRACTION / height, 3))
            y = round((work_h - height * scale) / 2)
            ours = {"window.x": "0", "window.y": str(y), "window.scale": str(scale)}
            ini = avd_dir / "emulator-user.ini"
            # latin-1 round-trips every byte, so unrelated lines are never altered.
            text = ini.read_bytes().decode("latin-1") if ini.exists() else ""
            kept = [ln for ln in text.splitlines(keepends=True)
                    if ln.partition("=")[0].lstrip("\xef\xbb\xbf").strip() not in ours]
            if kept and not kept[-1].endswith("\n"):
                kept[-1] += "\n"
            kept += [f"{k} = {v}\n" for k, v in ours.items()]
            atomic_write_bytes(ini, "".join(kept).encode("latin-1"))
        except Exception as e:
            _log.warning("Could not set emulator window placement for %s: %s",
                         self.device.avd, e)

    def _background_window(self, final: bool = False) -> None:
        """Send the emulator window we started to the back, exactly once (best effort).

        Called on each boot poll until it moves a window; `final` is the single
        post-boot attempt, which counts as the one time even if nothing is moved.
        """
        if (not self._started or self._window_done
                or self.settings.emulator_window != "background"):
            return
        if final:
            self._window_done = True
        try:
            count = self._send_to_back(self._proc.pid)
        except Exception as e:
            _log.warning("Could not send the emulator window to the back: %s", e)
            return
        if count > 0:
            self._window_done = True
            _log.info("Sent %s emulator window(s) to the back", count)
        elif final:
            _log.warning("No emulator window found to send to the back")

    def _wait_for_boot(self) -> None:
        total = self.settings.boot_timeout_s
        begin = self._clock()
        deadline = begin + total
        last_report = begin
        while True:  # wait-for-device in short slices so progress can be reported
            slice_s = min(float(BOOT_PROGRESS_INTERVAL_S), max(1.0, deadline - self._clock()))
            try:
                self.adb.wait_for_device(slice_s)
                break
            except AdbTimeout:
                now = self._clock()
                if now >= deadline:
                    raise
                last_report = now
                self._phase("emulator_booting", elapsed_s=int(now - begin))
        while True:
            try:
                if self.adb.shell("getprop", "sys.boot_completed").strip() == "1":
                    self._background_window(final=True)
                    self._phase("emulator_ready")
                    return
            except AdbError:
                pass  # transient (adb hiccup while booting); keep polling
            self._background_window()
            now = self._clock()
            if now - last_report >= BOOT_PROGRESS_INTERVAL_S:
                last_report = now
                self._phase("emulator_booting", elapsed_s=int(now - begin))
            if self._clock() >= deadline:
                raise AdbTimeout(strings_t(
                    "error_emulator_boot_timeout", avd=self.device.avd, seconds=total))
            self._sleep(2)

    def _prepare(self) -> None:
        size_text = self.adb.shell("wm", "size")
        physical = _parse_size(size_text, "Physical")
        base = _parse_size(size_text, "Override") or physical
        if physical is None or base is None:
            raise AdbError(strings_t("error_device_parse", what="wm size", text=size_text))
        natural_landscape = physical[0] > physical[1]
        for cmd in prep_commands(self.device.orientation, natural_landscape, self.network,
                                 self.data_type):
            self.adb.shell(*cmd)
        rotated = (self.device.orientation == "landscape") != natural_landscape
        self.screen = (base[1], base[0]) if rotated else base
        self.density = _parse_density(self.adb.shell("wm", "density"))

    def _kill_started(self) -> None:
        try:
            self.adb.emu("kill")
            return
        except Exception as e:
            _log.warning("Could not kill emulator %s with adb: %s", self.serial, e)
        proc = self._proc
        if proc is None:
            return
        try:
            self.runner(["taskkill", "/PID", str(proc.pid), "/T", "/F"], 30)
        except Exception as e:
            _log.warning("taskkill of emulator process failed: %s", e)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        except Exception as e:
            _log.warning("Waiting for emulator process failed: %s", e)

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._started:
            self._started = False
            self._kill_started()
        if self._open:
            self._open = False
            _log.info("Completed emulator session for %s", self.device.avd)
