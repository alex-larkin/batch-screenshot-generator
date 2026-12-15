# Written by Claude (Claude Opus 5.5) on 15 Dec, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Build bsg/assets/status_bar_4g.png: the white "4G + full signal bars" icon, with alpha.

Run from the repo folder:  python tools/make_status_bar_4g.py

Sources (both from the BSG_Phone_API36 AVD, Android 16, 1080x2400, density 420):
- tools/status_bar_source_dark_420dpi.png: screenshot pixels x 860-1019, y 0-59 of a
  night-mode Settings screen (status bar background #1e1f25, white icons). Its real modem
  showed "5G" + full bars + battery; the bars are taken from it as rendered.
- The "4G" badge is SystemUI's own vector drawable res/drawable/ic_4g_mobiledata.xml
  (SystemUIGoogle.apk), drawn in the place of the "5G" badge (same font, same layout).
"""

import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QByteArray, QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

REPO = Path(__file__).resolve().parent.parent
SOURCE = REPO / "tools" / "status_bar_source_dark_420dpi.png"
SOURCE_X0 = 860  # screenshot x of the source crop's left edge
OUT = REPO / "bsg" / "assets" / "status_bar_4g.png"

BACKGROUND = (30, 31, 37)
# Canvas in screenshot pixels (density 420): the 4G badge and the bars, battery excluded.
CANVAS = (871, 12, 966, 48)  # left, top, right, bottom (exclusive)
BARS = (933, 12, 966, 48)
# The 5G badge's ink in the source covers x 877-921, y 16-43. ic_4g_mobiledata's ink spans
# x 2.. and y 2.78-13.22 in its 22x16 viewport, so: scale and origin of the viewport.
SCALE = 28 / (13.22 - 2.78)
ORIGIN = (877 - 2 * SCALE, 16 - 2.78 * SCALE)
SUPERSAMPLE = 4

PATHS = [
    "M2,10.98V9.81l4.28,-6.83h1.6v6.59h1.19v1.41H7.88V13H6.4v-2.02H2zM3.68,9.57H6.4V5.33H6.31L3.68,9.57z",
    "M15,13.22c-0.88,0 -1.66,-0.21 -2.34,-0.64c-0.67,-0.44 -1.2,-1.05 -1.6,-1.83c-0.38,-0.79 -0.57,-1.71 "
    "-0.57,-2.76c0,-1.05 0.21,-1.96 0.62,-2.74c0.41,-0.79 0.97,-1.4 1.67,-1.83c0.7,-0.44 1.5,-0.66 "
    "2.39,-0.66c1.09,0 2.01,0.25 2.74,0.76c0.75,0.5 1.22,1.21 1.41,2.11l-1.47,0.39c-0.17,-0.56 -0.48,-1 "
    "-0.94,-1.32c-0.45,-0.33 -1.03,-0.49 -1.75,-0.49c-0.57,0 -1.09,0.14 -1.57,0.43c-0.48,0.29 -0.85,0.71 "
    "-1.13,1.27c-0.28,0.56 -0.42,1.25 -0.42,2.07c0,0.81 0.14,1.5 0.41,2.07c0.28,0.56 0.65,0.98 "
    "1.11,1.27c0.47,0.29 0.98,0.43 1.54,0.43c0.57,0 1.06,-0.11 1.47,-0.34c0.42,-0.23 0.75,-0.55 "
    "0.99,-0.94c0.25,-0.4 0.41,-0.85 0.46,-1.36h-2.88V7.79h4.37c0,0.87 0,1.74 0,2.6c0,0.87 0,1.74 "
    "0,2.6h-1.41v-1.4h-0.08c-0.28,0.49 -0.67,0.88 -1.18,1.18C16.34,13.07 15.73,13.22 15,13.22z",
]


def _badge_alpha() -> Image.Image:
    """The 4G badge as an L image the size of CANVAS (255 = fully inked)."""
    width, height = CANVAS[2] - CANVAS[0], CANVAS[3] - CANVAS[1]
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 22 16">'
           + "".join(f'<path fill="#ffffff" d="{d}"/>' for d in PATHS) + "</svg>")
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    image = QImage(width * SUPERSAMPLE, height * SUPERSAMPLE, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = SUPERSAMPLE
    painter.translate((ORIGIN[0] - CANVAS[0]) * s, (ORIGIN[1] - CANVAS[1]) * s)
    renderer.render(painter, QRectF(0, 0, 22 * SCALE * s, 16 * SCALE * s))
    painter.end()
    rgba = Image.frombuffer("RGBA", (image.width(), image.height()),
                            bytes(image.constBits()), "raw", "BGRA", 0, 1)
    return rgba.getchannel("A").resize((width, height), Image.LANCZOS)


def _bars_alpha() -> Image.Image:
    """The bars' coverage from the source: 0 at the background, 255 at white."""
    source = Image.open(SOURCE).convert("L")
    bg = round(0.299 * BACKGROUND[0] + 0.587 * BACKGROUND[1] + 0.114 * BACKGROUND[2])
    box = (BARS[0] - SOURCE_X0, BARS[1], BARS[2] - SOURCE_X0, BARS[3])
    return source.crop(box).point(lambda v: max(0, min(255, round((v - bg) * 255 / (255 - bg)))))


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    alpha = _badge_alpha()
    bars = _bars_alpha()
    alpha.paste(bars, (BARS[0] - CANVAS[0], 0))
    icon = Image.new("RGBA", alpha.size, (255, 255, 255, 0))
    icon.putalpha(alpha)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    icon.save(OUT)
    print(f"Wrote {OUT} ({icon.width}x{icon.height})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
