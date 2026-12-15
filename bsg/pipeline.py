# Written by Claude (Claude Opus 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Plan the stale work (captures and shots) for a project, then run it.

Run order: check every name and deep-link template, resolve every app's APK (one scan of
the APK folder), rotate the previous release aside if a version changed, plan, capture
(one emulator session per device; an app is installed once per session unless that AVD
already has this exact APK), compose and export each planned shot, then remove output
files this tool wrote earlier that no current shot owns any more. The manifest is saved
after every finished job, so a cancelled or crashed run resumes where it stopped.
"""

import copy
import dataclasses
import fnmatch
import logging
import math
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from bsg import strings_t
from bsg.apks import ApkError, ApkInfo, pick_newest, scan_folder
from bsg.capture import CaptureError, capture_screen
from bsg.config import AppSpec, ConfigError, ImageSetSpec, Project, ShotSpec, expand, shot_spec
from bsg.compose import compose_overlays
from bsg.device import AdbError, AdbTimeout, EmulatorSession, prep_commands
from bsg.export import export_raw, export_shot, output_paths
from bsg.manifest import Manifest, file_digest, fingerprint, version_label
from bsg.overlays import AnchorError, OverlayError, resolve_asset, resolve_shot
from bsg.release import rotate_if_new_release
from bsg.settings import Settings, SettingsError, tool_path
from bsg.status_bar import add_4g_icon, icon_fingerprint
from bsg.steps import U2Driver
from bsg.uitree import SelectorError, parse_hierarchy

_log = logging.getLogger(__name__)

ANCHOR_MOVE_LIMIT = 24  # reference px; multiplied by k = density / ref_density
ADB_TIMEOUT_LIMIT = 3  # consecutive adb timeouts before a device's remaining jobs fail fast


@dataclass
class Selection:
    image_sets: set[str] | None = None
    apps: set[str] | None = None
    shots: set[int] | None = None
    recapture: bool = False
    # Exact (image_set, app, device, nn) cells; when set, only those shots are planned.
    cells: set[tuple[str, str, str, int]] | None = None


@dataclass(frozen=True)
class CaptureJob:
    app: str
    device: str
    screen: str


@dataclass(frozen=True)
class ShotJob:
    image_set: str
    app: str
    device: str
    nn: int


@dataclass
class RunSummary:
    done: int
    failed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    cancelled: bool = False


# ---------------------------------------------------------------- keys, paths, fingerprints

def capture_key(job: CaptureJob) -> str:
    return f"capture:{job.app}:{job.device}:{job.screen}"


def shot_key(job: ShotJob) -> str:
    return f"shot:{job.image_set}:{job.app}:{job.device}:{job.nn:02d}"


def raw_paths(project: Project, job: CaptureJob) -> tuple[Path, Path]:
    """(raw PNG, UI dump XML) in the project's capture cache."""
    stem = f"{job.app}-{job.device}-{job.screen}"
    raw_dir = project.dir / "cache" / "raw"
    return raw_dir / f"{stem}.png", raw_dir / f"{stem}.xml"


def output_dir(project: Project, image_set: str, device: str) -> Path:
    return project.dir / "output" / image_set / device


def export_fields(image_set: ImageSetSpec, app: AppSpec, device: str, spec: ShotSpec) -> dict:
    return {"order": app.order, "code": app.code, "nn": spec.nn, "slug": spec.slug,
            "device": device, "set": image_set.name, "scheme": app.scheme or ""}


def shot_paths(project: Project, image_set: ImageSetSpec, app: AppSpec, device: str,
               spec: ShotSpec) -> list[Path]:
    """Every file the shot's export writes: full PNG, scaled or extra-format copy, raw copy."""
    return output_paths(image_set, export_fields(image_set, app, device, spec),
                        output_dir(project, image_set.name, device))


def _rel(project: Project, path: Path) -> str:
    """`path` relative to the project folder, with forward slashes (absolute if outside)."""
    try:
        return Path(path).relative_to(project.dir).as_posix()
    except ValueError:
        return str(path)


def _app(project: Project, code: str) -> AppSpec:
    return next(a for a in project.apps if a.code == code)


