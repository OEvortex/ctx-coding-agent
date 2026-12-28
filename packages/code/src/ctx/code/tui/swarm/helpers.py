"""Small formatting helpers for the swarm board: glyphs, styles, sparklines."""

from __future__ import annotations

import re
import zlib
from functools import lru_cache

from ctx.code.tui.ext import seam
from ctx.term import ansi, formatting, theme

MENTION_RE = re.compile(r"(@#?[A-Za-z0-9][A-Za-z0-9_-]*|@all)")


#: The states, in the order the roster lists them, with the glyph and the word.
STATES: tuple[tuple[str, str, str], ...] = (
    ("blocked", "◆", "needs you"),
    ("working", "◈", "working"),
    ("waiting", "⏸", "waiting"),
    ("stopped", "○", "idle"),
    ("killed", "✕", "killed"),
)

STATE_ORDER = {name: index for index, (name, _glyph, _word) in enumerate(STATES)}
STATE_WORD = {name: word for name, _glyph, word in STATES}

#: Tool families: the prefix of the tool name, the glyph that names it in one
#: cell, and the palette slot that colours it. A page that showed the same dot
#: for `bash` and `write` would be a list of events, not a picture of the work.
TOOL_FAMILIES: tuple[tuple[str, str, str], ...] = (
    ("bash", "❯", "bash"),
    ("shell", "❯", "bash"),
    ("exec", "❯", "bash"),
    ("read", "◎", "read"),
    ("view", "◎", "read"),
    ("open", "◎", "read"),
    ("edit", "✎", "edit"),
    ("write", "✎", "edit"),
    ("patch", "✎", "edit"),
    ("apply", "✎", "edit"),
    ("create", "✎", "edit"),
    ("grep", "⌕", "search"),
    ("search", "⌕", "search"),
    ("glob", "⌕", "search"),
    ("find", "⌕", "search"),
    ("list", "⌕", "search"),
    ("web", "☁", "web"),
    ("fetch", "☁", "web"),
    ("http", "☁", "web"),
    ("task", "⇄", "task"),
    ("delegate", "⇄", "task"),
    ("agent", "⇄", "task"),
    ("spawn", "⇄", "task"),
    ("board", "▤", "board"),
    ("swarm", "⬡", "board"),
    ("todo", "☑", "task"),
    ("plan", "☰", "task"),
    ("think", "✻", "tool"),
)

#: A running call spins. Time based, so it does not stutter when a frame runs long.
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

#: The header's activity sparkline, quietest to loudest.
BARS = "▁▂▃▄▅▆▇█"


@lru_cache(maxsize=256)
def _family_of(key: str) -> tuple[str, str]:
    for prefix, glyph, slot in TOOL_FAMILIES:
        if key == prefix or key.startswith(prefix):
            return glyph, slot
    return "⚙", "tool"


def _family(name: str) -> tuple[str, str]:
    return _family_of((name or "").strip().lower())


@seam("swarm.tool_glyph")
def tool_glyph(name: str) -> str:
    """The one cell that says which family of tool this call belongs to."""
    return _family(name)[0]


def tool_style(name: str) -> str:
    """That family's colour, so `bash` and `read` never look alike."""
    return getattr(theme.current().swarm, _family(name)[1])


@seam("swarm.spinner")
def spinner(now: float) -> str:
    """A frame of the running-call spinner.

    Reduced motion holds the first cell: a spinner is information, not
    decoration, and a frozen one still says "this call is in flight".
    """
    index = 0 if theme.reduced_motion() else int(max(0.0, now) * 12) % len(SPINNER)
    return SPINNER[index]


@seam("swarm.duration")
def duration(secs: float) -> str:
    """A tool call's length in the fewest cells that still read as seconds."""
    return formatting.duration(secs)


def sparkline(values: list[int], width: int) -> str:
    """The last ``width`` buckets as bars: how busy the room has been.

    The scale has a floor: a room making a couple of calls a second should not
    paint a wall of full blocks, or the sparkline stops being a comparison.
    """
    tail = values[-width:] if width > 0 else []
    if not tail:
        return ""
    top = max(3, max(tail))
    out: list[str] = []
    for value in tail:
        if value <= 0:
            out.append("·")
        else:
            out.append(BARS[min(len(BARS) - 1, value * len(BARS) // top)])
    return "".join(out)


# ---------------------------------------------------------------------------
# colour: the board is a dashboard, so it says who and what in more than one hue
# ---------------------------------------------------------------------------


def state_style(state: str) -> str:
    """The colour a state's glyph and its group head carry."""
    palette = theme.current().swarm
    return {
        "working": palette.working,
        "blocked": palette.blocked,
        "waiting": palette.waiting,
        "stopped": palette.waiting,
        "killed": palette.killed,
    }.get(state, palette.waiting)


@seam("swarm.person_style")
def person_style(name: str, index: int | None = None) -> str:
    """A member's own colour, fixed by its name so it never moves between frames.

    ``index`` is the member's roster position when the caller knows it: workers
    are then coloured in turn, so two of them never land on the same hue. Names
    without one (a coordinator post, an unknown agent) hash instead, which is
    stable but can repeat — a repeated colour is a small price for a stable page.
    """
    people = theme.current().swarm.people
    if not people:
        return ""
    slot = zlib.crc32((name or "").encode()) if index is None else index
    return people[slot % len(people)]


@lru_cache(maxsize=512)
def _styled_with(text: str, accent: str) -> str:
    out: list[str] = []
    for piece in MENTION_RE.split(text):
        if piece.startswith("@"):
            out.append(f"{ansi.RESET}{accent}{piece}{ansi.RESET}")
        else:
            out.append(piece)
    return "".join(out)


def _styled(text: str) -> str:
    """Mentions in the accent: they are the doorbell, so they read as one."""
    return _styled_with(text, theme.current().swarm.accent)
