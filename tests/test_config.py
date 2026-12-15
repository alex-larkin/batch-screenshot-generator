# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT

import copy
from pathlib import Path

import pytest
import yaml

from bsg.config import (
    ConfigError,
    RingSpec,
    expand,
    load_project,
    shot_spec,
)
from bsg.settings import Settings

BASE = {
    "project": {"name": "Demo", "apk_folder": "apks"},
    "apps": [
        {"code": "QUR", "order": 1, "name": "Biblia Chaupi", "package": "org.x.qur",
         "apk": "qur-*.apk", "scheme": "chaupi-qur"},
        {"code": "QXH", "order": 2, "name": "Biblia Qxh", "package": "org.x.qxh",
         "apk": "qxh-*.apk"},
    ],
    "devices": {"phone": {"avd": "BSG_Phone_API36", "orientation": "portrait"}},
    "assets": {"hand-tap": {"file": "assets/hand.png", "anchor": [38, 6]}},
    "screens": {"chapter": {"steps": [{"deep_link": "{scheme}://GEN.12"}]}},
    "image_sets": {
        "onboarding": {
            "devices": ["phone"],
            "naming": "{order}.{code}-{nn}-{slug}",
            "export": {"format": "jpg", "quality": 90, "scale": {"percent": 80}},
            "shots": [
                {"slug": "uno", "screen": "chapter",
                 "overlays": [{"asset": "hand-tap", "at": [10, 20]}]},
            ],
        }
    },
}


def write(tmp_path: Path, data: dict) -> Path:
    (tmp_path / "project.yaml").write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return tmp_path


def mutated(fn) -> dict:
    d = copy.deepcopy(BASE)
    fn(d)
    return d


def shot0(d):
    return d["image_sets"]["onboarding"]["shots"][0]


def test_load_minimal_project(tmp_path):
    p = load_project(write(tmp_path, BASE))
    assert p.name == "Demo"
    assert p.dir == tmp_path
    assert p.ref_density == 420
    assert p.apk_folder == tmp_path / "apks"
    assert [a.code for a in p.apps] == ["QUR", "QXH"]
    assert p.apps[0].scheme == "chaupi-qur" and p.apps[1].scheme is None
    assert p.devices["phone"].orientation == "portrait"
    asset = p.assets["hand-tap"]
    assert asset.file == tmp_path / "assets" / "hand.png"
    assert asset.anchor == (38, 6) and asset.zoom == 1.0
    assert p.screens["chapter"].steps == [{"deep_link": "{scheme}://GEN.12"}]
    s = p.image_sets["onboarding"]
    assert s.export.format == "jpg" and s.export.scale.percent == 80
    assert s.raw_naming == "{order}-{code}-{nn}-{slug}_raw"
    assert s.shots_raw[0]["slug"] == "uno"
    shot = shot_spec(s, 1, "QUR", "phone")
    assert shot.nn == 1 and shot.slug == "uno"
    assert shot.overlays[0].asset == "hand-tap" and shot.overlays[0].at == (10, 20)
    assert p.doc["project"]["name"] == "Demo"


def test_absolute_apk_folder_and_settings_override(tmp_path):
    d = mutated(lambda d: d["project"].update(apk_folder=str(tmp_path / "abs")))
    p = load_project(write(tmp_path, d))
    assert p.apk_folder == tmp_path / "abs"
    st = Settings(None, tmp_path, {"Demo": Path("D:/other")})
    assert load_project(tmp_path, st).apk_folder == Path("D:/other")


def test_expand_naming():
    assert expand(
        "{order}.{code}-{nn}-{slug}",
        {"order": 1, "code": "QUR", "nn": 4, "slug": "cambiar-tema-fuente"},
    ) == "1.QUR-04-cambiar-tema-fuente"


def test_expand_unknown_placeholder_raises():
    with pytest.raises(ConfigError, match="bogus"):
        expand("{bogus}", {"nn": 1})


