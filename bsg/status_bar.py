# Written by Claude (Claude Opus 5.5) on 15 Dec, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Add a "4G + full bars" icon to a capture whose network icons were hidden.

Android 16 emulators cannot show a reliable demo-mode 4G icon (Plan 2, Tasks 7b-7c), so the
`4g_overlay` status-bar choice captures with every network icon hidden (like `none`) and
this module draws the icon at compose time, where the real one would be: left of the battery.

Placement is fixed per density, measured from the right edge of the screen on
BSG_Phone_API36 (1080 x 2400, density 420), where the battery is always at x 985-1004,
y 14-47 once the network icons are hidden. The icon takes the battery's colour from the same
capture, so it is white on dark status bars and the same translucent-black shade as the
battery on light ones. Two checks guard against drawing over something else; when either
fails the icon is not drawn and the caller records a warning.

The icon file is made by tools/make_status_bar_4g.py.
"""

from pathlib import Path

from PIL import Image

from bsg.manifest import file_digest

ICON_FILE = Path(__file__).resolve().parent / "assets" / "status_bar_4g.png"
ICON_VERSION = 1  # bump when the placement or colour rules change (re-composes every shot)

REF_DENSITY = 420
# In pixels at REF_DENSITY, from the right edge of the screen (x) and the top (y).
_ICON_LEFT_FROM_RIGHT = 209
_ICON_TOP = 12
_ICON_SIZE = (95, 36)
_BATTERY_FROM_RIGHT = (95, 75)  # left edge, right edge (exclusive)
_BATTERY_Y = (14, 48)  # top, bottom (exclusive)

_INK = 24  # a channel this far from the background is part of an icon
_BATTERY_MIN_COVER = 0.35  # a battery at 100 % fills most of its box
_BUSY_MAX_COVER = 0.005  # the icon's area must be plain background


def _scaled(value: float, density: int) -> int:
    return round(value * density / REF_DENSITY)


def icon_box(width: int, density: int) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the icon, right and bottom exclusive."""
    left = width - _scaled(_ICON_LEFT_FROM_RIGHT, density)
    top = _scaled(_ICON_TOP, density)
    return (left, top, left + _scaled(_ICON_SIZE[0], density),
            top + _scaled(_ICON_SIZE[1], density))


def battery_box(width: int, density: int) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) where the battery icon is expected, right/bottom exclusive."""
    return (width - _scaled(_BATTERY_FROM_RIGHT[0], density), _scaled(_BATTERY_Y[0], density),
            width - _scaled(_BATTERY_FROM_RIGHT[1], density), _scaled(_BATTERY_Y[1], density))


def icon_fingerprint() -> list:
    """What a composed shot depends on when the icon is added."""
    return [ICON_VERSION, file_digest(ICON_FILE)]


def _inside(box, size) -> bool:
    return box[0] >= 0 and box[1] >= 0 and box[2] <= size[0] and box[3] <= size[1]


def _distance(a, b) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def _pixels(img: Image.Image) -> list:
    getter = getattr(img, "get_flattened_data", None)  # Pillow 13+; getdata is deprecated
    return list(getter() if getter else img.getdata())


def _background(area: Image.Image) -> tuple[int, int, int]:
    """The most common colour of an area."""
    return max(area.getcolors(area.width * area.height))[1]


def add_4g_icon(img: Image.Image, density: int) -> str | None:
    """Draw the icon on RGBA `img` in place. Returns None when drawn, else why not:
    "battery" (no battery where expected, so the layout is not the one measured) or
    "busy" (something other than plain background is where the icon goes)."""
    width = img.width
    icon_at, battery_at = icon_box(width, density), battery_box(width, density)
    if not (_inside(icon_at, img.size) and _inside(battery_at, img.size)):
        return "battery"
    rgb = img.convert("RGB")
    area = rgb.crop(icon_at)
    bg = _background(area)
    pixels = _pixels(area)
    if sum(_distance(p, bg) > _INK // 2 for p in pixels) > _BUSY_MAX_COVER * len(pixels):
        return "busy"
    battery = _pixels(rgb.crop(battery_at))
    ink = [(p, _distance(p, bg)) for p in battery]
    inked = [p for p, d in ink if d >= _INK]
    if len(inked) < _BATTERY_MIN_COVER * len(battery):
        return "battery"
    strongest = max(d for _p, d in ink)
    core = [p for p, d in ink if d >= strongest * 0.9]  # the solid body, not its soft edges
    tint = tuple(sorted(c[i] for c in core)[len(core) // 2] for i in range(3))
    with Image.open(ICON_FILE) as source:
        alpha = source.getchannel("A")
    size = (icon_at[2] - icon_at[0], icon_at[3] - icon_at[1])
    if alpha.size != size:
        alpha = alpha.resize(size, Image.LANCZOS)
    layer = Image.new("RGBA", size, tint + (255,))
    layer.putalpha(alpha)
    img.alpha_composite(layer, icon_at[:2])
    return None
