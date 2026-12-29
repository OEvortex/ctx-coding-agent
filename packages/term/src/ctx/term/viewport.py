"""Transcript viewport: block cache, spacing, scroll and the visible window.

A viewport owns a list of blocks — anything that can render itself to rows at a
given width — and keeps the painted window in sync with them. It caches each
block's rows against its signature so a streamed token re-renders one block
instead of the whole transcript, holds the reader's place when rows arrive
below them, and prunes the oldest blocks once a scrollback limit is reached.

The host supplies the three things that are product-specific: how much air two
blocks get (:func:`spacing`), which leading blocks are pinned (:func:`pinned`),
and the marker that stands in for what a limit dropped (:func:`fold`). Nothing
here imports the agent, the CLI, or an application's config.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Any, Protocol

from ctx.term import ansi, cache
from ctx.term import theme as _theme
from ctx.term.utility import ANY_ESCAPE_RE, Escape


class ScrollAlign(StrEnum):
    TOP = "top"
    CENTER = "center"
    BOTTOM = "bottom"


class Block(Protocol):
    """Anything the viewport can paint: a list of rows at a width."""

    kind: str

    def rows(self, width: int) -> list[str]: ...

    def parts(self) -> tuple[Any, ...]: ...

    def cacheable(self) -> bool: ...

    def signature(self) -> tuple | int: ...


class Fold(Protocol):
    """The marker a pruned viewport inserts in place of what it dropped."""

    dropped: int


#: Blank rows vx leaves between two blocks, given the previous and next kind.
Spacing = Callable[[str | None, str], int]
#: Whether a leading block is pinned above the scrolling tail.
Pinned = Callable[[Any], bool]
#: Build the marker for ``dropped`` rows, or ``None`` for no marker.
MakeFold = Callable[[int], Any]


@dataclass
class _CachedRows:
    """One block's rendered rows, and what they were rendered from."""

    block: Block
    width: int
    generation: int
    signature: tuple | int
    rows: list[str]


class _Page:
    """Screenful scrolling for a viewport: ``vp.scroll.page.up()`` / ``.down()``."""

    def __init__(self, owner: Viewport) -> None:
        self._owner = owner

    def up(self, width: int | None = None, height: int | None = None) -> None:
        """Scroll back one screenful (``height - 2`` rows)."""
        self._owner._page(1, width, height)

    def down(self, width: int | None = None, height: int | None = None) -> None:
        """Scroll toward the tail one screenful."""
        self._owner._page(-1, width, height)


class Scroll(int):
    """A viewport's scroll offset: an int with methods on it.

    ``viewport.scroll`` reads, compares, and assigns like the plain int it
    is (rows back from the tail; 0 = tail on screen). Scrolling happens
    here: ``viewport.scroll.up()`` (into history), ``.down()`` (toward the
    tail), ``.by(delta)``, ``.page.up()``, ``.page.down()``, ``.bottom()``.
    Dimensions come from the last ``visible()`` call when not passed.
    """

    _owner: Viewport

    def __new__(cls, owner: Viewport, value: int = 0) -> Scroll:
        obj = super().__new__(cls, int(value))
        obj._owner = owner
        return obj

    def up(self, amount: int = 1, width: int | None = None, height: int | None = None) -> None:
        """Scroll ``amount`` rows back into history."""
        self._owner._scroll_by(int(amount), width, height)

    def down(self, amount: int = 1, width: int | None = None, height: int | None = None) -> None:
        """Scroll ``amount`` rows toward the tail."""
        self._owner._scroll_by(-int(amount), width, height)

    def by(self, delta: int, width: int | None = None, height: int | None = None) -> None:
        """Scroll by ``delta`` rows (positive = back into history)."""
        self._owner._scroll_by(delta, width, height)

    @property
    def page(self) -> _Page:
        """Screenful scrolling: ``viewport.scroll.page.up()`` / ``.down()``."""
        return _Page(self._owner)

    def bottom(self) -> None:
        """Return to the tail and clear the new-rows counter."""
        self._owner._bottom()


@lru_cache(maxsize=4096)
def _glyph_spans(plain: str) -> tuple[tuple[int, int, int, int], ...]:
    """Each drawn glyph as ``(start, end, cell, cells)`` in plain text.

    A glyph is what a terminal moves the cursor for: a wide character, a base
    plus its combining marks, an emoji with its variation selector and ZWJ
    joiners. Cell columns follow :func:`ctx.term.ansi.width` exactly, so a
    slice by cells and a highlight by cells agree.

    Memoized on the plain row: a selection or a search re-measures the same
    rows on every frame of a drag, and the walk is the expensive half.
    """
    spans: list[tuple[int, int, int, int]] = []
    cell = 0
    glyph_cells = 0
    start = 0
    joined = False
    i = 0
    n = len(plain)
    while i < n:
        ch = plain[i]
        if ch == "\ufe0f":
            # Emoji presentation widens the glyph before it.
            if glyph_cells == 1:
                glyph_cells = 2
            joined = False
            i += 1
            continue
        if ch == "\u200d":
            # A joiner glues the next glyph onto this one: it shares its cells.
            joined = True
            i += 1
            continue
        if ch == "\t":
            cells = ansi.TAB_CELLS - ((cell + glyph_cells) % ansi.TAB_CELLS)
            joined = False
        else:
            cells = 0 if joined else ansi.char_width(ch)
            joined = False
        if not cells:
            i += 1
            continue
        if glyph_cells:
            spans.append((start, i, cell, glyph_cells))
            cell += glyph_cells
        start, glyph_cells = i, cells
        i += 1
    if glyph_cells:
        spans.append((start, n, cell, glyph_cells))
    return tuple(spans)


