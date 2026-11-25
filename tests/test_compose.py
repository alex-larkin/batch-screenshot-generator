# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Tests for bsg.compose using tiny synthetic images."""

from PIL import Image, ImageChops

from bsg.compose import compose_overlays, draw_ring, paste_asset
from bsg.overlays import ResolvedOverlay


def test_ring_is_hollow_and_colored():
    img = Image.new("RGBA", (400, 400), (255, 255, 255, 255))
    draw_ring(img, (200, 200), 200, 14, "#D46A0A")
    assert img.getpixel((200, 200)) == (255, 255, 255, 255)
    px = img.getpixel((200, 200 - 100 + 7))
    for got, want in zip(px[:3], (0xD4, 0x6A, 0x0A)):
        assert abs(got - want) <= 10


def _reddest_center(img):
    """Centre of the bounding box of the pixels with the maximal R - (G+B)/2."""
    r, g, b, _ = img.split()
    score = ImageChops.subtract(r, ImageChops.add(g, b, scale=2))
    top = score.getextrema()[1]
    return _bbox_center(score.point(lambda v: 255 if v == top else 0).getbbox())


def _bbox_center(bbox):
    return ((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)


def test_anchor_lands_on_target_with_rotation():
    asset = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
    asset.putpixel((10, 40), (255, 0, 0, 255))
    img = Image.new("RGBA", (600, 600), (255, 255, 255, 255))
    paste_asset(img, asset, (10, 40), (300, 300), 2, 90)
    x, y = _reddest_center(img)
    assert abs(x - 300) <= 2 and abs(y - 300) <= 2


def test_anchor_lands_on_target_at_30_degrees_non_square():
    # 40x20 asset; 2x2 red blob centred on the corner-coordinate anchor (14, 9).
    asset = Image.new("RGBA", (40, 20), (0, 0, 0, 0))
    for x in (13, 14):
        for y in (8, 9):
            asset.putpixel((x, y), (255, 0, 0, 255))
    img = Image.new("RGBA", (200, 200), (255, 255, 255, 255))
    paste_asset(img, asset, (14, 9), (100, 80), 1.0, 30)
    x, y = _reddest_center(img)
    assert abs(x - 100) <= 1.5 and abs(y - 80) <= 1.5


def test_rotation_leaves_no_dark_fringe():
    asset = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    for x in range(10, 30):
        for y in range(10, 30):
            asset.putpixel((x, y), (255, 0, 0, 255))
    img = Image.new("RGBA", (120, 120), (255, 255, 255, 255))
    paste_asset(img, asset, (20, 20), (60, 60), 1.0, 30)
    # Transparent pixels are black; a non-premultiplied rotate bleeds that into the edge.
    assert img.split()[0].getextrema()[0] >= 250


def test_compose_does_not_mutate_raw(tmp_path):
    raw = Image.new("RGB", (100, 100), (255, 255, 255))
    before = raw.tobytes()
    asset_path = tmp_path / "a.png"
    Image.new("RGBA", (10, 10), (255, 0, 0, 255)).save(asset_path)
    overlays = [
        ResolvedOverlay("asset", asset_path, (5, 5), (50, 50), 1.0, 0.0, 0, 0, ""),
        ResolvedOverlay("ring", None, (0, 0), (50, 50), 1.0, 0.0, 40, 4, "#D46A0A"),
    ]
    out = compose_overlays(raw, overlays)
    assert raw.tobytes() == before and raw.mode == "RGB"
    assert out is not raw and out.mode == "RGBA"
    assert out.getpixel((50, 50))[:3] == (255, 0, 0)
