# Written by Claude (Claude Opus 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Pipeline tests with fakes only: fake emulator session, fake capture, fake APK resolver."""

import copy
import json
import logging
import shutil
import threading
from pathlib import Path

import pytest
import yaml
from PIL import Image

from bsg import pipeline
from bsg.apks import ApkInfo
from bsg.capture import CaptureError
from bsg.config import load_project
from bsg.device import AdbError, AdbTimeout
from bsg.manifest import Manifest, file_digest
from bsg.pipeline import CaptureJob, Selection, ShotJob, plan_work
from bsg.settings import Settings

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
        env.session_kwargs.append(kw)
        self.adb = FakeAdb(env)
        self.serial = "emulator-5554"
        self.density = env.density
        self.screen = (1080, 2400)

    def __enter__(self):
        self.env.log.append(("session", self.device.name))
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
        self.settings = Settings(sdk_root=sdk, projects_dir=tmp_path)
        self.log: list = []
        self.on_device: dict[str, str] = {}  # package -> sha256 of the APK "installed"
        self.pm_error = False
        self.pm_output: str | None = None
        self.sha_error = False
        self.sha_output: str | None = None
        self.session_kwargs: list[dict] = []
        self.scan_calls = 0
        self.missing_apks: set[str] = set()
        self.skipped: list = []  # (path, reason) the fake scanner reports as unreadable
        self.capture_devices: list = []
        self.events: list[dict] = []
        self.fail_apps: set[str] = set()
        self.anchor = (100, 100)
        self.raw_color = (200, 200, 200)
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
        Image.new("RGB", (108, 240), self.raw_color).save(raw_png)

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


@pytest.fixture()
def env(tmp_path):
    return Env(tmp_path)


def test_fresh_project_plans_everything(env):
    captures, shots = env.plan()
    assert captures == [CaptureJob("QUR", "phone", "home"), CaptureJob("QXH", "phone", "home")]
    assert len(shots) == 4
    assert set(shots) == {ShotJob("onboarding", code, "phone", nn)
                          for code in ("QUR", "QXH") for nn in (1, 2)}

    summary = env.run()
    assert summary.failed == [] and summary.cancelled is False and summary.done == 6
    assert env.of("run_start") == [{"event": "run_start", "captures": 2, "shots": 4}]
    assert [e for e in env.log if e[0] not in ("capture", "pm path")] == [
        ("session", "phone"), ("install", "org.x.qur.apk"), ("install", "org.x.qxh.apk")]
    out = env.dir / "output" / "onboarding" / "phone"
    for name in ("1.QUR-01-uno", "1.QUR-02-dos", "2.QXH-01-uno", "2.QXH-02-dos"):
        assert (out / f"{name}.png").is_file()
    assert (out / "raw" / "1-QUR-02-dos_raw.png").is_file()
    assert (env.dir / "cache" / "raw" / "QUR-phone-home.png").is_file()
    assert (env.dir / "cache" / "raw" / "QUR-phone-home.xml").is_file()
    shot_events = env.of("shot")
    assert all(e["status"] == "ok" and Path(e["path"]).is_file() for e in shot_events)
    assert env.of("run_end") == [{"event": "run_end", "done": 6, "failed": 0, "cancelled": False}]
    m = env.manifest()
    assert m.get("capture:QUR:phone:home")["density"] == 420
    assert m.get("capture:QUR:phone:home")["screen"] == [1080, 2400]
    assert m.versions == {"QUR": "1.0 (1)", "QXH": "1.0 (1)"}

    assert env.plan() == ([], [])  # nothing left to do


def test_overlay_change_replans_only_that_shot_no_capture(env):
    env.run()
    env.data["image_sets"]["onboarding"]["shots"][1]["overlays"][0]["offset"] = [30, 0]
    env.write()
    captures, shots = env.plan()
    assert captures == []
    assert shots == [ShotJob("onboarding", "QUR", "phone", 2), ShotJob("onboarding", "QXH", "phone", 2)]
    env.log.clear()
    summary = env.run()
    assert summary.failed == [] and summary.done == 2
    assert env.log == []  # no session, no install, no capture


