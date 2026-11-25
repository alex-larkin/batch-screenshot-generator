# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Export finished shots: file naming, scaling, alpha flattening, atomic writes."""

import io
from collections.abc import Mapping
from pathlib import Path

from PIL import Image

from bsg.config import ImageSetSpec, ScaleSpec, expand
from bsg.fsutil import atomic_write_bytes


def scaled_size(size: tuple[int, int], scale: ScaleSpec | None) -> tuple[int, int]:
    """Aspect-preserving target size; rounds to nearest pixel (minimum 1)."""
    w, h = size
    if scale is None:
        return size
    if scale.percent is not None:
        f = scale.percent / 100
    elif scale.width is not None:
        f = scale.width / w
    elif scale.height is not None:
        f = scale.height / h
    else:
        return size
    return max(1, round(w * f)), max(1, round(h * f))


def flatten(img: Image.Image) -> Image.Image:
    """Return an RGB copy composited over white (Play Store rejects alpha)."""
    rgba = img.convert("RGBA")
    bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(bg, rgba).convert("RGB")


def _save_atomic(img: Image.Image, dest: Path, fmt: str, **opts) -> None:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **opts)
    atomic_write_bytes(dest, buf.getvalue())


def _save_as(img: Image.Image, dest: Path, fmt: str, quality: int) -> None:
    if fmt == "jpg":
        _save_atomic(img, dest, "JPEG", quality=quality, optimize=True, subsampling=0)
    else:
        _save_atomic(img, dest, "PNG")


def _shot_paths(image_set: ImageSetSpec, fields: Mapping, out_dir: Path) -> list[Path]:
    """Full-size PNG, then the scaled copy or the non-PNG copy if the export spec asks."""
    out_dir = Path(out_dir)
    name = expand(image_set.naming, fields)
    spec = image_set.export
    paths = [out_dir / f"{name}.png"]
    if spec.scale is not None:
        paths.append(out_dir / "scaled" / f"{name}.{spec.format}")
    elif spec.format != "png":
        paths.append(out_dir / f"{name}.{spec.format}")
    return paths


def _raw_path(image_set: ImageSetSpec, fields: Mapping, out_dir: Path) -> Path:
    return Path(out_dir) / "raw" / f"{expand(image_set.raw_naming, fields)}.png"


def output_paths(image_set: ImageSetSpec, fields: Mapping, out_dir: Path) -> list[Path]:
    """Every file export_shot and export_raw write for one shot, in that order."""
    return [*_shot_paths(image_set, fields, out_dir), _raw_path(image_set, fields, out_dir)]


def export_shot(img: Image.Image, image_set: ImageSetSpec, fields: Mapping, out_dir: Path) -> list[Path]:
    """Write the full-size PNG, plus a scaled copy or a non-PNG copy per export spec."""
    spec = image_set.export
    flat = flatten(img)
    written = _shot_paths(image_set, fields, out_dir)
    _save_as(flat, written[0], "png", spec.quality)
    if spec.scale is not None:
        small = flat.resize(scaled_size(flat.size, spec.scale), Image.Resampling.LANCZOS)
        _save_as(small, written[1], spec.format, spec.quality)
    elif len(written) > 1:
        _save_as(flat, written[1], spec.format, spec.quality)
    return written


def export_raw(raw_png: Path, image_set: ImageSetSpec, fields: Mapping, out_dir: Path) -> Path:
    """Copy the raw capture byte-for-byte to out_dir/raw/<raw_naming>.png."""
    dest = _raw_path(image_set, fields, out_dir)
    atomic_write_bytes(dest, Path(raw_png).read_bytes())
    return dest
