# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT

from pathlib import Path

import pytest

from bsg.settings import Settings, SettingsError, load_settings, tool_path


def test_missing_settings_file_is_created_with_defaults(tmp_path):
    p = tmp_path / "settings.yaml"
    s = load_settings(p)
    assert p.exists()
    assert s.sdk_root is None
    assert s.boot_timeout_s == 300 and s.adb_timeout_s == 60
    assert s.projects_dir.name == "local_projects"


def test_saved_settings_round_trip(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text(
        "sdk_root: C:/Sdk\nprojects_dir: D:/proj\nboot_timeout_s: 10\n"
        "apk_folder_overrides:\n  app1: E:/apks\n",
        encoding="utf-8",
    )
    s = load_settings(p)
    assert s.sdk_root == Path("C:/Sdk")
    assert s.projects_dir == Path("D:/proj")
    assert s.boot_timeout_s == 10 and s.adb_timeout_s == 60
    assert s.apk_folder_overrides == {"app1": Path("E:/apks")}
    assert load_settings(p) == s  # re-reading the same file is stable


def test_default_file_reloads_to_same_settings(tmp_path):
    p = tmp_path / "settings.yaml"
    assert load_settings(p) == load_settings(p)


def test_tool_path_picks_highest_build_tools(tmp_path):
    for v in ("34.0.0", "36.1.0", "9.0.0"):
        (tmp_path / "build-tools" / v).mkdir(parents=True)
        (tmp_path / "build-tools" / v / "aapt2.exe").touch()
    s = Settings(sdk_root=tmp_path, projects_dir=tmp_path)
    assert tool_path(s, "aapt2") == tmp_path / "build-tools" / "36.1.0" / "aapt2.exe"


def test_tool_path_adb_and_emulator(tmp_path):
    (tmp_path / "platform-tools").mkdir()
    (tmp_path / "platform-tools" / "adb.exe").touch()
    (tmp_path / "emulator").mkdir()
    (tmp_path / "emulator" / "emulator.exe").touch()
    s = Settings(sdk_root=tmp_path, projects_dir=tmp_path)
    assert tool_path(s, "adb") == tmp_path / "platform-tools" / "adb.exe"
    assert tool_path(s, "emulator") == tmp_path / "emulator" / "emulator.exe"


def test_tool_path_without_sdk_root_raises():
    with pytest.raises(SettingsError):
        tool_path(Settings(sdk_root=None, projects_dir=Path(".")), "adb")


def test_tool_path_missing_file_raises(tmp_path):
    with pytest.raises(SettingsError):
        tool_path(Settings(sdk_root=tmp_path, projects_dir=tmp_path), "adb")


def test_tool_path_no_build_tools_raises(tmp_path):
    with pytest.raises(SettingsError):
        tool_path(Settings(sdk_root=tmp_path, projects_dir=tmp_path), "aapt2")


def test_strings_t_formats():
    from bsg import strings_t
    msg = strings_t("error_settings_tool_missing", path="X:/adb.exe")
    assert "X:/adb.exe" in msg


def test_emulator_window_default_and_values(tmp_path):
    p = tmp_path / "settings.yaml"
    assert load_settings(p).emulator_window == "background"
    assert "emulator_window: background" in p.read_text(encoding="utf-8")
    for mode in ("background", "hidden", "normal"):
        p.write_text(f"emulator_window: {mode}\n", encoding="utf-8")
        assert load_settings(p).emulator_window == mode


def test_emulator_window_invalid_raises(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("emulator_window: floating\n", encoding="utf-8")
    with pytest.raises(SettingsError, match="floating"):
        load_settings(p)


def test_settings_path_is_under_home_not_appdata():
    import os
    from pathlib import Path
    from bsg.settings import settings_path
    p = settings_path()
    assert Path.home() in p.parents
    assert p.name == "settings.yaml"
    appdata = os.environ.get("APPDATA")
    if appdata:
        assert Path(appdata) not in p.parents


def test_status_bar_defaults_written_and_loaded(tmp_path):
    p = tmp_path / "settings.yaml"
    s = load_settings(p)
    assert (s.status_bar_network, s.status_bar_data_type) == ("4g_overlay", "4g")
    text = p.read_text(encoding="utf-8")
    assert "status_bar_network: 4g_overlay" in text and "status_bar_data_type: 4g" in text
    assert "none - no network icons" in text  # the comment lists every choice
    assert "4g_overlay - " in text and "airplane mode" in text
    p.write_text("sdk_root:\n", encoding="utf-8")  # an older file without the keys
    assert load_settings(p).status_bar_network == "4g_overlay"
    assert Settings(sdk_root=None, projects_dir=tmp_path).status_bar_network == "4g_overlay"
    for value in ("4g_overlay", "none", "data", "wifi", "both"):
        p.write_text(f"status_bar_network: {value}\n", encoding="utf-8")
        assert load_settings(p).status_bar_network == value
    p.write_text("status_bar_network: both\nstatus_bar_data_type: lte\n", encoding="utf-8")
    s = load_settings(p)
    assert (s.status_bar_network, s.status_bar_data_type) == ("both", "lte")


def test_status_bar_data_type_null_means_default_and_bad_values_raise(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("status_bar_data_type:\n", encoding="utf-8")
    assert load_settings(p).status_bar_data_type == "4g"
    for bad in ("''", "[1]", "{a: 1}", "true"):
        p.write_text(f"status_bar_data_type: {bad}\n", encoding="utf-8")
        with pytest.raises(SettingsError, match="status_bar_data_type"):
            load_settings(p)


def test_status_bar_network_invalid_raises(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("status_bar_network: satellite\n", encoding="utf-8")
    with pytest.raises(SettingsError, match="satellite"):
        load_settings(p)


# ---------------------------------------------------------------- final fix wave

def test_defaults_file_says_overrides_are_keyed_by_project_name(tmp_path):
    p = tmp_path / "settings.yaml"
    load_settings(p)
    text = p.read_text(encoding="utf-8")
    assert "apk_folder_overrides: optional map of project name -> folder" in text
    assert "app id" not in text


def test_settings_roundtrip_preserves_comments(tmp_path):
    from bsg.settings import save_settings

    p = tmp_path / "settings.yaml"
    s = load_settings(p)  # creates the commented default file
    original = p.read_text(encoding="utf-8")
    s.sdk_root = Path("C:/Sdk")
    s.projects_dir = Path("D:/my projects")
    s.emulator_window = "hidden"
    s.status_bar_network = "both"
    save_settings(s, p)
    text = p.read_text(encoding="utf-8")
    header = [ln for ln in original.splitlines() if ln.startswith("#")]
    assert header and all(ln in text.splitlines() for ln in header)
    again = load_settings(p)
    assert again.sdk_root == Path("C:/Sdk")
    assert again.projects_dir == Path("D:/my projects")
    assert again.emulator_window == "hidden" and again.status_bar_network == "both"
    assert again.boot_timeout_s == 300
    assert not (tmp_path / "settings.yaml.tmp").exists()


def test_save_settings_clears_sdk_root_and_keeps_unknown_keys(tmp_path):
    from bsg.settings import save_settings

    p = tmp_path / "settings.yaml"
    p.write_text("sdk_root: C:/Sdk  # mine\nfuture_key: 7\n", encoding="utf-8")
    s = load_settings(p)
    s.sdk_root = None
    save_settings(s, p)
    text = p.read_text(encoding="utf-8")
    assert "future_key: 7" in text
    assert load_settings(p).sdk_root is None
