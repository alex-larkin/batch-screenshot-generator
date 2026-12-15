# Written by Claude (Claude Opus 5.5) on 27 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Every colour the GUI sets itself, in one place (so a dark theme later changes only this file).

Widgets otherwise use the Qt palette. Values are hex strings; callers wrap them in QColor or
use them in a style sheet.
"""

# Review grid badges (filled circles) and the glyph colour on each
BADGE = {"failed": "#d32f2f", "stale": "#f9a825", "warning": "#fbc02d", "override": "#1976d2"}
BADGE_GLYPH = "#ffffff"
BADGE_GLYPH_ON_LIGHT = "#000000"  # on the yellow "stale" badge

# Review grid cell with no image yet: a grey rounded box
PLACEHOLDER_BORDER = "#9e9e9e"
PLACEHOLDER_FILL = "#eeeeee"

# Review grid selection: a translucent light-blue wash over the thumbnail plus a solid blue
# border, which reads on dark and light screenshots alike. The view paints SELECT_BACKGROUND
# behind a selected cell. The current cell (the one in the preview): a dark navy dashed frame.
SELECT_BACKGROUND = "#d6ebfd"
SELECT_FILL = "#6e64b5f6"  # #AARRGGBB: (100, 181, 246) at alpha 110
SELECT_BORDER = "#1e88e5"
CURRENT_FRAME = "#0d2c6b"

# Error text (home screen and settings dialog)
ERROR_TEXT = "#b00020"
