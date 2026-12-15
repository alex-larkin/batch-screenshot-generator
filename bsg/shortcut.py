# Written by Claude (Claude Opus 5.5) on 15 Dec, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Put a "Batch Screenshot Generator" shortcut on the Desktop:  python -m bsg.shortcut

The shortcut runs the GUI with the pythonw.exe of the virtual environment that runs this
module (no console window), starting in the repo folder (`-m bsg.gui` needs it). Re-running
replaces the shortcut, e.g. after the venv or the repo moved. Double-click
"Create Desktop Shortcut.bat" in the repo folder to run it. The installer (design §4.12,
step 7) is meant to call create_shortcut too.
"""

import argparse
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from bsg import strings_t

_log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
ICON_FILE = REPO_ROOT / "bsg" / "assets" / "app_icon.ico"
SHORTCUT_NAME = "Batch Screenshot Generator.lnk"
_TIMEOUT_S = 60

# Values arrive through environment variables, so no path is ever quoted into the script.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$folder = $env:BSG_LNK_FOLDER
if (-not $folder) { $folder = [Environment]::GetFolderPath('Desktop') }
$path = Join-Path -Path $folder -ChildPath $env:BSG_LNK_NAME
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($path)
$link.TargetPath = $env:BSG_LNK_TARGET
$link.Arguments = $env:BSG_LNK_ARGUMENTS
$link.WorkingDirectory = $env:BSG_LNK_WORKDIR
$link.IconLocation = $env:BSG_LNK_ICON + ',0'
$link.Description = $env:BSG_LNK_DESCRIPTION
$link.Save()
Write-Output $path
"""


class ShortcutError(Exception):
    """The shortcut could not be made. The message is translated."""


@dataclass(frozen=True)
class ShortcutSpec:
    name: str
    target: Path
    arguments: str
    working_dir: Path
    icon: Path
    description: str


def shortcut_spec(python: Path, repo: Path = REPO_ROOT) -> ShortcutSpec:
    """The shortcut for the venv whose python.exe (or pythonw.exe) is `python`."""
    pythonw = Path(python).with_name("pythonw.exe")
    if not pythonw.is_file():
        raise ShortcutError(strings_t("error_shortcut_no_pythonw", path=pythonw))
    repo = Path(repo)
    return ShortcutSpec(name=SHORTCUT_NAME, target=pythonw, arguments="-m bsg.gui",
                        working_dir=repo, icon=repo / "bsg" / "assets" / "app_icon.ico",
                        description=strings_t("shortcut_description"))


def create_shortcut(spec: ShortcutSpec, folder: Path | None = None,
                    run=subprocess.run) -> Path:
    """Write (or replace) the shortcut in `folder`, else on the Desktop; return its path."""
    env = {**os.environ, "BSG_LNK_NAME": spec.name, "BSG_LNK_TARGET": str(spec.target),
           "BSG_LNK_ARGUMENTS": spec.arguments, "BSG_LNK_WORKDIR": str(spec.working_dir),
           "BSG_LNK_ICON": str(spec.icon), "BSG_LNK_DESCRIPTION": spec.description}
    env.pop("BSG_LNK_FOLDER", None)
    if folder is not None:
        env["BSG_LNK_FOLDER"] = str(folder)
    args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-Command", _SCRIPT]
    try:
        result = run(args, env=env, capture_output=True, text=True, encoding="utf-8",
                     errors="replace", timeout=_TIMEOUT_S,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ShortcutError(strings_t("error_shortcut_failed", detail=e)) from e
    lines = (result.stdout or "").strip().splitlines()
    if result.returncode != 0 or not lines:
        detail = (result.stderr or "").strip() or f"exit code {result.returncode}"
        raise ShortcutError(strings_t("error_shortcut_failed", detail=detail))
    return Path(lines[-1].strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m bsg.shortcut",
                                     description=strings_t("shortcut_cli_description"))
    parser.add_argument("--folder", type=Path, default=None,
                        help=strings_t("shortcut_cli_folder_help"))
    options = parser.parse_args(argv)
    _log.info("Starting desktop shortcut")
    try:
        path = create_shortcut(shortcut_spec(Path(sys.executable)), folder=options.folder)
    except ShortcutError as e:
        _log.error("Failed desktop shortcut: %s", e)
        print(e, file=sys.stderr)
        return 1
    _log.info("Completed desktop shortcut: %s", path)
    print(strings_t("shortcut_created", path=path))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
