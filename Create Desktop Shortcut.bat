@echo off
rem Written by Claude (Claude Opus 5.5) on 15 Dec, 2026, for Alex Larkin.
rem Copyright (C) 2026 SIL Global
rem SPDX-License-Identifier: MIT
rem
rem Double-click to put a "Batch Screenshot Generator" shortcut on the Desktop.
rem Uses the tool's virtual environment: C:\venvs\batch_screenshot_generator (README, Setup),
rem else a .venv folder next to this file. Safe to run again; it replaces the shortcut.
setlocal
cd /d "%~dp0"
set "PY=C:\venvs\batch_screenshot_generator\Scripts\python.exe"
if not exist "%PY%" set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo The tool's Python was not found. Set it up first, as README.md describes under Setup.
    echo Looked for C:\venvs\batch_screenshot_generator\Scripts\python.exe and .venv\Scripts\python.exe
    pause
    exit /b 1
)
"%PY%" -m bsg.shortcut
if errorlevel 1 (
    pause
    exit /b 1
)
rem timeout /t 5: wait 5 seconds (or until a key is pressed) so the message can be read
timeout /t 5
