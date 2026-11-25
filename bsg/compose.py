# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Composite overlays (asset images and rings) onto a raw screenshot."""

import math

from PIL import Image, ImageColor, ImageDraw

from bsg.overlays import ResolvedOverlay

_SS = 4  # supersampling factor for rings


def draw_ring(img: Image.Image, center, diameter: float, stroke: float, color: str) -> None:
    """Draw a hollow ring in place. `diameter` is the outer diameter; the stroke is inward."""
    r = diameter / 2
    cx, cy = center
    pad = 2
    x0, y0 = math.floor(cx - r) - pad, math.floor(cy - r) - pad
    x1, y1 = math.ceil(cx + r) + pad, math.ceil(cy + r) + pad
    w, h = x1 - x0, y1 - y0
    mask = Image.new("L", (w * _SS, h * _SS), 0)
    d = ImageDraw.Draw(mask)
    lx, ly = (cx - x0) * _SS, (cy - y0) * _SS
    ro = r * _SS
    d.ellipse([lx - ro, ly - ro, lx + ro, ly + ro], fill=255)
    ri = max(r - stroke, 0) * _SS
    if ri > 0:
        d.ellipse([lx - ri, ly - ri, lx + ri, ly + ri], fill=0)
    mask = mask.resize((w, h), Image.LANCZOS)
    layer = Image.new("RGBA", (w, h), ImageColor.getrgb(color)[:3] + (255,))
    layer.putalpha(mask)
    _alpha_paste(img, layer, (x0, y0))


def _alpha_paste(img: Image.Image, layer: Image.Image, pos: tuple[int, int]) -> None:
    """Alpha-composite `layer` onto RGBA `img` at integer `pos`, clipping silently."""
    full = Image.new("RGBA", img.size, (0, 0, 0, 0))
    full.paste(layer, pos)  # paste clips to bounds
    img.alpha_composite(full)


def paste_asset(img: Image.Image, asset: Image.Image, anchor, target,
                scale: float, rotate: float) -> None:
    """Scale, rotate CCW about the anchor, and composite so the anchor lands on `target`.

    `img` must be RGBA; it is modified in place. `anchor` is in asset pixel coordinates
    (before scaling), with (0, 0) the top-left corner of the top-left pixel, so the centre
    of pixel (i, j) is (i + 0.5, j + 0.5). Parts falling outside `img` are clipped.
    """
    asset = asset.convert("RGBA")
    w = max(1, round(asset.width * scale))
    h = max(1, round(asset.height * scale))
    scaled = asset.resize((w, h), Image.LANCZOS)
    ax, ay = anchor[0] * scale, anchor[1] * scale
    if rotate % 360:
        # Rotate premultiplied so transparent pixels cannot bleed dark fringes into the edge.
        rotated = (scaled.convert("RGBa")
                   .rotate(rotate, resample=Image.BICUBIC, expand=True)
                   .convert("RGBA"))
        th = math.radians(rotate)
        vx, vy = ax - w / 2, ay - h / 2
        # CCW on screen (y down)
        nvx = vx * math.cos(th) + vy * math.sin(th)
        nvy = -vx * math.sin(th) + vy * math.cos(th)
        ax, ay = rotated.width / 2 + nvx, rotated.height / 2 + nvy
        scaled = rotated
    pos = (round(target[0] - ax), round(target[1] - ay))
    _alpha_paste(img, scaled, pos)


def compose_overlays(raw: Image.Image, overlays: list[ResolvedOverlay]) -> Image.Image:
    """Return a new RGBA image with every overlay drawn in list order; `raw` is untouched."""
    out = raw.convert("RGBA").copy()
    for ov in overlays:
        if ov.kind == "ring":
            draw_ring(out, ov.target, ov.diameter, ov.stroke, ov.color)
        else:
            with Image.open(ov.image_path) as asset:
                paste_asset(out, asset, ov.anchor, ov.target, ov.scale, ov.rotate)
    return out
