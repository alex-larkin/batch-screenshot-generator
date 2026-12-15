# Written by Claude (Claude Sonnet 5.5) on 26 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""The review grid: layout, badges, Regenerate selected, and reload after a run."""

import os
from pathlib import Path

import pytest
import shiboken6
from PIL import Image
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QLabel

from bsg.gui.app import MainWindow
from bsg.gui.image_view import PreviewPanel
from bsg.gui.review_grid import (SELECT_BORDER, SELECT_FILL, THUMB, GridTable, ReviewPanel,
                                 ThumbnailCache, badges_for)
from bsg.pipeline import Selection
from bsg.review import CellState
from bsg.settings import save_settings

pytestmark = pytest.mark.usefixtures("cached_apk_reads")
WAIT_MS = 20000


@pytest.fixture()
def panel(qtbot, env):
    p = ReviewPanel(env.settings)
    qtbot.addWidget(p)
    return p


def select(table, *cells):
    table.clearSelection()
    for row, col in cells:
        table.item(row, col).setSelected(True)


def png(env, name="1.QUR-01-uno.png"):
    return env.dir / "output" / "onboarding" / "phone" / name


def test_grid_layout_rows_shots_cols_apps(panel, env):
    env.run()
    panel.open(str(env.dir), "onboarding")
    assert panel.tabs.count() == 1 and panel.tabs.tabText(0) == "phone"
    t = panel.current_table()
    assert (t.rowCount(), t.columnCount()) == (2, 2)
    assert t.verticalHeaderItem(0).text().startswith("01 uno")
    assert t.verticalHeaderItem(1).text().startswith("02 dos")
    assert [t.horizontalHeaderItem(c).text() for c in (0, 1)] == ["1.QUR", "2.QXH"]
    assert not t.item(1, 1).icon().isNull()  # a thumbnail was drawn


def cell(**kw) -> CellState:
    base = dict(image_set="s", app="QUR", device="phone", nn=1, slug="uno", path=None,
                status="ok", error=None, warnings=[], overrides_used=False, mtime=None)
    return CellState(**{**base, **kw})


def test_badges_from_cell_state():
    assert badges_for(cell()) == []
    assert badges_for(cell(status="failed", error="boom")) == ["failed"]
    assert badges_for(cell(status="stale")) == ["stale"]
    assert badges_for(cell(status="missing")) == ["missing"]
    assert badges_for(cell(warnings=["w"], overrides_used=True)) == ["warning", "override"]


def test_failed_cell_tooltip_and_dimmed_last_good(panel, env):
    env.run()
    env.fail_apps = {"QUR"}
    env.run(Selection(apps={"QUR"}, shots={1}, recapture=True))
    panel.open(str(env.dir), "onboarding")
    t = panel.current_table()
    assert "QUR" in t.item(0, 0).toolTip()  # the engine's error text
    assert t.cell_at(0, 0).last_good_path is not None
    assert not t.item(0, 0).icon().isNull()  # the old good image, dimmed, under the badge


def test_warning_and_missing_tooltips(panel, env):
    panel.open(str(env.dir), "onboarding")  # nothing generated yet
    t = panel.current_table()
    assert t.item(0, 0).toolTip() and t.cell_at(0, 0).status == "missing"
    tip = t.tooltip_for(cell(warnings=["w one", "w two"]))
    assert "w one" in tip and "w two" in tip


def test_regenerate_selected_builds_exact_cell_args(panel, env, qtbot):
    env.run()
    panel.open(str(env.dir), "onboarding")
    select(panel.current_table(), (1, 1), (0, 0))
    with qtbot.waitSignal(panel.runRequested) as sig:
        panel.regenerate_button.click()
    project_dir, args = sig.args
    assert project_dir == str(env.dir)
    assert args == ["--cell", "onboarding:QUR:phone:1", "--cell", "onboarding:QXH:phone:2"]


def test_recapture_checkbox_adds_flag(panel, env, qtbot):
    env.run()
    panel.open(str(env.dir), "onboarding")
    select(panel.current_table(), (0, 1))
    panel.recapture_box.setChecked(True)
    with qtbot.waitSignal(panel.runRequested) as sig:
        panel.regenerate_button.click()
    assert sig.args[1] == ["--cell", "onboarding:QXH:phone:1", "--recapture"]