def effective_status_bar(project: Project, settings: Settings) -> tuple[str, str]:
    """(network, data_type) for the status bar: the project's override, else the machine setting."""
    return (project.status_bar_network or settings.status_bar_network,
            project.status_bar_data_type or settings.status_bar_data_type)


# Bump whenever capture behaviour changes (e.g. how scrolling is performed); it is part of
# capture_fp, so a bump re-captures everything once.
ENGINE_CAPTURE_VERSION = 2


def capture_fp(project: Project, app: AppSpec, device: str, screen: str, apk_digest: str,
               status_bar: tuple[str, str]) -> str:
    """APK hash + device profile + device-prep settings (incl. status bar) + screen steps.

    The app's package and scheme and the project's ref_density are included too: the
    steps are expanded with them, so changing one changes what is captured. So is
    ENGINE_CAPTURE_VERSION.
    """
    dev = project.devices[device]
    return fingerprint(apk_digest, dataclasses.asdict(dev),
                       prep_commands(dev.orientation, False, *status_bar),
                       project.screens[screen].steps,
                       app.package, app.scheme, project.ref_density, ENGINE_CAPTURE_VERSION)


def _asset_inputs(spec: ShotSpec, app: AppSpec, project: Project) -> list:
    """Digest and settings of every asset the shot uses. A broken reference is recorded
    as such (so the shot stays stale and fails at compose with a clear message)."""
    out = []
    for ov in spec.overlays:
        if ov.asset is None:
            continue
        try:
            asset = resolve_asset(ov.asset, app, project)
            out.append([ov.asset, _rel(project, asset.file), list(asset.anchor), asset.zoom,
                        file_digest(asset.file)])
        except (OverlayError, OSError) as e:
            out.append([ov.asset, "unavailable", str(e)])
    return out


def adds_4g_icon(status_bar: tuple[str, str]) -> bool:
    """True when compose draws the 4G status-bar icon (the capture itself is like `none`)."""
    return status_bar[0] == "4g_overlay"


def shot_fp(project: Project, image_set: ImageSetSpec, app: AppSpec, spec: ShotSpec,
            cap_fp: str, raw_digest: str | None, status_bar_icon: bool = False) -> str:
    """Capture fp + raw PNG digest + shot spec + used assets + export spec + naming.

    The raw digest makes every shot of a screen stale when that screen is recaptured
    (e.g. by --recapture for one of its shots). The app's ring colour and the project's
    ref_density are included too, since both change the composed image, and so is the 4G
    status-bar icon (its file and version) when compose adds it.
    """
    return fingerprint(cap_fp, raw_digest, dataclasses.asdict(spec),
                       _asset_inputs(spec, app, project),
                       dataclasses.asdict(image_set.export), image_set.naming,
                       image_set.raw_naming, app.ring_color, project.ref_density,
                       icon_fingerprint() if status_bar_icon else None)


def raw_digest(project: Project, cap: CaptureJob) -> str | None:
    try:
        return file_digest(raw_paths(project, cap)[0])
    except OSError:
        return None


def cell_fingerprints(project: Project, image_set: ImageSetSpec, app: AppSpec, device: str,
                      spec: ShotSpec, apk_digest: str,
                      status_bar: tuple[str, str]) -> tuple[CaptureJob, str, str]:
    """(capture job, capture fp, shot fp) as the next run would compute them for one cell.
    Shared by plan_work and the review read-model so both agree on what is stale."""
    cap = CaptureJob(app.code, device, spec.screen)
    cfp = capture_fp(project, app, device, spec.screen, apk_digest, status_bar)
    return cap, cfp, shot_fp(project, image_set, app, spec, cfp, raw_digest(project, cap),
                             adds_4g_icon(status_bar))


def shot_overrides_used(image_set: ImageSetSpec, app: AppSpec, nn: int) -> bool:
    """True if this app's asset_set / asset_map / ring_color, or a per_app override on the
    shot, applies to the shot."""
    per_app = image_set.shots_raw[nn - 1].get("per_app") or {}
    return bool(app.asset_set or app.asset_map or app.ring_color or per_app.get(app.code))


def _expand_at(template: str, fields: dict, where: str) -> None:
    try:
        expand(template, fields)
    except ConfigError as e:
        raise ConfigError(str(e), where) from None


