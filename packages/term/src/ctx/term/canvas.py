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

:func:`compose` builds the frame a painter consumes from ordered
:class:`Layer` s -- a modal over the transcript, a drawer over the sidebar --
clipping each layer at the screen edges without ever cutting a two-cell glyph
in half.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from ctx.term import ansi
from ctx.term.utility import ANSI_RE, FOREIGN_ESCAPE_RE, OSC_RE, Escape

#: DEC 2026: the terminal buffers everything between these and presents one
#: frame. Terminals that do not know the mode ignore it, per the spec.
_SYNC_ON = Escape.SYNC_ON
_SYNC_OFF = Escape.SYNC_OFF

_HIDE_CURSOR = Escape.CURSOR_HIDE
_SHOW_CURSOR = Escape.CURSOR_SHOW

#: Control characters a painted row may not carry: a newline would scroll the
#: frame, ``\r`` would move the caret. Tab is legal (it only advances), and
#: ``ESC`` is left to the escape test below.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0a-\x1a\x1c-\x1f\x7f-\x9f]")

#: ``ESC [ row ; 1 H`` for each row a full repaint can reach, built once: a
#: frame writes one per row, and formatting a hundred of them per frame is
#: a measurable share of the frame.
_MOVES = tuple(Escape.CURSOR_ROW.format(row) for row in range(1, 1025))


def _move(index: int) -> str:
    """The absolute write that positions the caret at the start of ``index``."""
    if index < len(_MOVES):
        return _MOVES[index]
    return Escape.CURSOR_ROW.format(index + 1)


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
    if not row.isprintable() and (_CONTROL_RE.search(row) or FOREIGN_ESCAPE_RE.search(row)):
        # ``isprintable`` is one C-level scan and answers "nothing here can be
        # a control or an escape" for a plain row, which skips both regexes.
        row = ansi.sanitize_line(row)
    if not row:
        return " " * cols
    cells = ansi.width_upto(row, cols)
    # Both of these are the result of the clip+pad pair below, without
    # measuring the row a second time to fill it.
    if cells == cols:
        return _sealed(row)
    if cells < cols:
        return _sealed(row) + " " * (cols - cells)
    return ansi.pad(ansi.clip(row, cols), cols)


_LINK_CLOSE = Escape.HYPERLINK_CLOSE

#: The sequences a renderer writes to close what it opened. Checking the tail
#: against these is how a row that is already closed skips the seal.
_CLOSED_TAILS = (
    Escape.RESET,
    Escape.RESET_SHORT,
    Escape.DIM_OFF,
    Escape.ITALIC_OFF,
    Escape.UNDERLINE_OFF,
    Escape.BLINK_OFF,
    Escape.REVERSE_OFF,
    Escape.HIDDEN_OFF,
    Escape.STRIKE_OFF,
    Escape.FG_DEFAULT,
    Escape.BG_DEFAULT,
)


def _sealed(row: str) -> str:
    """``row`` with the styling or hyperlink it leaves open closed off.

    A row is written at an absolute position, so an unterminated style does
    not stay on its own row: it lights every cell written after it, and an
    unterminated OSC 8 makes the rows below clickable. Only the last escape
    has to be read -- a renderer that ends its styling ends it by closing
    something -- so this is one scan from the tail, on the fitted row, once
    per distinct row rather than once per frame.
    """
    at = row.rfind(Escape.ESC)
    if at < 0:
        return row
    if row.startswith(_CLOSED_TAILS, at):
        return row
    if row.startswith(Escape.ST, at):
        # The string terminator of an OSC, not the start of a sequence: step
        # back to the ``ESC ]`` that opened it.
        at = row.rfind(Escape.ESC, 0, at)
        if at < 0:
            return row
    if row.startswith(Escape.HYPERLINK_PREFIX, at):
        # An OSC 8 with an empty URL closes the link; anything else opens one.
        if row.startswith((_LINK_CLOSE, Escape.HYPERLINK_CLOSE_BEL), at):
            return row
        return row + _LINK_CLOSE + ansi.RESET
    return row + ansi.RESET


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
                body.append(_move(index) + Escape.ERASE_LINE)

        if cursor is not None:
            if height <= 0 or cols <= 0:
                cursor = None
            else:
                # A row is written padded to the full width, so every row write
                # leaves the cursor on that row's last cell. The caret has to be
                # placed again whenever anything was repainted -- not only when
                # it moved -- or it is dragged along with the rows and ends up
                # sitting on the last cell of the last dirty row, which is a
                # solid block over the footer's last character.
                cursor = (min(cursor[0], height - 1), min(cursor[1], cols - 1))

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
                tail.append(Escape.CURSOR_POSITION.format(cursor[0] + 1, cursor[1] + 1))

        self._last = padded
        self._source = list(rows)
        self._rows = height
        self._cols = cols
        self._cursor = cursor

        if not body and not tail:
            return ""
        return _SYNC_ON + "".join(body) + "".join(tail) + _SYNC_OFF