def test_header_selection_selects_whole_row_or_column(panel, env):
    env.run()
    panel.open(str(env.dir), "onboarding")
    t = panel.current_table()
    t.selectRow(1)
    assert panel.build_args() == ["--cell", "onboarding:QUR:phone:2",
                                  "--cell", "onboarding:QXH:phone:2"]
    t.selectColumn(0)
    assert panel.build_args() == ["--cell", "onboarding:QUR:phone:1",
                                  "--cell", "onboarding:QUR:phone:2"]


def test_nothing_selected_does_not_run(panel, env, qtbot):
    env.run()
    panel.open(str(env.dir), "onboarding")
    panel.current_table().clearSelection()
    with qtbot.assertNotEmitted(panel.runRequested):
        panel.regenerate_button.click()
    assert panel.status_label.text()


def test_empty_image_set_opens_first_set(panel, env):
    panel.open(str(env.dir), "")
    assert panel.image_set == "onboarding"


def test_thumbnail_cache_keyed_by_path_and_mtime(env, qtbot):
    env.run()
    path = png(env)
    cache = ThumbnailCache()
    mtime = path.stat().st_mtime
    a = cache.get(path, mtime, 64)
    assert cache.get(path, mtime, 64) is a
    assert cache.get(path, mtime + 1, 64) is not a
    assert max(a.width(), a.height()) <= 64 * a.devicePixelRatio() + 1


def test_failed_reload_clears_the_old_tables(panel, env, qtbot):
    env.run()
    panel.open(str(env.dir), "onboarding")
    old = list(panel.tables)
    (env.dir / "project.yaml").write_text("image_sets: [broken", encoding="utf-8")
    panel.reload()
    assert panel.status_label.text().startswith("Could not open the review:")
    assert panel.tabs.count() == 0 and panel.tables == []
    qtbot.waitUntil(lambda: not any(shiboken6.isValid(t) for t in old), timeout=WAIT_MS)


def test_failed_open_clears_the_previous_project(panel, env, tmp_path):
    env.run()
    panel.open(str(env.dir), "onboarding")
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "project.yaml").write_text("image_sets: [broken", encoding="utf-8")
    panel.open(str(bad), "")
    assert panel.status_label.text().startswith("Could not open the review:")
    assert panel.tabs.count() == 0 and panel.tables == [] and panel.project is None
    assert panel.set_combo.count() == 0 and panel.title_label.text() == ""
    panel.reload()  # nothing to reload; must not bring the old project back
    assert panel.tabs.count() == 0


def cache_keys(panel):
    return set(panel.cache._cache)


def test_reload_deletes_the_old_tables(panel, env, qtbot):
    env.run()
    panel.open(str(env.dir), "onboarding")
    old = list(panel.tables)
    panel.reload()
    assert panel.tables and not set(map(id, panel.tables)) & set(map(id, old))
    qtbot.waitUntil(lambda: not any(shiboken6.isValid(t) for t in old), timeout=WAIT_MS)


def test_failed_cell_thumbnail_keyed_by_last_good_mtime(panel, env):
    env.run()
    env.fail_apps = {"QUR"}
    env.run(Selection(apps={"QUR"}, shots={1}, recapture=True))
    panel.open(str(env.dir), "onboarding")
    last_good = panel.current_table().cell_at(0, 0).last_good_path
    assert any(k[0] == str(last_good) and k[1] == last_good.stat().st_mtime
               for k in cache_keys(panel))
    assert not any(k[0] == str(last_good) and k[1] is None for k in cache_keys(panel))


def test_thumbnails_come_from_the_scaled_output(panel, env):
    env.data["image_sets"]["onboarding"]["export"] = {"format": "jpg", "scale": {"percent": 50}}
    env.write()
    env.run()
    panel.open(str(env.dir), "onboarding")
    scaled = panel.current_table().cell_at(0, 0).scaled_path
    assert scaled is not None and scaled.parent.name == "scaled"
    sources = {k[0] for k in cache_keys(panel)}
    assert str(scaled) in sources and str(png(env)) not in sources
    panel.current_table().setCurrentCell(0, 0)  # the preview still shows the full PNG
    assert panel.preview.current_pixmap().width() == 108