def test_overlay_needs_exactly_one_target(tmp_path):
    def both(d):
        shot0(d)["overlays"] = [{"asset": "hand-tap", "on": {"id": "x"}, "at": [1, 2]}]

    def neither(d):
        shot0(d)["overlays"] = [{"asset": "hand-tap"}]

    def both_kind(d):
        shot0(d)["overlays"] = [{"asset": "hand-tap", "ring": {}, "at": [1, 2]}]

    def neither_kind(d):
        shot0(d)["overlays"] = [{"at": [1, 2]}]

    for fn in (both, neither, both_kind, neither_kind):
        with pytest.raises(ConfigError) as ei:
            load_project(write(tmp_path, mutated(fn)))
        assert ei.value.where.endswith("overlays[0]")
        assert ei.value.where in str(ei.value)
    assert ei.value.where == "image_sets.onboarding.shots[0].overlays[0]"


@pytest.mark.parametrize(
    "fn,bad",
    [
        (lambda d: shot0(d).update(screen="nope_screen"), "nope_screen"),
        (lambda d: shot0(d)["overlays"][0].update(asset="nope_asset"), "nope_asset"),
        (lambda d: d["image_sets"]["onboarding"].update(devices=["nope_dev"]), "nope_dev"),
        (lambda d: shot0(d).update(per_device={"nope_pd": {}}), "nope_pd"),
        (lambda d: shot0(d).update(per_app={"ZZZ": {}}), "ZZZ"),
    ],
)
def test_unknown_screen_asset_or_device_reference_raises(tmp_path, fn, bad):
    with pytest.raises(ConfigError, match=bad):
        load_project(write(tmp_path, mutated(fn)))


def test_variant_assets_parsed_and_per_app_overlays_checked(tmp_path):
    def fn(d):
        shot0(d)["per_app"] = {"QXH": {"overlays": [{"asset": "ghost", "at": [1, 1]}]}}

    with pytest.raises(ConfigError, match="ghost"):
        load_project(write(tmp_path, mutated(fn)))
    d = mutated(lambda d: d["assets"]["hand-tap"].update(
        variants={"blue": {"file": "b.png", "anchor": [1, 2], "zoom": 2}}))
    p = load_project(write(tmp_path, d))
    v = p.assets["hand-tap"].variants["blue"]
    assert v.file == tmp_path / "b.png" and v.anchor == (1, 2) and v.zoom == 2.0


def test_duplicate_slug_or_app_code_raises(tmp_path):
    def dup_slug(d):
        d["image_sets"]["onboarding"]["shots"].append(copy.deepcopy(shot0(d)))

    def dup_code(d):
        d["apps"][1]["code"] = "QUR"

    with pytest.raises(ConfigError, match="uno"):
        load_project(write(tmp_path, mutated(dup_slug)))
    with pytest.raises(ConfigError, match="QUR"):
        load_project(write(tmp_path, mutated(dup_code)))


def test_per_app_override_replaces_overlay_list(tmp_path):
    def fn(d):
        s = shot0(d)
        s["overlays"] = [{"asset": "hand-tap", "at": [1, 1]}, {"ring": {}, "at": [2, 2]}]
        s["per_app"] = {"QXH": {"overlays": [{"asset": "hand-tap", "at": [3, 3]}]}}

    p = load_project(write(tmp_path, mutated(fn)))
    s = p.image_sets["onboarding"]
    assert len(shot_spec(s, 1, "QXH", "phone").overlays) == 1
    assert len(shot_spec(s, 1, "QUR", "phone").overlays) == 2


def test_per_device_override_applies_after_per_app(tmp_path):
    def fn(d):
        s = shot0(d)
        s["per_app"] = {"QXH": {"slug": "from-app"}}
        s["per_device"] = {"phone": {"slug": "from-device"}}

    s = load_project(write(tmp_path, mutated(fn))).image_sets["onboarding"]
    assert shot_spec(s, 1, "QXH", "phone").slug == "from-device"
    assert shot_spec(s, 1, "QUR", "phone").slug == "from-device"


