# Written by Claude (Claude Sonnet 5.5) on 26 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""The review screen: a thumbnail grid per device (rows = shots, columns = apps).

Each cell shows its image (the scaled output when there is one, else the full PNG) with
badges (failed, stale, warning, override, missing). Cells are multi-selectable, and clicking
a row or column header selects that whole row or column. Selected cells are tinted light blue
with a blue border drawn over the thumbnail; the current cell has a dark dashed frame.
The preview panel, right of the grid in a splitter, shows the current cell's full-size PNG and
follows clicks and arrow keys.
"Regenerate selected" emits `runRequested(project_dir, args)` with one `--cell
SET:CODE:DEVICE:NN` per selected cell (plus `--recapture` if ticked); the main window starts the
run and calls `reload()` when it finishes. The grid is re-read synchronously with `load_review`
(a few manifest and stat calls per cell, so a few milliseconds even for a large set).
"""

import logging
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel,
                               QPushButton, QSplitter, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from bsg import strings_t
from bsg.config import ConfigError, Project, load_project
from bsg.gui import colors
from bsg.gui.image_view import PreviewPanel
from bsg.review import CellState, ReviewGrid, load_review
from bsg.settings import Settings

_log = logging.getLogger(__name__)

THUMB = 140  # thumbnail box, in logical pixels
BADGE = 22
_GLYPHS = {"failed": "✕", "stale": "⟳", "warning": "⚠", "override": ""}
# Selection and current-cell colours (see bsg/gui/colors.py)
SELECT_BACKGROUND = QColor(colors.SELECT_BACKGROUND)
SELECT_FILL = QColor(colors.SELECT_FILL)
SELECT_BORDER = QColor(colors.SELECT_BORDER)
SELECT_BORDER_PX = 3
CURRENT_FRAME = QColor(colors.CURRENT_FRAME)


def badges_for(cell: CellState) -> list[str]:
    """The badge kinds for a cell, in drawing order (right to left from the top corner)."""
    kinds = []
    if cell.status in ("failed", "stale", "missing"):
        kinds.append(cell.status)
    if cell.warnings:
        kinds.append("warning")
    if cell.overrides_used:
        kinds.append("override")
    return kinds


class ThumbnailCache:
    """Scaled thumbnails keyed by (path, mtime, size, device pixel ratio): a file that is
    rewritten gets a new mtime, so it is re-read; an unchanged one never is."""

    def __init__(self):
        self._cache: dict[tuple, QPixmap] = {}

    def get(self, path: Path, mtime: float | None, size: int, dpr: float = 1.0) -> QPixmap:
        key = (str(path), mtime, size, dpr)
        pm = self._cache.get(key)
        if pm is None:
            src = QPixmap(str(path))
            if src.isNull():
                pm = src
            else:
                side = round(size * dpr)
                pm = src.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
                pm.setDevicePixelRatio(dpr)
            self._cache[key] = pm
        return pm


def thumb_source(cell: CellState) -> tuple[Path | None, float | None]:
    """The file a cell's thumbnail is drawn from, and its mtime for the cache key: the scaled
    output when there is one, else the full PNG (a failed cell: its last good image)."""
    path = cell.scaled_path or cell.path or cell.last_good_path
    if path is None:
        return None, None
    try:
        return path, path.stat().st_mtime
    except OSError:
        return None, None


def _draw_badge(p: QPainter, kind: str, right: int) -> None:
    rect = QRect(right - BADGE, 2, BADGE, BADGE)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(colors.BADGE[kind]))
    p.drawEllipse(rect)
    if _GLYPHS[kind]:
        p.setPen(QColor(colors.BADGE_GLYPH_ON_LIGHT if kind == "stale" else colors.BADGE_GLYPH))
        font = QFont(p.font())
        font.setPixelSize(14)
        font.setBold(True)
        p.setFont(font)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, _GLYPHS[kind])


def render_cell(cell: CellState, thumb: QPixmap | None, dpr: float = 1.0) -> QPixmap:
    """A THUMB-square pixmap: the thumbnail (dimmed for a failed cell's last good image, a grey
    placeholder when there is none) with the badges in the top right corner."""
    side = round(THUMB * dpr)
    out = QPixmap(side, side)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if thumb is None or thumb.isNull():
        p.setPen(QColor(colors.PLACEHOLDER_BORDER))
        p.setBrush(QColor(colors.PLACEHOLDER_FILL))
        p.drawRoundedRect(QRect(8, 8, THUMB - 16, THUMB - 16), 6, 6)
    else:
        w, h = thumb.width() / dpr, thumb.height() / dpr
        if cell.status == "failed":
            p.setOpacity(0.35)
        p.drawPixmap(round((THUMB - w) / 2), round((THUMB - h) / 2), thumb)
        p.setOpacity(1.0)
    x = THUMB - 2
    for kind in badges_for(cell):
        if kind == "missing":
            continue  # the grey placeholder is the badge
        _draw_badge(p, kind, x)
        x -= BADGE + 2
    p.end()
    return out


class SelectionDelegate(QStyledItemDelegate):
    """Paints the cell unselected, then the selection and current-cell marks ON TOP: the
    style's own highlight sits behind the thumbnail and barely shows (and its icon tint
    differs per style), so this delegate owns the whole selected look."""

    def paint(self, painter: QPainter, option, index) -> None:
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        plain = QStyleOptionViewItem(option)
        plain.state = option.state & ~QStyle.StateFlag.State_Selected
        super().paint(painter, plain, index)
        view = self.parent()
        # The current cell is the one in the preview, so it is marked even without focus
        current = view is not None and index == view.currentIndex()
        if not (selected or current):
            return
        painter.save()
        rect = option.rect
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if selected:
            painter.fillRect(rect, SELECT_FILL)
            pen = QPen(SELECT_BORDER, SELECT_BORDER_PX)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            half = SELECT_BORDER_PX // 2
            painter.drawRect(rect.adjusted(half, half, -half - 1, -half - 1))
        if current:
            painter.setPen(QPen(CURRENT_FRAME, 2, Qt.PenStyle.DashLine))
            inset = SELECT_BORDER_PX + 2
            painter.drawRect(rect.adjusted(inset, inset, -inset - 1, -inset - 1))
        painter.restore()


class GridTable(QTableWidget):
    """One device's grid. `cell_at(row, col)` gives the CellState behind a table cell."""

    def __init__(self, grid: ReviewGrid, cache: ThumbnailCache, parent=None):
        super().__init__(len(grid.shots), len(grid.apps), parent)
        self.grid = grid
        self._cache = cache
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setIconSize(QSize(THUMB, THUMB))
        self.setItemDelegate(SelectionDelegate(self))
        palette = self.palette()  # the view's own highlight, behind the delegate: light blue
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
            palette.setColor(group, QPalette.ColorRole.Highlight, SELECT_BACKGROUND)
        self.setPalette(palette)
        self.horizontalHeader().setDefaultSectionSize(THUMB + 16)
        self.verticalHeader().setDefaultSectionSize(THUMB + 12)
        dpr = self.devicePixelRatioF()
        for col, (order, code) in enumerate(grid.apps):
            self.setHorizontalHeaderItem(col, QTableWidgetItem(f"{order}.{code}"))
        for row, (nn, slug) in enumerate(grid.shots):
            # The blank second line is the caption strip (filled in by a later plan)
            self.setVerticalHeaderItem(row, QTableWidgetItem(f"{nn:02d} {slug}\n "))
            for col, (_order, code) in enumerate(grid.apps):
                cell = grid.cells[(nn, code)]
                item = QTableWidgetItem()
                item.setToolTip(self.tooltip_for(cell))
                shown, mtime = thumb_source(cell)
                thumb = self._cache.get(shown, mtime, THUMB, dpr) if shown is not None else None
                item.setIcon(QIcon(render_cell(cell, thumb, dpr)))
                self.setItem(row, col, item)

    @staticmethod
    def tooltip_for(cell: CellState) -> str:
        lines = []
        if cell.status == "failed":
            lines.append(strings_t("gui_review_badge_failed", error=cell.error or ""))
            if cell.last_good_path is not None:
                lines.append(strings_t("gui_review_badge_failed_old"))
        elif cell.status == "stale":
            lines.append(strings_t("gui_review_badge_stale"))
        elif cell.status == "missing":
            lines.append(strings_t("gui_review_missing"))
        if cell.warnings:
            lines.append(strings_t("gui_review_badge_warning",
                                   warnings="\n- " + "\n- ".join(cell.warnings)))
        if cell.overrides_used:
            lines.append(strings_t("gui_review_badge_override"))
        return "\n".join(lines)

    def cell_at(self, row: int, col: int) -> CellState:
        return self.grid.cells[(self.grid.shots[row][0], self.grid.apps[col][1])]

    def selected_cells(self) -> list[CellState]:
        """The selected cells in grid order (shot, then app)."""
        picked = {(i.row(), i.column()) for i in self.selectedItems()}
        return [self.cell_at(r, c) for r, c in sorted(picked)]