def _cells_text(plain: str, low: int, high: int) -> str:
    """The text of ``plain`` whose glyphs start in cells ``[low, high)``.

    A glyph is taken whole, so a wide character on an edge is either inside
    the slice or outside it, never cut down the middle.
    """
    if high <= low:
        return ""
    parts = [
        plain[start:end] for start, end, cell, _cells in _glyph_spans(plain) if low <= cell < high
    ]
    return "".join(parts)


#: Every style a row heading can carry: the overlay reads these off the SGR it
#: copies through, so it knows what is already lit on a cell.
_ATTR_ON = {1: "bold", 4: "underline", 7: "reverse"}
_ATTR_OFF = {22: ("bold",), 24: ("underline",), 27: ("reverse",)}

#: The selection stack: reverse video, and bold+underline on a cell that is
#: already reversed (a search hit, a diff row, a title bar).
SELECTION_STYLES: tuple[tuple[str, str], ...] = (
    (ansi.REVERSE, ansi.REVERSE_OFF),
    (ansi.BOLD + ansi.UNDERLINE, ansi.DIM_OFF + ansi.UNDERLINE_OFF),
)
#: With colour off the selection falls back to underline, which every terminal
#: still draws (``NO_COLOR`` suppresses colour, not attributes).
SELECTION_PLAIN: tuple[tuple[str, str], ...] = ((ansi.UNDERLINE, ansi.UNDERLINE_OFF),)
#: The match stack, layered under a selection: reverse, then underline when the
#: cell is already reversed.
MATCH_STYLES: tuple[tuple[str, str], ...] = (
    (ansi.REVERSE, ansi.REVERSE_OFF),
    (ansi.UNDERLINE, ansi.UNDERLINE_OFF),
)
#: With colour off a match is bold, so it still reads inside an underlined
#: selection.
MATCH_PLAIN: tuple[tuple[str, str], ...] = ((ansi.BOLD, ansi.DIM_OFF),)


def _sgr_attrs(sequence: str) -> set[str]:
    """The style attributes an SGR sequence turns on (colours ignored)."""
    if not sequence.startswith(Escape.CSI) or not sequence.endswith("m"):
        return set()
    attrs: set[str] = set()
    for part in sequence[2:-1].replace(":", ";").split(";"):
        if part.isdigit() and int(part) in _ATTR_ON:
            attrs.add(_ATTR_ON[int(part)])
    return attrs


def _apply_sgr(active: set[str], sequence: str) -> None:
    """Fold one SGR sequence into the set of attributes lit on the next cell."""
    if not sequence.startswith(Escape.CSI) or not sequence.endswith("m"):
        return
    codes = sequence[2:-1].replace(":", ";").split(";")
    for part in codes:
        if part and not part.isdigit():
            continue
        code = int(part or 0)
        if code == 0:
            active.clear()
        elif code in _ATTR_ON:
            active.add(_ATTR_ON[code])
        elif code in _ATTR_OFF:
            active.difference_update(_ATTR_OFF[code])


def _pick(styles: Sequence[tuple[str, str]], active: set[str]) -> tuple[str, str]:
    """The first style whose attributes are not all lit here, else the last."""
    for on, off in styles:
        if not _sgr_attrs(on) <= active:
            return on, off
    return styles[-1]


def _overlay(
    text: str, spans: Sequence[tuple[int, int]], styles: Sequence[tuple[str, str]]
) -> str:
    """``_overlay_cached``, with the unhashable caller arguments normalized."""
    if not spans or not styles:
        return text
    return _overlay_cached(text, tuple(spans), tuple(styles))


@lru_cache(maxsize=4096)
def _overlay_cached(
    text: str, spans: tuple[tuple[int, int], ...], styles: tuple[tuple[str, str], ...]
) -> str:
    """Lay ``styles`` over the glyphs of a styled row whose start cell is in a span.

    A glyph is covered when its first cell falls in ``[low, high)``, so a wide
    character is either in or out and the row never changes width. Styles are
    tried in order and the first one whose attributes are not already lit on
    that cell wins, which is what lets two highlights compose: a selection laid
    over a search hit goes bold+underline because the hit already reversed the
    cell, and a hit laid over a selection still shows because reverse is
    already on and underline is not. Escapes are copied through untouched.
    """
    plain = ansi.strip_ansi(text)
    if not plain:
        return text
    glyphs = _glyph_spans(plain)
    covered = bytearray(len(plain))
    touched = False
    # One sweep over the row's glyphs for the whole span set, not one per
    # span: a row with twenty search hits used to walk it twenty times.
    for low, high in sorted(spans):
        if high <= low:
            continue
        for start, end, cell, _cells in glyphs:
            if cell >= high:
                break
            if cell >= low:
                covered[start:end] = b"\x01" * (end - start)
                touched = True
    if not touched:
        return text
    out: list[str] = []
    base: set[str] = set()
    layer: tuple[str, str] | None = None
    picked_at: set[str] = set()
    index = plain_index = 0
    while index < len(text):
        if text[index] == Escape.ESC:
            match = ANY_ESCAPE_RE.match(text, index)
            if match:
                sequence = match.group(0)
                out.append(sequence)
                _apply_sgr(base, sequence)
                index = match.end()
                continue
        want = bool(covered[plain_index]) if plain_index < len(covered) else False
        if want:
            if layer is None or base != picked_at:
                # Chosen once per run of equally-lit cells, from what the row
                # itself lit: re-picking per glyph would flip between the
                # stack's styles, and ignoring the row's own SGR would hide the
                # layer inside text that is already reversed.
                choice = _pick(styles, base)
                picked_at = set(base)
                if choice != layer:
                    if layer is not None:
                        out.append(layer[1])
                    out.append(choice[0])
                    layer = choice
        elif layer is not None:
            out.append(layer[1])
            layer = None
        out.append(text[index])
        index += 1
        plain_index += 1
    if layer is not None:
        out.append(layer[1])
    return "".join(out)


