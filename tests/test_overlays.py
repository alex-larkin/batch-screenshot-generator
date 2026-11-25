# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
from pathlib import Path

import pytest

from bsg.config import AppSpec, AssetSpec, OverlaySpec, Project, RingSpec, ShotSpec
from bsg.overlays import AnchorError, OverlayError, resolve_asset, resolve_shot
from bsg.uitree import parse_hierarchy

XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node text="" resource-id="" class="android.widget.FrameLayout" content-desc="" clickable="false" bounds="[0,0][1080,2400]">
    <node text="" resource-id="target" class="android.view.View" content-desc="" clickable="true" bounds="[100,200][300,400]" />
    <node text="" resource-id="gone" class="android.view.View" content-desc="" clickable="true" bounds="[2000,200][2100,400]" />
  </node>
</hierarchy>
"""


def make_asset(name, zoom=1.0, variants=None):
    return AssetSpec(name, Path(f"{name}.png"), (10, 10), zoom, variants or {})


def make_app(**kw):
    base = dict(code="qur", order=1, name="Q", package="p", apk="a.apk")
    base.update(kw)
    return AppSpec(**base)


def make_project(assets=None):
    return Project("P", Path("."), Path("."), 420, [], {}, assets or {}, {}, {}, None)


@pytest.fixture()
def tree():
    return parse_hierarchy(XML)


def shot(*overlays):
    return ShotSpec(1, "s", "scr", list(overlays))


RING_ON = OverlaySpec(ring=RingSpec(), on={"id": "target"}, offset=(10, 0))


def test_anchored_ring_on_phone_and_tablet(tree):
    r = resolve_shot(shot(RING_ON), make_app(), make_project(), tree, (1080, 2400), 420)
    ov = r.overlays[0]
    assert ov.kind == "ring" and ov.image_path is None
    assert ov.target == (210, 300) and ov.diameter == 200 and ov.stroke == 14
    assert r.anchors == {"0": (200, 300)} and r.warnings == []

    k = 320 / 420
    ov = resolve_shot(shot(RING_ON), make_app(), make_project(), tree, (2560, 1600), 320).overlays[0]
    assert ov.target == pytest.approx((200 + 10 * k, 300))
    assert ov.diameter == pytest.approx(200 * k)
    assert ov.stroke == pytest.approx(14 * k)


def test_free_overlay_scaled_by_density(tree):
    proj = make_project({"hand": make_asset("hand", zoom=2.0)})
    free = OverlaySpec(asset="hand", at=(90, 600), zoom=1.5, rotate=30)
    r = resolve_shot(shot(free), make_app(), proj, tree, (2560, 1600), 320)
    k = 320 / 420
    ov = r.overlays[0]
    assert ov.target == pytest.approx((90 * k, 600 * k))
    assert ov.scale == pytest.approx(2.0 * 1.5 * k)
    assert ov.rotate == 30 and ov.anchor == (10, 10) and ov.image_path == Path("hand.png")
    assert ov.diameter == 0 and ov.stroke == 0 and ov.color == ""
    assert r.anchors == {}


def test_asset_override_order():
    blue = make_asset("hand-point", variants={})
    proj = make_project({
        "hand-tap": make_asset("hand-tap"),
        "hand-tap-big": make_asset("hand-tap-big", zoom=2),
        "hand-point": make_asset("hand-point", variants={"blue": blue}),
        "arrow": make_asset("arrow"),
    })
    app = make_app(asset_map={"hand-tap": "hand-tap-big"}, asset_set="blue")
    assert resolve_asset("hand-tap", app, proj).name == "hand-tap-big"
    assert resolve_asset("hand-point", app, proj) is blue
    assert resolve_asset("arrow", app, proj) is proj.assets["arrow"]


def test_asset_map_to_unknown_asset_raises():
    proj = make_project({"a": make_asset("a")})
    with pytest.raises(OverlayError, match="nope"):
        resolve_asset("a", make_app(asset_map={"a": "nope"}), proj)


def test_ring_color_override(tree):
    app = make_app(ring_color="#1E5AA8")
    ov = resolve_shot(shot(RING_ON), app, make_project(), tree, (1080, 2400), 420).overlays[0]
    assert ov.color == "#1E5AA8"
    ov = resolve_shot(shot(RING_ON), make_app(), make_project(), tree, (1080, 2400), 420).overlays[0]
    assert ov.color == "#D46A0A"


def test_anchor_on_invisible_element_raises(tree):
    off = OverlaySpec(ring=RingSpec(), on={"id": "gone"})
    with pytest.raises(AnchorError, match=r'"id":"gone".*qur'):
        resolve_shot(shot(off), make_app(), make_project(), tree, (1080, 2400), 420)


def test_anchor_no_match_raises_naming_selector(tree):
    miss = OverlaySpec(ring=RingSpec(), on={"id": "nothing"})
    with pytest.raises(AnchorError, match=r'"id":"nothing".*qur'):
        resolve_shot(shot(miss), make_app(), make_project(), tree, (1080, 2400), 420)


def test_asset_set_variant_supplies_file_anchor_and_zoom(tree):
    variant = AssetSpec("hand", Path("hand-blue.png"), (3, 4), 3.0, {})
    proj = make_project({"hand": make_asset("hand", zoom=1.0, variants={"blue": variant})})
    ov = OverlaySpec(asset="hand", at=(10, 20), zoom=2.0)
    r = resolve_shot(shot(ov), make_app(asset_set="blue"), proj, tree, (1080, 2400), 420)
    o = r.overlays[0]
    assert o.image_path == Path("hand-blue.png") and o.anchor == (3, 4)
    assert o.scale == pytest.approx(3.0 * 2.0)


def test_anchored_ring_at_fraction_point(tree):
    ov = OverlaySpec(ring=RingSpec(), on={"id": "target"}, point=(0.25, 0.5), offset=(10, 0))
    r = resolve_shot(shot(ov), make_app(), make_project(), tree, (1080, 2400), 420)
    assert r.anchors["0"][1] == 300 and r.overlays[0].target[0] == r.anchors["0"][0] + 10
