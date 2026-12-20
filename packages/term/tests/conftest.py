"""Hermetic environment for the term suite.

Everything here reads the environment at call time -- ``TERM``, ``NO_COLOR``,
``COLORFGBG``, ``VX_THEME``, the ambiguous-width locale -- so a developer
shell with ``TERM=dumb`` or ``NO_COLOR=1`` would otherwise flip half the
suite: latex falls back to ASCII, every theme slot empties, and the width
policy changes. Pin the usual answers and strip the rest, then hand the
environment back exactly as it was.
"""

import pytest
from ctx.term import ansi, theme

#: What the suite expects to talk to unless a test says otherwise.
_PINNED = {"TERM": "xterm-256color"}

#: Absent unless a test sets them, so each default path stays the default.
_SCRUBBED = (
    "NO_COLOR",
    "FORCE_COLOR",
    "CLICOLOR_FORCE",
    "COLORTERM",
    "COLORFGBG",
    "VX_THEME",
    "VX_AMBIGUOUS_WIDTH",
    "VX_REDUCED_MOTION",
)


@pytest.fixture(autouse=True)
def hermetic_env(monkeypatch):
    for name in _SCRUBBED:
        monkeypatch.delenv(name, raising=False)
    for name, value in _PINNED.items():
        monkeypatch.setenv(name, value)
    # The active theme is module state, not environment state: a test that
    # left it plain (NO_COLOR) would leak into every later one.
    theme.apply_theme(theme.VX_DARK)
    ansi.char_width.cache_clear()
    # ``_width_cached`` is the historical name of the memoized ``ansi.width``,
    # i.e. the same function and the same cache: clearing it here covers
    # ``width`` too, and is the only reset point for a new width cache.
    ansi._width_cached.cache_clear()
    yield
    theme.apply_theme(theme.VX_DARK)