def validate_templates(project: Project) -> None:
    """Expand every naming, raw_naming and deep_link template for every app, device and
    shot that uses it, so an unknown or empty placeholder is a ConfigError (with the
    YAML path in `where`) before any APK scan, rotation or emulator work."""
    for image_set, device, app, nn in _selected_shots(project, Selection()):
        spec = shot_spec(image_set, nn, app.code, device)
        fields = export_fields(image_set, app, device, spec)
        for key in ("naming", "raw_naming"):
            _expand_at(getattr(image_set, key), fields, f"image_sets.{image_set.name}.{key}")
        link_fields = {"code": app.code, "order": app.order}
        if app.scheme is not None:
            link_fields["scheme"] = app.scheme
        for i, step in enumerate(project.screens[spec.screen].steps):
            if isinstance(step, dict) and len(step) == 1 and isinstance(step.get("deep_link"), str):
                _expand_at(step["deep_link"], link_fields,
                           f"screens.{spec.screen}.steps[{i}].deep_link")


# ---------------------------------------------------------------- planning

def _selected_shots(project: Project, selection: Selection):
    """Yield (image_set, device, app, nn) for every selected shot, in output order."""
    for set_name, image_set in project.image_sets.items():
        if selection.image_sets is not None and set_name not in selection.image_sets:
            continue
        for device in image_set.devices:
            for app in project.apps:
                if selection.apps is not None and app.code not in selection.apps:
                    continue
                for nn in range(1, len(image_set.shots_raw) + 1):
                    if selection.cells is not None:
                        if (set_name, app.code, device, nn) not in selection.cells:
                            continue
                    if selection.shots is None or nn in selection.shots:
                        yield image_set, device, app, nn


def _capture_is_fresh(project: Project, manifest: Manifest, job: CaptureJob, fp: str) -> bool:
    """Fresh only if the fp matches, both files exist, and the entry records the capture's
    density and screen size (compose needs them; an entry without them is recaptured)."""
    raw_png, dump_xml = raw_paths(project, job)
    entry = manifest.get(capture_key(job)) or {}
    return (manifest.is_fresh(capture_key(job), fp) and raw_png.is_file()
            and dump_xml.is_file() and "density" in entry and "screen" in entry)


def plan_work(project: Project, manifest: Manifest, apk_digests: dict[str, str],
              selection: Selection,
              status_bar: tuple[str, str] = ("data", "4g")) -> tuple[list[CaptureJob], list[ShotJob]]:
    """Captures and shots that are stale, limited to the selection.

    A shot is stale if its fingerprint changed or any file it writes (full PNG, scaled or
    extra-format copy, raw copy) is missing; with `recapture` every selected shot is.
    Only captures that a stale shot needs are planned, and only if they are stale too
    (or `recapture` is set).
    """
    captures: list[CaptureJob] = []
    shots: list[ShotJob] = []
    for image_set, device, app, nn in _selected_shots(project, selection):
        spec = shot_spec(image_set, nn, app.code, device)
        cap, cfp, fp = cell_fingerprints(project, image_set, app, device, spec,
                                         apk_digests[app.code], status_bar)
        job = ShotJob(image_set.name, app.code, device, nn)
        shot_stale = (selection.recapture
                      or not manifest.is_fresh(shot_key(job), fp)
                      or not all(p.is_file()
                                 for p in shot_paths(project, image_set, app, device, spec)))
        if not shot_stale:
            continue
        shots.append(job)
        if cap not in captures and (selection.recapture
                                    or not _capture_is_fresh(project, manifest, cap, cfp)):
            captures.append(cap)
    return captures, shots


# ---------------------------------------------------------------- running

