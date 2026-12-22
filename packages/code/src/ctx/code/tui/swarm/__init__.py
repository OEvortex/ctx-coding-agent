"""The swarm board: the page ``left`` opens when there is a swarm to watch.

Split by responsibility: :mod:`.helpers` formats glyphs and styles,
:mod:`.view` holds the snapshot the board reads, :mod:`.board` draws and keys
it, and :mod:`.mouse` maps clicks back to members, channels and asks.

The page reads a :class:`SwarmView`, which :func:`snapshot_from_engine` builds
from the live :class:`ctx.code.swarm.SwarmEngine`. Nothing here imports the
agent harness: this is layout and keys, testable without a model.
"""

from __future__ import annotations

from .board import MIN_COLS, MIN_ROWS, SwarmBoard
from .controller import SwarmPage
from .helpers import (
    STATE_ORDER,
    STATE_WORD,
    STATES,
    duration,
    person_style,
    sparkline,
    spinner,
    state_style,
    tool_glyph,
    tool_style,
)
from .view import Ask, EventView, MemberView, PostView, SwarmView, snapshot_from_engine

__all__ = [
    "MIN_COLS",
    "MIN_ROWS",
    "STATES",
    "STATE_ORDER",
    "STATE_WORD",
    "Ask",
    "EventView",
    "MemberView",
    "PostView",
    "SwarmBoard",
    "SwarmPage",
    "SwarmView",
    "duration",
    "person_style",
    "snapshot_from_engine",
    "sparkline",
    "spinner",
    "state_style",
    "tool_glyph",
    "tool_style",
]