def test_asset_file_change_replans_shots_that_use_it(env):
    env.run()
    Image.new("RGBA", (5, 5), (255, 0, 0, 255)).save(env.dir / "assets" / "hand.png")
    assert env.plan() == ([], [ShotJob("onboarding", "QUR", "phone", 2),
                               ShotJob("onboarding", "QXH", "phone", 2)])


def test_missing_output_replans_shot(env):
    env.run()
    (env.dir / "output" / "onboarding" / "phone" / "2.QXH-01-uno.png").unlink()
    assert env.plan() == ([], [ShotJob("onboarding", "QXH", "phone", 1)])


def test_selection_limits_work(env):
    sel = Selection(apps={"QUR"}, shots={1})
    captures, shots = env.plan(sel)
    assert captures == [CaptureJob("QUR", "phone", "home")]
    assert shots == [ShotJob("onboarding", "QUR", "phone", 1)]
    summary = env.run(sel)
    assert summary.done == 2 and summary.failed == []
    # every app's APK is still resolved, so the version record is complete (no false rotation)
    assert env.manifest().versions == {"QUR": "1.0 (1)", "QXH": "1.0 (1)"}
    assert ("install", "org.x.qxh.apk") not in env.log
    assert env.plan(Selection(image_sets={"other"})) == ([], [])


def test_recapture_forces_capture(env):
    env.run()
    env.log.clear()
    sel = Selection(apps={"QXH"}, recapture=True)
    captures, shots = env.plan(sel)
    assert captures == [CaptureJob("QXH", "phone", "home")]
    assert shots == [ShotJob("onboarding", "QXH", "phone", 1), ShotJob("onboarding", "QXH", "phone", 2)]
    summary = env.run(sel)
    assert summary.done == 3 and summary.failed == []
    assert ("capture", "QXH", "home") in env.log


def test_run_continues_after_capture_timeout(env):
    env.fail_apps = {"QUR"}
    summary = env.run()
    assert summary.cancelled is False
    assert len(summary.failed) == 2
    assert all("QUR" in f for f in summary.failed)
    caps = env.of("capture")
    assert [(c["app"], c["status"]) for c in caps] == [("QUR", "failed"), ("QXH", "ok")]
    assert "timed out" in caps[0]["error"]
    shots = {(e["app"], e["nn"]): e for e in env.of("shot")}
    assert shots[("QUR", 1)]["status"] == "failed" and shots[("QUR", 1)]["error"]
    assert shots[("QXH", 1)]["status"] == "ok" and shots[("QXH", 2)]["status"] == "ok"
    out = env.dir / "output" / "onboarding" / "phone"
    assert (out / "2.QXH-01-uno.png").is_file() and (out / "2.QXH-02-dos.png").is_file()
    assert not (out / "1.QUR-01-uno.png").exists()
    assert env.of("run_end")[0]["failed"] == 2
    assert ("install", "org.x.qxh.apk") in env.log


def test_rerun_after_partial_failure_only_redoes_remainder(env):
    env.fail_apps = {"QUR"}
    env.run()
    env.fail_apps = set()
    captures, shots = env.plan()
    assert captures == [CaptureJob("QUR", "phone", "home")]
    assert shots == [ShotJob("onboarding", "QUR", "phone", 1), ShotJob("onboarding", "QUR", "phone", 2)]
    env.log.clear()
    summary = env.run()
    assert summary.failed == [] and summary.done == 3
    assert [e for e in env.log if e[0] == "capture"] == [("capture", "QUR", "home")]


def test_cancel_between_jobs(env):
    def on_event(event):
        env.events.append(event)
        if event["event"] == "shot":
            env.cancel.set()

    env.on_event = on_event
    summary = env.run()
    assert summary.cancelled is True
    assert len(env.of("shot")) == 1
    assert env.of("run_end")[0]["cancelled"] is True
    m = env.manifest()
    assert sorted(m.entries) == [
        "capture:QUR:phone:home", "capture:QXH:phone:home", "shot:onboarding:QUR:phone:01"]


def test_cancel_before_start_does_nothing(env):
    env.cancel.set()
    summary = env.run()
    assert summary.cancelled is True and summary.done == 0
    assert env.log == []


