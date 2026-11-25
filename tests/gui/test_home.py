# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Home screen: project list, image-set status, and the buttons' signals."""

import pytest

from bsg.gui.home import HomeWidget
from bsg.settings import save_settings


@pytest.fixture()
def home(qtbot, env, cached_apk_reads, tmp_path):
    settings_file = tmp_path / "machine" / "settings.yaml"
    save_settings(env.settings, settings_file)
    w = HomeWidget(env.settings, settings_file)
    qtbot.addWidget(w)
    return w


def test_home_lists_projects(home, env):
    assert home.project_names() == ["proj"]
    assert str(env.settings.projects_dir) in home.folder_label.text()
    assert not home.generate_button.isEnabled()  # nothing selected yet
    home.select_project("proj")
    assert home.generate_button.isEnabled()
    assert home.image_set_names() == ["onboarding"]
    text = home.status_text("onboarding")
    assert "phone" in text and "4 missing" in text  # nothing generated yet


def test_status_counts_follow_a_run(home, env):
    env.run()
    home.select_project("proj")
    assert "4 ok" in home.status_text("onboarding") and "0 missing" in home.status_text("onboarding")


def test_buttons_emit_signals(home, env, qtbot):
    home.select_project("proj")
    home.select_image_set("onboarding")
    with qtbot.waitSignal(home.generateRequested) as sig:
        home.generate_button.click()
    assert sig.args == [str(env.dir), []]
    with qtbot.waitSignal(home.generateRequested) as sig:
        home.generate_set_button.click()
    assert sig.args == [str(env.dir), ["--set", "onboarding"]]
    with qtbot.waitSignal(home.reviewRequested) as sig:
        home.review_button.click()
    assert sig.args == [str(env.dir), "onboarding"]


def test_set_buttons_need_a_selected_set(home):
    home.select_project("proj")
    home.image_set_list.clearSelection()
    home.image_set_list.setCurrentItem(None)
    assert not home.generate_set_button.isEnabled()
    assert not home.review_button.isEnabled()


def test_config_error_shown_and_generate_disabled(home, env):
    data = env.data
    data["devices"]["phone"]["orientation"] = "sideways"
    env.write()
    home.select_project("proj")
    assert not home.generate_button.isEnabled()
    assert not home.generate_set_button.isEnabled()
    assert not home.review_button.isEnabled()
    assert home.error_label.isVisibleTo(home)
    assert "sideways" in home.error_label.text() or "orientation" in home.error_label.text()
    assert home.image_set_list.count() == 0


def test_projects_folder_without_projects(qtbot, tmp_path, env):
    from bsg.settings import Settings

    empty = tmp_path / "nothing"
    empty.mkdir()
    w = HomeWidget(Settings(sdk_root=None, projects_dir=empty), tmp_path / "s.yaml")
    qtbot.addWidget(w)
    assert w.project_names() == []
    assert w.empty_label.isVisibleTo(w)
