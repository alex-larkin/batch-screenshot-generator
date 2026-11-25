# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Parse a project's project.yaml into typed specs, and expand name templates."""

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from bsg import strings_t
from bsg.settings import STATUS_BAR_NETWORKS, Settings
from bsg.uitree import POINT_NAMES, parse_point

PROJECT_FILE = "project.yaml"
DEFAULT_RAW_NAMING = "{order}-{code}-{nn}-{slug}_raw"
KNOWN_PLACEHOLDERS = ("order", "code", "nn", "slug", "device", "scheme", "set")


class ConfigError(Exception):
    """project.yaml is invalid. `where` is the YAML path of the problem."""

    def __init__(self, message: str, where: str = ""):
        super().__init__(message)
        self.where = where


@dataclass(frozen=True)
class AppSpec:
    code: str
    order: int
    name: str
    package: str
    apk: str
    scheme: str | None = None
    asset_set: str | None = None
    asset_map: dict[str, str] = field(default_factory=dict)
    ring_color: str | None = None


@dataclass(frozen=True)
class DeviceSpec:
    name: str
    avd: str
    orientation: Literal["portrait", "landscape"]


@dataclass(frozen=True)
class AssetSpec:
    name: str
    file: Path
    anchor: tuple[int, int]
    zoom: float = 1.0
    variants: dict[str, "AssetSpec"] = field(default_factory=dict)


@dataclass(frozen=True)
class ScreenSpec:
    name: str
    steps: list[dict]


@dataclass(frozen=True)
class RingSpec:
    diameter: float = 200
    stroke: float = 14
    color: str = "#D46A0A"


@dataclass(frozen=True)
class OverlaySpec:
    asset: str | None = None
    ring: RingSpec | None = None
    on: dict | None = None
    point: "str | tuple[float, float]" = "center"
    offset: tuple[float, float] = (0, 0)
    at: tuple[float, float] | None = None
    zoom: float = 1.0
    rotate: float = 0.0


@dataclass(frozen=True)
class ScaleSpec:
    percent: float | None = None
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class ExportSpec:
    format: Literal["png", "jpg"]
    quality: int = 92
    scale: ScaleSpec | None = None


@dataclass(frozen=True)
class ShotSpec:
    nn: int
    slug: str
    screen: str
    overlays: list[OverlaySpec]


class ImageSetSpec:
    """One image set. `shots_raw` are the unmerged shot dicts (see shot_spec)."""

    def __init__(self, name, devices, naming, raw_naming, export, shots_raw):
        self.name = name
        self.devices = devices
        self.naming = naming
        self.raw_naming = raw_naming
        self.export = export
        self.shots_raw = shots_raw


@dataclass
class Project:
    name: str
    dir: Path
    apk_folder: Path
    ref_density: int
    apps: list[AppSpec]
    devices: dict[str, DeviceSpec]
    assets: dict[str, AssetSpec]
    screens: dict[str, ScreenSpec]
    image_sets: dict[str, ImageSetSpec]
    doc: Any  # ruamel CommentedMap, kept unmodified for round-trip saving
    status_bar_network: str | None = None  # None = use the machine setting
    status_bar_data_type: str | None = None


# ---------------------------------------------------------------- helpers

def _err(string_id: str, where: str, **fmt) -> ConfigError:
    return ConfigError(strings_t(string_id, where=where, **fmt), where)


def _plain(v):
    """Deep-copy ruamel containers/scalars into plain Python types."""
    if isinstance(v, Mapping):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        return float(v)
    if isinstance(v, str):
        return str(v)
    return v


def _map(v, where: str) -> dict:
    if not isinstance(v, Mapping):
        raise _err("error_config_wrong_type", where, expected="a mapping")
    return v


def _list(v, where: str) -> list:
    if not isinstance(v, list):
        raise _err("error_config_wrong_type", where, expected="a list")
    return v


def _req(d: Mapping, key: str, where: str):
    if key not in d or d[key] is None:
        raise _err("error_config_missing_key", where, key=key)
    return d[key]


