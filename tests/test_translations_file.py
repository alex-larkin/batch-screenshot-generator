# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT

from pathlib import Path

from bsg.translations import load_translations

BSG_DIR = Path(__file__).resolve().parent.parent / "bsg"


def test_every_string_has_eng_and_spa_keys():
    strings, fallbacks = load_translations(BSG_DIR / "BSG_String_ID_Translations.yaml")
    assert fallbacks == {"eng": None, "spa": "eng"}
    for sid, entry in strings.items():
        assert entry.get("eng"), sid
        assert "spa" in entry, sid
