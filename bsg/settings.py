# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Machine settings file: ~/.batch-screenshot-generator/settings.yaml (not under AppData,
which Microsoft Store Python virtualises)."""

import io
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml
from ruamel.yaml import YAML

from bsg import strings_t
from bsg.fsutil import atomic_write_bytes

REPO_ROOT = Path(__file__).resolve().parent.parent

_DEFAULTS_FILE_TEXT = """\
# Batch Screenshot Generator machine settings (auto-created; safe to edit).
# This file lives in your user folder: ~/.batch-screenshot-generator/settings.yaml
# sdk_root: folder of the Android SDK (contains platform-tools, emulator, build-tools).
#   Leave empty until the SDK location is known.
# projects_dir: folder holding the screenshot projects.
# apk_folder_overrides: optional map of project name -> folder to look for APKs in
#   (the project's name: from its project.yaml), replacing that project's apk_folder.
# boot_timeout_s: seconds to wait for an emulator to finish booting.
# adb_timeout_s: seconds before an adb command is treated as hung.
# emulator_window: how an emulator started by this tool is shown. One of:
#   background - window placed at the left-middle of the screen and sent behind other windows
#   hidden     - no window at all (emulator runs with -no-window)
#   normal     - window placed at the left-middle of the screen, left on top as usual
# status_bar_network: what the screenshots' status bar shows. One of:
#   4g_overlay - a "4G" icon with full bars, added by this tool after capture (the default).
#          Captures run like "none", in airplane mode, so shots that need the internet fail.
#   none - no network icons, only the clock and battery. Also captured in airplane mode.
#   data - mobile-data signal only; wifi - Wi-Fi only; both - Wi-Fi and mobile data.
#          These show Android's own icons, which Android 16 emulators sometimes get wrong.
#   A project can override this with status_bar_network in its project.yaml.
# status_bar_data_type: the mobile-data badge requested for "data" or "both" (4g, lte, 3g, 5g, e, h ...).
#   Android 16 emulators ignore this and always show "4G" with full bars; older Androids honour it.
sdk_root:
projects_dir: {projects_dir}
apk_folder_overrides: {{}}
boot_timeout_s: 300
adb_timeout_s: 60
emulator_window: background
status_bar_network: 4g_overlay
status_bar_data_type: 4g
"""


EMULATOR_WINDOW_MODES = ("background", "hidden", "normal")
STATUS_BAR_NETWORKS = ("4g_overlay", "none", "data", "wifi", "both")  # this order in the GUI
OFFLINE_NETWORKS = ("4g_overlay", "none")  # captured in airplane mode: no internet


class SettingsError(Exception):
    """Machine settings are missing, invalid or point at missing tools."""


@dataclass
class Settings:
    sdk_root: Path | None
    projects_dir: Path
    apk_folder_overrides: dict[str, Path] = field(default_factory=dict)
    boot_timeout_s: int = 300
    adb_timeout_s: int = 60
    emulator_window: Literal["background", "hidden", "normal"] = "background"
    status_bar_network: Literal["4g_overlay", "none", "data", "wifi", "both"] = "4g_overlay"
    status_bar_data_type: str = "4g"


def settings_path() -> Path:
    return Path.home() / ".batch-screenshot-generator" / "settings.yaml"


def _default_projects_dir() -> Path:
    return REPO_ROOT / "local_projects"


def load_settings(path: Path | None = None) -> Settings:
    """Read the settings file, creating it with defaults if it is missing."""
    path = Path(path) if path is not None else settings_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        text = _DEFAULTS_FILE_TEXT.format(
            projects_dir=yaml.safe_dump(
                _default_projects_dir().as_posix(), allow_unicode=True
            ).splitlines()[0]
        )
        path.write_text(text, encoding="utf-8")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError("top level must be a mapping")
        sdk_root = data.get("sdk_root")
        projects_dir = data.get("projects_dir")
        window = data.get("emulator_window", "background")
        if window not in EMULATOR_WINDOW_MODES:
            raise SettingsError(strings_t(
                "error_settings_emulator_window", value=window, path=path,
                allowed=", ".join(EMULATOR_WINDOW_MODES)))
        network = data.get("status_bar_network", "4g_overlay")
        if network not in STATUS_BAR_NETWORKS:
            raise SettingsError(strings_t(
                "error_settings_status_bar_network", value=network, path=path,
                allowed=", ".join(STATUS_BAR_NETWORKS)))
        data_type = data.get("status_bar_data_type")
        if data_type is None:
            data_type = "4g"  # absent or an explicit null
        if not isinstance(data_type, str) or not data_type.strip():
            raise SettingsError(strings_t("error_settings_status_bar_data_type",
                                          value=data_type, path=path))
        data_type = data_type.strip()
        return Settings(
            sdk_root=Path(sdk_root) if sdk_root else None,
            projects_dir=Path(projects_dir) if projects_dir else _default_projects_dir(),
            apk_folder_overrides={
                str(k): Path(v) for k, v in (data.get("apk_folder_overrides") or {}).items()
            },
            boot_timeout_s=int(data.get("boot_timeout_s", 300)),
            adb_timeout_s=int(data.get("adb_timeout_s", 60)),
            emulator_window=window,
            status_bar_network=network,
            status_bar_data_type=data_type,
        )
    except (yaml.YAMLError, ValueError, TypeError, AttributeError) as e:
        raise SettingsError(
            strings_t("error_settings_invalid", path=path, detail=e)
        ) from e


def save_settings(settings: Settings, path: Path | None = None) -> None:
    """Write `settings` to the settings file, keeping its comments and any keys this
    version does not know (ruamel round-trip), atomically. A missing file is first created
    from the commented defaults."""
    path = Path(path) if path is not None else settings_path()
    if not path.exists():
        load_settings(path)
    yml = YAML(typ="rt")
    yml.preserve_quotes = True
    yml.width = 4096  # never wrap long paths
    doc = yml.load(path.read_text(encoding="utf-8"))
    if doc is None:
        doc = yml.load("{}")
    doc["sdk_root"] = settings.sdk_root.as_posix() if settings.sdk_root else None
    doc["projects_dir"] = settings.projects_dir.as_posix()
    doc["apk_folder_overrides"] = {k: v.as_posix() for k, v in settings.apk_folder_overrides.items()}
    doc["boot_timeout_s"] = settings.boot_timeout_s
    doc["adb_timeout_s"] = settings.adb_timeout_s
    doc["emulator_window"] = settings.emulator_window
    doc["status_bar_network"] = settings.status_bar_network
    doc["status_bar_data_type"] = settings.status_bar_data_type
    buf = io.StringIO()
    yml.dump(doc, buf)
    atomic_write_bytes(path, buf.getvalue().encode("utf-8"))


def _version_key(name: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", name))


def tool_path(settings: Settings, name: Literal["adb", "emulator", "aapt2"]) -> Path:
    """Absolute path of an Android SDK tool, or raise SettingsError."""
    if settings.sdk_root is None:
        raise SettingsError(strings_t("error_settings_no_sdk", settings_file=settings_path()))
    root = settings.sdk_root
    if name == "adb":
        p = root / "platform-tools" / "adb.exe"
    elif name == "emulator":
        p = root / "emulator" / "emulator.exe"
    elif name == "aapt2":
        bt = root / "build-tools"
        versions = sorted(
            (d for d in bt.iterdir() if (d / "aapt2.exe").is_file()),
            key=lambda d: _version_key(d.name),
        ) if bt.is_dir() else []
        if not versions:
            raise SettingsError(strings_t("error_settings_no_build_tools", path=bt))
        p = versions[-1] / "aapt2.exe"
    else:
        raise ValueError(name)
    if not p.is_file():
        raise SettingsError(strings_t("error_settings_tool_missing", path=p))
    return p