def test_project_without_image_sets_shows_message(panel, env):
    env.data["image_sets"] = {}
    env.write()
    panel.open(str(env.dir), "")  # no StopIteration
    assert panel.tabs.count() == 0
    assert panel.status_label.text() == "This project has no image sets yet."
    panel.reload()
    assert panel.tabs.count() == 0


def test_thumbnails_at_dpr_2(env, qtbot, monkeypatch):
    env.run()
    monkeypatch.setattr(GridTable, "devicePixelRatioF", lambda self: 2.0)
    p = ReviewPanel(env.settings)
    qtbot.addWidget(p)
    p.open(str(env.dir), "onboarding")
    thumbs = list(p.cache._cache.items())
    assert thumbs and all(k[3] == 2.0 and pm.devicePixelRatio() == 2.0 for k, pm in thumbs)
    # drawn at twice the logical size, so a 140-px box holds 280 device pixels
    assert all(max(pm.width(), pm.height()) == THUMB * 2 for _k, pm in thumbs)


# ------------------------------------------------------------------ selection highlight (F2)

def grab_cell(table, row, col):
    index = table.model().index(row, col)
    table.scrollTo(index)  # the current cell may have scrolled it out of sight
    QApplication.processEvents()
    rect = table.visualRect(index)
    return table.viewport().grab().toImage().copy(rect)


def blueness(img, x, y):
    c = img.pixelColor(x, y)
    return c.blue() - (c.red() + c.green()) / 2


@pytest.fixture()
def shown(panel, env):
    env.run()
    panel.resize(900, 700)
    panel.show()
    panel.open(str(env.dir), "onboarding")
    return panel


def test_selected_cell_is_light_blue_on_top_of_the_thumbnail(shown):
    t = shown.current_table()
    t.setCurrentCell(1, 1)  # the current cell elsewhere, so (0, 0) is only selected
    t.clearSelection()
    plain = grab_cell(t, 0, 0)
    select(t, (0, 0))
    chosen = grab_cell(t, 0, 0)
    cx, cy = plain.width() // 2, plain.height() // 2  # the middle of the thumbnail
    # The light-blue wash is blended over the thumbnail's own pixels (not drawn behind it)
    under, a = plain.pixelColor(cx, cy), SELECT_FILL.alphaF()
    want = [round(SELECT_FILL.red() * a + under.red() * (1 - a)),
            round(SELECT_FILL.green() * a + under.green() * (1 - a)),
            round(SELECT_FILL.blue() * a + under.blue() * (1 - a))]
    got = chosen.pixelColor(cx, cy)
    assert all(abs(g - w) <= 3 for g, w in zip((got.red(), got.green(), got.blue()), want))
    assert blueness(chosen, cx, cy) > blueness(plain, cx, cy) + 25
    for x, y in ((1, cy), (cx, 1), (plain.width() - 2, cy), (cx, plain.height() - 2)):
        assert chosen.pixelColor(x, y) == SELECT_BORDER, (x, y)  # the solid blue border


def test_current_cell_is_marked_without_selection(shown):
    t = shown.current_table()
    t.setCurrentCell(1, 1)
    t.clearSelection()
    plain = grab_cell(t, 0, 0)
    t.setCurrentCell(0, 0)
    t.clearSelection()
    current = grab_cell(t, 0, 0)
    assert current != plain  # the same cell, now with the current-cell frame
    frame = [current.pixelColor(x, y) for x in (5, 6) for y in range(20, 60)]
    assert any(c.blue() < 150 and c.red() < 60 for c in frame)  # dark navy, not white
    select(t, (0, 0))
    both = grab_cell(t, 0, 0)  # selected AND current differs from only selected
    t.setCurrentCell(1, 1)
    select(t, (0, 0))
    only_selected = grab_cell(t, 0, 0)
    assert both != only_selected


# ------------------------------------------------------------------ preview panel (F3, F4)

