# Written by Claude (Claude Opus 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""A tiny synthetic project in tmp_path plus the fakes (emulator, adb, APK scanner) that
drive the pipeline; shared by the pipeline, review and GUI tests through the `env` fixture."""

import copy
import json
import os
import threading
from pathlib import Path

import pytest
import yaml
from PIL import Image

from bsg import fsutil, pipeline
from bsg.apks import ApkInfo
from bsg.capture import CaptureError
from bsg.config import load_project
from bsg.device import AdbError, AdbTimeout
from bsg.manifest import Manifest, file_digest
from bsg.pipeline import Selection, plan_work
from bsg.settings import Settings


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


PROJECT = {
    "project": {"name": "Demo", "apk_folder": "apks"},
    "apps": [
        {"code": "QUR", "order": 1, "name": "Q1", "package": "org.x.qur", "apk": "qur-*.apk"},
        {"code": "QXH", "order": 2, "name": "Q2", "package": "org.x.qxh", "apk": "qxh-*.apk"},
    ],
    "devices": {"phone": {"avd": "BSG_Phone_API36", "orientation": "portrait"}},
    "assets": {"hand-tap": {"file": "assets/hand.png", "anchor": [2, 2]}},
    "screens": {"home": {"steps": []}},
    "image_sets": {
        "onboarding": {
            "devices": ["phone"],
            "naming": "{order}.{code}-{nn}-{slug}",
            "export": {"format": "png"},
            "shots": [
                {"slug": "uno", "screen": "home"},  # no overlays, like onboarding shot 05
                {"slug": "dos", "screen": "home", "overlays": [
                    {"ring": {}, "on": {"id": "target"}, "offset": [0, 0]},
                    {"asset": "hand-tap", "at": [10, 10]},
                ]},
            ],
        }
    },
}

XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node text="" resource-id="" class="android.widget.FrameLayout" content-desc="" clickable="false" bounds="[0,0][1080,2400]">
    <node text="" resource-id="target" class="android.view.View" content-desc="" clickable="true" bounds="[{x0},{y0}][{x1},{y1}]" />
  </node>
</hierarchy>
"""


class FakeAdb:
    def __init__(self, env):
        self.env, self.log = env, env.log

    def install(self, apk):
        self.log.append(("install", Path(apk).name))
        pkg = Path(apk).stem  # the fake APKs are named <package>.apk
        self.env.on_device[pkg] = file_digest(apk)

    def shell(self, *args, timeout=None):
        env = self.env
        if args[:2] == ("pm", "path"):
            self.log.append(("pm path", args[2]))
            if env.pm_error:
                raise AdbError("pm failed")
            if env.pm_output is not None:
                return env.pm_output
            if args[2] not in env.on_device:
                return ""
            return f"package:/data/app/~~x/{args[2]}-1/base.apk"
        assert args[0] == "sha256sum" and len(args) == 2  # the path is one argv element
        self.log.append(("sha256sum", args[1]))
        if env.sha_error:
            raise AdbError("sha256sum failed")
        if env.sha_output is not None:
            return env.sha_output
        pkg = args[1].split("/")[-2].rsplit("-", 1)[0]
        return f"{env.on_device[pkg]}  {args[1]}"


class FakeSession:
    def __init__(self, env, settings, device, **kw):
        self.env, self.device = env, device
        self.progress = kw.pop("progress", None)  # phase-event hook; not part of the recorded kwargs
        env.session_kwargs.append(kw)
        self.adb = FakeAdb(env)
        self.serial = "emulator-5554"
        self.density = env.density
        self.screen = (1080, 2400)
        self.warnings = list(env.session_warnings)  # e.g. the status-bar icon could not be verified

    def __enter__(self):
        self.env.log.append(("session", self.device.name))
        if self.env.session_phases and self.progress:
            name = self.device.name
            for phase, extra in (("emulator_starting", {}), ("emulator_booting", {"elapsed_s": 5}),
                                 ("emulator_ready", {})):
                self.progress({"event": "phase", "phase": phase, "device": name, **extra})
        return self

    def __exit__(self, *exc):
        return None