def test_anchor_moved_warning(env):
    sel = Selection(apps={"QUR"}, shots={2})
    env.run(sel)
    assert env.of("warning") == []

    env.anchor = (140, 100)  # 40 px > 24 * k (k = 420 / 420 = 1)
    summary = env.run(Selection(apps={"QUR"}, shots={2}, recapture=True))
    warnings = env.of("warning")
    assert len(warnings) == 1 and summary.warnings == [warnings[0]["message"]]
    msg = warnings[0]["message"]
    assert "QUR" in msg and "dos" in msg and "1" in msg

    env.anchor = (150, 100)  # only 10 px from the last capture (140, 100)
    summary = env.run(Selection(apps={"QUR"}, shots={2}, recapture=True))
    assert env.of("warning") == [] and summary.warnings == []


def test_anchor_moved_warning_uses_previous_release(env):
    sel = Selection(apps={"QUR"}, shots={2})
    env.run(sel)
    env.versions["org.x.qur"] = (2, "2.0")  # new release: output is rotated aside
    env.anchor = (140, 100)
    summary = env.run(sel)
    assert (env.dir / "previous_version_images" / "onboarding" / "phone" / "1.QUR-02-dos.png").is_file()
    assert len(summary.warnings) == 1

    m = env.manifest()
    m.previous_anchors = {"shot:onboarding:QUR:phone:02": {"0": [100, 100]}}
    m.entries = {}
    m.save()
    env.anchor = (110, 100)
    summary = env.run(sel)
    assert summary.warnings == []


def test_anchor_error_marks_shot_failed_and_run_continues(env):
    env.anchor = (5000, 100)  # off screen
    summary = env.run()
    shots = {(e["app"], e["nn"]): e["status"] for e in env.of("shot")}
    assert shots == {("QUR", 1): "ok", ("QUR", 2): "failed", ("QXH", 1): "ok", ("QXH", 2): "failed"}
    assert len(summary.failed) == 2


def test_manifest_load_warning_is_reported(env):
    (env.dir / "cache").mkdir()
    (env.dir / "cache" / "manifest.json").write_text("{not json", encoding="utf-8")
    env.run()
    assert len(env.of("warning")) == 1
    assert "manifest" in env.of("warning")[0]["message"].lower()


def test_missing_apk_stops_before_rotation_or_work(env):
    env.run()
    env.versions["org.x.qur"] = (2, "2.0")
    env.missing_apks = {"org.x.qxh"}
    env.log.clear()
    summary = env.run()
    assert len(summary.failed) == 1 and "org.x.qxh" in summary.failed[0] and summary.done == 0
    assert env.log == []
    assert env.manifest().versions == {"QUR": "1.0 (1)", "QXH": "1.0 (1)"}
    assert not (env.dir / "previous_version_images").exists()
    assert env.of("run_end")[0]["failed"] == 1


def test_session_failure_fails_that_devices_shots(env):
    class Broken(FakeSession):
        def __enter__(self):
            raise AdbTimeout("boot timed out")

    summary = pipeline.run(
        env.project(), env.settings, Selection(), env.on_event, env.cancel,
        session_factory=lambda s, d, **kw: Broken(env, s, d), apk_scanner=env.apk_scanner,
        capture=env.capture, driver_factory=lambda adb, serial: object())
    assert len(summary.failed) == 4
    assert [c["status"] for c in env.of("capture")] == ["failed", "failed"]
    assert "boot timed out" in env.of("capture")[0]["error"]


def test_bad_selector_fails_only_that_shot(env):
    env.data["image_sets"]["onboarding"]["shots"][1]["per_app"] = {
        "QUR": {"overlays": [{"ring": {}, "on": {"bogus": "x"}}]}}
    env.write()
    summary = env.run()
    shots = {(e["app"], e["nn"]): e["status"] for e in env.of("shot")}
    assert shots == {("QUR", 1): "ok", ("QUR", 2): "failed", ("QXH", 1): "ok", ("QXH", 2): "ok"}
    assert len(summary.failed) == 1 and "QUR" in summary.failed[0]
    assert env.of("run_end")[0]["failed"] == 1


