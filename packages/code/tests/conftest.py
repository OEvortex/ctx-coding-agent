"""Hermetic environment for the code suite.

``ctx.term`` reads the colour and width signals at call time, so a developer
shell with ``NO_COLOR=1`` or ``TERM=dumb`` (any non-interactive shell, and
every agent run) would flip a ninth of this suite: the palette empties, the
swarm loses its hues, the search footer loses its styling and the width probe
refuses to ask a dumb terminal anything. Pin the answers the suite expects and
strip the rest; tests about the fallback set what they want through
``monkeypatch``.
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
    ansi._width_cached.cache_clear()
    yield
    theme.apply_theme(theme.VX_DARK)
