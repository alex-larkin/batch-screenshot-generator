# Batch Screenshot Generator

*Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.*
*Copyright © 2026 SIL Global*
*SPDX-License-Identifier: MIT*

A Windows tool that drives Android emulators to capture app screenshots and composite annotated images.

**Status:** in development.

## Running the tests

```
.venv\Scripts\python -m pytest -v
```

Tests that need a running Android emulator are marked `emulator` and skipped by default. Run them with `.venv\Scripts\python -m pytest -m emulator`.

## Desktop app

```
.venv\Scripts\pythonw -m bsg.gui
```

Home lists the projects in your projects folder (a project is a folder with a `project.yaml`), shows each image set's status per device (ok / stale / failed / missing), and has the **Generate**, **Generate set**, **Review** and **Settings** buttons. A project whose `project.yaml` is invalid shows the error and its location, and Generate stays disabled. Use `python` instead of `pythonw` to see log output in a console. The machine settings it edits live in `%USERPROFILE%\.batch-screenshot-generator\settings.yaml`. Generate and Review are wired up in later steps; for now they only report that they are not available yet.

GUI tests run headless (`QT_QPA_PLATFORM=offscreen`, set in `tests\gui\conftest.py`).

## Command line

Run from the repo folder with the repo's virtual environment:

```
.venv\Scripts\python -m bsg check local_projects\x
.venv\Scripts\python -m bsg generate local_projects\x
.venv\Scripts\python -m bsg generate local_projects\x --set onboarding --app QUR --shot 4 --recapture
.venv\Scripts\python -m bsg apks "C:\Dropbox\App Builder\Apk Output"
```

- `check` validates `project.yaml` only (no emulator or aapt2 needed).
- `generate` captures and composes whatever is stale. `--set`, `--app` and `--shot` can each be repeated to narrow the run; `--recapture` re-captures even fresh screens; `--json-progress` prints one JSON event per line; `--force-unlock` takes over a `project.lock` left by someone else.
- `apks` lists the newest APK for each package in a folder.
- Exit codes: `0` OK, `1` some jobs failed, `2` config or settings error, `3` project locked, `4` internal error (unexpected exception; details and traceback in the run log), `130` cancelled with Ctrl+C.
- Each `generate` writes `logs\run-YYYYMMDD-HHMMSS.log` in the project folder.
