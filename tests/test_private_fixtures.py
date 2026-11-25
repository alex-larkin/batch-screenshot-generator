# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Selectors against real UI dumps. The dumps are private: set BSG_PRIVATE_FIXTURES to the
folder holding them (alex-tools/images/Batch_Screenshot_Generator/fixtures). Skipped if unset."""

import os
from pathlib import Path

import pytest

from bsg.uitree import find, is_visible, parse_hierarchy

_ENV = os.environ.get("BSG_PRIVATE_FIXTURES")
SCREEN = (1080, 2400)


@pytest.fixture(scope="module")
def font_tree():
    if not _ENV:
        pytest.skip("BSG_PRIVATE_FIXTURES not set")
    path = Path(_ENV) / "d_font36.xml"
    if not path.is_file():
        pytest.skip("d_font36.xml not found in BSG_PRIVATE_FIXTURES")
    return parse_hierarchy(path.read_text(encoding="utf-8"))


def test_menu_font_is_visible(font_tree):
    node = find(font_tree, {"id": "menu_font"})
    assert node is not None and is_visible(node, SCREEN)


def test_swatch_row_is_fourth_child_of_inside_view(font_tree):
    inside = find(font_tree, {"id": "insideView"})
    assert len(inside.children) == 4
    row = find(font_tree, {"id": "insideView", "child": [3]})
    assert row is inside.children[3]
    assert is_visible(row, SCREEN)
    assert row.bounds[3] - row.bounds[1] < inside.bounds[3] - inside.bounds[1]
