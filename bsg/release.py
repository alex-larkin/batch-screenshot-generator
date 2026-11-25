# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Rotate the previous release's images aside when an app version changes."""

import logging
import shutil
from pathlib import Path

from bsg import strings_t
from bsg.manifest import Manifest

_log = logging.getLogger(__name__)


def _remove(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    else:
        p.unlink()


def _move_contents(src: Path, dst: Path) -> None:
    """Move src's children into dst, merging with anything already there.

    A leftover in src after an interrupted run is the complete original, so it
    replaces a same-named (possibly partial) file already in dst. Nothing in dst
    that has no counterpart in src is touched.
    """
    if not src.is_dir():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for item in list(src.iterdir()):
        target = dst / item.name
        if target.exists() or target.is_symlink():
            if item.is_dir() and target.is_dir() and not target.is_symlink():
                _move_contents(item, target)
                item.rmdir()
                continue
            _remove(target)
        shutil.move(str(item), str(target))


def _has_contents(p: Path) -> bool:
    return p.is_dir() and any(p.iterdir())


def _anchors_from(entries: dict) -> dict[str, dict]:
    out = {}
    for key, entry in entries.items():
        if key.startswith("shot:") and isinstance(entry, dict) \
                and isinstance(entry.get("anchors"), dict):
            out[key] = dict(entry["anchors"])
    return out


def _save_or_warn(manifest: Manifest, warn) -> None:
    """A save that only records versions: if it fails after the retries, log and warn but
    carry on (the next run records them again). Rotation saves do not use this."""
    try:
        manifest.save()
    except OSError as e:
        _log.warning("Could not save manifest %s: %s", manifest.path, e)
        if warn is not None:
            warn(strings_t("warning_manifest_save_failed", path=str(manifest.path), detail=str(e)))


def rotate_if_new_release(project_dir: Path, manifest: Manifest, current: dict[str, str],
                          warn=None) -> bool:
    """Move last release's output aside if an app present in both the recorded and the
    current versions changed version. Returns True if it did. Adding or removing an app
    only updates the version record.

    Crash safety: before anything destructive, the new versions and
    rotation_pending=True are saved. If a run dies midway, the next call resumes
    by moving what is left, without deleting anything, so the already-rotated
    previous release is never wiped by a retry. An empty output never replaces
    (wipes) the existing previous release.

    The saves that only record versions (first run, apps added or removed) must not stop
    a run: a failed one is logged and passed to `warn(message)`. Saves that guard a
    rotation still raise OSError.
    """
    project_dir = Path(project_dir)
    output = project_dir / "output"
    raw = project_dir / "cache" / "raw"
    previous = project_dir / "previous_version_images"

    if manifest.rotation_pending:
        _move_contents(output, previous)
        _move_contents(raw, previous / "_raw")
        manifest.rotation_pending = False
        manifest.save()

    if not manifest.versions:
        manifest.versions = dict(current)
        _save_or_warn(manifest, warn)
        return False
    shared = set(manifest.versions) & set(current)
    if all(manifest.versions[code] == current[code] for code in shared):
        # Only apps were added or removed: record them, keep the release and its entries.
        if manifest.versions != current:
            manifest.versions = dict(current)
            _save_or_warn(manifest, warn)
        return False

    anchors = _anchors_from(manifest.entries)

    if not _has_contents(output) and not _has_contents(raw):
        manifest.versions = dict(current)
        manifest.entries = {}
        if anchors:
            manifest.previous_anchors = anchors
        _save_or_warn(manifest, warn)
        return False

    manifest.versions = dict(current)
    manifest.previous_anchors = anchors
    manifest.entries = {}
    manifest.rotation_pending = True
    manifest.save()

    if previous.is_dir():
        for item in list(previous.iterdir()):
            _remove(item)
    _move_contents(output, previous)
    _move_contents(raw, previous / "_raw")

    manifest.rotation_pending = False
    manifest.save()
    return True