@pytest.mark.parametrize(
    "scale,ok",
    [({"percent": 80}, True), ({"width": 500}, True), ({"height": 9}, True),
     ({"percent": 80, "width": 5}, False), ({}, False)],
)
def test_scale_spec_allows_only_one_of_percent_width_height(tmp_path, scale, ok):
    d = mutated(lambda d: d["image_sets"]["onboarding"]["export"].update(scale=scale))
    if ok:
        load_project(write(tmp_path, d))
    else:
        with pytest.raises(ConfigError) as ei:
            load_project(write(tmp_path, d))
        assert ei.value.where.endswith("export.scale")


def test_ring_defaults(tmp_path):
    d = mutated(lambda d: shot0(d).update(overlays=[{"ring": {}, "at": [5, 5]}]))
    p = load_project(write(tmp_path, d))
    ov = shot_spec(p.image_sets["onboarding"], 1, "QUR", "phone").overlays[0]
    assert ov.ring == RingSpec(200, 14, "#D46A0A")
    assert ov.asset is None and ov.zoom == 1.0 and ov.point == "center"


def test_missing_file_and_bad_yaml(tmp_path):
    with pytest.raises(ConfigError):
        load_project(tmp_path)
    (tmp_path / "project.yaml").write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_project(tmp_path)


def test_overlay_point_must_be_a_known_name(tmp_path):
    shot0_ok = mutated(lambda d: shot0(d).update(overlays=[{"asset": "hand-tap", "on": {"id": "x"}, "point": "top_left"}]))
    load_project(write(tmp_path, shot0_ok))

    def bad(d):
        shot0(d)["overlays"] = [{"asset": "hand-tap", "on": {"id": "x"}, "point": "middle"}]

    with pytest.raises(ConfigError, match="middle") as ei:
        load_project(write(tmp_path, mutated(bad)))
    assert ei.value.where.endswith("overlays[0]")


def test_status_bar_overrides_default_none_and_validate(tmp_path):
    p = load_project(write(tmp_path, BASE))
    assert p.status_bar_network is None and p.status_bar_data_type is None
    d = mutated(lambda d: d["project"].update(status_bar_network="both", status_bar_data_type="lte"))
    p = load_project(write(tmp_path, d))
    assert (p.status_bar_network, p.status_bar_data_type) == ("both", "lte")
    d = mutated(lambda d: d["project"].update(status_bar_network="none"))
    assert load_project(write(tmp_path, d)).status_bar_network == "none"
    d = mutated(lambda d: d["project"].update(status_bar_data_type=None))
    assert load_project(write(tmp_path, d)).status_bar_data_type is None  # null = machine setting
    for bad in ("", ["x"], True):
        d = mutated(lambda d: d["project"].update(status_bar_data_type=bad))
        with pytest.raises(ConfigError) as e:
            load_project(write(tmp_path, d))
        assert e.value.where == "project.status_bar_data_type"
    d = mutated(lambda d: d["project"].update(status_bar_network="satellite"))
    with pytest.raises(ConfigError) as e:
        load_project(write(tmp_path, d))
    assert e.value.where == "project.status_bar_network"


def test_overlay_point_fraction(tmp_path):
    d = mutated(lambda d: shot0(d).update(
        overlays=[{"ring": {}, "on": {"id": "x"}, "point": {"fraction": [0.4, 0.5]}}]))
    p = load_project(write(tmp_path, d))
    assert shot_spec(p.image_sets["onboarding"], 1, "QUR", "phone").overlays[0].point == (0.4, 0.5)

    def bad(d):
        shot0(d)["overlays"] = [{"ring": {}, "on": {"id": "x"}, "point": {"fraction": [1.4, 0.5]}}]

    with pytest.raises(ConfigError) as ei:
        load_project(write(tmp_path, mutated(bad)))
    assert ei.value.where.endswith("overlays[0]")