# -- composition --------------------------------------------------------------


@dataclass(frozen=True)
class Layer:
    """Rows painted at a placement (``x``, ``y``, ``width``, ``height``).

    ``width``/``height`` default to the layer's natural size -- its widest row
    and its row count. An **opaque** layer (the default) owns its whole box:
    the blank cells it carries clear whatever sits underneath, which is what a
    modal expects. A transparent layer (``opaque=False``) paints only the cells
    whose glyph is not a space, so a badge or a corner ornament can sit on top
    of live content.
    """

    rows: Sequence[str] = ()
    x: int = 0
    y: int = 0
    width: int | None = None
    height: int | None = None
    opaque: bool = True


@dataclass(frozen=True)
class _Placed:
    rows: Sequence[str]
    x: int
    y: int
    width: int
    height: int
    opaque: bool


def compose(
    layers: Sequence[Layer], cols: int | None = None, rows: int | None = None
) -> list[str]:
    """Paint ``layers`` in order onto one frame of ``cols`` x ``rows`` cells.

    Later layers win. ``cols``/``rows`` default to the smallest frame that
    holds every layer box, so ``compose([base, modal])`` with a full-screen
    base needs no size at all. Layers are clipped at every edge: a layer
    placed partly off-screen contributes only the cells inside the frame, and
    the cell that would be half-covered of a two-cell glyph becomes a space in
    that layer rather than half a glyph on the screen.

    The rows come back exactly ``cols`` cells wide, ready for
    :meth:`Painter.paint`, which still diffs them, so a composed frame costs
    the same as a plain one.
    """
    placed = tuple(_placed(layer) for layer in layers)
    width = max(0, int(cols or 0)) if cols is not None else _span(placed, "x", "width")
    height = max(0, int(rows or 0)) if rows is not None else _span(placed, "y", "height")
    return list(_composed(placed, width, height))


@lru_cache(maxsize=16)
def _composed(placed: tuple[_Placed, ...], cols: int, rows: int) -> tuple[str, ...]:
    """The frame itself, kept for the last few layer stacks.

    Hashing the stack costs a scan of the rows; painting it costs a window per
    row per layer. A host composes the same stack again whenever something
    *else* asked for a repaint, and every row of the answer is the same string
    object it was last time, so the painter's identity check recognises them
    without re-measuring.
    """
    frame: list[str] = [" " * cols] * rows
    if cols and rows:
        for layer in placed:
            _paint(frame, layer, cols, rows)
    return tuple(frame)


def _placed(layer: Layer) -> _Placed:
    rows = tuple(layer.rows)
    width = layer.width if layer.width is not None else max(map(ansi.width, rows), default=0)
    height = layer.height if layer.height is not None else len(rows)
    return _Placed(
        rows,
        int(layer.x),
        int(layer.y),
        max(0, int(width)),
        max(0, int(height)),
        bool(layer.opaque),
    )


def _span(placed: Sequence[_Placed], start: str, size: str) -> int:
    return max((max(0, getattr(p, start)) + getattr(p, size) for p in placed), default=0)


def _paint(frame: list[str], layer: _Placed, cols: int, rows: int) -> None:
    skip_x = max(0, -layer.x)
    skip_y = max(0, -layer.y)
    x = max(0, layer.x)
    width = min(layer.width - skip_x, cols - x)
    for index in range(skip_y, layer.height):
        row = layer.y + index
        if not 0 <= row < rows:
            continue
        source = layer.rows[index] if index < len(layer.rows) else ""
        frame[row] = _paint_row(frame[row], source, x, skip_x, width, cols, layer.opaque)


