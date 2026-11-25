# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Cache manifest: fingerprints of captures and shots, app versions, previous anchors.

Key formats: ``capture:{code}:{device}:{screen}`` and ``shot:{set}:{code}:{device}:{nn}``.
"""

import hashlib
import json
import os
import time
from pathlib import Path

from bsg import strings_t
from bsg.apks import ApkInfo
from bsg.fsutil import atomic_write_bytes

_FORMAT_VERSION = 1
_digest_cache: dict[tuple[str, int, int], str] = {}


def fingerprint(*parts) -> str:
    """Stable sha256 over the parts (order-sensitive, dict key order ignored)."""
    blob = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def file_digest(path: Path) -> str:
    """sha256 of a file's bytes, cached in-process by (resolved path, size, mtime_ns)."""
    path = Path(path)
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    cached = _digest_cache.get(key)
    if cached is None:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        cached = _digest_cache[key] = h.hexdigest()
    return cached


def version_label(info: ApkInfo) -> str:
    return f"{info.version_name} ({info.version_code})"


class Manifest:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.versions: dict[str, str] = {}
        self.previous_anchors: dict[str, dict] = {}
        self.entries: dict[str, dict] = {}
        self.apk_cache: dict[str, dict] = {}  # aapt2 reads keyed by APK path (see apks.scan_folder)
        self.rotation_pending: bool = False
        self.load_warning: str | None = None

    @classmethod
    def load(cls, path: Path) -> "Manifest":
        m = cls(path)
        if not m.path.exists():
            return m
        try:
            data = json.loads(m.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("top level is not an object")
            versions = data.get("versions", {})
            anchors = data.get("previous_anchors", {})
            entries = data.get("entries", {})
            apk_cache = data.get("apk_cache", {})
            if not all(isinstance(x, dict) for x in (versions, anchors, entries, apk_cache)):
                raise ValueError("unexpected structure")
        except (OSError, ValueError) as e:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
            m._set_aside(str(e))
            return m
        m.versions, m.previous_anchors, m.entries = versions, anchors, entries
        m.apk_cache = apk_cache
        m.rotation_pending = data.get("rotation_pending", False) is True
        return m

    def _set_aside(self, detail: str) -> None:
        backup = self.path.with_name(f"{self.path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
        n = 1
        while backup.exists():
            backup = self.path.with_name(
                f"{self.path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}-{n}")
            n += 1
        try:
            os.replace(self.path, backup)
        except OSError as e:
            detail = f"{detail}; {e}"
        self.load_warning = strings_t(
            "msg_manifest_corrupt", path=str(self.path), backup=str(backup), detail=detail)

    def get(self, key: str) -> dict | None:
        return self.entries.get(key)

    def put(self, key: str, fp: str, **data) -> None:
        self.entries[key] = {"fp": fp, **data}

    def is_fresh(self, key: str, fp: str) -> bool:
        entry = self.entries.get(key)
        return entry is not None and entry.get("fp") == fp

    def save(self) -> None:
        """Write atomically, retrying short Dropbox locks; raises OSError if it still fails."""
        payload = {
            "version": _FORMAT_VERSION,
            "versions": self.versions,
            "previous_anchors": self.previous_anchors,
            "rotation_pending": self.rotation_pending,
            "entries": self.entries,
            "apk_cache": self.apk_cache,
        }
        atomic_write_bytes(self.path,
                           json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"))