class ReviewPanel(QWidget):
    runRequested = Signal(str, list)  # project dir, CLI args for generate
    backRequested = Signal()

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.project: Project | None = None
        self.image_set = ""
        self.preview = PreviewPanel()
        # (image set, device) -> current (row, col), so a reload lands on the same cell
        self._current: dict[tuple[str, str], tuple[int, int]] = {}
        self.cache = ThumbnailCache()
        self.tables: list[GridTable] = []

        self.title_label = QLabel()
        self.set_combo = QComboBox()
        self.tabs = QTabWidget()
        self.status_label = QLabel()
        self.recapture_box = QCheckBox(strings_t("gui_review_recapture"))
        self.recapture_box.setToolTip(strings_t("gui_review_recapture_tip"))
        self.regenerate_button = QPushButton(strings_t("gui_review_regenerate"))
        self.reload_button = QPushButton(strings_t("gui_review_reload"))
        self.back_button = QPushButton(strings_t("gui_review_back"))

        top = QHBoxLayout()
        top.addWidget(self.title_label, 1)
        top.addWidget(QLabel(strings_t("gui_review_set_label")))
        top.addWidget(self.set_combo)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status_label, 1)
        for w in (self.recapture_box, self.regenerate_button, self.reload_button,
                  self.back_button):
            bottom.addWidget(w)
        # The splitter is never rebuilt, so the divider stays where it was dragged across
        # reloads and tab switches
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.tabs)
        self.splitter.addWidget(self.preview)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setChildrenCollapsible(False)
        self._split_set = False
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.splitter, 1)
        layout.addLayout(bottom)

        self.set_combo.activated.connect(lambda _: self._set_chosen())
        self.regenerate_button.clicked.connect(self._on_regenerate)
        self.reload_button.clicked.connect(self.reload)
        self.back_button.clicked.connect(self.backRequested.emit)
        self.tabs.currentChanged.connect(lambda _: self._show_current())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._split_set:  # first show only: then it is wherever the user dragged it
            self._split_set = True
            width = max(self.splitter.width(), 2)
            self.splitter.setSizes([width * 3 // 5, width - width * 3 // 5])

    # ------------------------------------------------------------ public

    def open(self, project_dir: str, image_set: str) -> None:
        """Show the grid for a project's image set. An empty image set keeps the one already
        open for this project, else the project's first."""
        same = self.project is not None and str(self.project.dir) == str(project_dir)
        try:
            project = load_project(Path(project_dir), self.settings)
        except ConfigError as e:
            # Nothing of the previous project stays on screen (or reloadable) under the error
            self._clear_tables()
            self._current.clear()
            self.project, self.image_set = None, ""
            self.title_label.clear()
            self.set_combo.clear()
            self.status_label.setText(strings_t("gui_review_load_error", detail=e))
            return
        if not same:
            self._current.clear()
        if not image_set:
            image_set = self.image_set if same and self.image_set in project.image_sets \
                else next(iter(project.image_sets), "")
        self.project = project
        self.image_set = image_set
        self.title_label.setText(f"<b>{strings_t('gui_review_title', project=project.name)}</b>")
        self.set_combo.clear()
        self.set_combo.addItems(list(project.image_sets))
        self.set_combo.setCurrentText(image_set)
        self.reload()

    def reload(self) -> None:
        """Re-read every device's grid from disk (synchronous; see the module docstring)."""
        if self.project is None:
            return
        keep = self.tabs.currentIndex()
        try:
            self.project = load_project(self.project.dir, self.settings)
            if not self.project.image_sets:
                self._clear_tables()
                self.status_label.setText(strings_t("gui_review_no_image_sets"))
                return
            iset = self.project.image_sets[self.image_set]
            grids = [load_review(self.project, self.settings, self.image_set, device)
                     for device in iset.devices]
        except (ConfigError, KeyError, OSError) as e:
            _log.exception("Could not read the review grid")
            self._clear_tables()  # the old grid no longer matches what is on disk
            self.status_label.setText(strings_t("gui_review_load_error", detail=e))
            return
        self._clear_tables()
        for grid in grids:
            table = GridTable(grid, self.cache)
            pos = self._current.get((self.image_set, grid.device))
            if pos is not None and pos[0] < table.rowCount() and pos[1] < table.columnCount():
                # Back on the cell it was on (e.g. after Regenerate), without selecting it
                table.selectionModel().setCurrentIndex(
                    table.model().index(*pos), QItemSelectionModel.SelectionFlag.NoUpdate)
            table.itemSelectionChanged.connect(self._on_selection_changed)
            table.currentCellChanged.connect(
                lambda r, c, _pr, _pc, t=table: self._on_current_changed(t, r, c))
            self.tables.append(table)
            self.tabs.addTab(table, grid.device)
        if 0 <= keep < self.tabs.count():
            self.tabs.setCurrentIndex(keep)
        self._on_selection_changed()
        self._show_current()

    def _clear_tables(self) -> None:
        """Remove the device tabs and delete their tables (QTabWidget.clear() only removes
        the tabs, so each reload would otherwise leak a full set of thumbnail tables)."""
        self.tables, old = [], self.tables  # the tab changes below must not see them
        self.tabs.clear()
        for table in old:
            table.deleteLater()
        self.preview.clear()

    def current_table(self) -> GridTable | None:
        widget = self.tabs.currentWidget()
        return widget if widget in self.tables else None

    def selected_cells(self) -> list[CellState]:
        table = self.current_table()
        return table.selected_cells() if table is not None else []

    def build_args(self) -> list[str]:
        """`--cell SET:CODE:DEVICE:NN` per selected cell (NN a plain integer, as the engine
        parses it), then `--recapture` when ticked."""
        args: list[str] = []
        for c in self.selected_cells():
            args += ["--cell", f"{c.image_set}:{c.app}:{c.device}:{c.nn}"]
        if args and self.recapture_box.isChecked():
            args.append("--recapture")
        return args

    # ------------------------------------------------------------ events

    def _set_chosen(self) -> None:
        name = self.set_combo.currentText()
        if name and name != self.image_set and self.project is not None:
            self.image_set = name
            self.reload()

    def _on_selection_changed(self) -> None:
        count = len(self.selected_cells())
        self.status_label.setText(strings_t("gui_review_selected_count", count=count))

    def _on_regenerate(self) -> None:
        args = self.build_args()
        if not args:
            self.status_label.setText(strings_t("gui_review_no_selection"))
            return
        self.runRequested.emit(str(self.project.dir), args)

    def _on_current_changed(self, table: GridTable, row: int, col: int) -> None:
        if row >= 0 and col >= 0:
            self._current[(table.grid.image_set, table.grid.device)] = (row, col)
        if table is self.current_table():
            self._show_current()

    def _show_current(self) -> None:
        """Show the current table's current cell in the preview: its full PNG, a failed
        cell's last good image, or a placeholder."""
        table = self.current_table()
        row = table.currentRow() if table is not None else -1
        col = table.currentColumn() if table is not None else -1
        if row < 0 or col < 0:
            self.preview.clear()
            return
        cell = table.cell_at(row, col)
        caption = strings_t("gui_review_view_title", app=cell.app, nn=f"{cell.nn:02d}",
                            slug=cell.slug)
        path = cell.path or cell.last_good_path
        if path is None:
            self.preview.show_message(caption, strings_t("gui_review_missing"))
        else:
            self.preview.show_image(path, caption)
