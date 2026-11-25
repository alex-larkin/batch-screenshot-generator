# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Parse uiautomator2 hierarchy dumps and find nodes with YAML-style selectors."""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from bsg import strings_t

_MATCHERS = ("id", "desc", "text", "class")
_ALLOWED = _MATCHERS + ("within", "index", "child")
_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")

Bounds = tuple[int, int, int, int]

# name -> (horizontal, vertical) anchor; the single definition of the valid point names
_POINTS = {"center": ("center", "center"), "left": ("left", "center"), "right": ("right", "center"),
           "top": ("center", "top"), "bottom": ("center", "bottom"),
           "top_left": ("left", "top"), "top_right": ("right", "top"),
           "bottom_left": ("left", "bottom"), "bottom_right": ("right", "bottom")}
POINT_NAMES = tuple(_POINTS)


class SelectorError(Exception):
    """A selector is malformed. The message is already translated."""


@dataclass(eq=False)
class Node:
    cls: str
    resource_id: str
    text: str
    desc: str
    bounds: Bounds
    clickable: bool
    children: list["Node"] = field(default_factory=list, repr=False)
    parent: "Node | None" = field(default=None, repr=False)


def _parse_bounds(value: str) -> Bounds:
    m = _BOUNDS_RE.fullmatch(value or "")
    return tuple(int(g) for g in m.groups()) if m else (0, 0, 0, 0)


def _build(elem: ET.Element, parent: Node) -> Node:
    node = Node(
        cls=elem.get("class", ""),
        resource_id=elem.get("resource-id", ""),
        text=elem.get("text", ""),
        desc=elem.get("content-desc", ""),
        bounds=_parse_bounds(elem.get("bounds", "")),
        clickable=elem.get("clickable") == "true",
        parent=parent,
    )
    node.children = [_build(c, node) for c in elem if c.tag == "node"]
    return node


def parse_hierarchy(xml: str) -> Node:
    """Parse a dump_hierarchy() string into a synthetic 'hierarchy' root Node."""
    try:
        elem = ET.fromstring(xml.encode("utf-8") if xml.lstrip().startswith("<?xml") else xml)
    except ET.ParseError as exc:
        raise ValueError(strings_t("error_hierarchy_invalid", detail=str(exc))) from exc
    root = Node("hierarchy", "", "", "", (0, 0, 0, 0), False)
    root.children = [_build(c, root) for c in elem if c.tag == "node"]
    return root


def _fail(string_id: str, sel, **fmt):
    raise SelectorError(strings_t(string_id, selector=str(sel), **fmt))


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def validate_selector(sel: dict) -> None:
    """Raise SelectorError unless sel is a well-formed selector (recursively)."""
    if not isinstance(sel, dict) or not sel:
        _fail("error_selector_empty", sel)
    for key, value in sel.items():
        if key not in _ALLOWED:
            _fail("error_selector_unknown_key", sel, key=key)
        if key in _MATCHERS and not isinstance(value, str):
            _fail("error_selector_bad_value", sel, key=key, expected="text")
        if key == "index" and not (_is_int(value) and value >= 0):
            _fail("error_selector_bad_value", sel, key=key, expected="a whole number, 0 or more")
        if key == "child" and not (
            isinstance(value, list) and all(_is_int(v) and v >= 0 for v in value)
        ):
            _fail("error_selector_bad_value", sel, key=key, expected="a list of whole numbers, 0 or more")
        if key == "within":
            if not isinstance(value, dict):
                _fail("error_selector_bad_value", sel, key=key, expected="a nested selector")
            validate_selector(value)
    if not any(k in sel for k in _MATCHERS):
        _fail("error_selector_empty", sel)


def _matches(node: Node, sel: dict) -> bool:
    if "id" in sel:
        rid = sel["id"]
        if not node.resource_id or not (
            node.resource_id == rid or node.resource_id.endswith(":id/" + rid)
        ):
            return False
    if "desc" in sel and node.desc != sel["desc"]:
        return False
    if "text" in sel and node.text != sel["text"]:
        return False
    if "class" in sel:
        want = sel["class"]
        if node.cls != want and node.cls.rsplit(".", 1)[-1] != want:
            return False
    return True


def _walk(node: Node):
    """Yield descendants of node (not node itself) in document order."""
    for child in node.children:
        yield child
        yield from _walk(child)


def _has_ancestor(node: Node, ancestor: Node) -> bool:
    p = node.parent
    while p is not None:
        if p is ancestor:
            return True
        p = p.parent
    return False


def find_all(root: Node, sel: dict) -> list[Node]:
    """All nodes matching sel's matcher keys (and `within`), in document order.

    `index` and `child` are not applied here; see find(). `within` is resolved
    with find(), so the first node matching it (honouring its own index) is the
    scope.
    """
    validate_selector(sel)
    scope = None
    if "within" in sel:
        scope = find(root, sel["within"])
        if scope is None:
            return []
    return [
        n for n in _walk(root)
        if _matches(n, sel) and (scope is None or _has_ancestor(n, scope))
    ]


def find(root: Node, sel: dict) -> Node | None:
    """First match after applying `index`, then the `child` path. None if absent."""
    matches = find_all(root, sel)
    index = sel.get("index", 0)
    if index >= len(matches):
        return None
    node = matches[index]
    for i in sel.get("child", []):
        if i >= len(node.children):
            return None
        node = node.children[i]
    return node


def is_visible(node: Node, screen: tuple[int, int]) -> bool:
    """True if node has positive area that intersects the screen rectangle."""
    left, top, right, bottom = node.bounds
    w, h = screen
    return right > left and bottom > top and left < w and right > 0 and top < h and bottom > 0


def parse_point(raw) -> "str | tuple[float, float]":
    """Validate a point: a name from POINT_NAMES, or {fraction: [fx, fy]} with 0 <= fx, fy <= 1.

    Returns the name, or the (fx, fy) tuple. Raises ValueError (untranslated; callers wrap it).
    """
    if isinstance(raw, str):
        if raw not in _POINTS:
            raise ValueError(f"Unknown point: {raw}")
        return raw
    if isinstance(raw, dict) and set(raw) == {"fraction"}:
        pair = raw["fraction"]
        if (isinstance(pair, (list, tuple)) and len(pair) == 2
                and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                        and 0 <= v <= 1 for v in pair)):
            return (pair[0], pair[1])
    raise ValueError(f"Invalid point: {raw!r}")


def point_on(bounds: Bounds, point) -> tuple[float, float]:
    """A named point (centre, edge midpoint or corner), or an (fx, fy) fraction of bounds."""
    left, top, right, bottom = bounds
    if isinstance(point, tuple):
        fx, fy = point
        return (left + fx * (right - left), top + fy * (bottom - top))
    xs = {"left": left, "center": (left + right) / 2, "right": right}
    ys = {"top": top, "center": (top + bottom) / 2, "bottom": bottom}
    if point not in _POINTS:
        raise ValueError(f"Unknown point: {point}")
    x, y = _POINTS[point]
    return (xs[x], ys[y])
