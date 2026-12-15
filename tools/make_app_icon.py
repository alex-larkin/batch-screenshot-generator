# Written by Claude (Claude Opus 5.5) on 15 Dec, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Build bsg/assets/app_icon.ico: the app's icon (desktop shortcut and window).

Run from the repo folder:  python tools/make_app_icon.py

Two stacked phones (a batch of screenshots); the front one shows the orange tap ring this
tool draws on onboarding screenshots. Drawn at 1024 px and scaled down for each size.
"""

from pathlib import Path

from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "bsg" / "assets" / "app_icon.ico"
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

S = 1024
BACKGROUND = (26, 35, 126, 255)  # indigo, like QUR's status bar
BACK_PHONE = (255, 255, 255, 120)
PHONE = (255, 255, 255, 255)
SCREEN = (197, 202, 233, 255)
RING = (245, 124, 0, 255)  # the tool's default orange


def _phone(draw: ImageDraw.ImageDraw, x: int, y: int, fill, screen=None) -> None:
    w, h = 430, 720
    draw.rounded_rectangle((x, y, x + w, y + h), radius=70, fill=fill)
    if screen is not None:
        draw.rounded_rectangle((x + 34, y + 70, x + w - 34, y + h - 70), radius=24, fill=screen)


def build() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, S - 1, S - 1), radius=200, fill=BACKGROUND)
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    _phone(ImageDraw.Draw(layer), 220, 120, BACK_PHONE)
    img.alpha_composite(layer)
    _phone(d, 380, 190, PHONE, SCREEN)
    cx, cy, r, stroke = 595, 560, 120, 46
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=RING, width=stroke)
    return img


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    build().save(OUT, sizes=SIZES)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
