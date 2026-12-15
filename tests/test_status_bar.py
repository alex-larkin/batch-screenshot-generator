# Written by Claude (Claude Opus 5.5) on 15 Dec, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""The 4G status-bar icon stamped onto captures taken with the network icons hidden."""

from PIL import Image, ImageChops, ImageDraw

from bsg import status_bar
from bsg.status_bar import add_4g_icon, icon_box, battery_box

WHITE = (255, 255, 255, 255)


def capture(bg, battery=WHITE, size=(1080, 2400), density=420):
    """A plain screenshot with only a battery icon in the status bar, where Android 16 puts it."""
    img = Image.new("RGBA", size, bg)
    if battery is not None:
        ImageDraw.Draw(img).rectangle(_inclusive(battery_box(size[0], density)), fill=battery)
    return img


def _inclusive(box):
    left, top, right, bottom = box
    return (left, top, right - 1, bottom - 1)


def _solid_pixel(density=420, width=1080):
    """A screen point well inside the icon's ink (the signal triangle), at any density."""
    alpha = Image.open(status_bar.ICON_FILE).getchannel("A")
    r = 3
    x, y = next((x, y) for y in range(r, alpha.height - r) for x in range(alpha.width - r - 1, r, -1)
                if all(alpha.getpixel((x + dx, y + dy)) == 255
                       for dx in range(-r, r + 1) for dy in range(-r, r + 1)))
    k = density / status_bar.REF_DENSITY
    left, top, _, _ = icon_box(width, density)
    return left + int((x + 0.5) * k), top + int((y + 0.5) * k)


def _same(a, b):
    return ImageChops.difference(a, b).getbbox() is None


def test_reference_geometry_matches_the_android_16_phone():
    """Measured on BSG_Phone_API36 (1080 x 2400, density 420), network icons hidden."""
    assert battery_box(1080, 420) == (985, 14, 1005, 48)
    assert icon_box(1080, 420) == (871, 12, 966, 48)


def test_white_icons_get_a_white_4g_left_of_the_battery():
    bg = (26, 35, 126, 255)
    img = capture(bg)
    assert add_4g_icon(img, 420) is None
    assert img.getpixel(_solid_pixel()) == WHITE
    assert img.getpixel((860, 30)) == bg  # left of the icon: untouched


def test_dark_icons_take_the_batterys_exact_colour():
    """Android draws light-mode icons as translucent black, so the battery is a dark shade of
    the background (QVA: #664d03 on #ffc107); the 4G icon must match it, not pure black."""
    bg, shade = (255, 193, 7, 255), (102, 77, 3, 255)
    img = capture(bg, battery=shade)
    assert add_4g_icon(img, 420) is None
    assert img.getpixel(_solid_pixel()) == shade


def test_low_contrast_icons_under_a_drawer_scrim_still_get_the_icon():
    """QVA's open drawer dims the status bar: battery #291f01 on #664d03."""
    bg, shade = (102, 77, 3, 255), (41, 31, 1, 255)
    img = capture(bg, battery=shade)
    assert add_4g_icon(img, 420) is None
    assert img.getpixel(_solid_pixel()) == shade


def test_other_densities_scale_the_icon_from_the_right_edge():
    img = capture((24, 24, 24, 255), size=(1440, 3120), density=560)
    assert battery_box(1440, 560) == (1313, 19, 1340, 64)
    assert add_4g_icon(img, 560) is None
    assert img.getpixel(_solid_pixel(560, 1440)) == WHITE


def test_something_else_in_the_icon_area_skips_the_icon():
    """E.g. the satellite icon of a capture taken before airplane mode, or an app's own
    icon: never stamp over it."""
    bg = (26, 35, 126, 255)
    img = capture(bg)
    left, top, right, bottom = icon_box(1080, 420)
    ImageDraw.Draw(img).rectangle((left + 45, top + 5, left + 80, top + 30), fill=WHITE)
    before = img.copy()
    assert add_4g_icon(img, 420) == "busy"
    assert _same(img, before)


def test_no_battery_where_expected_skips_the_icon():
    img = capture((26, 35, 126, 255), battery=None)
    before = img.copy()
    assert add_4g_icon(img, 420) == "battery"
    assert _same(img, before)


def test_a_screenshot_too_small_for_the_status_bar_skips_the_icon():
    img = capture((200, 200, 200, 255), battery=None, size=(108, 240))
    assert add_4g_icon(img, 420) == "battery"


def test_icon_fingerprint_changes_with_the_icon_file(tmp_path, monkeypatch):
    before = status_bar.icon_fingerprint()
    copy = tmp_path / "icon.png"
    Image.open(status_bar.ICON_FILE).transpose(Image.FLIP_LEFT_RIGHT).save(copy)
    monkeypatch.setattr(status_bar, "ICON_FILE", copy)
    assert status_bar.icon_fingerprint() != before