class Env:
    """A tiny synthetic project in tmp_path plus the fakes that drive it."""

    def __init__(self, tmp_path: Path):
        self.dir = tmp_path / "proj"
        self.dir.mkdir()
        self.data = copy.deepcopy(PROJECT)
        (self.dir / "assets").mkdir()
        Image.new("RGBA", (5, 5), (0, 0, 255, 255)).save(self.dir / "assets" / "hand.png")
        (self.dir / "apks").mkdir()
        self.versions = {"org.x.qur": (1, "1.0"), "org.x.qxh": (1, "1.0")}
        for pkg in self.versions:
            (self.dir / "apks" / f"{pkg}.apk").write_bytes(pkg.encode())
        sdk = tmp_path / "sdk"
        (sdk / "build-tools" / "36.0.0").mkdir(parents=True)
        (sdk / "build-tools" / "36.0.0" / "aapt2.exe").write_bytes(b"")
        # `none`: these fake 108 x 240 captures have no status bar for a 4G icon
        self.settings = Settings(sdk_root=sdk, projects_dir=tmp_path,
                                 status_bar_network="none")
        self.log: list = []
        self.on_device: dict[str, str] = {}  # package -> sha256 of the APK "installed"
        self.pm_error = False
        self.pm_output: str | None = None
        self.sha_error = False
        self.sha_output: str | None = None
        self.session_kwargs: list[dict] = []
        self.session_phases = False  # FakeSession emits emulator_* phase events when True
        self.session_warnings: list[str] = []  # FakeSession.warnings (EmulatorSession.warnings)
        self.scan_calls = 0
        self.missing_apks: set[str] = set()
        self.skipped: list = []  # (path, reason) the fake scanner reports as unreadable
        self.capture_devices: list = []
        self.events: list[dict] = []
        self.fail_apps: set[str] = set()
        self.anchor = (100, 100)
        self.raw_color = (200, 200, 200)
        self.raw_image = None  # a callable returning the raw PIL image, else a small grey one
        self.density = 420
        self.cancel = threading.Event()
        self.write()

    def write(self):
        (self.dir / "project.yaml").write_text(
            yaml.safe_dump(self.data, sort_keys=False), encoding="utf-8")

    def project(self):
        return load_project(self.dir)

    def manifest(self):
        return Manifest.load(self.dir / "cache" / "manifest.json")

    def apk_scanner(self, folder, aapt2, timeout, cache=None):
        self.scan_calls += 1
        groups = {pkg: [ApkInfo(Path(folder) / f"{pkg}.apk", pkg, code, name, [], 0.0)]
                  for pkg, (code, name) in self.versions.items() if pkg not in self.missing_apks}
        return groups, list(self.skipped)

    def capture(self, adb, driver, app, screen, raw_png, dump_xml, failures_dir,
                density, ref_density, *, device):
        self.capture_devices.append(device)
        self.log.append(("capture", app.code, screen.name))
        if app.code in self.fail_apps:
            try:
                raise AdbTimeout("adb timed out")
            except AdbTimeout as e:
                raise CaptureError(f"Capture failed for app {app.code}: timed out") from e
        x, y = self.anchor
        raw_png.parent.mkdir(parents=True, exist_ok=True)
        dump_xml.write_text(XML.format(x0=x - 20, y0=y - 20, x1=x + 20, y1=y + 20),
                            encoding="utf-8")
        img = self.raw_image() if self.raw_image else Image.new("RGB", (108, 240), self.raw_color)
        img.save(raw_png)

    def run(self, selection=None):
        self.events = []
        return pipeline.run(
            self.project(), self.settings, selection or Selection(), self.on_event, self.cancel,
            session_factory=lambda s, d, **kw: FakeSession(self, s, d, **kw),
            apk_scanner=self.apk_scanner, capture=self.capture,
            driver_factory=lambda adb, serial: object())

    def on_event(self, event):
        json.dumps(event)  # every event must be JSON-serialisable for the CLI
        self.events.append(event)

    def plan(self, selection=None):
        project = self.project()
        digests = {a.code: file_digest(self.dir / "apks" / f"{a.package}.apk")
                   for a in project.apps}
        return plan_work(project, self.manifest(), digests, selection or Selection(),
                         pipeline.effective_status_bar(project, self.settings))

    def of(self, kind):
        return [e for e in self.events if e["event"] == kind]
