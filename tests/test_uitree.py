# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import pytest

from bsg.uitree import SelectorError, find, find_all, is_visible, parse_hierarchy, point_on

XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node text="" resource-id="" class="android.widget.FrameLayout" content-desc="" clickable="false" bounds="[0,0][1080,2400]">
    <node text="" resource-id="org.jawca.biblia.qur:id/toolbar_controls" class="android.widget.LinearLayout" content-desc="" clickable="false" bounds="[0,63][1080,252]">
      <node text="A &amp; B" resource-id="" class="android.widget.TextView" content-desc="" clickable="false" bounds="[0,63][100,252]" />
      <node text="Second" resource-id="" class="android.widget.TextView" content-desc="" clickable="true" bounds="[100,63][200,252]" />
      <node text="" resource-id="org.jawca.biblia.qur:id/menu_font" class="android.widget.ImageView" content-desc="Font" clickable="true" bounds="[200,63][300,252]" />
    </node>
    <node text="" resource-id="mt1" class="android.webkit.WebView" content-desc="" clickable="false" bounds="[52,2180][1026,2180]" />
    <node text="" resource-id="insideView" class="android.view.View" content-desc="" clickable="false" bounds="[0,300][1080,900]">
      <node text="a" resource-id="" class="android.view.View" content-desc="" clickable="false" bounds="[0,300][10,310]" />
      <node text="b" resource-id="" class="android.view.View" content-desc="" clickable="false" bounds="[0,310][10,320]" />
      <node text="c" resource-id="" class="android.view.View" content-desc="" clickable="false" bounds="[0,320][10,330]">
        <node text="c0" resource-id="" class="android.view.View" content-desc="" clickable="false" bounds="[0,320][10,325]" />
        <node text="c1" resource-id="" class="android.view.View" content-desc="" clickable="false" bounds="[0,325][10,330]" />
      </node>
    </node>
  </node>
</hierarchy>
"""


@pytest.fixture()
def root():
    return parse_hierarchy(XML)


def test_parse_builds_synthetic_root_and_parents(root):
    assert root.cls == "hierarchy" and root.bounds == (0, 0, 0, 0)
    assert len(root.children) == 1
    assert root.children[0].parent is root
    assert find(root, {"text": "A & B"}).bounds == (0, 63, 100, 252)


def test_id_matches_suffix_and_bare_webview_id(root):
    assert find(root, {"id": "menu_font"}).resource_id == "org.jawca.biblia.qur:id/menu_font"
    assert find(root, {"id": "org.jawca.biblia.qur:id/menu_font"}) is not None
    assert find(root, {"id": "mt1"}).cls == "android.webkit.WebView"
    assert find(root, {"id": "nope"}) is None


def test_desc_and_class_last_segment(root):
    assert find(root, {"desc": "Font"}).resource_id.endswith("menu_font")
    assert find(root, {"class": "ImageView"}).desc == "Font"
    assert find(root, {"class": "android.widget.ImageView"}) is not None


def test_within_index_and_child_path(root):
    assert find(root, {"id": "insideView", "child": [2, 1]}).text == "c1"
    node = find(root, {"class": "TextView", "within": {"id": "toolbar_controls"}, "index": 1})
    assert node.text == "Second"
    assert [n.text for n in find_all(root, {"class": "TextView"})] == ["A & B", "Second"]


def test_find_returns_none_for_bad_index_or_child(root):
    assert find(root, {"class": "TextView", "index": 5}) is None
    assert find(root, {"id": "insideView", "child": [2, 9]}) is None


def test_unknown_selector_key_raises(root):
    with pytest.raises(SelectorError):
        find(root, {"idd": "x"})


@pytest.mark.parametrize("sel", [
    {}, {"index": 0}, {"child": [0]}, {"within": {"id": "x"}},
    {"id": 3}, {"id": "x", "index": -1}, {"id": "x", "index": "1"},
    {"id": "x", "child": "1"}, {"id": "x", "child": [-1]}, {"id": "x", "within": "y"},
    {"id": "x", "index": True},
])
def test_invalid_selectors_raise(root, sel):
    with pytest.raises(SelectorError):
        find(root, sel)


def test_offscreen_clamped_node_is_not_visible(root):
    screen = (1080, 2400)
    assert is_visible(find(root, {"id": "mt1"}), screen) is False
    assert is_visible(find(root, {"text": "A & B"}), screen) is True
    from bsg.uitree import Node
    right = Node("x", "", "", "", (1100, 0, 1200, 100), False, [], None)
    assert is_visible(right, screen) is False


def test_point_on():
    b = (100, 200, 300, 400)
    assert point_on(b, "center") == (200, 300)
    assert point_on(b, "top_left") == (100, 200)
    assert point_on(b, "right") == (300, 300)
    assert point_on(b, "bottom") == (200, 400)
    with pytest.raises(ValueError):
        point_on(b, "middle")


def test_point_on_fraction_and_parse_point():
    from bsg.uitree import parse_point
    b = (100, 200, 300, 400)
    assert point_on(b, (0.25, 0.5)) == (150, 300)
    assert point_on(b, (0, 1)) == (100, 400)
    assert parse_point("top_left") == "top_left"
    assert parse_point({"fraction": [0.25, 1]}) == (0.25, 1)
    for bad in ("middle", {"fraction": [1.5, 0]}, {"fraction": [0, -0.1]}, {"fraction": [0.5]},
                {"fraction": "x"}, {"fraction": [True, 0]}, {"frac": [0, 0]}, 5,
                {"fraction": [0, 0], "x": 1}):
        with pytest.raises(ValueError):
            parse_point(bad)
