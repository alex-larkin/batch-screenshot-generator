# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Read APK manifests with aapt2 and choose the newest APK for a package."""

import fnmatch
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from bsg import strings_t
from bsg.winwindow import NO_CONSOLE

_IGNORED_SCHEMES = {"http", "https", "genericidp", "recaptcha"}
_PACKAGE_RE = re.compile(
    r"package:.*?\bname='([^']*)'.*?\bversionCode='(\d+)'.*?\bversionName='([^']*)'"
)
_SCHEME_RE = re.compile(r':scheme\([^)]*\)="([^"]*)"')
_FILE_VERSION_RE = re.compile(r"-(\d+(?:\.\d+)*)\.apk$", re.IGNORECASE)


class ApkError(Exception):
    """An APK could not be read or found. The message is already translated."""


@dataclass
class ApkInfo:
    path: Path
    package: str
    version_code: int
    version_name: str
    schemes: list[str]
    mtime: float


def parse_badging(text: str) -> tuple[str, int, str]:
    """Return (package, version_code, version_name) from `aapt2 dump badging` output."""
    for line in text.splitlines():
        m = _PACKAGE_RE.match(line.strip())
        if m:
            return m.group(1), int(m.group(2)), m.group(3)
    raise ApkError(strings_t("error_apk_no_package_line"))


def parse_schemes(xmltree_text: str) -> list[str]:
    """Return custom URL schemes (first-seen order, no duplicates)."""
    found: list[str] = []
    for m in _SCHEME_RE.finditer(xmltree_text):
        scheme = m.group(1)
        if scheme.lower() not in _IGNORED_SCHEMES and scheme not in found:
            found.append(scheme)
    return found


def filename_version(name: str) -> tuple[int, ...] | None:
    m = _FILE_VERSION_RE.search(name)
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def _name_key(version_name: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version_name))


def pick_newest(infos: list[ApkInfo]) -> ApkInfo:
    """Newest by version_code, then numeric version_name, then file-name version, then mtime."""
    return max(
        infos,
        key=lambda i: (
            i.version_code,
            _name_key(i.version_name),
            filename_version(i.path.name) or (),
            i.mtime,
        ),
    )


def _run_aapt2(apk: Path, aapt2: Path, timeout: float, args: list[str]) -> str:
    cmd = [str(aapt2), "dump", *args, str(apk)]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=NO_CONSOLE
        )
    except subprocess.TimeoutExpired:
        raise ApkError(strings_t("error_apk_timeout", file=apk.name, seconds=timeout))
    except OSError as e:
        raise ApkError(strings_t("error_apk_read_failed", file=apk.name, detail=str(e)))
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip() or f"exit code {proc.returncode}"
        raise ApkError(strings_t("error_apk_read_failed", file=apk.name, detail=detail))
    return proc.stdout


def read_apk(apk: Path, aapt2: Path, timeout: float) -> ApkInfo:
    badging = _run_aapt2(apk, aapt2, timeout, ["badging"])
    try:
        package, code, name = parse_badging(badging)
    except ApkError as e:
        raise ApkError(f"{apk.name}: {e}")
    xml = _run_aapt2(apk, aapt2, timeout, ["xmltree", "--file", "AndroidManifest.xml"])
    try:
        mtime = apk.stat().st_mtime
    except OSError as e:
        raise ApkError(strings_t("error_apk_read_failed", file=apk.name, detail=str(e)))
    return ApkInfo(apk, package, code, name, parse_schemes(xml), mtime)


def _cached_info(apk: Path, cache: dict) -> tuple[ApkInfo | None, tuple[int, int] | None]:
    """(info, stamp): the cached read of `apk` if its size and mtime_ns are unchanged, and
    the file's current (size, mtime_ns), or (None, None) if it cannot be stat'ed."""
    try:
        st = apk.stat()
    except OSError:
        return None, None
    stamp = (st.st_size, st.st_mtime_ns)
    e = cache.get(str(apk))
    try:
        if e and (e["size"], e["mtime_ns"]) == stamp:
            return ApkInfo(apk, e["package"], int(e["version_code"]), e["version_name"],
                           list(e["schemes"]), st.st_mtime), stamp
    except (KeyError, TypeError, ValueError):
        pass  # malformed entry: read the file again
    return None, stamp


def scan_folder(
    folder: Path, aapt2: Path, timeout: float, cache: dict | None = None
) -> tuple[dict[str, list[ApkInfo]], list[tuple[Path, str]]]:
    """Read every *.apk directly in folder. Returns (infos grouped by package, skipped (path, reason)).

    `cache` (optional, JSON-friendly, updated in place) maps str(path) to an earlier read plus
    the file's size and mtime_ns; a file whose size and mtime_ns are unchanged is not re-read
    by aapt2. Entries for files no longer in the folder are dropped.
    """
    groups: dict[str, list[ApkInfo]] = {}
    skipped: list[tuple[Path, str]] = []
    seen: dict[str, dict] = {}
    for apk in sorted(folder.glob("*.apk")):
        info, stamp = _cached_info(apk, cache) if cache is not None else (None, None)
        if info is None:
            try:
                info = read_apk(apk, aapt2, timeout)
            except ApkError as e:
                skipped.append((apk, str(e)))
                continue
            if cache is not None and stamp is not None:
                cache[str(apk)] = {"size": stamp[0], "mtime_ns": stamp[1],
                                   "package": info.package, "version_code": info.version_code,
                                   "version_name": info.version_name, "schemes": info.schemes}
        if cache is not None:
            seen[str(apk)] = cache[str(apk)]
        groups.setdefault(info.package, []).append(info)
    if cache is not None:
        cache.clear()
        cache.update(seen)
    return groups, skipped


def newest_apk(folder: Path, package: str, aapt2: Path, timeout: float) -> ApkInfo:
    groups, _skipped = scan_folder(folder, aapt2, timeout)
    if package not in groups:
        raise ApkError(strings_t("error_apk_none_for_package", package=package, folder=str(folder)))
    return pick_newest(groups[package])


def cached_newest(folder: Path, package: str, apk_pattern: str, cache: dict) -> ApkInfo | None:
    """The newest APK for `package` according to `cache` alone (never runs aapt2).

    None when it cannot be known: no cached read of the package, or a file named like
    `apk_pattern` whose cached read is missing or out of date (it may be the newest build).
    """
    pattern = Path(apk_pattern).name.lower()
    found: list[ApkInfo] = []
    for apk in sorted(Path(folder).glob("*.apk")):
        info, _stamp = _cached_info(apk, cache)
        if info is None:
            if fnmatch.fnmatchcase(apk.name.lower(), pattern):
                return None
        elif info.package == package:
            found.append(info)
    return pick_newest(found) if found else None
