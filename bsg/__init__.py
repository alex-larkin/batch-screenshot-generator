# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Batch Screenshot Generator."""

from functools import lru_cache
from pathlib import Path

from bsg.translations import load_translations, t

_TRANSLATIONS_FILE = Path(__file__).resolve().parent / "BSG_String_ID_Translations.yaml"


@lru_cache(maxsize=1)
def _load():
    return load_translations(_TRANSLATIONS_FILE)


def strings_t(string_id: str, lang: str = "eng", **fmt) -> str:
    """Translate string_id into lang, then fill {placeholders} from fmt."""
    strings, fallbacks = _load()
    text = t(strings, fallbacks, string_id, lang)
    return text.format(**fmt) if fmt else text