def test_preview_follows_click_and_arrow_keys(shown, qtbot):
    t = shown.current_table()
    rect = t.visualRect(t.model().index(0, 1))
    qtbot.mouseClick(t.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert shown.preview.caption.text() == "QXH · 01 uno"
    assert shown.preview.current_pixmap().width() > 0
    qtbot.keyClick(t, Qt.Key.Key_Down)
    assert shown.preview.caption.text() == "QXH · 02 dos"
    qtbot.keyClick(t, Qt.Key.Key_Left)
    assert shown.preview.caption.text() == "QUR · 02 dos"


def test_double_click_opens_no_window(shown, qtbot):
    before = set(QApplication.topLevelWidgets())
    t = shown.current_table()
    rect = t.visualRect(t.model().index(1, 0))
    qtbot.mouseDClick(t.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    QApplication.processEvents()
    assert set(QApplication.topLevelWidgets()) == before
    assert shown.preview.caption.text() == "QUR · 02 dos"


def test_multi_select_keeps_working_with_the_preview(shown, qtbot):
    t = shown.current_table()
    t.clearSelection()
    for pos in ((0, 0), (1, 1)):
        rect = t.visualRect(t.model().index(*pos))
        qtbot.mouseClick(t.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.ControlModifier, rect.center())
    assert shown.build_args() == ["--cell", "onboarding:QUR:phone:1",
                                  "--cell", "onboarding:QXH:phone:2"]
    assert shown.preview.caption.text() == "QXH · 02 dos"


def test_preview_placeholder_for_missing_and_last_good_for_failed(panel, env):
    panel.open(str(env.dir), "onboarding")  # nothing generated yet
    assert panel.preview.image_label.text() == "Click a picture in the grid to see it here."
    panel.current_table().setCurrentCell(0, 0)
    assert panel.preview.caption.text() == "QUR · 01 uno"
    assert panel.preview.image_label.text() == "Not generated yet"
    assert panel.preview.current_pixmap().isNull()
    env.run()
    env.fail_apps = {"QUR"}
    env.run(Selection(apps={"QUR"}, shots={1}, recapture=True))
    panel.reload()
    assert panel.current_table().cell_at(0, 0).status == "failed"
    assert panel.preview.caption.text() == "QUR · 01 uno"  # the current cell survives reload
    assert panel.preview.current_pixmap().width() == 108  # its last good image


def test_splitter_sizes_survive_reload_and_tab_switch(shown):
    QApplication.processEvents()
    shown.splitter.setSizes([400, 480])
    sizes = shown.splitter.sizes()
    shown.reload()
    shown.tabs.setCurrentIndex(0)
    shown.open(str(shown.project.dir), "onboarding")
    QApplication.processEvents()
    assert shown.splitter.sizes() == sizes


def test_preview_keeps_one_image_label_across_reloads(panel, env):
    env.run()
    panel.open(str(env.dir), "onboarding")
    preview = panel.preview
    labels = len(preview.findChildren(QLabel))
    for _ in range(3):
        panel.current_table().setCurrentCell(1, 1)
        panel.reload()
    assert panel.preview is preview and len(preview.findChildren(QLabel)) == labels


def test_failed_open_clears_the_preview(shown, tmp_path):
    shown.current_table().setCurrentCell(0, 0)
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "project.yaml").write_text("image_sets: [broken", encoding="utf-8")
    shown.open(str(bad), "")
    assert shown.preview.caption.text() == "" and shown.preview.current_pixmap().isNull()


def big_png(tmp_path, w=1080, h=2400):
    path = tmp_path / "big.png"
    Image.new("RGB", (w, h), (10, 200, 30)).save(path)
    return path


@pytest.fixture()
def preview(qtbot):
    p = PreviewPanel()
    qtbot.addWidget(p)
    p.resize(400, 600)
    p.show()
    QApplication.processEvents()
    return p


def logical_size(pm):
    return pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio()


def test_preview_defaults_to_fit_and_never_enlarges(preview, tmp_path, env):
    preview.show_image(big_png(tmp_path), "big")
    assert preview.zoom is None and preview.fit_button.isChecked()
    vp = preview.scroll.viewport().size()
    w, h = logical_size(preview.current_pixmap())
    assert w <= vp.width() and h <= vp.height() and h > vp.height() - 2
    preview.resize(300, 450)  # re-fits when the panel is resized
    QApplication.processEvents()
    assert logical_size(preview.current_pixmap())[0] < w
    env.run()
    preview.show_image(png(env), "small")  # 108 px wide: fits already, never enlarged
    assert preview.current_pixmap().width() == 108


def test_zoom_is_kept_from_cell_to_cell_and_fit_restores(shown, env, qtbot, tmp_path):
    Image.open(big_png(tmp_path)).save(png(env))  # cell (0, 0) is now a 1080x2400 PNG
    preview = shown.preview
    t = shown.current_table()
    t.setCurrentCell(0, 0)
    fitted = preview.current_pixmap().width()
    preview.zoom_in_button.click()
    zoom = preview.zoom
    assert zoom is not None and preview.current_pixmap().width() > fitted
    preview.actual_button.click()  # 1:1 is larger than the panel: it scrolls
    QApplication.processEvents()
    assert preview.scroll.verticalScrollBar().maximum() > 0
    preview.zoom_in_button.click()
    zoom = preview.zoom
    t.setFocus()
    qtbot.keyClick(t, Qt.Key.Key_Down)  # another cell: the 108-px PNG of shot 02
    assert preview.caption.text() == "QUR · 02 dos"
    assert preview.zoom == zoom
    assert preview.current_pixmap().width() == round(108 * zoom)
    preview.zoom_out_button.click()
    assert preview.zoom < zoom
    preview.fit_button.click()
    assert preview.zoom is None and preview.fit_button.isChecked()
    qtbot.keyClick(t, Qt.Key.Key_Up)
    assert preview.current_pixmap().width() == fitted


def test_zoom_in_stops_at_three(preview, tmp_path):
    preview.show_image(big_png(tmp_path), "big")
    for _ in range(20):
        preview.zoom_in_button.click()
    assert preview.zoom == 3.0


def test_arrow_keys_keep_moving_the_grid_after_using_the_preview(shown, qtbot):
    t = shown.current_table()
    t.setFocus()
    t.setCurrentCell(0, 0)
    vp = shown.preview.scroll.viewport()
    qtbot.mousePress(vp, Qt.MouseButton.LeftButton, pos=vp.rect().center())
    qtbot.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=vp.rect().center())
    shown.preview.zoom_in_button.click()
    focused = QApplication.focusWidget()
    assert focused is t
    qtbot.keyClick(focused, Qt.Key.Key_Down)
    assert (t.currentRow(), t.currentColumn()) == (1, 0)
    assert shown.preview.caption.text() == "QUR · 02 dos"


