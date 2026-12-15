# Written by Claude (Claude Opus 5.5) on 15 Dec, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Desktop shortcut that starts the GUI (python -m bsg.shortcut)."""

import subprocess
from pathlib import Path

import pytest
from PIL import Image

from bsg import shortcut
from bsg.shortcut import ShortcutError, create_shortcut, shortcut_spec


@pytest.fixture()
def venv(tmp_path):
    scripts = tmp_path / "venv" / "Scripts"
    scripts.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe"):
        (scripts / name).write_bytes(b"")
    return scripts


def test_spec_starts_the_gui_windowless_from_the_repo_folder(venv, tmp_path):
    """pythonw (no console) next to the python that runs this, and Start in = the repo,
    since `-m bsg.gui` only works from the repo folder."""
    spec = shortcut_spec(venv / "python.exe", repo=tmp_path / "repo")
    assert spec.target == venv / "pythonw.exe"
    assert spec.arguments == "-m bsg.gui"
    assert spec.working_dir == tmp_path / "repo"
    assert spec.icon == tmp_path / "repo" / "bsg" / "assets" / "app_icon.ico"
    assert spec.name == "Batch Screenshot Generator.lnk"


def test_spec_accepts_being_run_by_pythonw_itself(venv, tmp_path):
    assert shortcut_spec(venv / "pythonw.exe", repo=tmp_path).target == venv / "pythonw.exe"


def test_missing_pythonw_is_a_clear_error(venv, tmp_path):
    (venv / "pythonw.exe").unlink()
    with pytest.raises(ShortcutError, match="pythonw.exe"):
        shortcut_spec(venv / "python.exe", repo=tmp_path)


def test_values_reach_powershell_through_the_environment(venv, tmp_path):
    """Paths with spaces, quotes or accents are never pasted into the PowerShell text."""
    seen = {}

    def run(args, **kw):
        seen.update(args=args, **kw)
        return subprocess.CompletedProcess(args, 0, stdout="C:\\Users\\x\\Desktop\\a.lnk\n",
                                           stderr="")

    spec = shortcut_spec(venv / "python.exe", repo=tmp_path / "it's ñ")
    path = create_shortcut(spec, run=run)
    assert path == Path("C:\\Users\\x\\Desktop\\a.lnk")
    script = seen["args"][-1]
    assert str(tmp_path) not in script and "pythonw" not in script
    env = seen["env"]
    assert env["BSG_LNK_TARGET"] == str(venv / "pythonw.exe")
    assert env["BSG_LNK_WORKDIR"] == str(tmp_path / "it's ñ")
    assert "BSG_LNK_FOLDER" not in env  # the Desktop, as Windows reports it
    assert seen["timeout"] > 0
    assert seen["args"][0] == "powershell.exe" and "-NoProfile" in seen["args"]


def test_powershell_failure_raises_with_its_message(venv, tmp_path):
    def run(args, **kw):
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="Access is denied.")

    with pytest.raises(ShortcutError, match="Access is denied"):
        create_shortcut(shortcut_spec(venv / "python.exe", repo=tmp_path), run=run)


def test_a_real_shortcut_is_written_and_reads_back(venv, tmp_path):
    """Windows only (WScript.Shell). Written to a temp folder, not the Desktop."""
    folder = tmp_path / "desk top"
    folder.mkdir()
    spec = shortcut_spec(venv / "python.exe", repo=tmp_path / "repo")
    path = create_shortcut(spec, folder=folder)
    assert path == folder / "Batch Screenshot Generator.lnk" and path.is_file()
    check = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "$l = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); "
         "\"$($l.TargetPath)|$($l.Arguments)|$($l.WorkingDirectory)\""],
        env={**__import__("os").environ, "LNK": str(path)},
        capture_output=True, text=True, timeout=60)
    assert check.stdout.strip() == f"{venv / 'pythonw.exe'}|-m bsg.gui|{tmp_path / 'repo'}"


def test_app_icon_has_the_sizes_windows_uses():
    with Image.open(shortcut.ICON_FILE) as ico:
        sizes = ico.info["sizes"]
    assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= set(sizes)


def test_main_reports_where_the_shortcut_went(monkeypatch, capsys, venv):
    monkeypatch.setattr(shortcut.sys, "executable", str(venv / "python.exe"))
    monkeypatch.setattr(shortcut, "create_shortcut",
                        lambda spec, **kw: Path("C:/Users/x/Desktop") / spec.name)
    assert shortcut.main([]) == 0
    assert "Batch Screenshot Generator.lnk" in capsys.readouterr().out


def test_main_reports_a_failure_and_exits_non_zero(monkeypatch, capsys, venv):
    (venv / "pythonw.exe").unlink()
    monkeypatch.setattr(shortcut.sys, "executable", str(venv / "python.exe"))
    assert shortcut.main([]) == 1
    assert "pythonw.exe" in capsys.readouterr().err
