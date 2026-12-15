# Written by Claude (Claude Sonnet 5.5) on 26 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""The review screen's preview panel: the full-size PNG of the grid's current cell.

Zoom is either "fit" (`zoom is None`: shrink to the panel, never enlarge past 1:1) or a factor
in device pixels per image pixel, so 1.0 is 1:1 on the physical screen: the pixmap's
devicePixelRatio is set to the widget's, and Windows display scaling never resamples it.
The zoom is kept when another image is shown. Shrinking uses Qt's SmoothTransformation;
enlarging past 1:1 uses nearest-neighbour, so single pixels stay sharp for inspection.
Only one image is held at a time (the source and the pixmap on screen).
"""

from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QSize, Qt
from PySide6.QtGui import QKeySequence, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from bsg import strings_t

ZOOM_STEP = 1.25
QWIDGETSIZE_MAX = (1 << 24) - 1  # Qt's QWIDGETSIZE_MAX (not exported by PySide6)
ZOOM_MIN = 0.05
ZOOM_MAX = 3.0  # 3x a 1080x2400 screenshot is already a ~93 MB pixmap


class PreviewPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.zoom: float | None = None  # None = fit to the panel
        self._source = QPixmap()
        self._pan_from: QPoint | None = None

        self.caption = QLabel()
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.fit_button = self._button("gui_review_zoom_fit", "gui_review_zoom_fit_tip",
                                       QKeySequence("Ctrl+0"), self.fit)
        self.fit_button.setCheckable(True)
        self.actual_button = self._button("gui_review_zoom_actual", "gui_review_zoom_actual_tip",
                                          QKeySequence("Ctrl+1"), self.one_to_one)
        self.zoom_out_button = self._button("gui_review_zoom_out", "gui_review_zoom_out_tip",
                                            QKeySequence(QKeySequence.StandardKey.ZoomOut),
                                            self.zoom_out)
        self.zoom_in_button = self._button("gui_review_zoom_in", "gui_review_zoom_in_tip",
                                           QKeySequence(QKeySequence.StandardKey.ZoomIn),
                                           self.zoom_in)
        self.percent_label = QLabel()
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setWordWrap(True)
        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.image_label)
        self.scroll.setWidgetResizable(False)
        self.scroll.viewport().installEventFilter(self)

        tools = QHBoxLayout()
        tools.addWidget(self.caption, 1)
        tools.addWidget(self.percent_label)
        for b in (self.fit_button, self.actual_button, self.zoom_out_button,
                  self.zoom_in_button):
            tools.addWidget(b)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(tools)
        layout.addWidget(self.scroll, 1)
        # Nothing here takes keyboard focus, so clicking, dragging or zooming the preview
        # leaves it on the grid and the arrow keys keep moving the grid's current cell.
        # Mouse wheel, drag-to-pan and the buttons work without focus; the zoom shortcuts
        # are window-wide.
        for w in (self, *self.findChildren(QWidget)):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clear()

    def _button(self, text_id: str, tip_id: str, keys: QKeySequence, slot) -> QToolButton:
        b = QToolButton()
        b.setText(strings_t(text_id))
        b.setToolTip(strings_t(tip_id))
        b.setShortcut(keys)  # only active while the panel is on screen
        b.clicked.connect(lambda _=False: slot())
        return b

    # ------------------------------------------------------------ content

    def clear(self, message: str = "") -> None:
        """No image: an empty caption and `message` (default: the hint to click a cell)."""
        self.show_message("", message or strings_t("gui_review_preview_none"))

    def show_message(self, caption: str, message: str) -> None:
        self.caption.setText(caption)
        self._source = QPixmap()
        self._refresh(message)

    def show_image(self, path: Path, caption: str) -> None:
        """Show the file at `path` with the current zoom (re-read every time, so a file a run
        just rewrote shows its new pixels)."""
        self.caption.setText(caption)
        self._source = QPixmap(str(path))
        self._refresh(strings_t("gui_review_view_unreadable"))

    def current_pixmap(self) -> QPixmap:
        """The pixmap on screen (a null pixmap when there is no image)."""
        if self._source.isNull():
            return QPixmap()
        dpr = self.devicePixelRatioF()
        factor = self.effective_zoom()
        if factor == 1.0:
            pm = QPixmap(self._source)
        else:
            mode = (Qt.TransformationMode.SmoothTransformation if factor < 1.0
                    else Qt.TransformationMode.FastTransformation)
            size = QSize(max(1, round(self._source.width() * factor)),
                         max(1, round(self._source.height() * factor)))
            pm = self._source.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, mode)
        pm.setDevicePixelRatio(dpr)  # 1 image pixel x factor = that many device pixels
        return pm

    def effective_zoom(self) -> float:
        """The zoom factor in use: the fixed one, or for fit the factor that fits the panel."""
        if self.zoom is not None:
            return self.zoom
        if self._source.isNull():
            return 1.0
        avail = self.scroll.viewport().size() * self.devicePixelRatioF()
        return min(1.0, avail.width() / self._source.width(),
                   avail.height() / self._source.height())

    # ------------------------------------------------------------ zoom

    def fit(self) -> None:
        self._set_zoom(None)

    def one_to_one(self) -> None:
        self._set_zoom(1.0)

    def zoom_in(self) -> None:
        self._set_zoom(self.effective_zoom() * ZOOM_STEP)

    def zoom_out(self) -> None:
        self._set_zoom(self.effective_zoom() / ZOOM_STEP)

    def _set_zoom(self, zoom: float | None) -> None:
        if zoom is not None:
            zoom = min(ZOOM_MAX, max(ZOOM_MIN, zoom))
            if abs(zoom - 1.0) < 0.01:
                zoom = 1.0  # stepping back to 1:1 lands on exact device pixels
        self.zoom = zoom
        self._refresh(self.image_label.text())

    def _refresh(self, message: str) -> None:
        fitting = self.zoom is None
        self.fit_button.setChecked(fitting)
        # Fitting never needs scroll bars; letting them appear would shrink the viewport and
        # re-fit in a loop
        policy = (Qt.ScrollBarPolicy.ScrollBarAlwaysOff if fitting
                  else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setHorizontalScrollBarPolicy(policy)
        self.scroll.setVerticalScrollBarPolicy(policy)
        if self._source.isNull():
            # The message fills the viewport and follows its size (a fixed label size here
            # would feed back into the scroll area's size hint and grow the panel)
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(message)
            self.image_label.setMinimumSize(0, 0)
            self.image_label.setMaximumSize(QWIDGETSIZE_MAX, QWIDGETSIZE_MAX)
            self.scroll.setWidgetResizable(True)
            self.percent_label.clear()
            return
        self.scroll.setWidgetResizable(False)
        pm = self.current_pixmap()
        self.image_label.setPixmap(pm)  # replaces (and frees) the previous one
        self.image_label.setFixedSize(QSize(round(pm.width() / pm.devicePixelRatio()),
                                            round(pm.height() / pm.devicePixelRatio())))
        self.percent_label.setText(strings_t("gui_review_zoom_percent",
                                             percent=round(self.effective_zoom() * 100)))

    # ------------------------------------------------------------ events

    def eventFilter(self, obj, event) -> bool:
        if obj is self.scroll.viewport():
            kind = event.type()
            if kind == QEvent.Type.Resize:
                if self.zoom is None and not self._source.isNull():
                    self._refresh(self.image_label.text())
            elif kind == QEvent.Type.Wheel and (
                    event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                delta = event.angleDelta().y()
                if delta > 0:
                    self.zoom_in()
                elif delta < 0:
                    self.zoom_out()
                return True  # Ctrl+wheel zooms instead of scrolling
            elif kind == QEvent.Type.MouseButtonPress and \
                    event.button() == Qt.MouseButton.LeftButton:
                self._pan_from = event.globalPosition().toPoint()
            elif kind == QEvent.Type.MouseMove and self._pan_from is not None:
                pos = event.globalPosition().toPoint()
                step = pos - self._pan_from
                self._pan_from = pos
                h, v = self.scroll.horizontalScrollBar(), self.scroll.verticalScrollBar()
                h.setValue(h.value() - step.x())
                v.setValue(v.value() - step.y())
            elif kind == QEvent.Type.MouseButtonRelease:
                self._pan_from = None
        return super().eventFilter(obj, event)
