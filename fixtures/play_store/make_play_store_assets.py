# Written by Claude (Opus 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Make placeholder Play Store test assets for the Batch Screenshot Generator.

Reads play_store_captions.yaml (next to this file) and writes, into $BSG_PRIVATE_FIXTURES/play_store_out/assets:
  bg-phone.png, bg-phone-dark.png, bg-tablet10.png   opaque backgrounds
  fg-NN-<slug>.png                                     transparent caption foregrounds
and, into play_store_out/, preview_*.png mock-ups built from the real fixture screenshots.

Captions are rendered with FreeType through Pillow (ImageFont.truetype), so the glyphs and the
font's kerning are the real Arial Bold ones; nothing is drawn by hand.

Usage:  python make_play_store_assets.py [--no-preview]
"""

import argparse
import os
import sys

import yaml
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "play_store_captions.yaml")
# Real screenshots are private and live in a local-only repo, not in this one.
# Set BSG_PRIVATE_FIXTURES to that repo's folder (it holds screens/ and ui-dumps/).
PRIVATE = os.environ.get("BSG_PRIVATE_FIXTURES")
if not PRIVATE:
    sys.exit("Set the BSG_PRIVATE_FIXTURES environment variable to the private fixtures folder.")
FIXTURES = os.path.join(PRIVATE, "screens")
OUT = os.path.join(PRIVATE, "play_store_out")  # generated and rebuildable, so never committed
ASSETS = os.path.join(OUT, "assets")


def load_config(path=CONFIG):
    if not os.path.exists(path):
        sys.exit("Config not found: %s\nCopy play_store_captions.yaml.template to play_store_captions.yaml first." % path)
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def hex_rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


# ---------------------------------------------------------------- backgrounds

def gradient(size, top, bottom):
    """Vertical gradient with a slight diagonal tilt, top colour to bottom colour."""
    w, h = size
    # Build the ramp larger than the canvas, tilt it, then crop the centre, so the rotated
    # corners (which would be empty) never show.
    side = int((w * w + h * h) ** 0.5) + 4
    ramp = Image.linear_gradient("L").resize((side, side), Image.BICUBIC)
    ramp = ramp.rotate(-12, resample=Image.BICUBIC)
    x0, y0 = (side - w) // 2, (side - h) // 2
    ramp = ramp.crop((x0, y0, x0 + w, y0 + h))
    return Image.composite(Image.new("RGB", size, hex_rgb(bottom)),
                           Image.new("RGB", size, hex_rgb(top)), ramp)


def pallay_band(width, height, color, opacity):
    """A woven-looking strip: a row of diamonds with small diamonds between, plus edge lines."""
    band = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if opacity <= 0:
        return band
    d = ImageDraw.Draw(band)
    rgba = hex_rgb(color) + (int(255 * opacity),)
    step = height * 2
    mid = height / 2
    for x in range(-step, width + step, step):
        big = height * 0.42
        d.polygon([(x, mid - big), (x + big, mid), (x, mid + big), (x - big, mid)], fill=rgba)
        small = height * 0.16
        cx = x + step / 2
        d.polygon([(cx, mid - small), (cx + small, mid), (cx, mid + small), (cx - small, mid)], fill=rgba)
    line = max(2, height // 12)
    d.rectangle([0, 0, width, line], fill=rgba)
    d.rectangle([0, height - line, width, height], fill=rgba)
    return band


def make_background(size, colors, band_color, band_opacity):
    img = gradient(size, colors["top"], colors["bottom"]).convert("RGBA")
    band_h = max(28, size[1] // 50)
    band = pallay_band(size[0], band_h, band_color, band_opacity)
    img.alpha_composite(band, (0, 0))
    img.alpha_composite(band, (0, size[1] - band_h))
    return img.convert("RGB")


# ---------------------------------------------------------------- captions

def wrap(text, font, max_width, draw):
    """Greedy word wrap using measured widths (draw.textlength includes the font's kerning)."""
    lines, current = [], ""
    for word in text.split():
        trial = word if not current else current + " " + word
        if draw.textlength(trial, font=font) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def balance(text, font, max_width, draw):
    """Shorten the wrap width until the line count would grow, so lines come out even."""
    lines = wrap(text, font, max_width, draw)
    width = max_width
    while width > 200:
        trial = wrap(text, font, width - 10, draw)
        if len(trial) > len(lines):
            break
        lines, width = trial, width - 10
    return lines


def make_caption(canvas, text, position, style, colors, font_path):
    font = ImageFont.truetype(font_path, style["size"])
    w, h = canvas
    text_layer = Image.new("L", canvas, 0)
    d = ImageDraw.Draw(text_layer)
    lines = balance(text, font, style["max_width"], d)
    line_h = style["size"] * style["line_spacing"]
    block_h = line_h * (len(lines) - 1) + style["size"]
    center_y = style["top_center_y"] if position == "top" else style["bottom_center_y"]
    y = center_y - block_h / 2 + style["size"] * 0.8  # baseline of the first line
    for line in lines:
        d.text((w / 2, y), line, font=font, fill=255, anchor="ms")  # middle, baseline
        y += line_h

    shadow_alpha = text_layer.filter(ImageFilter.GaussianBlur(style["shadow_blur"]))
    shadow_alpha = shadow_alpha.point(lambda v: int(v * style["shadow_opacity"]))
    out = Image.new("RGBA", canvas, (0, 0, 0, 0))
    shadow = Image.new("RGBA", canvas, hex_rgb(colors["shadow"]) + (0,))
    shadow.putalpha(shadow_alpha)
    out.alpha_composite(shadow, tuple(style["shadow_offset"]))
    fill = Image.new("RGBA", canvas, hex_rgb(colors["text"]) + (0,))
    fill.putalpha(text_layer)
    out.alpha_composite(fill)

    bbox = out.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
    area = 0 if not bbox else (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
    percent = 100.0 * area / (w * h)
    return out, lines, percent


# ---------------------------------------------------------------- compositing (preview only)

def place_screenshot(canvas_img, shot, scale, offset, corner_radius, shadow, rotate=0):
    """Reference version of the engine's screenshot layer: rounded corners, shadow, scale,
    rotation, offset from canvas centre. corner_radius and shadow are in screenshot pixels."""
    shot = shot.convert("RGBA")
    mask = Image.new("L", shot.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, shot.size[0] - 1, shot.size[1] - 1],
                                           radius=corner_radius, fill=255)
    shot.putalpha(mask)
    pad = int(shadow["blur"] * 3 + max(map(abs, shadow["offset"])))
    big = (shot.size[0] + 2 * pad, shot.size[1] + 2 * pad)
    layer = Image.new("RGBA", big, (0, 0, 0, 0))
    sh_alpha = Image.new("L", big, 0)
    sh_alpha.paste(mask, (pad + shadow["offset"][0], pad + shadow["offset"][1]))
    sh_alpha = sh_alpha.filter(ImageFilter.GaussianBlur(shadow["blur"]))
    sh_alpha = sh_alpha.point(lambda v: int(v * shadow["opacity"]))
    sh = Image.new("RGBA", big, (0, 0, 0, 0))
    sh.putalpha(sh_alpha)
    layer.alpha_composite(sh)
    layer.alpha_composite(shot, (pad, pad))
    new_size = (round(big[0] * scale), round(big[1] * scale))
    layer = layer.resize(new_size, Image.LANCZOS)
    if rotate:
        layer = layer.rotate(rotate, resample=Image.BICUBIC, expand=True)
    cx = canvas_img.size[0] / 2 + offset[0]
    cy = canvas_img.size[1] / 2 + offset[1]
    canvas_img.alpha_composite(layer, (round(cx - layer.size[0] / 2), round(cy - layer.size[1] / 2)))


def compose(background_path, shot_path, foreground_path, out_path, ss):
    canvas_img = Image.open(background_path).convert("RGBA")
    place_screenshot(canvas_img, Image.open(shot_path), ss["scale"], ss["offset"],
                     ss["corner_radius"], ss["shadow"])
    if foreground_path:
        canvas_img.alpha_composite(Image.open(foreground_path).convert("RGBA"))
    canvas_img.convert("RGB").save(out_path)  # flattened, no alpha (Play Store rule)
    print("  preview  %s" % os.path.basename(out_path))


# ---------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-preview", action="store_true", help="skip the preview mock-ups")
    args = parser.parse_args()

    cfg = load_config()
    os.makedirs(ASSETS, exist_ok=True)
    colors = cfg["colors"]
    phone = tuple(cfg["canvas"]["phone"])
    tablet = tuple(cfg["canvas"]["tablet10"])

    print("Backgrounds")
    bgs = {
        "bg-phone.png": (phone, colors["background"]),
        "bg-phone-dark.png": (phone, colors["background_dark"]),
        "bg-tablet10.png": (tablet, colors["background"]),
    }
    for name, (size, grad) in bgs.items():
        make_background(size, grad, colors["band"], colors["band_opacity"]).save(os.path.join(ASSETS, name))
        print("  %-22s %dx%d" % (name, size[0], size[1]))

    print("Captions (phone %dx%d)" % phone)
    style = cfg["caption_style"]
    for cap in cfg["captions"]:
        img, lines, percent = make_caption(phone, cap["text"], cap["position"], style, colors, cfg["font"])
        name = "fg-%02d-%s.png" % (cap["nn"], cap["slug"])
        img.save(os.path.join(ASSETS, name))
        flag = "  <-- over %d%%!" % style["max_area_percent"] if percent > style["max_area_percent"] else ""
        print("  %-26s %-6s %4.1f%% of image  %s%s" % (name, cap["position"], percent, " / ".join(lines), flag))

    if args.no_preview:
        return
    print("Previews")
    sp = cfg["screenshot_style"]["phone"]
    st = cfg["screenshot_style"]["tablet10"]
    by_nn = {c["nn"]: c for c in cfg["captions"]}

    def phone_preview(nn, shot_file):
        cap = by_nn[nn]
        ss = dict(sp, offset=sp["offset_top_caption"] if cap["position"] == "top" else sp["offset_bottom_caption"])
        bg = "bg-phone-dark.png" if cap.get("dark") else "bg-phone.png"
        compose(os.path.join(ASSETS, bg), os.path.join(FIXTURES, shot_file),
                os.path.join(ASSETS, "fg-%02d-%s.png" % (nn, cap["slug"])),
                os.path.join(OUT, "preview_phone_%02d_%s.png" % (nn, cap["slug"])), ss)

    phone_preview(3, "u2_font.png")
    phone_preview(6, "s_drawer.png")
    compose(os.path.join(ASSETS, "bg-tablet10.png"), os.path.join(FIXTURES, "tab_land.png"), None,
            os.path.join(OUT, "preview_tablet10_01_idioma.png"), st)


if __name__ == "__main__":
    main()