def test_preview_takes_no_keyboard_focus(preview):
    from PySide6.QtWidgets import QWidget
    for w in [preview, *preview.findChildren(QWidget)]:
        assert w.focusPolicy() == Qt.FocusPolicy.NoFocus, w


def test_gui_colours_come_from_one_module():
    import re
    gui = Path(__file__).resolve().parents[2] / "bsg" / "gui"
    for py in gui.glob("*.py"):
        if py.name == "colors.py":
            continue
        text = py.read_text(encoding="utf-8")
        assert not re.search(r"#[0-9a-fA-F]{6}\b", text), py.name
        assert not re.search(r"QColor\(\s*[\"'\d]", text), py.name  # literal colours
        assert not re.search(r"GlobalColor\.(white|black)", text), py.name


def test_one_to_one_at_dpr_2_is_device_pixels(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPanel, "devicePixelRatioF", lambda self: 2.0)
    p = PreviewPanel()
    qtbot.addWidget(p)
    p.show_image(big_png(tmp_path), "big")
    p.actual_button.click()
    pm = p.current_pixmap()
    assert p.zoom == 1.0
    assert pm.devicePixelRatio() == 2.0 and pm.width() == 1080  # 1 image px = 1 device px


def test_ctrl_wheel_zooms(preview, tmp_path):
    preview.show_image(big_png(tmp_path), "big")
    fitted = preview.current_pixmap().width()
    vp = preview.scroll.viewport()
    pos = QPointF(vp.width() / 2, vp.height() / 2)
    event = QWheelEvent(pos, QPointF(vp.mapToGlobal(pos)), QPoint(0, 0), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(vp, event)
    assert preview.zoom is not None and preview.current_pixmap().width() > fitted


def test_unreadable_image_shows_message(preview, tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not a png")
    preview.show_image(bad, "bad")
    assert preview.image_label.text() == "This image could not be read."
    assert preview.current_pixmap().isNull()


# ------------------------------------------------------------------ in the main window

@pytest.fixture()
def window(qtbot, env, tmp_path, fake_command):
    settings_file = tmp_path / "machine" / "settings.yaml"
    save_settings(env.settings, settings_file)
    w = MainWindow(env.settings, settings_file, confirm_cancel=lambda: True)
    w.run_panel.worker._command_factory = fake_command("pass")  # exits at once, runs no engine
    qtbot.addWidget(w)
    return w


def test_home_and_run_panel_review_open_the_grid(window, env):
    window.home.reviewRequested.emit(str(env.dir), "onboarding")
    assert window.stack.currentWidget() is window.review_panel
    window.show_home()
    window.run_panel.reviewRequested.emit(str(env.dir), "")  # run not limited to one set
    assert window.stack.currentWidget() is window.review_panel
    assert window.review_panel.image_set == "onboarding"


def test_grid_reloads_after_run(window, env, qtbot):
    window.home.reviewRequested.emit(str(env.dir), "onboarding")
    t = window.review_panel.current_table()
    assert all(t.cell_at(r, c).status == "missing" for r in (0, 1) for c in (0, 1))
    select(t, (0, 0))
    window.review_panel.regenerate_button.click()  # shows the run panel, starts the fake worker
    assert window.stack.currentWidget() is window.run_panel
    env.run()  # what the real engine would have done meanwhile
    qtbot.waitUntil(lambda: not window.run_panel.is_running(), timeout=WAIT_MS)
    qtbot.waitUntil(lambda: window.review_panel.current_table().cell_at(0, 0).status == "ok",
                    timeout=WAIT_MS)
    # Review on the run panel returns to the same set although the run named none
    window.run_panel.review_button.click()
    assert window.stack.currentWidget() is window.review_panel
    assert window.review_panel.image_set == "onboarding"


def test_regenerate_then_reload_rereads_a_changed_file(window, env, qtbot):
    env.run()
    window.home.reviewRequested.emit(str(env.dir), "onboarding")
    panel = window.review_panel
    path = png(env)
    before = path.stat().st_mtime
    old_thumb = next(pm for k, pm in panel.cache._cache.items() if k[0] == str(path))
    old_table = panel.current_table()
    select(old_table, (0, 0))
    panel.regenerate_button.click()
    # What the engine would have done meanwhile: rewrite the file (new pixels, new mtime)
    Image.new("RGB", (108, 240), (0, 0, 255)).save(path)
    os.utime(path, (before + 10, before + 10))
    qtbot.waitUntil(lambda: not window.run_panel.is_running(), timeout=WAIT_MS)
    qtbot.waitUntil(lambda: panel.current_table() is not old_table, timeout=WAIT_MS)
    new = [(k, pm) for k, pm in panel.cache._cache.items()
           if k[0] == str(path) and k[1] == before + 10]
    assert len(new) == 1  # a cache miss on the new mtime read the file again
    assert new[0][1] is not old_thumb
    assert new[0][1].toImage().pixelColor(5, 5).blue() > 200  # the new pixels


def test_drag_pans_the_zoomed_preview(preview, tmp_path, qtbot):
    preview.show_image(big_png(tmp_path), "big")
    preview.actual_button.click()
    QApplication.processEvents()
    vp = preview.scroll.viewport()
    bar = preview.scroll.verticalScrollBar()
    start = vp.rect().center()
    qtbot.mousePress(vp, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(vp, start - QPoint(0, 50))
    qtbot.mouseRelease(vp, Qt.MouseButton.LeftButton, pos=start - QPoint(0, 50))
    assert bar.value() > 0  # dragging up scrolls down