def test_capture_entry_without_density_is_recaptured(env):
    env.run()
    m = env.manifest()
    entry = m.get("capture:QUR:phone:home")
    del entry["density"], entry["screen"]
    m.save()
    captures, shots = env.plan(Selection(apps={"QUR"}, shots={1}))
    assert shots == []  # the shot itself is fresh ...
    (env.dir / "output" / "onboarding" / "phone" / "1.QUR-01-uno.png").unlink()
    captures, shots = env.plan(Selection(apps={"QUR"}, shots={1}))
    assert captures == [CaptureJob("QUR", "phone", "home")]  # ... but its capture is redone
    summary = env.run(Selection(apps={"QUR"}, shots={1}))
    assert summary.failed == []
    assert env.manifest().get("capture:QUR:phone:home")["density"] == 420


def test_anchor_moved_warning_scales_with_density(env):
    env.density = 320  # k = 320 / 420, limit = 24 * k = about 18.3 px
    sel = Selection(apps={"QUR"}, shots={2})
    env.run(sel)
    env.anchor = (120, 100)  # 20 px: over the tablet limit, under the k = 1 limit of 24
    summary = env.run(Selection(apps={"QUR"}, shots={2}, recapture=True))
    assert len(summary.warnings) == 1
    env.anchor = (135, 100)  # 15 px from the last capture
    summary = env.run(Selection(apps={"QUR"}, shots={2}, recapture=True))
    assert summary.warnings == []


# ---------------------------------------------------------------- Task 16

def test_status_bar_setting_reaches_session_and_defaults_to_data(env):
    env.run()
    assert env.session_kwargs == [{"network": "data", "data_type": "4g"}]


def test_project_overrides_machine_status_bar_setting(env):
    env.settings.status_bar_network = "wifi"
    env.settings.status_bar_data_type = "3g"
    env.run()
    assert env.session_kwargs[-1] == {"network": "wifi", "data_type": "3g"}
    env.data["project"]["status_bar_network"] = "both"
    env.data["project"]["status_bar_data_type"] = "lte"
    env.write()
    env.run(Selection(recapture=True))
    assert env.session_kwargs[-1] == {"network": "both", "data_type": "lte"}


def test_changing_status_bar_makes_everything_stale(env):
    env.run()
    assert env.plan() == ([], [])
    env.settings.status_bar_network = "both"
    captures, shots = env.plan()
    assert len(captures) == 2 and len(shots) == 4
    env.settings.status_bar_network = "data"
    env.settings.status_bar_data_type = "lte"
    captures, shots = env.plan()
    assert len(captures) == 2 and len(shots) == 4
    env.settings.status_bar_data_type = "4g"
    assert env.plan() == ([], [])
    env.data["project"]["status_bar_data_type"] = "5g"  # a project override counts too
    env.write()
    assert len(env.plan()[0]) == 2


def installs(env):
    return [e for e in env.log if e[0] == "install"]


def recapture_all(env):
    env.log.clear()
    return env.run(Selection(recapture=True))


def test_apk_already_on_device_with_same_hash_is_not_reinstalled(env):
    env.run()
    assert installs(env) == [("install", "org.x.qur.apk"), ("install", "org.x.qxh.apk")]
    summary = recapture_all(env)
    assert summary.failed == []
    assert installs(env) == []
    assert ("pm path", "org.x.qur") in env.log
    assert any(e[0] == "sha256sum" and e[1].endswith("/base.apk") for e in env.log)
    assert {e["event"] for e in env.events} <= {"run_start", "capture", "shot", "run_end"}


def test_other_build_on_device_is_reinstalled(env):
    env.run()
    env.on_device["org.x.qur"] = "0" * 64  # someone installed a different build
    recapture_all(env)
    assert installs(env) == [("install", "org.x.qur.apk")]


def test_device_is_the_source_of_truth_not_the_manifest(env):
    env.run()
    assert not any(k.startswith("installed:") for k in env.manifest().entries)
    (env.dir / "apks" / "org.x.qur.apk").write_bytes(b"a new build")
    recapture_all(env)
    assert installs(env) == [("install", "org.x.qur.apk")]
    recapture_all(env)  # the device now has the new build
    assert installs(env) == []


def test_app_missing_from_device_is_reinstalled(env):
    env.run()
    del env.on_device["org.x.qxh"]
    recapture_all(env)
    assert installs(env) == [("install", "org.x.qxh.apk")]