def _num(v, where: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _err("error_config_wrong_type", where, expected="a number")
    return float(v) if isinstance(v, float) else int(v)


def _int(v, where: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise _err("error_config_wrong_type", where, expected="a whole number")
    return int(v)


def _str(v, where: str) -> str:
    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
        raise _err("error_config_wrong_type", where, expected="text")
    return str(v)


def _data_type(v, where: str) -> str:
    if not isinstance(v, str) or not v.strip():
        raise _err("error_config_wrong_type", where, expected="non-empty text such as 4g or lte")
    return v.strip()


def _pair(v, where: str) -> tuple:
    if not isinstance(v, list) or len(v) != 2:
        raise _err("error_config_wrong_type", where, expected="a pair [x, y]")
    return (_num(v[0], where), _num(v[1], where))


def _choice(v, allowed: tuple, where: str) -> str:
    if v not in allowed:
        raise _err("error_config_bad_value", where, value=v, expected=", ".join(allowed))
    return v


# ---------------------------------------------------------------- parsers

def _parse_app(raw, where: str) -> AppSpec:
    raw = _map(raw, where)
    amap = raw.get("asset_map") or {}
    _map(amap, f"{where}.asset_map")
    return AppSpec(
        code=_str(_req(raw, "code", where), f"{where}.code"),
        order=_int(_req(raw, "order", where), f"{where}.order"),
        name=_str(_req(raw, "name", where), f"{where}.name"),
        package=_str(_req(raw, "package", where), f"{where}.package"),
        apk=_str(_req(raw, "apk", where), f"{where}.apk"),
        scheme=_str(raw["scheme"], f"{where}.scheme") if raw.get("scheme") else None,
        asset_set=_str(raw["asset_set"], f"{where}.asset_set") if raw.get("asset_set") else None,
        asset_map={str(k): _str(v, f"{where}.asset_map.{k}") for k, v in amap.items()},
        ring_color=_str(raw["ring_color"], f"{where}.ring_color") if raw.get("ring_color") else None,
    )


def _parse_device(name: str, raw, where: str) -> DeviceSpec:
    raw = _map(raw, where)
    return DeviceSpec(
        name=name,
        avd=_str(_req(raw, "avd", where), f"{where}.avd"),
        orientation=_choice(
            raw.get("orientation", "portrait"), ("portrait", "landscape"), f"{where}.orientation"
        ),
    )


def _parse_asset(name: str, raw, where: str, project_dir: Path, with_variants=True) -> AssetSpec:
    raw = _map(raw, where)
    variants = {}
    if with_variants:
        vraw = _map(raw.get("variants") or {}, f"{where}.variants")
        for vname, v in vraw.items():
            variants[str(vname)] = _parse_asset(
                name, v, f"{where}.variants.{vname}", project_dir, with_variants=False
            )
    ax, ay = _pair(_req(raw, "anchor", where), f"{where}.anchor")
    return AssetSpec(
        name=name,
        file=project_dir / _str(_req(raw, "file", where), f"{where}.file"),
        anchor=(int(ax), int(ay)),
        zoom=float(_num(raw.get("zoom", 1.0), f"{where}.zoom")),
        variants=variants,
    )


def _parse_screen(name: str, raw, where: str) -> ScreenSpec:
    raw = _map(raw, where)
    steps = _list(raw.get("steps") or [], f"{where}.steps")
    for i, s in enumerate(steps):
        _map(s, f"{where}.steps[{i}]")
    return ScreenSpec(name=name, steps=_plain(steps))


def _parse_ring(raw, where: str) -> RingSpec:
    raw = _map(raw if raw is not None else {}, where)
    d = RingSpec()
    return RingSpec(
        diameter=_num(raw.get("diameter", d.diameter), f"{where}.diameter"),
        stroke=_num(raw.get("stroke", d.stroke), f"{where}.stroke"),
        color=_str(raw.get("color", d.color), f"{where}.color"),
    )


def _parse_overlay(raw, where: str, asset_names) -> OverlaySpec:
    raw = _map(raw, where)
    if ("asset" in raw) == ("ring" in raw):
        raise _err("error_config_exactly_one", where, keys="asset, ring")
    if ("on" in raw) == ("at" in raw):
        raise _err("error_config_exactly_one", where, keys="on, at")
    raw_point = raw.get("point", "center")
    try:
        point = parse_point(_plain(raw_point))
    except ValueError:
        raise _err("error_config_bad_value", where, value=_plain(raw_point),
                   expected=", ".join(POINT_NAMES) + ", or {fraction: [fx, fy]} (0 to 1)") from None
    asset = None
    if "asset" in raw:
        asset = _str(raw["asset"], f"{where}.asset")
        if asset_names is not None and asset not in asset_names:
            raise _err("error_config_unknown_ref", f"{where}.asset", kind="asset", name=asset)
    return OverlaySpec(
        asset=asset,
        ring=_parse_ring(raw["ring"], f"{where}.ring") if "ring" in raw else None,
        on=_plain(_map(raw["on"], f"{where}.on")) if "on" in raw else None,
        point=point,
        offset=_pair(raw.get("offset", [0, 0]), f"{where}.offset"),
        at=_pair(raw["at"], f"{where}.at") if "at" in raw else None,
        zoom=float(_num(raw.get("zoom", 1.0), f"{where}.zoom")),
        rotate=float(_num(raw.get("rotate", 0.0), f"{where}.rotate")),
    )


def _parse_export(raw, where: str) -> ExportSpec:
    raw = _map(raw, where)
    scale = None
    if raw.get("scale") is not None:
        sw = f"{where}.scale"
        sraw = _map(raw["scale"], sw)
        present = [k for k in ("percent", "width", "height") if sraw.get(k) is not None]
        if len(present) != 1:
            raise _err("error_config_exactly_one", sw, keys="percent, width, height")
        k = present[0]
        scale = ScaleSpec(**{k: _int(sraw[k], f"{sw}.{k}") if k != "percent" else _num(sraw[k], f"{sw}.{k}")})
    return ExportSpec(
        format=_choice(_req(raw, "format", where), ("png", "jpg"), f"{where}.format"),
        quality=_int(raw.get("quality", 92), f"{where}.quality"),
        scale=scale,
    )


def _check_shot_refs(shot: dict, where: str, screens, devices, app_codes, asset_names):
    """Validate one shot dict or override dict (cross-references and overlays)."""
    if "screen" in shot and _str(shot["screen"], f"{where}.screen") not in screens:
        raise _err("error_config_unknown_ref", f"{where}.screen", kind="screen", name=shot["screen"])
    if "overlays" in shot:
        for i, ov in enumerate(_list(shot["overlays"], f"{where}.overlays")):
            _parse_overlay(ov, f"{where}.overlays[{i}]", asset_names)


def _parse_image_set(name: str, raw, where: str, screens, devices, app_codes, asset_names):
    raw = _map(raw, where)
    dev_names = _list(_req(raw, "devices", where), f"{where}.devices")
    for i, d in enumerate(dev_names):
        if d not in devices:
            raise _err("error_config_unknown_ref", f"{where}.devices[{i}]", kind="device", name=d)
    shots = _list(_req(raw, "shots", where), f"{where}.shots")
    slugs: set[str] = set()
    for i, shot in enumerate(shots):
        sw = f"{where}.shots[{i}]"
        _map(shot, sw)
        slug = _str(_req(shot, "slug", sw), f"{sw}.slug")
        if slug in slugs:
            raise _err("error_config_duplicate", f"{sw}.slug", kind="slug", name=slug)
        slugs.add(slug)
        _req(shot, "screen", sw)
        _check_shot_refs(shot, sw, screens, devices, app_codes, asset_names)
        for key, known, kind in (("per_app", app_codes, "app"), ("per_device", devices, "device")):
            for k, override in _map(shot.get(key) or {}, f"{sw}.{key}").items():
                if k not in known:
                    raise _err("error_config_unknown_ref", f"{sw}.{key}.{k}", kind=kind, name=k)
                _check_shot_refs(_map(override, f"{sw}.{key}.{k}"), f"{sw}.{key}.{k}",
                                 screens, devices, app_codes, asset_names)
    return ImageSetSpec(
        name=name,
        devices=[str(d) for d in dev_names],
        naming=_str(_req(raw, "naming", where), f"{where}.naming"),
        raw_naming=_str(raw.get("raw_naming", DEFAULT_RAW_NAMING), f"{where}.raw_naming"),
        export=_parse_export(_req(raw, "export", where), f"{where}.export"),
        shots_raw=_plain(shots),
    )


# ---------------------------------------------------------------- public API

def load_project(project_dir: Path, settings: Settings | None = None) -> Project:
    """Load and validate <project_dir>/project.yaml. The project dir is resolved to an
    absolute path, so a relative and an absolute invocation give the same project."""
    project_dir = Path(project_dir).resolve()
    path = project_dir / PROJECT_FILE
    if not path.is_file():
        raise ConfigError(strings_t("error_config_not_found", path=path), "")
    try:
        doc = YAML(typ="rt").load(path.read_text(encoding="utf-8"))
    except YAMLError as e:
        raise ConfigError(strings_t("error_config_yaml", path=path, detail=e), "") from e
    doc = _map(doc, "")  # an empty/odd file reports as a wrong-type error at the top level

    pw = "project"
    praw = _map(_req(doc, "project", ""), pw)
    name = _str(_req(praw, "name", pw), f"{pw}.name")
    apk_folder = project_dir / _str(_req(praw, "apk_folder", pw), f"{pw}.apk_folder")
    if settings is not None and name in settings.apk_folder_overrides:
        apk_folder = Path(settings.apk_folder_overrides[name])
    ref_density = _int(praw.get("ref_density", 420), f"{pw}.ref_density")

    apps, codes = [], set()
    for i, a in enumerate(_list(_req(doc, "apps", ""), "apps")):
        app = _parse_app(a, f"apps[{i}]")
        if app.code in codes:
            raise _err("error_config_duplicate", f"apps[{i}].code", kind="app code", name=app.code)
        codes.add(app.code)
        apps.append(app)

    devices = {str(k): _parse_device(str(k), v, f"devices.{k}")
               for k, v in _map(_req(doc, "devices", ""), "devices").items()}
    assets = {str(k): _parse_asset(str(k), v, f"assets.{k}", project_dir)
              for k, v in _map(doc.get("assets") or {}, "assets").items()}
    screens = {str(k): _parse_screen(str(k), v, f"screens.{k}")
               for k, v in _map(_req(doc, "screens", ""), "screens").items()}
    image_sets = {
        str(k): _parse_image_set(str(k), v, f"image_sets.{k}", screens, devices, codes, assets)
        for k, v in _map(_req(doc, "image_sets", ""), "image_sets").items()
    }
    network = praw.get("status_bar_network")
    data_type = praw.get("status_bar_data_type")
    return Project(
        name, project_dir, apk_folder, ref_density, apps, devices, assets, screens, image_sets,
        doc,
        status_bar_network=(_choice(network, STATUS_BAR_NETWORKS, f"{pw}.status_bar_network")
                            if network is not None else None),
        status_bar_data_type=(_data_type(data_type, f"{pw}.status_bar_data_type")
                              if data_type is not None else None))


def _deep_merge(base: dict, over: Mapping) -> dict:
    """Merge `over` into a copy of `base`; dicts merge recursively, everything else replaces."""
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, Mapping) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def shot_spec(image_set: ImageSetSpec, nn: int, app_code: str, device: str) -> ShotSpec:
    """Resolve shot number `nn` (1-based) for one app and device.

    per_app[app_code] is merged over the base shot, then per_device[device]; a list
    (such as `overlays`) replaces the earlier list rather than merging element-wise.
    """
    where = f"image_sets.{image_set.name}.shots[{nn - 1}]"
    if not 1 <= nn <= len(image_set.shots_raw):
        raise _err("error_config_unknown_ref", where, kind="shot", name=nn)
    base = image_set.shots_raw[nn - 1]
    merged = {k: v for k, v in base.items() if k not in ("per_app", "per_device")}
    for key, k in (("per_app", app_code), ("per_device", device)):
        override = (base.get(key) or {}).get(k)
        if override:
            merged = _deep_merge(merged, override)
    # Overlay references were validated at load time, so the asset-name check is skipped here.
    overlays = [
        _parse_overlay(ov, f"{where}.overlays[{i}]", None)
        for i, ov in enumerate(merged.get("overlays") or [])
    ]
    return ShotSpec(nn=nn, slug=str(merged["slug"]), screen=str(merged["screen"]), overlays=overlays)


_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")


def expand(template: str, fields: Mapping[str, object]) -> str:
    """Fill {order} {code} {nn} {slug} {device} {scheme} {set}; `nn` is 2-digit zero-padded."""

    def repl(m: re.Match) -> str:
        key = m.group(1)
        if key not in KNOWN_PLACEHOLDERS:
            raise ConfigError(strings_t("error_config_unknown_placeholder", name=key,
                                        template=template, known=", ".join(KNOWN_PLACEHOLDERS)))
        if key not in fields:
            raise ConfigError(strings_t("error_config_placeholder_no_value", name=key,
                                        template=template))
        return f"{int(fields[key]):02d}" if key == "nn" else str(fields[key])

    return _PLACEHOLDER_RE.sub(repl, template)