class SelectionSource(Protocol):
    """What :class:`Selection` asks of whatever it selects over.

    A :class:`Viewport` answers these from the window it painted; the
    plain-rows target behind :meth:`Selection.for_rows` answers them with
    identity coordinates. Both are internal seams, not a host-facing API.
    """

    _rows: list[str]
    _width: int
    _view_size: tuple[int, int] | None

    def _row_at(self, doc_row: int) -> tuple[Block | None, int] | None: ...

    @property
    def _window(self) -> list[int | None]: ...

    def doc_point(self, row: int, col: int) -> tuple[int, int] | None: ...

    def _nearest_point(self, row: int, col: int) -> tuple[int, int] | None: ...


class _Rows:
    """Plain painted rows as a selection target: screen coords are row indices.

    A pane painted from a host's own rows -- a markdown reply, a diff, a table
    -- has no viewport under it, so there is no window to map through: what is
    painted on row ``n`` is row ``n`` of the transcript.
    """

    def __init__(self, rows: list[str]) -> None:
        self._rows = rows
        self._view_size: tuple[int, int] | None = (0, 0)
        self._width = 0

    def _row_at(self, doc_row: int) -> tuple[Block | None, int] | None:
        #: Rows have no block or wrap structure, so a boundary is a newline.
        return None

    @property
    def _window(self) -> list[int | None]:
        return list(range(len(self._rows)))

    def doc_point(self, row: int, col: int) -> tuple[int, int] | None:
        if row < 0 or col < 0 or row >= len(self._rows):
            return None
        return row, min(col, ansi.width(self._rows[row]))

    def _nearest_point(self, row: int, col: int) -> tuple[int, int] | None:
        """A drag past an edge still means "through here", as on a viewport."""
        if not self._rows:
            return None
        last = len(self._rows) - 1
        if row < 0:
            return 0, 0
        if row > last:
            return last, ansi.width(self._rows[last])
        return row, min(max(0, int(col)), ansi.width(self._rows[row]))