def test_two_package_paths_means_reinstall(env):
    env.run()
    env.pm_output = "package:/data/app/a/base.apk\npackage:/data/app/a/split_config.apk"
    recapture_all(env)
    assert len(installs(env)) == 2
    assert not any(e[0] == "sha256sum" for e in env.log)


def test_pm_path_error_means_reinstall(env):
    env.run()
    env.pm_error = True
    recapture_all(env)
    assert len(installs(env)) == 2


def test_sha256sum_error_means_reinstall(env):
    env.run()
    env.sha_error = True
    recapture_all(env)
    assert len(installs(env)) == 2


def test_unparseable_output_means_reinstall(env):
    env.run()
    env.pm_output = "something odd"
    recapture_all(env)
    assert len(installs(env)) == 2
    env.pm_output = None
    env.sha_output = "sha256sum: not found"
    recapture_all(env)
    assert len(installs(env)) == 2


def test_path_with_spaces_is_one_argv_element(env):
    env.run()
    seen = []
    real = FakeAdb.shell

    def shell(self, *args, timeout=None):
        if args[0] == "pm":
            return "package:/data/app/my dir/org.x.qur-1/base.apk"
        seen.append(args)
        return f"{self.env.on_device['org.x.qur']}  {args[1]}"

    FakeAdb.shell = shell
    try:
        recapture_all(env)
    finally:
        FakeAdb.shell = real
    assert seen[0] == ("sha256sum", "/data/app/my dir/org.x.qur-1/base.apk")
    assert [e for e in installs(env) if e[1] == "org.x.qur.apk"] == []


def test_apk_folder_oserror_reports_real_error_and_stops_before_rotation(env):
    env.run()
    env.versions["org.x.qur"] = (2, "2.0")

    def scanner(folder, aapt2, timeout, cache=None):
        raise OSError("The network name cannot be found")

    env.apk_scanner = scanner
    env.log.clear()
    summary = env.run()
    assert len(summary.failed) == 1 and "network name" in summary.failed[0]
    assert env.log == [] and summary.done == 0
    assert not (env.dir / "previous_version_images").exists()


def test_apks_are_scanned_once_per_run_for_all_apps(env):
    env.run()
    assert env.scan_calls == 1
    env.run(Selection(recapture=True))
    assert env.scan_calls == 2


def test_apk_cache_is_passed_in_and_saved_even_on_a_no_op_run(env):
    real = env.apk_scanner

    def scanner(folder, aapt2, timeout, cache=None):
        cache["seen"] = {"size": 1}
        return real(folder, aapt2, timeout, cache)

    env.apk_scanner = scanner
    env.run()
    assert env.manifest().apk_cache == {"seen": {"size": 1}}
    m = env.manifest()
    m.apk_cache = {}
    m.save()
    env.run()  # nothing to do, yet the cache is written back
    assert env.of("run_start")[0]["captures"] == 0
    assert env.manifest().apk_cache == {"seen": {"size": 1}}


# ---------------------------------------------------------------- final fix wave

OUT = ("output", "onboarding", "phone")


def out(env, *parts):
    return env.dir.joinpath(*OUT, *parts)


def use_jpg(env, scale=None):
    env.data["image_sets"]["onboarding"]["export"] = (
        {"format": "jpg", "scale": scale} if scale else {"format": "jpg"})
    env.write()


# item 1: unreadable APKs

def test_unreadable_apk_is_reported_as_a_warning(env):
    env.skipped = [(env.dir / "apks" / "notes.apk", "not an APK")]
    summary = env.run()
    assert summary.failed == []
    assert any("notes.apk" in w["message"] and "not an APK" in w["message"]
               for w in env.of("warning"))
    assert any("notes.apk" in w for w in summary.warnings)


def test_unreadable_apk_matching_an_apps_glob_fails_it_before_rotation(env):
    env.run()
    env.versions["org.x.qur"] = (2, "2.0")
    env.skipped = [(env.dir / "apks" / "QXH-1.1.apk", "truncated")]  # matches qxh-*.apk
    env.log.clear()
    summary = env.run()
    assert len(summary.failed) == 1
    assert "QXH-1.1.apk" in summary.failed[0] and "QXH" in summary.failed[0]
    assert env.log == [] and summary.done == 0
    assert not (env.dir / "previous_version_images").exists()
    assert env.manifest().versions == {"QUR": "1.0 (1)", "QXH": "1.0 (1)"}


