# Batch Screenshot Generator

*Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.*
*Copyright © 2026 SIL Global*
*SPDX-License-Identifier: MIT*

A Windows tool that drives Android emulators to capture app screenshots and composite annotated images.

**Status:** in development.

## Setup

Install Python 3.11 or newer from python.org (or `winget install --exact --id Python.Python.3.13 --scope user`), not from the Microsoft Store. Then create a virtual environment with a short path, outside the repo, so PySide6's deep file paths stay under Windows' 260-character limit:

```powershell
py -3.13 -m venv C:\venvs\batch_screenshot_generator   # -3.13 picks the Python version (no long form)
C:\venvs\batch_screenshot_generator\Scripts\python.exe -m pip install --requirement requirements.txt
```

Run every command below from the repo folder.

## Running the tests

```
C:\venvs\batch_screenshot_generator\Scripts\python -m pytest --verbose
```

Tests that need a running Android emulator are marked `emulator` and skipped by default. Run them with `C:\venvs\batch_screenshot_generator\Scripts\python -m pytest -m emulator` (`-m` selects tests by marker; it has no long form).

Tests that use the real Android SDK or a real APK find them through environment variables, so no machine paths are in the code (details in `tests/local_paths.py`):
- `BSG_TEST_SDK`: the Android SDK folder. If unset, `sdk_root` from the settings file is used.
- `BSG_TEST_APK_FOLDER`: a folder holding the published QXH app (`org.jawca.panatawabiblia.qxh-14.7.2.apk`).

A test whose SDK or APK can't be found is skipped, not failed.

## Desktop app

```
C:\venvs\batch_screenshot_generator\Scripts\pythonw -m bsg.gui
```

Run it from the repo folder; from anywhere else it fails silently. Easier: double-click **Create Desktop Shortcut.bat** once, and start the app from the "Batch Screenshot Generator" icon on the Desktop. Run the .bat again if the repo or the virtual environment moves.

Home lists the projects in your projects folder (a project is a folder with a `project.yaml`), shows each image set's status per device (ok / stale / failed / missing), and has the **Generate**, **Generate set**, **Review** and **Settings** buttons. A project whose `project.yaml` is invalid shows the error and its location, and Generate stays disabled. Use `python` instead of `pythonw` to see log output in a console. The machine settings it edits live in `%USERPROFILE%\.batch-screenshot-generator\settings.yaml`.

- **Generate** runs the whole project; **Generate set** runs only the chosen image set. The run screen shows a progress bar, the current step, the elapsed time and a log, with **Cancel**. The run happens in a separate worker process (`python -m bsg generate --json-progress`), so the window stays responsive, and neither it nor the tools it starts (adb, aapt2) open console windows.
- **Review** opens the review grid for an image set: one tab per device, a row per shot and a column per app. Badges mark failed (dimmed last good image), out-of-date, warning and override cells; hover over a cell for details.
  - Click a cell, or move with the arrow keys, to see its full-size image in the **preview panel** on the right. Drag the divider to give the grid or the preview more room.
  - The preview starts fitted to the panel. Zoom with **Ctrl+mouse wheel** or the buttons (**Fit** Ctrl+0, **1:1** Ctrl+1, **−** Ctrl+-, **+** Ctrl++); when zoomed in, scroll or drag the picture. 1:1 is one image pixel per screen pixel, whatever the Windows display scaling. The zoom stays the same as you move between images.
  - Select cells with Ctrl+click or Shift+click, or a whole shot or app by clicking its row or column header. Selected cells are light blue; the cell in the preview has a dashed frame. **Regenerate selected** runs just those cells; tick **Re-capture** to take fresh screenshots from the emulator instead of reusing the saved ones. The grid reloads when the run ends.

GUI tests run headless (`QT_QPA_PLATFORM=offscreen`, set in `tests\gui\conftest.py`).

## Command line

Run from the repo folder with the tool's virtual environment:

```
C:\venvs\batch_screenshot_generator\Scripts\python -m bsg check local_projects\x
C:\venvs\batch_screenshot_generator\Scripts\python -m bsg generate local_projects\x
C:\venvs\batch_screenshot_generator\Scripts\python -m bsg generate local_projects\x --set onboarding --app QUR --shot 4 --recapture
C:\venvs\batch_screenshot_generator\Scripts\python -m bsg apks "<your APK folder>"
```

- `check` validates `project.yaml` only (no emulator or aapt2 needed).
- `generate` captures and composes whatever is stale. `--set`, `--app` and `--shot` can each be repeated to narrow the run; `--recapture` re-captures even fresh screens; `--json-progress` prints one JSON event per line; `--force-unlock` takes over a `project.lock` left by someone else.
- `apks` lists the newest APK for each package in a folder.
- Exit codes: `0` OK, `1` some jobs failed, `2` config or settings error, `3` project locked, `4` internal error (unexpected exception; details and traceback in the run log), `130` cancelled with Ctrl+C.
- Each `generate` writes `logs\run-YYYYMMDD-HHMMSS.log` in the project folder.