class _Run:
    def __init__(self, project, settings, progress, cancel, session_factory, capture,
                 driver_factory):
        self.project = project
        self.settings = settings
        self.progress = progress
        self.cancel = cancel
        self.session_factory = session_factory
        self.capture = capture
        self.driver_factory = driver_factory
        self.manifest: Manifest | None = None
        self.status_bar = effective_status_bar(project, settings)
        self.apks: dict[str, ApkInfo] = {}
        self.digests: dict[str, str] = {}
        self.capture_errors: dict[CaptureJob, str] = {}
        self.captured: set[CaptureJob] = set()
        self.done = 0
        self.failed: list[str] = []
        self.warnings: list[str] = []
        self.save_failed = False  # the latest manifest save failed
        self.save_warned = False
        self.timeouts = 0  # consecutive adb timeouts on the current device
        self.abandoned: str | None = None  # set when the current device stopped responding
        self.session_warnings: list[str] = []  # the current device session's warnings

    def phase(self, phase: str, **extra) -> None:
        self.progress({"event": "phase", "phase": phase, **extra})

    def warn(self, message: str) -> None:
        _log.warning(message)
        self.warnings.append(message)
        self.progress({"event": "warning", "message": message})

    def save_manifest(self) -> None:
        """Save, but never let a failure (a Dropbox lock outlasting the retries) stop the
        run: log it, warn once, and try again after the next job and at the end."""
        try:
            self.manifest.save()
        except OSError as e:
            _log.error("Failed saving manifest %s: %s", self.manifest.path, e)
            self.save_failed = True
            if not self.save_warned:
                self.save_warned = True
                self.warn(strings_t("warning_manifest_save_failed",
                                    path=str(self.manifest.path), detail=str(e)))
            return
        if self.save_failed:
            _log.info("Saved manifest %s after an earlier failure", self.manifest.path)
        self.save_failed = False

    def finish_manifest(self) -> None:
        """Last attempt to save a manifest whose latest save failed."""
        if self.save_failed:
            self.save_manifest()
            if self.save_failed:
                self.warn(strings_t("warning_manifest_not_saved", path=str(self.manifest.path)))

    # -- step 1: APKs and release rotation

    def resolve_apks(self, apk_scanner) -> bool:
        """Resolve EVERY app's APK (the version record must be complete). False on failure.

        The folder is scanned once for all apps; aapt2 reads of unchanged files come from
        the manifest's apk_cache, which is saved right away so a no-op run still keeps it."""
        aapt2 = tool_path(self.settings, "aapt2")
        before = copy.deepcopy(self.manifest.apk_cache)
        try:
            groups, skipped = apk_scanner(self.project.apk_folder, aapt2,
                                           self.settings.adb_timeout_s, self.manifest.apk_cache)
        except OSError as e:
            _log.error("Scanning %s: %s", self.project.apk_folder, e)
            self.failed.append(str(e))
            self.progress({"event": "warning", "message": str(e)})
            return False
        if self.manifest.apk_cache != before:
            self.save_manifest()
        for path, reason in skipped:
            self.warn(strings_t("warning_apk_skipped", file=Path(path).name, reason=reason))
        ok = True
        for app in self.project.apps:
            try:
                # An unreadable file named like this app's builds may be its newest one:
                # never silently fall back to an older build.
                pattern = Path(app.apk).name.lower()
                unreadable = [Path(p).name for p, _r in skipped
                              if fnmatch.fnmatchcase(Path(p).name.lower(), pattern)]
                if unreadable:
                    raise ApkError(strings_t("error_apk_unreadable_for_app", app=app.code,
                                             files=", ".join(unreadable), pattern=app.apk))
                if app.package not in groups:
                    raise ApkError(strings_t("error_apk_none_for_package", package=app.package,
                                             folder=str(self.project.apk_folder)))
                info = pick_newest(groups[app.package])
                self.digests[app.code] = file_digest(info.path)
            except (ApkError, OSError) as e:
                _log.error("APK for %s: %s", app.code, e)
                self.failed.append(str(e))
                self.progress({"event": "warning", "message": str(e)})
                ok = False
                continue
            self.apks[app.code] = info
        return ok

    # -- step 3: captures

    def run_captures(self, captures: list[CaptureJob]) -> None:
        by_device: dict[str, list[CaptureJob]] = {}
        for job in captures:
            by_device.setdefault(job.device, []).append(job)
        for device in self.project.devices:
            jobs = by_device.get(device)
            if not jobs or self.cancel.is_set():
                continue
            _log.info("Starting device %s", device)
            self.timeouts, self.abandoned, self.session_warnings = 0, None, []
            try:
                with self.session_factory(self.settings, self.project.devices[device],
                                          network=self.status_bar[0],
                                          data_type=self.status_bar[1],
                                          progress=self.progress) as session:
                    # e.g. the status-bar icon could not be verified: once as an event,
                    # then on every capture (and so every shot) of this session
                    self.session_warnings = list(session.warnings)
                    for message in self.session_warnings:
                        self.warn(message)
                    driver = self.driver_factory(session.adb, session.serial)
                    self._captures_on(session, driver, jobs)
            except (AdbError, SettingsError, OSError) as e:
                msg = strings_t("error_session_failed", device=device, detail=str(e))
                _log.error(msg, exc_info=True)
                for job in jobs:
                    if job not in self.capture_errors and job not in self.captured:
                        self._capture_failed(job, msg)
            _log.info("Completed device %s", device)

    def _captures_on(self, session, driver, jobs: list[CaptureJob]) -> None:
        for code in [a.code for a in self.project.apps]:
            app_jobs = [j for j in jobs if j.app == code]
            if not app_jobs or self.cancel.is_set():
                continue
            app = _app(self.project, code)
            device = app_jobs[0].device
            if self.abandoned:
                for job in app_jobs:
                    self._capture_failed(job, self.abandoned)
                continue
            _log.info("Starting app %s on %s", code, device)
            apk = self.apks[code].path
            try:
                self._install_if_needed(session, app, apk)
            except (AdbError, OSError) as e:
                msg = strings_t("error_install_failed", apk=Path(apk).name,
                                device=device, detail=str(e))
                _log.error("Failed app %s on %s: %s", code, device, msg)
                self._count_timeout(e, device)
                for job in app_jobs:
                    self._capture_failed(job, msg)
                continue
            self._count_timeout(None, device)
            for job in app_jobs:
                if self.cancel.is_set():
                    break
                if self.abandoned:
                    self._capture_failed(job, self.abandoned)
                    continue
                self._one_capture(session, driver, app, job)
            if self.abandoned:
                _log.error("Failed app %s on %s: %s", code, device, self.abandoned)
            else:
                _log.info("Completed app %s on %s", code, device)

    def _count_timeout(self, exc: BaseException | None, device: str) -> None:
        """Count consecutive adb timeouts (anywhere in the cause chain); any other outcome
        resets the count. At ADB_TIMEOUT_LIMIT the device is abandoned for this run."""
        if exc is None or not _caused_by_timeout(exc):
            self.timeouts = 0
            return
        self.timeouts += 1
        if self.timeouts >= ADB_TIMEOUT_LIMIT and self.abandoned is None:
            self.abandoned = strings_t("error_emulator_not_responding", device=device,
                                       count=self.timeouts)
            _log.error(self.abandoned)

    def _install_if_needed(self, session, app: AppSpec, apk: Path) -> None:
        """Install `apk` unless the device itself already has this exact build: `pm path`
        gives exactly one APK path and its sha256sum equals the local file's SHA-256.
        Anything else (missing, split APKs, adb error, other hash, odd output) installs."""
        if self._device_has_apk(session, app, self.digests[app.code]):
            _log.info("Skipped install (unchanged): %s on %s", app.package, session.device.avd)
            return
        self.phase("installing", app=app.code, device=session.device.name)
        session.adb.install(apk)

    @staticmethod
    def _device_has_apk(session, app: AppSpec, digest: str) -> bool:
        try:
            lines = [ln.strip() for ln in session.adb.shell("pm", "path", app.package).splitlines()
                     if ln.strip()]
            if len(lines) != 1 or not lines[0].startswith("package:") or len(lines[0]) <= 8:
                return False
            out = session.adb.shell("sha256sum", lines[0][len("package:"):])
        except AdbError:
            return False
        words = out.split()
        return bool(words) and words[0].lower() == digest.lower()

    def _one_capture(self, session, driver, app: AppSpec, job: CaptureJob) -> None:
        raw_png, dump_xml = raw_paths(self.project, job)
        failures_dir = self.project.dir / "cache" / "failures"
        try:
            self.capture(session.adb, driver, app, self.project.screens[job.screen],
                         raw_png, dump_xml, failures_dir, session.density,
                         self.project.ref_density, device=job.device)
        except CaptureError as e:
            self._count_timeout(e, job.device)
            self._capture_failed(job, str(e))
            return
        self._count_timeout(None, job.device)
        fp = capture_fp(self.project, app, job.device, job.screen, self.digests[app.code],
                        self.status_bar)
        self.manifest.put(capture_key(job), fp, density=session.density,
                          screen=list(session.screen), warnings=list(self.session_warnings))
        self.save_manifest()
        self.captured.add(job)
        self.done += 1
        self.progress({"event": "capture", "app": job.app, "device": job.device,
                       "screen": job.screen, "status": "ok"})

    def _capture_failed(self, job: CaptureJob, message: str) -> None:
        _log.error("Failed capture %s: %s", capture_key(job), message)
        self.capture_errors[job] = message
        self.progress({"event": "capture", "app": job.app, "device": job.device,
                       "screen": job.screen, "status": "failed", "error": message})

    # -- step 5: compose and export

    def run_shots(self, shots: list[ShotJob]) -> None:
        for job in shots:
            if self.cancel.is_set():
                return
            self._one_shot(job)

    def _one_shot(self, job: ShotJob) -> None:
        project = self.project
        image_set = project.image_sets[job.image_set]
        app = _app(project, job.app)
        spec = shot_spec(image_set, job.nn, job.app, job.device)
        cap = CaptureJob(job.app, job.device, spec.screen)
        key = shot_key(job)
        _log.info("Starting shot %s", key)
        fields = export_fields(image_set, app, job.device, spec)
        try:
            error = self.capture_errors.get(cap)
            if error is not None:
                raise _ShotFailed(error)
            cfp = capture_fp(project, app, job.device, spec.screen, self.digests[app.code],
                             self.status_bar)
            entry = self.manifest.get(capture_key(cap))
            raw_png, dump_xml = raw_paths(project, cap)
            if (not self.manifest.is_fresh(capture_key(cap), cfp) or not raw_png.is_file()
                    or not dump_xml.is_file() or "density" not in entry or "screen" not in entry):
                raise _ShotFailed(strings_t("error_shot_no_capture", app=job.app,
                                            screen=spec.screen, device=job.device))
            density = int(entry["density"])
            screen = (int(entry["screen"][0]), int(entry["screen"][1]))
            tree = parse_hierarchy(dump_xml.read_text(encoding="utf-8"))
            resolved = resolve_shot(spec, app, project, tree, screen, density)
            with Image.open(raw_png) as raw:
                base = raw.convert("RGBA")
            icon_warnings = []
            if adds_4g_icon(self.status_bar):
                problem = add_4g_icon(base, density)
                if problem is not None:
                    icon_warnings.append(strings_t(
                        "warning_status_bar_4g_" + problem, app=job.app, set=job.image_set,
                        nn=f"{job.nn:02d}", slug=spec.slug, device=job.device))
            img = compose_overlays(base, resolved.overlays)
            raw_digest = file_digest(raw_png)
            out_dir = output_dir(project, job.image_set, job.device)
            self._remove_replaced(key, output_paths(image_set, fields, out_dir))
            written = export_shot(img, image_set, fields, out_dir)
            written.append(export_raw(raw_png, image_set, fields, out_dir))
        except (_ShotFailed, AnchorError, OverlayError, SelectorError, ConfigError, ValueError,
                OSError) as e:
            message = str(e)
            _log.error("Failed shot %s: %s", key, message)
            # An entry with no fp freshness (so it is always replanned) that keeps what the
            # earlier good run recorded, so its files are still tracked and cleaned up.
            earlier = self.manifest.get(key) or {}
            self.manifest.put(key, "", status="failed", error=message, warnings=[],
                              overrides_used=shot_overrides_used(image_set, app, job.nn),
                              **{k: earlier[k] for k in ("path", "paths", "anchors")
                                 if k in earlier})
            self.save_manifest()
            self.failed.append(strings_t(
                "summary_shot_failed", set=job.image_set, nn=f"{job.nn:02d}", slug=spec.slug,
                app=job.app, device=job.device, detail=message))
            self.progress({"event": "shot", "set": job.image_set, "app": job.app,
                           "device": job.device, "nn": job.nn, "status": "failed",
                           "error": message})
            return
        for w in [*icon_warnings, *resolved.warnings]:
            self.warn(w)
        # the capture's session warnings (already reported as events when it was taken)
        capture_warnings = entry.get("warnings")
        if not isinstance(capture_warnings, list):
            capture_warnings = []
        shot_warnings = [*(w for w in capture_warnings if isinstance(w, str)),
                         *icon_warnings,
                         *resolved.warnings,
                         *self._check_anchors(job, spec, key, resolved.anchors, density)]
        anchors = {i: [float(x), float(y)] for i, (x, y) in resolved.anchors.items()}
        self.manifest.put(key, shot_fp(project, image_set, app, spec, cfp, raw_digest,
                                       adds_4g_icon(self.status_bar)),
                          anchors=anchors, path=str(written[0]),
                          paths=[_rel(project, p) for p in written],
                          status="ok", error=None, warnings=shot_warnings,
                          overrides_used=shot_overrides_used(image_set, app, job.nn))
        self.save_manifest()
        self.done += 1
        _log.info("Completed shot %s", key)
        self.progress({"event": "shot", "set": job.image_set, "app": job.app,
                       "device": job.device, "nn": job.nn, "status": "ok",
                       "path": str(written[0])})

    # -- output files this tool wrote earlier

    def _recorded_paths(self, entry) -> list[Path]:
        """The paths a shot entry recorded, limited to files inside output/ (anything
        else is never touched)."""
        if not isinstance(entry, dict) or not isinstance(entry.get("paths"), list):
            return []
        root = self.project.dir / "output"  # project.dir is already resolved
        out = []
        for rel in entry["paths"]:
            if not isinstance(rel, str) or not rel:
                continue
            path = Path(os.path.normpath(self.project.dir / rel))  # lexical: no disk access
            if path != root and path.is_relative_to(root):
                out.append(path)
        return out

    def _remove_output(self, path: Path, stale: bool) -> bool:
        """Delete one file this tool wrote earlier; True if it is gone. `stale`: it belongs
        to a shot that no longer exists (a warning), else to a renamed shot (a log line)."""
        rel = _rel(self.project, path)
        try:
            if not path.is_file():
                return True
            path.unlink()
        except OSError as e:
            self.warn(strings_t("warning_output_remove_failed", path=rel, detail=str(e)))
            return False
        if stale:
            self.warn(strings_t("warning_stale_output_removed", path=rel))
        else:
            _log.info("Removed replaced output file %s", rel)
        return True

    def _remove_replaced(self, key: str, new_paths: list[Path]) -> None:
        """Before a shot is written, delete the files its entry recorded that it will not
        write again (renamed slug, jpg -> png, ...). Exact-name matches are kept and
        overwritten; a case-only rename is deleted first so the new case is used. A file
        another entry also records is kept."""
        keep = {os.path.normpath(p) for p in new_paths}
        others = {os.path.normcase(str(p)) for k, e in self.manifest.entries.items()
                  if k != key for p in self._recorded_paths(e)}
        for path in self._recorded_paths(self.manifest.get(key)):
            if str(path) not in keep and os.path.normcase(str(path)) not in others:
                self._remove_output(path, stale=False)

    def remove_stale_outputs(self) -> None:
        """Delete files under output/ that an entry for a shot that no longer exists
        recorded, unless a current shot's entry records them too, then drop those entries.
        Files the tool never recorded (the user's own) are never touched."""
        current = {shot_key(ShotJob(s.name, a.code, d, nn))
                   for s, d, a, nn in _selected_shots(self.project, Selection())}
        owned = {os.path.normcase(str(p)) for k, e in self.manifest.entries.items()
                 if k in current for p in self._recorded_paths(e)}
        # also whatever each current shot would write, so a renumbered or unselected shot's
        # expected file is never deleted as another entry's leftover
        for image_set, device, app, nn in _selected_shots(self.project, Selection()):
            spec = shot_spec(image_set, nn, app.code, device)
            owned.update(os.path.normcase(str(p))
                         for p in shot_paths(self.project, image_set, app, device, spec))
        gone = [k for k in self.manifest.entries if k.startswith("shot:") and k not in current]
        for key in gone:
            kept = [p for p in self._recorded_paths(self.manifest.entries[key])
                    if os.path.normcase(str(p)) not in owned
                    and not self._remove_output(p, stale=True)]
            if kept:  # could not delete: keep the record so the next run tries again
                self.manifest.entries[key] = {"fp": "", "paths": [_rel(self.project, p)
                                                                  for p in kept]}
            else:
                del self.manifest.entries[key]
        if gone:
            self.save_manifest()

    def _check_anchors(self, job: ShotJob, spec: ShotSpec, key: str,
                       anchors: dict[str, tuple[float, float]], density: int) -> list[str]:
        """Warn when an anchored overlay's element moved more than 24 * k px since the
        previous capture of this shot (this release's entry, else the previous release's).
        Returns the warning messages, which the shot's manifest entry stores."""
        messages: list[str] = []
        entry = self.manifest.get(key) or {}
        previous = entry.get("anchors")
        if not isinstance(previous, dict):
            previous = self.manifest.previous_anchors.get(key)
        if not isinstance(previous, dict):
            return messages
        limit = ANCHOR_MOVE_LIMIT * density / self.project.ref_density
        for index, (x, y) in anchors.items():
            old = previous.get(index)
            if not (isinstance(old, (list, tuple)) and len(old) == 2):
                continue
            distance = math.hypot(x - old[0], y - old[1])
            if distance > limit:
                message = strings_t(
                    "warning_anchor_moved", app=job.app, set=job.image_set, nn=f"{job.nn:02d}",
                    slug=spec.slug, device=job.device, overlay=int(index) + 1,
                    distance=round(distance), limit=round(limit))
                messages.append(message)
                self.warn(message)
        return messages