# items 2 and 3: apps added/removed, stale output cleanup

def test_shot_entry_records_every_written_path(env):
    use_jpg(env, scale={"percent": 50})
    env.run()
    assert env.manifest().get("shot:onboarding:QUR:phone:01")["paths"] == [
        "output/onboarding/phone/1.QUR-01-uno.png",
        "output/onboarding/phone/scaled/1.QUR-01-uno.jpg",
        "output/onboarding/phone/raw/1-QUR-01-uno_raw.png"]


def test_renamed_slug_removes_the_old_files(env):
    env.run()
    old = [out(env, "1.QUR-01-uno.png"), out(env, "raw", "1-QUR-01-uno_raw.png")]
    assert all(p.is_file() for p in old)
    env.data["image_sets"]["onboarding"]["shots"][0]["slug"] = "one"
    env.write()
    summary = env.run()
    assert summary.failed == []
    assert not any(p.exists() for p in old)
    assert out(env, "1.QUR-01-one.png").is_file()
    assert out(env, "raw", "1-QUR-01-one_raw.png").is_file()


def test_jpg_to_png_removes_the_old_jpg(env):
    use_jpg(env)
    env.run()
    jpg = out(env, "1.QUR-01-uno.jpg")
    assert jpg.is_file()
    env.data["image_sets"]["onboarding"]["export"] = {"format": "png"}
    env.write()
    summary = env.run()
    assert summary.failed == [] and not jpg.exists()
    assert out(env, "1.QUR-01-uno.png").is_file()


def test_users_own_files_in_output_are_never_removed(env):
    mine = out(env, "my-notes.png")
    mine.parent.mkdir(parents=True)
    mine.write_bytes(b"mine")
    env.run()
    env.data["image_sets"]["onboarding"]["shots"].pop()  # shot 02 "dos" no longer exists
    env.write()
    summary = env.run()
    assert mine.read_bytes() == b"mine"
    assert not out(env, "1.QUR-02-dos.png").exists()
    assert not out(env, "raw", "1-QUR-02-dos_raw.png").exists()
    assert out(env, "1.QUR-01-uno.png").is_file()
    assert len([w for w in summary.warnings if "1.QUR-02-dos.png" in w]) == 1
    assert "shot:onboarding:QUR:phone:02" not in env.manifest().entries


def test_no_cleanup_after_apk_failure_or_cancel_and_selection_is_not_cleanup(env):
    env.run()
    env.run(Selection(apps={"QUR"}))  # a narrower selection removes nothing
    assert out(env, "2.QXH-01-uno.png").is_file()
    env.data["image_sets"]["onboarding"]["shots"].pop()
    env.write()
    env.missing_apks = {"org.x.qxh"}
    env.run()
    assert out(env, "1.QUR-02-dos.png").is_file()
    env.missing_apks = set()
    env.cancel.set()
    env.run()
    assert out(env, "1.QUR-02-dos.png").is_file()
    env.cancel.clear()
    env.run()
    assert not out(env, "1.QUR-02-dos.png").exists()


def test_adding_an_app_does_not_rotate_or_redo_the_others(env):
    env.run()
    env.data["apps"].append({"code": "QAB", "order": 3, "name": "Q3", "package": "org.x.qab",
                             "apk": "qab-*.apk"})
    env.write()
    env.versions["org.x.qab"] = (1, "1.0")
    (env.dir / "apks" / "org.x.qab.apk").write_bytes(b"qab")
    env.log.clear()
    summary = env.run()
    assert summary.failed == []
    assert not (env.dir / "previous_version_images").exists()
    assert [e for e in env.log if e[0] == "capture"] == [("capture", "QAB", "home")]
    assert out(env, "1.QUR-01-uno.png").is_file() and out(env, "3.QAB-01-uno.png").is_file()


def test_removing_an_app_neither_rotates_nor_keeps_its_images(env):
    env.run()
    env.data["apps"].pop()
    env.write()
    summary = env.run()
    assert summary.failed == []
    assert not (env.dir / "previous_version_images").exists()
    assert out(env, "1.QUR-01-uno.png").is_file()
    assert not out(env, "2.QXH-01-uno.png").exists()
    assert env.manifest().versions == {"QUR": "1.0 (1)"}