class Selection:
    """A text selection over a viewport's transcript.

    ``begin`` and ``extend_to`` take the coordinates a mouse event carries --
    a row and column in the visible transcript -- and settle them into
    transcript coordinates at once, so scrolling afterwards moves the window
    under the selection instead of dragging the selection off its text. A
    click with no drag is not a selection: ``active`` is false and
    ``selected_text()`` is empty until the corner is dragged away.

    :meth:`for_rows` builds the same object over a plain list of painted rows,
    for a pane that has no viewport under it.
    """

    def __init__(
        self, owner: SelectionSource, *, styles: Sequence[tuple[str, str]] | None = None
    ) -> None:
        self._owner = owner
        self._anchor: tuple[int, int] | None = None
        self._cursor: tuple[int, int] | None = None
        #: ``(on, off)`` SGR pairs tried in order, first not-already-lit wins.
        #: ``None`` picks the defaults for the terminal's colour mode.
        self.styles = styles

    @classmethod
    def for_rows(
        cls, rows: list[str], *, styles: Sequence[tuple[str, str]] | None = None
    ) -> Selection:
        """A selection over plain rows, with no viewport behind it.

        ``begin`` and ``extend_to`` take the row and cell indices a host
        painted, so a pane that draws from its own list of rows selects text
        without building a throwaway viewport: ``highlight`` hands the same
        rows back with the selection lit and ``selected_text`` copies it.

        The list is read live, so a host that reuses one list (``rows[:] =
        new``) keeps the selection object across frames; rows carry no block
        or wrap structure, so every boundary copies as a newline.
        """
        return cls(_Rows(rows), styles=styles)

    def __repr__(self) -> str:
        return f"Selection(anchor={self._anchor!r}, cursor={self._cursor!r})"

    @property
    def active(self) -> bool:
        """Whether a selection covers any text."""
        return (
            self._anchor is not None and self._cursor is not None and self._anchor != self._cursor
        )

    @property
    def anchor(self) -> tuple[int, int] | None:
        """The ``(doc_row, cell)`` the drag started at."""
        return self._anchor

    @property
    def cursor(self) -> tuple[int, int] | None:
        """The ``(doc_row, cell)`` the drag has reached."""
        return self._cursor

    @property
    def span(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        """``(start, end)`` in transcript order, whichever way the drag went."""
        if self._anchor is None or self._cursor is None:
            return None
        return (
            (self._anchor, self._cursor)
            if self._anchor <= self._cursor
            else (self._cursor, self._anchor)
        )

    def begin(self, row: int, col: int) -> bool:
        """Start a selection at a visible cell; False when nothing is there."""
        if self._owner._view_size is None:
            raise ValueError("pass width/height or call visible() first")
        point = self._owner.doc_point(row, col)
        if point is None:
            return False
        self._anchor = self._cursor = point
        return True

    def extend_to(self, row: int, col: int) -> bool:
        """Drag the far corner to a visible cell; False before a ``begin``."""
        if self._anchor is None:
            return False
        if self._owner._view_size is None:
            raise ValueError("pass width/height or call visible() first")
        point = self._owner.doc_point(row, col) or self._owner._nearest_point(row, col)
        if point is None:
            return False
        self._cursor = point
        return True

    def to(self, row: int, col: int) -> bool:
        """``extend_to`` under the name a drag handler likes."""
        return self.extend_to(row, col)

    def clear(self) -> None:
        """Drop the selection."""
        self._anchor = self._cursor = None

    def selected_text(self) -> str:
        """The selected text, plain and ready for the clipboard.

        Styling is stripped, a wide glyph on an edge comes whole, trailing
        blanks are trimmed, and a row that soft-wrapped into the next is
        joined without a newline so a copy reads as the paragraph it was.
        """
        span = self.span
        if span is None or not self.active:
            return ""
        (start_row, start_col), (end_row, end_col) = span
        rows = self._owner._rows
        row_at = self._owner._row_at
        cols = self._owner._width
        start_row = max(0, start_row)
        end_row = min(len(rows) - 1, end_row)
        if start_row > end_row:
            return ""
        pieces: list[str] = []
        previous_plain = ""
        for doc in range(start_row, end_row + 1):
            line = ansi.strip_ansi(rows[doc])
            line_width = ansi.width(line)
            low = start_col if doc == start_row else 0
            high = end_col if doc == end_row else line_width + 1
            if low <= 0 and high > line_width:
                piece = line.rstrip()
            else:
                piece = _cells_text(line, low, high).rstrip()
            if pieces:
                # The rows arrive styled and the join needs their plain text:
                # pass the line this loop already stripped rather than letting
                # the join strip both rows of every boundary a second time.
                join = _join_between(previous_plain, line, row_at, doc - 1, doc, cols)
                if join != "\n":
                    # A wrapped continuation keeps its own indent in front of
                    # the text; the join is the separator, so the indent goes.
                    piece = piece.lstrip()
                pieces.append(join)
            pieces.append(piece)
            previous_plain = line
        return "".join(pieces).rstrip()

    def highlight(self, rows: list[str]) -> list[str]:
        """Overlay the selection on rows about to be painted.

        Accepts the visible rows from :meth:`Viewport.visible` or the whole
        transcript from :meth:`Viewport.lines`; the selection is mapped in
        transcript coordinates either way, so a window that scrolled since
        the drag still highlights the text that was selected.

        The overlay is a style stack, not a single escape: reverse video where
        the cell is plain, bold+underline where it is already reversed, so a
        search hit or a reversed row keeps its highlight and the selection
        still shows at the edge. ``styles`` overrides the stack.
        """
        span = self.span
        if span is None or not self.active:
            return rows
        owner = self._owner
        if len(rows) == len(owner._rows):
            where: list[int | None] = list(range(len(rows)))
        elif len(rows) == len(owner._window):
            where = owner._window
        else:
            return rows
        styles = self.styles
        if styles is None:
            styles = SELECTION_STYLES if _theme.color_enabled() else SELECTION_PLAIN
        (start_row, start_col), (end_row, end_col) = span
        out = list(rows)
        for screen, doc in enumerate(where):
            if doc is None or doc < start_row or doc > end_row:
                continue
            width = ansi.width(rows[screen])
            low = start_col if doc == start_row else 0
            high = end_col if doc == end_row else width + 1
            if low <= 0 and high > width and Escape.CSI not in rows[screen]:
                # The whole row is selected on plain text: no cell walk needed.
                out[screen] = f"{styles[0][0]}{rows[screen]}{styles[0][1]}"
            else:
                out[screen] = _overlay(rows[screen], [(low, high)], styles)
        return out


#: The box-drawing block, where a frame's edges live.
_BOX_DRAWING = range(0x2500, 0x2580)


def _edge(line: str, end: int) -> bool:
    """Whether a row starts (``end=0``) or ends (``end=1``) on a drawn edge."""
    text = line.lstrip() if end == 0 else line.rstrip()
    if not text:
        return False
    return ord(text[0] if end == 0 else text[-1]) in _BOX_DRAWING


def _soft_wrapped(previous: str, following: str, cols: int) -> bool:
    """Whether ``following`` is where a wrapped row of ``previous`` continues.

    Rows carry no wrap flag, so geometry has to say it: a row that filled the
    width was cut at the edge, and a shorter one was cut only if the first
    word of the next row would not have fitted beside it. A row that ended
    with room to spare held a line of its own, which is a newline.
    """
    if cols <= 0 or not following.strip():
        return False
    used = ansi.width(previous)
    if used >= cols:
        return True
    head = following.lstrip().split(" ", 1)[0]
    return used + 1 + ansi.width(head) > cols


def _join_between(
    before_plain: str,
    after_plain: str,
    row_at: Callable[[int], tuple[Block | None, int] | None],
    previous: int,
    current: int,
    cols: int,
) -> str:
    """What belongs between two selected transcript rows: ``""``, ``" "`` or a newline.

    ``before_plain`` and ``after_plain`` are those two rows with their styling
    already stripped.

    A soft wrap gets no newline, so a copy reads as the paragraph it was. The
    renderer drops the space it broke at, so a break between two single-cell
    glyphs gets that space back; a wide glyph on either edge is a break with
    no space to keep (CJK prose carries none), which also keeps an emoji or a
    hard-split token from being torn apart by an invented one.
    """
    if previous < 0 or cols <= 0:
        return "\n"
    before, after = row_at(previous), row_at(current)
    if before is None or after is None:
        return "\n"
    if before[0] is None or before[0] is not after[0] or after[1] != before[1] + 1:
        return "\n"
    if _edge(before_plain, 1) or _edge(after_plain, 0):
        # A border drawn box to box is a frame, not a wrap: a code fence, a
        # card, a table. Gluing a line of text onto it copies the frame.
        return "\n"
    if not _soft_wrapped(before_plain, after_plain, cols):
        return "\n"
    if not any(ch.isspace() for ch in before_plain):
        # A row with no gap in it was cut inside one token -- how a long URL,
        # path or hash wraps. A space there would make the copy unusable.
        return ""
    trimmed = before_plain.rstrip()
    head = after_plain.lstrip()
    if not trimmed or not head:
        return ""
    if len(trimmed) != len(before_plain):
        # The space the wrap broke at is already the last cell of the row.
        return ""
    if ansi.char_width(trimmed[-1]) != 1 or ansi.char_width(head[0]) != 1:
        # A wide glyph or an emoji edge: the break carried no space.
        return ""
    return " "


@lru_cache(maxsize=32768)
def _row_matches(row: str, needle: str) -> tuple[tuple[int, int], ...]:
    """Where ``needle`` (already lowercased) occurs in *row*'s plain text.

    Memoized per row: a search re-runs on every rebuild -- every streamed
    token -- and stripping and lower-casing the whole transcript each time
    was what made a search on a long transcript cost milliseconds a frame.
    The key is the row itself, so an edited row is a miss, never a stale hit.
    """
    plain = ansi.strip_ansi(row).lower()
    out: list[tuple[int, int]] = []
    start = 0
    step = max(1, len(needle))
    while True:
        found = plain.find(needle, start)
        if found < 0:
            return tuple(out)
        out.append((found, found + len(needle)))
        start = found + step


class Viewport:
    """Blocks, their rows, and the window the terminal shows.

    The transcript is kept whole unless a scrollback limit says otherwise: the
    host owns the scrollback (the alternate screen has none of the terminal's),
    so bounding it is a preference, the way tmux's ``history-limit`` bounds a
    pane.
    """

    def __init__(
        self,
        *,
        spacing: Spacing | None = None,
        pinned: Pinned | None = None,
        fold: MakeFold | None = None,
    ) -> None:
        self.blocks: list[Block] = []
        self.scroll: Scroll = Scroll(self, 0)
        #: Rows to keep; 0 keeps every block.
        self.history_rows = 0
        #: Rows the limit has dropped so far, and where its marker sits.
        self.dropped_rows = 0
        self.fold: Fold | None = None
        self._spacing: Spacing = spacing or (lambda previous, kind: 0)
        self._pinned: Pinned = pinned or (lambda block: False)
        self._make_fold: MakeFold | None = fold
        #: Last (width, height) from visible()/scroll calls, for scroll.up() etc.
        self._view_size: tuple[int, int] | None = None
        self._width = 0
        self._rows: list[str] = []
        #: Rendered rows per block, keyed by ``id()`` and validated by identity:
        #: an id can be reused once its block is dropped.
        self._cache: dict[int, _CachedRows] = {}
        self._dirty = True
        self._pinned_rows = 2
        #: ``scroll == 0`` means the tail is on screen. Scrolling up sets this
        #: false; new rows then count up instead of yanking the window down.
        self.follow = True
        self.unseen = 0
        #: Incremental search (ctrl+f): (row, start, end) spans into the rows.
        self.search = ""
        self.search_matches: list[tuple[int, int, int]] = []
        self.search_index = 0
        #: Full-transcript row behind each visible row, for highlighting.
        self._window: list[int | None] = []
        #: The (width, height) and scroll offset the window was mapped at.
        self._window_size: tuple[int, int] | None = None
        self._window_scroll = 0
        #: The text selection, in transcript coordinates.
        self.selection = Selection(self)
        #: ``(on, off)`` SGR pairs for search hits; ``None`` uses the defaults
        #: for the terminal's colour mode (reverse, or underline on a reversed
        #: cell; bold with colour off).
        self.match_styles: Sequence[tuple[str, str]] | None = None
        #: The block behind each run of transcript rows: ``(first_row, block,
        #: local_start)``. A block's rows are contiguous, so one entry per
        #: block -- plus one per spacing gap, with ``block`` None -- answers
        #: "which block is at this row" without a tuple per row, which used
        #: to be most of the cost of a rebuild on a long transcript.
        self._segments: list[tuple[int, Block | None, int]] = []
        #: ``_segments``' first and one-past-last rows, for ``_row_at``: the
        #: bisect finds the run and the ends bound it, so a row past the
        #: transcript is answered without asking the row list its length.
        self._segment_starts: list[int] = []
        self._segment_ends: list[int] = []

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "scroll":
            value = Scroll(self, int(value))
        object.__setattr__(self, name, value)

    # -- content -----------------------------------------------------------

    def add(self, block: Block) -> None:
        """Append a block, keeping the reader's place if they scrolled up.

        Resetting the scroll here would yank the view back to the tail every
        time a token or a tool call arrived, which makes reading scrollback
        impossible while a turn is running. ``_rebuild`` moves the anchor by
        the new rows instead, so the visible text does not shift.
        """
        self.blocks.append(block)
        self._dirty = True

    def remove(self, block: Block) -> bool:
        """Drop one block by identity; True when it was still there.

        A block is replaced and dismissed while the transcript keeps growing
        under it, so it cannot assume it is the tail. Identity, not equality:
        two blocks read the same, and the one that goes is the one on screen.
        """
        for index, existing in enumerate(self.blocks):
            if existing is block:
                del self.blocks[index]
                self._cache.pop(id(block), None)
                self._dirty = True
                return True
        return False

    def clear(self) -> None:
        self.blocks.clear()
        self._rows = []
        self._cache.clear()
        self.scroll = Scroll(self, 0)
        self.dropped_rows = 0
        self.fold = None
        self._dirty = False
        self.follow = True
        self.unseen = 0
        self.search = ""
        self.search_matches = []
        self.search_index = 0
        self._window = []
        self._window_size = None
        self._window_scroll = 0
        self._segments = []
        self._segment_starts = []
        self._segment_ends = []
        self.selection.clear()

    def limit_history(self, rows: int) -> None:
        """Bound the transcript to ``rows`` of scrollback; 0 keeps everything."""
        self.history_rows = max(0, rows)
        self._dirty = True

    def touch(self) -> None:
        self._dirty = True

    def invalidate(self) -> None:
        """Re-render every block, for a change no block's fields record.

        The theme and any global expansion a block reads while drawing are not
        part of its fields, so a repaint that kept their cached rows would show
        them in a state the user already left. The generation bump makes every
        entry a miss; a plain ``touch()`` only rebuilds the window from the
        cache.
        """
        cache.bump_generation()
        self._dirty = True

    def tail(self) -> Block | None:
        return self.blocks[-1] if self.blocks else None

    # -- measurement -------------------------------------------------------

    def _build(
        self, width: int
    ) -> tuple[list[str], list[int], list[tuple[int, Block | None, int]]]:
        """Rows, and how many rows each block (plus its gap) took.

        Rows are reused from the cache while the block's signature, the width
        and the paint generation all still match, so a streamed token re-renders
        one block instead of the whole transcript: the same deal a ratatui or
        Textual widget gets from its own buffer.
        """
        rows: list[str] = []
        segments: list[tuple[int, Block | None, int]] = []
        heights: list[int] = []
        previous: str | None = None
        generation = cache.generation()
        live: set[int] = set()
        cacheable = 0
        for block in self.blocks:
            key = id(block)
            live.add(key)
            cached = block.cacheable()
            cacheable += 1 if cached else 0
            signature = block.signature()
            entry = self._cache.get(key)
            if (
                cached
                and entry is not None
                and entry.block is block
                and entry.width == width
                and entry.generation == generation
                and entry.signature == signature
            ):
                block_rows = entry.rows
            else:
                block_rows = block.rows(width)
                if cached:
                    self._cache[key] = _CachedRows(block, width, generation, signature, block_rows)
                else:
                    self._cache.pop(key, None)
            if not block_rows:
                heights.append(0)
                continue
            gap = self._spacing(previous, block.kind)
            heights.append(gap + len(block_rows))
            for _ in range(gap):
                segments.append((len(rows), None, -1))
                rows.append("")
            segments.append((len(rows), block, 0))
            rows.extend(block_rows)
            previous = block.kind
        if len(self._cache) != cacheable:
            # Blocks that left (a prune, a replaced block) take their rows with
            # them; the sweep is rare enough to be free when it is a no-op.
            self._cache = {key: entry for key, entry in self._cache.items() if key in live}
        return rows, heights, segments

    def _rebuild(self, width: int) -> None:
        rows, heights, segments = self._build(width)
        dropped = 0
        if self.history_rows and len(rows) > self.history_rows:
            # The fold marker is added by the prune, so it has to fit too.
            excess = len(rows) - self.history_rows + (0 if self.fold is not None else 2)
            dropped = self._prune(width, excess, heights)
            if dropped:
                rows, _, segments = self._build(width)
        reflowed = width != self._width
        # Rows appended below the window are what moves the reader's text down;
        # rows dropped above it shift every index but not what is on screen, so
        # they are added back rather than counted as growth.
        grown = len(rows) - len(self._rows) + dropped
        if not self.follow and not reflowed:
            # Hold the reader's place: rows appended below the window would
            # otherwise slide the text they are looking at out from under them.
            self.scroll = Scroll(self, max(0, self.scroll + grown))
            self.unseen += max(0, grown)
        self._rows = rows
        self._segments = segments
        starts = [start for start, _block, _local in segments]
        self._segment_starts = starts
        self._segment_ends = [*starts[1:], len(rows)]
        self._width = width
        self._dirty = False
        self._find_matches()

    def _row_at(self, doc_row: int) -> tuple[Block | None, int] | None:
        """The block and its local row for a full-transcript row, if any.

        A spacing gap, a row past the end and the marker standing in for
        pruned blocks answer ``None``.
        """
        if doc_row < 0:
            return None
        index = bisect_right(self._segment_starts, doc_row) - 1
        if index < 0 or doc_row >= self._segment_ends[index]:
            return None
        start, block, local = self._segments[index]
        if block is None:
            return None
        return block, local + doc_row - start

    def block_row_at(self, doc_row: int) -> tuple[Block | None, int] | None:
        """The block and its local row for a full-transcript row, if any."""
        return self._row_at(doc_row)

    def _first_droppable(self) -> int:
        """Index of the first block the limit may drop.

        Leading pinned blocks and the fold marker that stands in for what was
        dropped are part of the frame, so pruning starts after them.
        """
        index = 0
        while index < len(self.blocks) and self._pinned(self.blocks[index]):
            index += 1
        if self.fold is not None and index < len(self.blocks) and self.blocks[index] is self.fold:
            index += 1
        return index

    def _prune(self, width: int, excess: int, heights: list[int]) -> int:
        """Drop the oldest blocks until ``excess`` rows are gone; rows dropped."""
        start = self._first_droppable()
        # The tail stays: it is where the running turn draws.
        cut = start
        removed_rows = 0
        while cut < len(self.blocks) - 1 and removed_rows < excess:
            removed_rows += heights[cut]
            cut += 1
        if cut == start:
            return 0
        for block in self.blocks[start:cut]:
            self._cache.pop(id(block), None)
        del self.blocks[start:cut]
        self.dropped_rows += removed_rows
        if self._make_fold is not None:
            if self.fold is None:
                self.fold = self._make_fold(self.dropped_rows)
                self.blocks.insert(start, self.fold)
            else:
                self.fold.dropped = self.dropped_rows
        return removed_rows

    def lines(self, width: int) -> list[str]:
        if self._dirty or width != self._width:
            self._rebuild(width)
        return self._rows

    def total(self, width: int) -> int:
        return len(self.lines(width))

    # -- search ------------------------------------------------------------

    def _find_matches(self) -> None:
        query = self.search.strip()
        self.search_matches = []
        if query:
            needle = query.lower()
            matches = self.search_matches
            for row_index, row in enumerate(self._rows):
                for start, end in _row_matches(row, needle):
                    matches.append((row_index, start, end))
        self.search_index = min(self.search_index, max(0, len(self.search_matches) - 1))

    def set_search(self, query: str, width: int) -> None:
        self.search = query
        self.search_index = 0
        self.lines(width)  # a fresh query must see the current rows
        self._find_matches()

    def search_next(self, delta: int, width: int, height: int) -> tuple[int, int, int] | None:
        """Cycle matches (``n``/``N``) and bring the current one into view."""
        self._view_size = (width, height)
        if not self.search_matches:
            return None
        self.search_index = (self.search_index + delta) % len(self.search_matches)
        match = self.search_matches[self.search_index]
        total = self.total(width)
        _pinned, tail_space, max_scroll = self._view_geometry(height, total)
        end = min(total, match[0] + max(1, tail_space // 2) + 1)
        self.scroll = Scroll(self, max(0, min(max_scroll, total - end)))
        self._set_follow()
        return match

    def highlight(self, rows: list[str]) -> list[str]:
        """Mark the search matches currently on screen.

        Reverse video where the cell is plain, underline where it is already
        reversed (a selection, a reversed row), so a hit stays visible either
        way. ``match_styles`` overrides the stack; it is also what
        :meth:`highlights` composes with the selection.
        """
        if not self.search_matches or len(self._window) != len(rows):
            return rows
        where = {full: vis for vis, full in enumerate(self._window) if full is not None}
        spans: dict[int, list[tuple[int, int]]] = {}
        for row_index, start, end in self.search_matches:
            visible_index = where.get(row_index)
            if visible_index is not None:
                # The match is stored in character offsets (a plain-text
                # search); the overlay works in cells, which differ once a
                # wide glyph is in front of it.
                plain = ansi.strip_ansi(rows[visible_index])
                spans.setdefault(visible_index, []).append(
                    (ansi.width(plain[:start]), ansi.width(plain[:end]))
                )
        styles = self.match_styles
        if styles is None:
            styles = MATCH_STYLES if _theme.color_enabled() else MATCH_PLAIN
        return [
            _overlay(row, spans[index], styles) if index in spans else row
            for index, row in enumerate(rows)
        ]

    def highlights(self, rows: list[str]) -> list[str]:
        """Search hits and then the selection, so both stay visible.

        The order matters: the match layer paints first and the selection
        reads what is already lit, so a hit inside the selection keeps its
        reverse and the selection adds underline over it. Rows are the ones
        :meth:`visible` returned.
        """
        return self.selection.highlight(self.highlight(rows))

    # -- window ------------------------------------------------------------

    def _paint(self, width: int, height: int) -> tuple[list[str], list[int | None]]:
        """The body rows on screen, and the transcript row behind each.

        One pass serves both the paint (:meth:`visible`) and every coordinate
        question (:meth:`hit_test`, :meth:`doc_point`), so what a click lands
        on is by construction what the last frame drew.
        """
        height = max(1, height)
        self._view_size = (width, height)
        rows = self.lines(width)
        body = max(1, height - 1)  # keep one blank row as the footer gap
        window: list[str]
        where: list[int | None]

        if len(rows) <= body:
            window = list(rows)
            where = list(range(len(rows)))
            window += [""] * (body - len(rows))
            where += [None] * (body - len(rows))
        else:
            pinned, tail_space, max_scroll = self._view_geometry(height, len(rows))
            self.scroll = Scroll(self, max(0, min(self.scroll, max_scroll)))
            if self.scroll == 0 and not self.follow:
                self._set_follow()
            end = len(rows) - self.scroll
            start = max(pinned, end - tail_space)
            window = list(rows[:pinned]) + list(rows[start:end])
            window = window[:body]
            where = []
            where.extend(range(pinned))
            where.extend(range(start, start + len(window) - pinned))
            where = where[:body]
            window += [""] * (body - len(window))
            where += [None] * (body - len(window))
        self._window = [*where, None]
        self._window_size = (width, height)
        self._window_scroll = int(self.scroll)
        return window, where

    def visible(self, width: int, height: int) -> list[str]:
        """Exactly ``height`` rows for the transcript area.

        Content is top-aligned (the transcript grows downward from the pinned
        head), the last row stays blank as the idle gap above the divider, and
        once content overflows the pinned blocks stay above the scrolling tail.
        """
        window, _ = self._paint(width, height)
        return [*window, ""]

    @property
    def window(self) -> tuple[int | None, ...]:
        """The transcript row behind each visible row; ``None`` for blanks.

        This is the mapping a mouse handler needs and used to dig out of
        ``_window``: ``window[row]`` is the full-transcript row painted at
        that screen row, or ``None`` for padding, the footer gap and spacing
        between blocks.
        """
        return tuple(self._window)

    def doc_row(self, row: int) -> int | None:
        """The transcript row painted at visible ``row``, if anything."""
        if 0 <= row < len(self._window):
            return self._window[row]
        return None

    def _sync_window(self, width: int, height: int) -> None:
        """Make ``_window`` match what a paint at this size would show."""
        stale = self._dirty
        self.lines(width)
        moved = self._window_scroll != int(self.scroll)
        if stale or moved or self._window_size != (width, height):
            self._paint(width, height)

    def doc_point(self, row: int, col: int) -> tuple[int, int] | None:
        """The transcript point a visible cell covers: ``(doc_row, cell)``.

        ``col`` is a cell column, so a click past the end of a short line
        lands at the end of that line rather than off the edge. Blank filler,
        spacing gaps and out-of-range coordinates have no block under them
        and answer ``None``.
        """
        if self._view_size is None:
            raise ValueError("pass width/height or call visible() first")
        width, height = self._view_size
        self._sync_window(width, height)
        if row < 0 or col < 0 or row >= len(self._window):
            return None
        doc = self._window[row]
        if doc is None or self._row_at(doc) is None:
            return None
        return doc, min(col, ansi.width(self._rows[doc]))

    def hit_test(
        self, row: int, col: int, *, width: int | None = None, height: int | None = None
    ) -> tuple[Block, int, int] | None:
        """What sits under a visible cell: ``(block, local_row, local_col)``.

        ``row`` and ``col`` are the visible coordinates a mouse event carries
        (the transcript area starts at row 0), and the answer is in the
        block's own rows, so wrapped rows and tall blocks need no arithmetic
        at the call site. Out-of-range coordinates, the footer gap, spacing
        between blocks and the blank padding under short content return
        ``None`` instead of raising, which is what a hit test wants when the
        pointer is somewhere no block is.
        """
        width, height = self._resolve_size(width, height)
        self.lines(width)
        point = self.doc_point(row, col)
        if point is None:
            return None
        doc, local_col = point
        entry = self._row_at(doc)
        if entry is None:
            return None
        block, local_row = entry
        if block is None:
            return None
        return block, local_row, local_col

    def _nearest_point(self, row: int, col: int) -> tuple[int, int] | None:
        """The closest selectable transcript point to a visible position.

        A drag that runs past the last painted row, or over the blank padding
        under short content, still means "through here": the nearest real row
        above or below stands in, at its end or its start respectively.
        """
        order = sorted(range(len(self._window)), key=lambda index: abs(index - row))
        for index in order:
            doc = self._window[index]
            if doc is None:
                continue
            entry = self._row_at(doc)
            if entry is None or entry[0] is None:
                continue
            line_width = ansi.width(self._rows[doc])
            if index < row:
                return doc, line_width
            if index > row:
                return doc, 0
            return doc, min(max(0, col), line_width)
        return None

    # -- scrolling ---------------------------------------------------------

    def _view_geometry(self, height: int, total: int) -> tuple[int, int, int]:
        """Pinned rows, scrolling tail rows, and the furthest scroll offset.

        The pinned head shrinks when the view is too short for it, so ``body``
        rows always stay filled and the maximum offset matches what
        :meth:`_paint` can actually paint.
        """
        body = max(1, height - 1)
        pinned = min(self._pinned_rows, max(0, body - 1), total)
        tail_space = max(1, body - pinned)
        return pinned, tail_space, max(0, total - pinned - tail_space)

    def _max_scroll(self, width: int, height: int) -> int:
        """The furthest back the window goes without leaving the transcript.

        One formula for every caller: the window keeps the pinned rows and
        fills the rest, so a bound computed differently would either hide the
        first rows or let the view drift into blank space.
        """
        return self._view_geometry(height, len(self.lines(width)))[2]

    def _set_follow(self) -> None:
        if self.scroll <= 0:
            self.follow = True
            self.unseen = 0
        else:
            self.follow = False

    def _resolve_size(self, width: int | None, height: int | None) -> tuple[int, int]:
        if width is None or height is None:
            if self._view_size is None:
                raise ValueError("pass width/height or call visible() first")
            view_w, view_h = self._view_size
            width = view_w if width is None else width
            height = view_h if height is None else height
        self._view_size = (width, height)
        return width, height

    def _bottom(self) -> None:
        """Return to the tail and clear the new-rows counter (``end``/submit)."""
        self.scroll = Scroll(self, 0)
        self._set_follow()

    def _scroll_by(self, delta: int, width: int | None = None, height: int | None = None) -> None:
        width, height = self._resolve_size(width, height)
        self.scroll = Scroll(
            self, max(0, min(self._max_scroll(width, height), self.scroll + delta))
        )
        self._set_follow()

    def _page(self, direction: int, width: int | None = None, height: int | None = None) -> None:
        width, height = self._resolve_size(width, height)
        self._scroll_by(direction * max(1, height - 2), width, height)

    # -- scrolling helpers -------------------------------------------------

    @property
    def at_bottom(self) -> bool:
        """Whether the tail is on screen, which is also what ``follow`` means."""
        return int(self.scroll) <= 0

    def page_up(self, width: int | None = None, height: int | None = None) -> None:
        """Scroll back one screenful (``height - 2`` rows)."""
        self._page(1, width, height)

    def page_down(self, width: int | None = None, height: int | None = None) -> None:
        """Scroll toward the tail one screenful."""
        self._page(-1, width, height)

    def to_top(self, width: int | None = None, height: int | None = None) -> None:
        """Scroll to the first transcript row."""
        width, height = self._resolve_size(width, height)
        self.scroll = Scroll(self, self._max_scroll(width, height))
        self._set_follow()

    def to_bottom(self, width: int | None = None, height: int | None = None) -> None:
        """Return to the tail and start following it again."""
        self._resolve_size(width, height)
        self._bottom()

    def refollow(self) -> None:
        """Jump to the tail and stick to it again (``follow`` back on)."""
        self._bottom()

    def unfollow(self) -> None:
        """Stop sticking to the tail.

        New rows below then hold the view where it is (the ``_rebuild`` anchor
        moves by the growth) instead of yanking it down, which is what a chat
        host wants the moment the reader scrolls up.
        """
        self.follow = False

    def scroll_to_block(
        self,
        index: int | Block,
        align: str | ScrollAlign = "top",
        width: int | None = None,
        height: int | None = None,
    ) -> bool:
        """Scroll so a block's first row sits at ``align`` in the tail area.

        ``index`` is a block position (negative counts from the end) or the
        block itself; ``align`` is ``"top"``, ``"center"`` or ``"bottom"``.
        Pinned rows are frame, not scroll: ``"top"`` puts the block directly
        under them. Returns ``False`` when the block has no rows to scroll to
        (it was pruned or renders empty).
        """
        if align not in ("top", "center", "bottom"):
            raise ValueError(f"align must be top, center or bottom, not {align!r}")
        width, height = self._resolve_size(width, height)
        block = self.blocks[index] if isinstance(index, int) else index
        rows = self.lines(width)
        row = next((start for start, owner, _local in self._segments if owner is block), None)
        if row is None:
            return False
        _pinned, tail_space, max_scroll = self._view_geometry(height, len(rows))
        if align == "top":
            end = row + tail_space
        elif align == "center":
            end = row + tail_space - (tail_space - 1) // 2
        else:
            end = row + 1
        self.scroll = Scroll(self, max(0, min(max_scroll, len(rows) - end)))
        self._set_follow()
        return True