@lru_cache(maxsize=8192)
def _paint_row(
    base: str, source: str, x: int, skip: int, width: int, cols: int, opaque: bool
) -> str:
    """One row of one layer over one base row.

    Memoized on the pair, so the frame a modal sits on is composed again only
    where the modal or the row underneath it actually changed -- a quiet
    composed frame then costs a dictionary lookup per row, which is what keeps
    it in the same range as a plain one.
    """
    if width <= 0:
        return base
    if opaque:
        body = ansi.pad(_window(source, skip, width), width) if source else " " * width
        if x == 0 and width >= cols:
            return body
        return _window(base, 0, x) + body + _window(base, x + width, cols - x - width)
    pieces: list[str] = []
    cursor = 0
    for start, cells, text in _runs(_window(source, skip, width)):
        left = x + start
        if left > cursor:
            pieces.append(_window(base, cursor, left - cursor))
        pieces.append(text)
        cursor = left + cells
    if cursor < cols:
        pieces.append(_window(base, cursor, cols - cursor))
    return "".join(pieces)


@lru_cache(maxsize=4096)
def _units(row: str) -> tuple[tuple[str, int], ...]:
    """One row as ``(piece, cells)`` pairs; an escape is a piece of 0 cells.

    A tab carries ``-1`` cells: how far it advances depends on the column it
    lands in, so only the walker that knows the running cell count can resolve
    it. The accounting is :func:`ctx.term.ansi.width`'s, so a window cut here
    and a row measured there never disagree.
    """
    units: list[tuple[str, int]] = []
    previous, joined = 1, False
    i, n = 0, len(row)
    while i < n:
        ch = row[i]
        if ch == Escape.ESC:
            match = OSC_RE.match(row, i) or ANSI_RE.match(row, i)
            if match:
                units.append((match.group(0), 0))
                i = match.end()
                continue
            i += 1
            continue
        if ch == "\t":
            cells, next_previous, next_joined = -1, 1, False
        elif ch == "\ufe0f":
            cells, next_previous, next_joined = (1 if previous == 1 else 0), 2, False
        elif ch == "\u200d":
            cells, next_previous, next_joined = 0, 1, True
        else:
            cells = 0 if joined else ansi.char_width(ch)
            next_previous, next_joined = (cells if cells else previous), False
        units.append((ch, cells))
        previous, joined = next_previous, next_joined
        i += 1
    return tuple(units)


