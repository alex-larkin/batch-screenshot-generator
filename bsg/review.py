# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Read-model for the review grid: one cell per (shot, app) for an image set and device.

Pure: it reads the manifest and the output files, and runs no emulator and no aapt2 (APK
identity comes from the manifest's apk_cache). Staleness uses the pipeline's own
fingerprint helpers, so a cell is stale exactly when the next run would redo it.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from bsg.apks import cached_newest
from bsg.config import ImageSetSpec, Project, shot_spec
from bsg.manifest import Manifest, file_digest
from bsg.pipeline import (ShotJob, cell_fingerprints, effective_status_bar, shot_key,
                          shot_paths)
from bsg.settings import Settings

Status = Literal["ok", "failed", "stale", "missing"]


@dataclass(frozen=True)
class CellState:
    image_set: str
    app: str
    device: str
    nn: int
    slug: str
    path: Path | None  # the full-size PNG; None when failed or missing
    status: Status
    error: str | None
    warnings: list[str]
    overrides_used: bool
    mtime: float | None
    last_good_path: Path | None = None  # failed cells: the earlier good image, if still on disk
    scaled_path: Path | None = None  # the scaled copy beside the shown PNG, if one is on disk


@dataclass
class ReviewGrid:
    image_set: str
    device: str
    shots: list[tuple[int, str]]  # rows: (nn, slug)
    apps: list[tuple[int, str]]  # columns: (order, code)
    cells: dict[tuple[int, str], CellState]  # keyed (nn, app code)


def _str_list(value) -> list[str]:
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


def _last_good(project: Project, entry: dict) -> Path | None:
    """The full-size PNG an earlier good run recorded (a failed entry keeps its paths), if it
    is still a file inside the project's output folder."""
    paths = entry.get("paths")
    if not isinstance(paths, list) or not paths or not isinstance(paths[0], str):
        return None
    try:
        out = (project.dir / "output").resolve()
        path = (project.dir / paths[0]).resolve()
        if out != path and out not in path.parents:
            return None
        return path if path.is_file() else None
    except (OSError, ValueError):
        return None


def _scaled(iset: ImageSetSpec, paths: list[Path], shown: Path | None) -> Path | None:
    """The scaled copy that goes with `shown` (the full PNG on view), if the export spec makes
    one and it is on disk. shot_paths() lists it second, after the full PNG."""
    if shown is None or iset.export.scale is None or len(paths) < 3:
        return None
    try:
        if paths[0].resolve() != Path(shown).resolve():  # last_good_path is resolved
            return None
        return paths[1] if paths[1].is_file() else None
    except (OSError, ValueError):
        return None


def load_review(project: Project, settings: Settings, image_set: str, device: str) -> ReviewGrid:
    """Build the grid for one image set and device. `failed` is a stored status; `missing`
    is a missing or never-written output file; `stale` is a stored fingerprint that no
    longer matches (or an APK whose identity the cache cannot confirm)."""
    iset = project.image_sets[image_set]
    manifest = Manifest.load(project.dir / "cache" / "manifest.json")
    status_bar = effective_status_bar(project, settings)
    apps = sorted(project.apps, key=lambda a: a.order)
    digests: dict[str, str | None] = {}
    for app in apps:
        info = cached_newest(project.apk_folder, app.package, app.apk, manifest.apk_cache)
        try:
            digests[app.code] = file_digest(info.path) if info else None
        except OSError:
            digests[app.code] = None
    cells: dict[tuple[int, str], CellState] = {}
    for nn in range(1, len(iset.shots_raw) + 1):
        for app in apps:
            spec = shot_spec(iset, nn, app.code, device)
            entry = manifest.get(shot_key(ShotJob(image_set, app.code, device, nn))) or {}
            paths = shot_paths(project, iset, app, device, spec)
            overrides = entry.get("overrides_used")
            if not isinstance(overrides, bool):
                overrides = False
            error = entry.get("error") if isinstance(entry.get("error"), str) else None
            warnings = _str_list(entry.get("warnings"))
            if entry.get("status") == "failed":
                status: Status = "failed"
            elif not entry or not all(p.is_file() for p in paths):
                status = "missing"
            elif digests[app.code] is None:
                status = "stale"
            else:
                _cap, _cfp, fp = cell_fingerprints(project, iset, app, device, spec,
                                                   digests[app.code], status_bar)
                status = "ok" if entry.get("fp") == fp else "stale"  # no status key = "ok"
            path = paths[0] if status in ("ok", "stale") else None
            try:
                mtime = path.stat().st_mtime if path else None
            except OSError:
                path, mtime = None, None
            last_good = _last_good(project, entry) if status == "failed" else None
            cells[(nn, app.code)] = CellState(
                image_set, app.code, device, nn, spec.slug, path, status, error, warnings,
                overrides, mtime, last_good, _scaled(iset, paths, path or last_good))
    # Row label: the base slug (a per_app override may rename it in one column; the cell has its own)
    shots = [(nn, str(raw["slug"])) for nn, raw in enumerate(iset.shots_raw, start=1)]
    return ReviewGrid(image_set, device, shots, [(a.order, a.code) for a in apps], cells)
