# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Tests for bsg.export."""

from PIL import Image

from bsg.config import ExportSpec, ImageSetSpec, ScaleSpec
from bsg.export import export_raw, export_shot, flatten, output_paths, scaled_size


def _set(fmt="jpg", scale=ScaleSpec(percent=80)):
    return ImageSetSpec("onb", [], "{order}.{code}-{nn}-{slug}", "{order}-{code}-{nn}-{slug}_fuente",
                        ExportSpec(fmt, 92, scale), [])


FIELDS = {"order": 1, "code": "QUR", "nn": 4, "slug": "cambiar-tema-fuente"}


def test_scaled_size():
    assert scaled_size((1080, 2400), ScaleSpec(percent=80)) == (864, 1920)
    assert scaled_size((1080, 2400), ScaleSpec(width=540)) == (540, 1200)
    assert scaled_size((1080, 2400), ScaleSpec(height=1200)) == (540, 1200)
    assert scaled_size((1080, 2400), None) == (1080, 2400)


def test_export_onboarding_layout(tmp_path):
    img = Image.new("RGBA", (1080, 2400), (10, 20, 30, 255))
    paths = export_shot(img, _set(), FIELDS, tmp_path)
    full = tmp_path / "1.QUR-04-cambiar-tema-fuente.png"
    small = tmp_path / "scaled" / "1.QUR-04-cambiar-tema-fuente.jpg"
    assert paths == [full, small]
    with Image.open(full) as f:
        assert f.size == (1080, 2400) and f.mode == "RGB"
    with Image.open(small) as s:
        assert s.size == (864, 1920) and s.mode == "RGB"
    assert not list(tmp_path.rglob("*.tmp"))


def test_export_jpg_without_scale(tmp_path):
    paths = export_shot(Image.new("RGB", (100, 200), "red"), _set(scale=None), FIELDS, tmp_path)
    assert [p.suffix for p in paths] == [".png", ".jpg"]
    assert paths[1].parent == tmp_path


def test_export_png_only(tmp_path):
    paths = export_shot(Image.new("RGB", (100, 200), "red"), _set("png", None), FIELDS, tmp_path)
    assert len(paths) == 1


def test_flatten_removes_alpha():
    out = flatten(Image.new("RGBA", (2, 2), (255, 0, 0, 128)))
    assert out.mode == "RGB"
    r, g, b = out.getpixel((0, 0))
    assert r == 255 and abs(g - 127) <= 2 and abs(b - 127) <= 2


def test_export_raw_name(tmp_path):
    src = tmp_path / "src.png"
    Image.new("RGBA", (4, 4), (1, 2, 3, 100)).save(src)
    out = export_raw(src, _set(), FIELDS, tmp_path / "o")
    assert out == tmp_path / "o" / "raw" / "1-QUR-04-cambiar-tema-fuente_fuente.png"
    assert out.read_bytes() == src.read_bytes()


# ---------------------------------------------------------------- final fix wave

def test_export_and_raw_survive_a_transient_dropbox_lock(tmp_path, locked_replace):
    src = tmp_path / "src.png"
    Image.new("RGB", (4, 4), "red").save(src)
    calls = locked_replace(2)
    paths = export_shot(Image.new("RGB", (100, 200), "red"), _set(), FIELDS, tmp_path / "o")
    assert all(p.is_file() for p in paths) and len(calls) == 4
    locked_replace(2)
    assert export_raw(src, _set(), FIELDS, tmp_path / "o").read_bytes() == src.read_bytes()
    assert not list((tmp_path / "o").rglob("*.tmp"))


def test_output_paths_match_what_export_writes(tmp_path):
    src = tmp_path / "src.png"
    Image.new("RGB", (4, 4), "red").save(src)
    for image_set in (_set(), _set(scale=None), _set("png", None)):
        out = tmp_path / image_set.export.format / str(image_set.export.scale is None)
        written = export_shot(Image.new("RGB", (100, 200), "red"), image_set, FIELDS, out)
        written.append(export_raw(src, image_set, FIELDS, out))
        assert output_paths(image_set, FIELDS, out) == written