@lru_cache(maxsize=8192)
def _window(row: str, start: int, width: int) -> str:
    """Cells ``[start, start + width)`` of one styled row, on glyph boundaries.

    The result is exactly ``width`` cells unless the row ends first, and it is
    self-contained: styling (and a hyperlink) still open where the window
    starts is re-opened on it and closed at its end, so it cannot colour the
    row it is spliced into. A two-cell glyph straddling either edge is dropped
    and the cell it half-covered becomes a space -- a half glyph would shift
    every cell after it and corrupt the frame.

    A tab is expanded to the spaces it advances over, measured from the start
    of ``row``: its stop is the row's, not the frame's, which is the same
    measure ``Painter`` pads the composed row by.

    Memoized because a composed frame asks for the same window of the same
    base row on every tick, and only the layers above it moved.
    """
    if width <= 0 or start < 0 or not row:
        return ""
    if Escape.ESC not in row and row.isascii() and row.isprintable():
        return row[start : start + width]
    if (
        start == 0
        and "\t" not in row
        and "\u200d" not in row
        and "\ufe0f" not in row
        and ansi.width(row) <= width
    ):
        return _sealed(row)
    out: list[str] = []
    style: list[str] = []
    link = ""
    cell = 0
    used = 0
    started = False
    skipping = False
    done = False
    pending_zwj: list[str] = []
    for piece, cells in _units(row):
        if piece.startswith(Escape.ESC):
            if piece == ansi.RESET:
                style.clear()
            elif piece.startswith(Escape.HYPERLINK_PREFIX):
                body = piece[2:-1] if piece.endswith("\x07") else piece[2:-2]
                link = piece if body[3:] else ""
            elif piece.endswith("m"):
                style.append(piece)
            if started:
                out.append(piece)
            continue
        if cells == -1:
            cells = ansi.TAB_CELLS - (cell % ansi.TAB_CELLS)
        if done and (cells or piece == "\ufe0f"):
            # The window is full, but a cluster may continue in zero-width
            # pieces (ZWJ, a joined emoji, combining marks): finishing it
            # keeps a glyph whole at the right edge instead of truncating it
            # to a different glyph. The first cell-bearing piece ends it.
            break
        if piece == "\ufe0f" and skipping:
            filler = min(cells, width - used)
            if filler > 0:
                out.append(" " * filler)
                used += filler
                if used >= width:
                    break
            cell += cells
            continue
        if piece == "\ufe0f" and not started:
            # A variation selector belongs to the glyph before it. At a cut
            # boundary that glyph is gone, so the orphan is dropped instead of
            # promoting whatever sits next to the window; the cell it counted
            # for stays a blank.
            if cell + cells <= start:
                cell += cells
                continue
            started = True
            filler = min(cells, width)
            if filler > 0:
                out.append(" " * filler)
                used = filler
                if used >= width:
                    break
            cell += cells
            skipping = True
            continue
        if not started:
            if cell + cells <= start:
                cell += cells
                continue
            started = True
            if cell < start:
                if piece == "\t":
                    # A tab that ran across the left edge still advances
                    # blanks up to its stop.
                    filler = min(cells - (start - cell), width)
                    out.append(" " * filler)
                    used = filler
                    cell += cells
                    if used >= width:
                        break
                    continue
                # The glyph straddles the left edge: its half-covered cell is
                # a space, and the glyph itself is dropped whole. Anything
                # zero-width that follows belongs to the dropped glyph, not the
                # filler space.
                filler = min(start - cell, width)
                out.append(" " * filler)
                used = filler
                cell += cells
                if used >= width:
                    break
                skipping = True
                continue
            out.append(link + "".join(style))
        if cells == 0:
            if skipping:
                continue
            if piece == "\u200d":
                # Keep a joiner only when the glyph it joins is itself kept:
                # a dangling joiner would glue the cell after the window.
                pending_zwj.append(piece)
                continue
            if pending_zwj:
                out.extend(pending_zwj)
                pending_zwj.clear()
            out.append(piece)
            continue
        pending_zwj.clear()
        if skipping:
            skipping = False
            out.append(link + "".join(style))
        room = width - used
        if cells > room:
            out.append(" " * room)
            break
        out.append(" " * cells if piece == "\t" else piece)
        used += cells
        cell += cells
        if used >= width:
            done = True
    text = "".join(out)
    if link:
        text += Escape.HYPERLINK_CLOSE
    if style:
        text += ansi.RESET
    return text


@lru_cache(maxsize=4096)
def _runs(text: str) -> list[tuple[int, int, str]]:
    """The non-blank runs of one windowed row as ``(start cell, cells, text)``.

    A transparent layer paints only these; every other cell stays the base
    row's. Each run carries the styling open where it starts and closes it, so
    a run cannot colour the base cells on either side of it.
    """
    runs: list[tuple[int, int, str]] = []
    pending: list[str] = []
    buffer: list[str] = []
    start = 0
    cells = 0
    cell = 0
    for piece, width in _units(text):
        if piece.startswith(Escape.ESC):
            pending.append(piece)
            continue
        if width == -1:
            width = ansi.TAB_CELLS - (cell % ansi.TAB_CELLS)
        if piece == "\ufe0f" and not buffer:
            cell += width
            continue
        if width == 0:
            if buffer:
                buffer.append(piece)
            continue
        if piece == " " and width == 1:
            if buffer:
                runs.append((start, cells, _closed("".join(buffer))))
                buffer = []
                cells = 0
            pending.clear()
        else:
            if not buffer:
                start = cell
            buffer.extend(pending)
            buffer.append(" " * width if piece == "\t" else piece)
            cells += width
            pending.clear()
        cell += width
    if buffer:
        runs.append((start, cells, _closed("".join(buffer))))
    return runs


def _closed(text: str) -> str:
    """``text`` with any styling it still has open closed off."""
    return text + ansi.RESET if Escape.ESC in text and not text.endswith(ansi.RESET) else text