# item 4: staleness checks every path the shot writes

@pytest.mark.parametrize("rel", [("scaled", "1.QUR-01-uno.jpg"), ("raw", "1-QUR-01-uno_raw.png")])
def test_missing_scaled_or_raw_copy_replans_the_shot(env, rel):
    use_jpg(env, scale={"percent": 50})
    env.run()
    out(env, *rel).unlink()
    assert env.plan() == ([], [ShotJob("onboarding", "QUR", "phone", 1)])


# item 5: manifest save failures

def _break_saves_from_first_capture(env, monkeypatch):
    real_save = Manifest.save
    broken = {"on": False}

    def save(self):
        if broken["on"]:
            raise PermissionError(13, "locked by Dropbox", str(self.path))
        return real_save(self)

    monkeypatch.setattr(Manifest, "save", save)
    real_capture = env.capture

    def capture(*a, **k):
        broken["on"] = True
        return real_capture(*a, **k)

    env.capture = capture
    return broken


def test_manifest_save_failure_does_not_abort_the_run(env, monkeypatch):
    _break_saves_from_first_capture(env, monkeypatch)
    summary = env.run()
    assert summary.failed == [] and summary.done == 6
    assert [c["status"] for c in env.of("capture")] == ["ok", "ok"]
    assert all(e["status"] == "ok" for e in env.of("shot"))
    saves = [w for w in summary.warnings if "manifest" in w.lower()]
    # once when saving first fails (not once per job), once when the end-of-run save fails too
    assert len(saves) == 2 and "locked by Dropbox" in saves[0]
    assert "next run" in saves[1]


def test_manifest_is_saved_at_the_end_once_the_lock_clears(env, monkeypatch):
    broken = _break_saves_from_first_capture(env, monkeypatch)

    def on_event(e):
        env.events.append(e)
        if e["event"] == "shot" and len(env.of("shot")) == 4:
            broken["on"] = False

    env.on_event = on_event
    env.run()
    assert env.plan() == ([], [])


def test_rotation_failure_stops_before_work_without_crashing(env, monkeypatch):
    env.run()
    env.versions["org.x.qur"] = (2, "2.0")

    def rotate(*a, **k):
        raise PermissionError(13, "locked by Dropbox")

    monkeypatch.setattr(pipeline, "rotate_if_new_release", rotate)
    env.log.clear()
    summary = env.run()
    assert len(summary.failed) == 1 and "locked by Dropbox" in summary.failed[0]
    assert env.log == [] and summary.done == 0
    assert out(env, "1.QUR-01-uno.png").is_file()


# item 6: --recapture of a shared screen

def test_recapture_of_a_shared_screen_makes_its_other_shots_stale(env):
    env.run()
    env.raw_color = (10, 10, 10)
    env.run(Selection(apps={"QUR"}, shots={1}, recapture=True))
    assert env.plan() == ([], [ShotJob("onboarding", "QUR", "phone", 2)])


# item 7: project path given relative or absolute, or moved

def test_project_dir_is_resolved(env, monkeypatch):
    monkeypatch.chdir(env.dir.parent)
    assert load_project(Path("proj")).dir == env.dir.resolve()
    assert load_project(Path("proj")).dir.is_absolute()


def test_fingerprints_survive_moving_the_project_folder(env, tmp_path):
    env.run()
    moved = tmp_path / "moved"
    shutil.copytree(env.dir, moved)
    project = load_project(moved)
    digests = {a.code: file_digest(moved / "apks" / f"{a.package}.apk") for a in project.apps}
    manifest = Manifest.load(moved / "cache" / "manifest.json")
    assert plan_work(project, manifest, digests, Selection(),
                     pipeline.effective_status_bar(project, env.settings)) == ([], [])


# item 9: Failed lines in the log

