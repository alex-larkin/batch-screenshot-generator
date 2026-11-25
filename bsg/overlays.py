# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Resolve a shot's overlays into screen-pixel positions and sizes for one app and device."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from bsg import strings_t
from bsg.config import AppSpec, AssetSpec, OverlaySpec, Project, ShotSpec
from bsg.uitree import Node, find, is_visible, point_on


class AnchorError(Exception):
    """An anchored overlay's element is missing or off screen. The message is translated."""


class OverlayError(Exception):
    """An overlay refers to an asset that does not exist. The message is translated."""


@dataclass(frozen=True)
class ResolvedOverlay:
    """One overlay in screen pixels. Rotation is in degrees, counter-clockwise."""

    kind: Literal["asset", "ring"]
    image_path: Path | None
    anchor: tuple[float, float]
    target: tuple[float, float]
    scale: float
    rotate: float
    diameter: float
    stroke: float
    color: str


@dataclass
class ResolvedShot:
    overlays: list[ResolvedOverlay]
    anchors: dict[str, tuple[float, float]]  # overlay index (str) -> element point, before offset
    warnings: list[str] = field(default_factory=list)


def resolve_asset(name: str, app: AppSpec, project: Project) -> AssetSpec:
    """Apply app.asset_map first, then the app.asset_set variant if the asset has one."""
    mapped = app.asset_map.get(name, name)
    asset = project.assets.get(mapped)
    if asset is None:
        raise OverlayError(strings_t("error_overlay_unknown_asset", asset=mapped, app=app.code))
    if app.asset_set and app.asset_set in asset.variants:
        return asset.variants[app.asset_set]
    return asset


def _find_anchor(overlay: OverlaySpec, app: AppSpec, tree: Node, screen: tuple[int, int]) -> Node:
    selector = json.dumps(overlay.on, separators=(",", ":"), ensure_ascii=False)
    node = find(tree, overlay.on)
    if node is None:
        raise AnchorError(strings_t("error_anchor_missing", selector=selector, app=app.code))
    if not is_visible(node, screen):
        raise AnchorError(strings_t("error_anchor_offscreen", selector=selector, app=app.code))
    return node


def resolve_shot(shot: ShotSpec, app: AppSpec, project: Project, tree: Node,
                 screen: tuple[int, int], density: int) -> ResolvedShot:
    k = density / project.ref_density
    overlays: list[ResolvedOverlay] = []
    anchors: dict[str, tuple[float, float]] = {}
    for i, ov in enumerate(shot.overlays):
        if ov.on is not None:
            node = _find_anchor(ov, app, tree, screen)
            px, py = point_on(node.bounds, ov.point)
            anchors[str(i)] = (px, py)
            target = (px + ov.offset[0] * k, py + ov.offset[1] * k)
        else:
            target = (ov.at[0] * k, ov.at[1] * k)
        if ov.asset is not None:
            asset = resolve_asset(ov.asset, app, project)
            overlays.append(ResolvedOverlay(
                kind="asset", image_path=asset.file,
                anchor=(float(asset.anchor[0]), float(asset.anchor[1])), target=target,
                scale=asset.zoom * ov.zoom * k, rotate=ov.rotate,
                diameter=0, stroke=0, color=""))
        else:
            ring = ov.ring
            overlays.append(ResolvedOverlay(
                kind="ring", image_path=None, anchor=(0, 0), target=target, scale=1.0,
                rotate=ov.rotate, diameter=ring.diameter * ov.zoom * k,
                stroke=ring.stroke * k, color=app.ring_color or ring.color))
    return ResolvedShot(overlays, anchors, [])
