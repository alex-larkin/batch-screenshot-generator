# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
#
# VENDORED from alex-tools/shared/translations.py on 25 Nov 2026 (logic unchanged).
# Original written by Claude Opus 4.8 on 15 Jul, 2026, for Alex Larkin.
#
# String ID translation loader
#
# Canonical, shared loader for [SCRIPT_NAME]_String_ID_Translations.yaml files.
# Import this from CPython scripts instead of pasting the logic in each one:
#
#     import os, sys
#     sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'shared'))  # adjust depth
#     from translations import load_translations, t
#
#     strings, fallbacks = load_translations('MyScript_String_ID_Translations.yaml')
#     title = t(strings, fallbacks, 'prompt_select_book', lang)
#
# Public API is intentionally just load_translations() and t() -- keep it that way
# so callers don't break. See the string-id-translations skill for the file schema.
#
# NOTE: This targets CPython (needs PyYAML and open(encoding=)). Paratext custom
# tools run IronPython 2.7 with no pip and no open(encoding=); a tool that ships
# into Paratext should vendor an IronPython-safe copy (codecs.open, % formatting)
# rather than importing this module off the workspace path.

import yaml


def load_translations(path):
    """Load a translations file, returning (strings, fallbacks)."""
    with open(path, 'r', encoding='utf-8') as f:
        data = yaml.safe_load(f)              # safe_load, never load, on any file
    return data['strings'], data['meta']['fallbacks']


def _root_lang(fallbacks):
    """The base language: the single entry with no parent."""
    roots = [code for code, parent in fallbacks.items() if not parent]
    if len(roots) != 1:
        raise ValueError(
            "fallbacks needs exactly one root (a language with no parent); found: %r" % roots)
    return roots[0]


def lang_chain(fallbacks, lang):
    """Ordered fallback chain, always ending at the root language.

    lang_chain(fb, 'qxt') -> ['qxt', 'qur', 'spa', 'eng']
    lang_chain(fb, 'fra') -> ['fra', 'eng']   # unknown lang still reaches the root
    """
    root = _root_lang(fallbacks)
    chain, seen, current = [], set(), lang
    while current and current not in seen:     # `not in seen` guards against cycles
        seen.add(current)
        chain.append(current)
        current = fallbacks.get(current)       # None at the root ends the walk
    if root not in seen:                       # orphan/unknown lang: append the global default
        chain.append(root)
    return chain


def t(strings, fallbacks, string_id, lang):
    """Translate string_id into lang; last resort is the ID itself."""
    entry = strings[string_id]                 # unknown ID fails loud (a code bug)
    for code in lang_chain(fallbacks, lang):
        value = entry.get(code)
        if value:                              # non-empty wins; "" and None both skip
            return value
    return string_id
