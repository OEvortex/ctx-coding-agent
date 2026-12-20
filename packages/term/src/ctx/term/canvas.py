"""Frame painting: absolute row writes with a changed-row diff.

vx rewrites only the rows that changed. Writing each row at an absolute
position (never a newline) means the frame can never scroll the screen, which
is what keeps the composer glued to the bottom row.

Two things matter beyond correctness, and they are what a GPU-rendered terminal
(Ghostty, Kitty, WezTerm, Alacritty, a VTE with the GL renderer) punishes:

* **Quiet frames cost nothing.** A frame that changed nothing returns ``""`` so
  the caller writes nothing at all. Emitting a cursor move every tick was 33
  damage events a second on an idle session, and every damage event on those
  terminals is a composite.
* **A frame is one atomic repaint.** The rows are wrapped in synchronized output
  (DEC 2026) so the terminal shows the finished frame instead of the half-written
  one. The caret is placed in the same frame as the rows it belongs to: a
  repaint that left it alone would hand the cursor to whichever row was written
  last.

Autowrap is turned off for the session by :class:`ctx.term.terminal.Terminal`, so a
row padded to the full width ends in a plain last cell rather than the terminal's
pending-wrap state.
"""

from __future__ import annotations

import re
from functools import lru_cache

from ctx.term import ansi

#: DEC 2026: the terminal buffers everything between these and presents one
#: frame. Terminals that do not know the mode ignore it, per the spec.
_SYNC_ON = "\x1b[?2026h"
_SYNC_OFF = "\x1b[?2026l"

_HIDE_CURSOR = "\x1b[?25l"
_SHOW_CURSOR = "\x1b[?25h"

#: Control characters a painted row may not carry: a newline would scroll the
#: frame, ``\r`` would move the caret. Tab is legal (it only advances), and
#: ``ESC`` is left to the escape test below.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0a-\x1a\x1c-\x1f\x7f-\x9f]")

#: An escape that is neither SGR styling nor an OSC 8 link, so the only kinds
#: of sequence the row painter hands through are the harmless ones.
_FOREIGN_ESCAPE_RE = re.compile(r"\x1b(?!\[[0-9;:]*m)(?!\]8;;)(?!\\)")

#: ``ESC [ row ; 1 H`` for each row a full repaint can reach, built once: a
#: frame writes one per row, and formatting a hundred of them per frame is
#: a measurable share of the frame.
_MOVES = tuple(f"\x1b[{row};1H" for row in range(1, 1025))


def _move(index: int) -> str:
    """The absolute write that positions the caret at the start of ``index``."""
    if index < len(_MOVES):
        return _MOVES[index]
    return f"\x1b[{index + 1};1H"


@lru_cache(maxsize=16384)
def _fit(row: str, cols: int) -> str:
    """One full-width painted row; memoized because frames repeat rows.

    A quiet frame still walks every row, and ``clip``+``pad`` each measure the
    text -- twice for styled rows. The frame's rows are the same strings frame
    after frame, so the measurement is paid once per distinct row, not per
    frame. The cache is keyed on the row itself, so a theme change (which
    rewrites the escapes inside the row) misses rather than serving stale
    styling.

    Every row is also the last-resort guard against escape injection: a text
    renderer that forgot to sanitize its own input still cannot clear the
    screen or retitle the terminal. Deliberate SGR/OSC-8 styling survives. The
    guard costs nothing on a quiet frame -- it sits behind the row cache, so a
    row is checked once -- and the two regexes below answer "already clean"
    for nearly every row a renderer produces, before ``sanitize_line`` has to
    walk the string.
    """
    if not row.isprintable() and (_CONTROL_RE.search(row) or _FOREIGN_ESCAPE_RE.search(row)):
        # ``isprintable`` is one C-level scan and answers "nothing here can be
        # a control or an escape" for a plain row, which skips both regexes.
        row = ansi.sanitize_line(row)
    if not row:
        return " " * cols
    cells = ansi.width(row)
    # Both of these are the result of the clip+pad pair below, without
    # measuring the row a second time to fill it.
    if cells == cols:
        return row
    if cells < cols:
        return row + " " * (cols - cells)
    return ansi.pad(ansi.clip(row, cols), cols)


class Painter:
    def __init__(self) -> None:
        self._last: list[str] = []
        #: The rows ``_last`` was fitted from, so an untouched row can be
        #: recognised by identity instead of re-measured.
        self._source: list[str] = []
        self._rows = 0
        self._cols = 0
        self._cursor: tuple[int, int] | None = None
        #: Whether the caret is currently hidden, so visibility is a transition
        #: rather than a state re-asserted every frame. It starts hidden because
        #: ``Terminal.enter()`` hides it when it switches to the alternate
        #: screen: the first frame ends the state the terminal is already in.
        self._hidden = True

    def reset(self) -> None:
        self._last = []
        self._source = []
        self._rows = 0
        self._cols = 0
        self._cursor = None
        self._hidden = True

    def paint(self, rows: list[str], cols: int, cursor: tuple[int, int] | None = None) -> str:
        """The bytes for one frame, or ``""`` when the screen is already current."""
        height = len(rows)
        full = height != self._rows or cols != self._cols or not self._last
        body: list[str] = []
        if full:
            padded = [_fit(row, cols) for row in rows]
            for index, clipped in enumerate(padded):
                # Always emit exactly one full-width row. A separate 2K first
                # would briefly blank the line, and a screenshot (or a busy
                # terminal) catches that gap as a solid bar through the picture.
                body.append(_move(index))
                body.append(clipped)
        else:
            padded = list(self._last)
            source = self._source
            for index, row in enumerate(rows):
                # A renderer that rebuilt its rows still hands back the same
                # string objects for the rows it did not touch, and its fitted
                # form is already known. Identity is only ever true of equal
                # content, so this cannot serve a stale row.
                if row is source[index]:
                    continue
                clipped = _fit(row, cols)
                padded[index] = clipped
                if clipped != self._last[index]:
                    body.append(_move(index))
                    body.append(clipped)

        if height < self._rows and cols == self._cols:
            # The frame got shorter: the rows it no longer owns would keep
            # showing the previous frame's text. Same terminal width, so those
            # rows are still on screen and an erase-line each is enough. A
            # resize (cols changed) reflows the screen, so nothing is inferred
            # there.
            for index in range(height, self._rows):
                body.append(_move(index) + "\x1b[K")

        if cursor is not None:
            # A row is written padded to the full width, so every row write
            # leaves the cursor on that row's last cell. The caret has to be
            # placed again whenever anything was repainted -- not only when it
            # moved -- or it is dragged along with the rows and ends up sitting
            # on the last cell of the last dirty row, which is a solid block
            # over the footer's last character.
            cursor = (min(cursor[0], height - 1), min(cursor[1], max(0, cols - 1)))

        tail: list[str] = []
        if cursor is None:
            if not self._hidden:
                tail.append(_HIDE_CURSOR)
                self._hidden = True
        else:
            if self._hidden:
                tail.append(_SHOW_CURSOR)
                self._hidden = False
            if body or self._cursor != cursor:
                tail.append(f"\x1b[{cursor[0] + 1};{cursor[1] + 1}H")

        self._last = padded
        self._source = list(rows)
        self._rows = height
        self._cols = cols
        self._cursor = cursor

        if not body and not tail:
            return ""
        return _SYNC_ON + "".join(body) + "".join(tail) + _SYNC_OFF