def test_failed_shot_and_capture_log_failed_lines(env, caplog):
    env.fail_apps = {"QUR"}
    env.anchor = (5000, 100)  # QXH shot 02 fails at compose
    with caplog.at_level(logging.INFO, logger="bsg"):
        env.run()
    msgs = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("Failed capture capture:QUR:phone:home") for m in msgs)
    assert any(m.startswith("Failed shot shot:onboarding:QXH:phone:02") for m in msgs)
    assert any(m.startswith("Failed shot shot:onboarding:QUR:phone:01") for m in msgs)
    assert "Completed shot shot:onboarding:QXH:phone:02" not in msgs


def test_install_failure_logs_failed_line(env, caplog, monkeypatch):
    def install(self, apk):
        raise AdbError("no space left")

    monkeypatch.setattr(FakeAdb, "install", install)
    with caplog.at_level(logging.INFO, logger="bsg"):
        env.run()
    msgs = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("Failed app QUR on phone") and "no space left" in m for m in msgs)
    assert not any(m.startswith("Completed app QUR") for m in msgs)


# item 10: failure files are named per device

def test_capture_is_told_the_device(env):
    env.run()
    assert env.capture_devices == ["phone", "phone"]


# item 13: an emulator that stops responding

def _four_screens(env):
    names = ("home", "s2", "s3", "s4")
    env.data["screens"] = {n: {"steps": []} for n in names}
    env.data["image_sets"]["onboarding"]["shots"] = [{"slug": n, "screen": n} for n in names]
    env.write()


def test_device_abandoned_after_three_consecutive_adb_timeouts(env):
    _four_screens(env)
    env.fail_apps = {"QUR"}
    summary = env.run()
    assert [e for e in env.log if e[0] == "capture"] == [
        ("capture", "QUR", "home"), ("capture", "QUR", "s2"), ("capture", "QUR", "s3")]
    caps = env.of("capture")
    assert len(caps) == 8 and all(c["status"] == "failed" for c in caps)
    assert all("not responding" in c["error"] for c in caps[3:])
    assert ("install", "org.x.qxh.apk") not in env.log
    assert len(summary.failed) == 8


def test_a_success_resets_the_timeout_count(env):
    _four_screens(env)
    env.fail_apps = {"QUR"}
    real = env.capture

    def capture(adb, driver, app, screen, *a, **k):
        if screen.name == "s3":
            env.fail_apps = set()
            try:
                return real(adb, driver, app, screen, *a, **k)
            finally:
                env.fail_apps = {"QUR"}
        return real(adb, driver, app, screen, *a, **k)

    env.capture = capture
    env.run()
    assert len([e for e in env.log if e[0] == "capture" and e[1] == "QUR"]) == 4


def test_recorded_paths_outside_output_are_never_deleted(env):
    env.run()
    outside = env.dir.parent / "outside.png"
    outside.write_bytes(b"keep")
    m = env.manifest()
    m.entries["shot:gone:QUR:phone:01"] = {"fp": "x", "paths": [
        "project.yaml", "../outside.png", "output", "output/../project.yaml"]}
    m.save()
    env.run()
    assert outside.read_bytes() == b"keep" and (env.dir / "project.yaml").is_file()
    assert (env.dir / "output").is_dir()
    assert "shot:gone:QUR:phone:01" not in env.manifest().entries


def test_case_only_rename_takes_the_new_case(env):
    env.run()
    env.data["image_sets"]["onboarding"]["shots"][0]["slug"] = "UNO"
    env.write()
    env.run()
    names = {p.name for p in out(env).iterdir()}
    assert "1.QUR-01-UNO.png" in names and "1.QUR-01-uno.png" not in names


def test_stale_cleanup_never_deletes_a_current_shots_expected_file(env):
    env.run()
    expected = out(env, "1.QUR-02-dos.png")
    # an orphaned entry (for a shot no longer in the project) recorded that same file
    m = env.manifest()
    m.entries["shot:onboarding:QUR:phone:99"] = {"fp": "x", "paths": [
        "output/onboarding/phone/1.QUR-02-dos.png"]}
    m.entries.pop("shot:onboarding:QUR:phone:02")  # the current shot has no entry of its own
    m.save()
    summary = env.run(Selection(shots={1}))  # shot 02 is not selected
    assert expected.is_file()
    assert "shot:onboarding:QUR:phone:99" not in env.manifest().entries
    assert not [w for w in summary.warnings if "1.QUR-02-dos.png" in w]