class _ShotFailed(Exception):
    """A shot cannot be composed; the message is already translated."""


def _caused_by_timeout(exc: BaseException) -> bool:
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, AdbTimeout):
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False


def run(project: Project, settings: Settings, selection: Selection,
        progress: Callable[[dict], None], cancel: threading.Event,
        session_factory=EmulatorSession, apk_scanner=scan_folder, capture=capture_screen,
        driver_factory=U2Driver) -> RunSummary:
    """Plan and run the stale work for `selection`. Never raises for a failed job;
    a SettingsError (no SDK / aapt2) or ConfigError (bad naming or deep-link template)
    propagates, before any APK scan or rotation."""
    validate_templates(project)
    r = _Run(project, settings, progress, cancel, session_factory, capture, driver_factory)
    _log.info("Starting run of %s", project.name)
    r.manifest = Manifest.load(project.dir / "cache" / "manifest.json")
    if r.manifest.load_warning:
        r.warn(r.manifest.load_warning)

    captures, shots = [], []
    ready = True  # False after an APK or rotation failure: no work, no cleanup
    if not cancel.is_set():
        r.phase("resolving_apks")
        ready = r.resolve_apks(apk_scanner)
        if ready:
            versions = {code: version_label(info) for code, info in r.apks.items()}
            try:
                rotate_if_new_release(project.dir, r.manifest, versions, warn=r.warn)
            except OSError as e:  # resumed next run (rotation_pending); nothing is lost
                message = strings_t("error_rotation_failed", detail=str(e))
                _log.error(message, exc_info=True)
                r.failed.append(message)
                progress({"event": "warning", "message": message})
                ready = False
        if ready:
            captures, shots = plan_work(project, r.manifest, r.digests, selection, r.status_bar)

    progress({"event": "run_start", "captures": len(captures), "shots": len(shots)})
    if ready:
        r.run_captures(captures)
        if shots and not cancel.is_set():
            r.phase("composing")
        r.run_shots(shots)
        if not cancel.is_set():
            r.remove_stale_outputs()
    r.finish_manifest()
    cancelled = cancel.is_set()
    progress({"event": "run_end", "done": r.done, "failed": len(r.failed),
              "cancelled": cancelled})
    _log.info("Completed run of %s", project.name)
    return RunSummary(r.done, r.failed, r.warnings, cancelled)
