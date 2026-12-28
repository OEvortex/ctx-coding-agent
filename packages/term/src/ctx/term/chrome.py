"""Generic terminal chrome: rules, status lines, chips, pills and boot frames.

Every terminal UI draws the same handful of shapes — a rule above the composer,
a status row with a right-aligned note, a row of chips, a centred clickable
pill, and a boot frame that fills the screen while the real UI loads. None of
them carry product semantics: the host supplies the words and the colours come
from :mod:`ctx.term.theme`.

The layout is cell-accurate: widths are measured with :mod:`ctx.term.ansi`, so a
row clipped here never wraps a lone wide glyph onto the next line.

The second half is a small widget set for an agent's own panes: a tab strip
(:func:`tabs`), a foldable tree (:class:`Tree`), a rolling scrollback pane for
streamed tool output (:class:`Log`), and two number displays
(:func:`sparkline`, :func:`digits`).
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from ctx.term import ansi
from ctx.term import theme as _theme
from ctx.term.composer import prompt as composer_prompt
from ctx.term.composer import render


class BoxStyle(StrEnum):
    ROUND = "round"
    HEAVY = "heavy"
    ASCII = "ascii"
    NONE = "none"


class TabStyle(StrEnum):
    LINE = "line"
    BOX = "box"
    PLAIN = "plain"


class SparkStyle(StrEnum):
    BLOCKS = "blocks"
    ASCII = "ascii"


class DigitStyle(StrEnum):
    PLAIN = "plain"
    SEVEN = "seven"


#: Corner set per ``style=``: top-left, top-right, bottom-left, bottom-right,
#: horizontal, vertical.
_BORDERS: dict[str, tuple[str, str, str, str, str, str]] = {
    "round": ("╭", "╮", "╰", "╯", "─", "│"),
    "heavy": ("┏", "┓", "┗", "┛", "━", "┃"),
    "ascii": ("+", "+", "+", "+", "-", "|"),
    "none": ("", "", "", "", "", ""),
}


def rule(cols: int) -> str:
    """A full-width divider in the theme's divider slot."""
    t = _theme.current()
    bar = ansi.repeat("─", max(1, cols))
    return f"{t.divider_style}{bar}{ansi.RESET}"


def status(*, cols: int, left: str, right: str = "") -> str:
    """``left`` clipped into the width, ``right`` pinned to the right edge.

    The left side keeps whatever cells the right note leaves it; when the note
    is wider than the row the left side is clipped instead and the note is
    dropped, because half a status line is worse than a short one.
    """
    t = _theme.current()
    right_width = ansi.width(right)
    left_budget = cols - right_width - 1 if right and cols > right_width else cols
    left_text = ansi.ellipsis(left, max(0, left_budget))
    row = f"{t.statusline_style}{left_text}{ansi.RESET}"
    if right:
        pad = cols - ansi.width(left_text) - right_width
        if pad > 0:
            row += " " * pad + f"{t.dim_style}{right}{ansi.RESET}"
        else:
            row = f"{t.statusline_style}{ansi.ellipsis(left, cols)}{ansi.RESET}"
    return ansi.pad(row, cols) if ansi.width(row) < cols else ansi.clip(row, cols)


def pill(label: str, *, cols: int, uri: str | None = None) -> str:
    """``label`` centred in a coloured pill, clickable when ``uri`` is set."""
    t = _theme.current()
    label = ansi.ellipsis(label, max(1, cols - 2))
    text = f" {label} "
    left = max(0, (cols - ansi.width(text)) // 2)
    right = max(0, cols - ansi.width(text) - left)
    body = f"{t.tooltip_style}{text}{ansi.RESET}"
    if uri:
        body = ansi.osc8(uri, body)
    return " " * left + body + " " * right


def chips(chips: Sequence[str], *, cols: int, hint: str = "", marker: str = "⧉ ") -> str:
    """A row of ``marker``-prefixed chips, with a dim ``hint`` after them."""
    t = _theme.current()
    text = "  ".join(f"{marker}{chip}" for chip in chips)
    body = f"{text}   {ansi.DIM_OFF}{hint}" if text and hint else text or hint
    return ansi.ellipsis(f"  {t.tag_style}{body}{ansi.RESET}", cols)


def input(
    text: str,
    cursor: int,
    *,
    cols: int,
    max_rows: int,
    prompt: str | None = None,
    above: Sequence[str] = (),
    secret: bool = False,
    scroll: int | None = None,
) -> tuple[list[str], tuple[int, int] | None]:
    """Rules, an optional prompt label, extra rows, the composer, and the caret.

    Returns the rows and the caret's ``(row, column)`` inside them, or ``None``
    when a pinned window leaves the caret off screen. ``above`` is for a host's
    own strip, such as a row of attachments, that belongs between the prompt and
    the text.
    """
    rows = [rule(cols)]
    if prompt is not None:
        rows.append(composer_prompt(prompt, cols))
    rows.extend(above)
    composer, caret_row, caret_col = render(
        text, cursor, cols, max_rows, secret=secret, scroll=scroll
    )
    at = len(rows)
    rows.extend(composer)
    caret: tuple[int, int] | None = (
        None if caret_row < 0 or caret_row >= len(composer) else (at + caret_row, caret_col)
    )
    return rows, caret


def frame(head: Sequence[str], foot: Sequence[str], *, rows: int) -> list[str]:
    """Top-align ``head`` above ``foot`` and clip or pad to exactly ``rows``.

    A boot frame and the real frame are the same shape: content grows downward
    from the head, the composer owns the last rows, and the result is always
    the terminal's height so a repaint never scrolls the screen.
    """
    rows = max(1, rows)
    area = max(1, rows - len(foot))
    body = list(head)[:area]
    body += [""] * (area - len(body))
    out = body + list(foot)
    if len(out) > rows:
        return out[:rows]
    return [*out, *([""] * (rows - len(out)))]


def box(
    body: Sequence[str],
    cols: int,
    *,
    title: str | None = None,
    right: str | None = None,
    foot: str | None = None,
    foot_right: str | None = None,
    style: str | BoxStyle = "round",
    theme: _theme.Theme | None = None,
    note_share: int = 3,
) -> list[str]:
    """``body`` inside a frame ``cols`` cells wide, rules top and bottom.

    ``title``/``right`` share the top rule, the title first and the note pinned
    to the right end (``╭─ Plan ────── 2/3 ─╮``); ``foot``/``foot_right`` do
    the same on the bottom one (``╰─ 3 files ────── 2/3 ─╯``). Every slot may
    be omitted. All are clipped with :func:`ctx.term.ansi.ellipsis`, so a
    long name costs its own text and never pushes a corner off the row. Body
    rows are clipped and padded to the inner width, so every returned row is
    exactly ``cols`` cells -- including on a CJK title and at widths too narrow
    to hold a frame (below three columns the box degrades to a rule, clipped
    rows and a rule).

    ``note_share`` is the divisor a right-hand note is clipped to when it and
    its left label do not both fit: ``3`` (default) always let the title keep
    two-thirds, but a caller that wants the note to hold half passes ``2``.
    With no note on a rule it has no effect.

    ``style`` chooses the corners: ``round`` (default), ``heavy``, ``ascii``
    or ``none``. ``none`` drops the frame entirely and returns the body rows
    on their own. Borders paint in the theme's divider slot, the labels bold,
    the notes dim.
    """
    if style not in _BORDERS:
        raise ValueError(f"Unknown box style {style!r}. Choose from: {', '.join(_BORDERS)}")
    t = theme or _theme.current()
    width = max(1, int(cols))
    rows = list(body)
    top_left, top_right, bottom_left, bottom_right, across, down = _BORDERS[style]
    if style == "none":
        return [ansi.pad(ansi.clip(row, width), width) for row in rows]
    if width < 3:
        # No room for a wall and a body cell between two corners.
        return [
            f"{t.divider_style}{ansi.repeat(across, width)}{ansi.RESET}",
            *(ansi.pad(ansi.clip(row, width), width) for row in rows),
            f"{t.divider_style}{ansi.repeat(across, width)}{ansi.RESET}",
        ]
    inner = width - 2
    top = _edge_rule(inner, title, right, across, t, note_share)
    bottom = _edge_rule(inner, foot, foot_right, across, t, note_share)
    out = [f"{t.divider_style}{top_left}{top}{top_right}{ansi.RESET}"]
    for row in rows:
        out.append(
            f"{t.divider_style}{down}{ansi.RESET}"
            f"{ansi.pad(ansi.clip(row, inner), inner)}"
            f"{t.divider_style}{down}{ansi.RESET}"
        )
    out.append(f"{t.divider_style}{bottom_left}{bottom}{bottom_right}{ansi.RESET}")
    return out


def card(
    body: Sequence[str],
    cols: int,
    *,
    title: str | None = None,
    right: str | None = None,
    foot: str | None = None,
    foot_right: str | None = None,
    style: str | BoxStyle = "round",
    theme: _theme.Theme | None = None,
    note_share: int = 3,
) -> list[str]:
    """A :func:`box` with breathing room: one blank row inside each edge and a
    one-cell inset for the body, the shape a summary panel wants.

    Extra rows cost height, never width: the result is still exactly ``cols``
    wide and every body row is clipped at the inset.
    """
    inset = [text if not text else f" {text}" for text in body]
    return box(
        ["", *inset, ""],
        cols,
        title=title,
        right=right,
        foot=foot,
        foot_right=foot_right,
        style=style,
        theme=theme,
        note_share=note_share,
    )


def _edge_rule(
    inner: int, left: str | None, right: str | None, across: str, t: _theme.Theme, note_share: int
) -> str:
    """The inner cells of a rule: ``─ left ───── right ─``.

    One horizontal cell sits at each end, so the corners read as continuation.
    The note is clipped to ``1/note_share`` of the room before the label spends
    what is left, which keeps the name recognisable in a narrow box. The same
    shape paints the top rule (``title``/``right``) and the bottom
    (``foot``/``foot_right``).
    """
    label = f" {left} " if left else ""
    note = f" {right} " if right else ""
    room = inner - 2
    if room <= 0 or not (label or note):
        return ansi.repeat(across, max(0, inner))
    if label and note:
        if ansi.width(label) + ansi.width(note) > room:
            # Two cells of note read as a bare ellipsis; the label is worth
            # more than that, so a share under three cells drops it.
            share = room // max(1, note_share)
            note = "" if share < 3 else ansi.ellipsis(note, share)
            label = ansi.ellipsis(label, max(0, room - ansi.width(note)))
    elif label:
        label = ansi.ellipsis(label, room)
    else:
        note = ansi.ellipsis(note, room)
    fill = max(0, room - ansi.width(label) - ansi.width(note))
    # ``tag_style`` is the bold foreground both built-ins and host palettes
    # already carry, so a passed-in theme styles its own title.
    return (
        f"{across}{t.tag_style}{label}{ansi.RESET}{t.divider_style}"
        f"{ansi.repeat(across, fill)}{ansi.RESET}{t.dim_style}{note}{ansi.RESET}"
        f"{t.divider_style}{across}"
    )


#: The spinner's frames: a braille wheel, the set the agent transcript uses.
SPINNER: tuple[str, ...] = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def progress(fraction: float, cols: int, *, filled: str = "█", empty: str = "░") -> str:
    """A meter exactly ``cols`` cells wide: ``████░░░░░░``.

    ``fraction`` is out of one and clamps to ``0..1``; a NaN reads as empty
    rather than painting a broken row. The two glyphs may be
    anything -- a wide glyph still yields exactly ``cols`` cells, because the
    bar is laid out with :func:`ctx.term.ansi.repeat`.
    """
    width = max(0, int(cols))
    if width == 0:
        return ""
    ratio = 0.0 if math.isnan(fraction) else min(1.0, max(0.0, float(fraction)))
    lit = int(ratio * width + 0.5)
    return ansi.repeat(filled, lit) + ansi.repeat(empty, width - lit)


def spinner(frame: int, *, reduced: bool | None = None) -> str:
    """One cell of the spinner wheel for ``frame``.

    Frames advance by one per call (the host owns the clock). ``reduced``
    holds the first frame still -- a spinner is information, not decoration,
    and a frozen one still says "in flight". ``None`` asks
    :func:`ctx.term.theme.reduced_motion`, so a host that honours
    ``VX_REDUCED_MOTION`` can pass nothing.
    """
    still = _theme.reduced_motion() if reduced is None else reduced
    if still:
        return SPINNER[0]
    return SPINNER[int(frame) % len(SPINNER)]


#: Tab strip styles: ``plain`` is the labels alone, ``line`` adds an underline
#: under the active tab, ``box`` frames the whole strip.
_TAB_STYLES: tuple[str, ...] = ("line", "box", "plain")


def tabs(
    labels: Sequence[str],
    active: int,
    cols: int,
    *,
    style: str | TabStyle = "line",
    theme: _theme.Theme | None = None,
) -> list[str]:
    """A tab strip exactly ``cols`` cells wide with the active tab marked.

    Labels are rendered as ``" label "`` and joined by two spaces. The active
    tab paints in ``selected_completion_style``, the others dim, and the
    ``+N`` overflow notes in ``statusline_style``.

    When the labels do not fit, the strip is a window centred on the active
    tab: tabs after it are added first (a tab bar follows the selection), then
    tabs before it, until the row is full. Hidden tabs are counted by a ``+N``
    note on the side they were dropped from, so ``+3  b  c  d  e  +2`` says
    three tabs before ``b`` and two after ``e``. The active tab is never
    scrolled out of view; a label longer than the strip is clipped with
    :func:`ctx.term.ansi.ellipsis`, and the overflow notes are dropped
    before the active label loses cells.

    ``style`` is ``line`` (default: the label row plus a divider with a heavy
    bar under the active tab), ``plain`` (the label row alone) or ``box`` (the
    strip inside a rounded frame, three rows). ``box`` below three columns and
    an empty ``labels`` both fall back to the plain row, which is always a
    single row.
    """
    if style not in _TAB_STYLES:
        raise ValueError(f"Unknown tab style {style!r}. Choose from: {', '.join(_TAB_STYLES)}")
    t = theme or _theme.current()
    width = max(0, int(cols))
    names = [str(label) for label in labels]
    if not names or width <= 0:
        return [""]
    index = max(0, min(int(active), len(names) - 1))
    if style == "box":
        if width < 3:
            return [_tab_row(names, index, width, t)[0]]
        inner = width - 2
        row, _start, _span = _tab_row(names, index, inner, t)
        return [
            f"{t.divider_style}╭{ansi.repeat('─', inner)}╮{ansi.RESET}",
            f"{t.divider_style}│{ansi.RESET}{row}{t.divider_style}│{ansi.RESET}",
            f"{t.divider_style}╰{ansi.repeat('─', inner)}╯{ansi.RESET}",
        ]
    row, start, span = _tab_row(names, index, width, t)
    if style == "line":
        return [row, _tab_underline(start, span, width, t)]
    return [row]


def _tab_row(
    names: Sequence[str], index: int, width: int, t: _theme.Theme
) -> tuple[str, int, int]:
    """The label row, plus the active tab's start cell and visible width."""
    gap = 2
    n = len(names)
    segw = [ansi.width(f" {name} ") for name in names]

    def items(lo: int, hi: int) -> list[tuple[int | None, str]]:
        out: list[tuple[int | None, str]] = []
        if lo > 0:
            out.append((None, f"+{lo}"))
        out.extend((i, f" {names[i]} ") for i in range(lo, hi + 1))
        if hi < n - 1:
            out.append((None, f"+{n - 1 - hi}"))
        return out

    def spanned(parts: Sequence[tuple[int | None, str]]) -> int:
        return sum(segw[i] if i is not None else ansi.width(text) for i, text in parts) + gap * (
            len(parts) - 1
        )

    lo = hi = index
    while hi + 1 < n and spanned(items(lo, hi + 1)) <= width:
        hi += 1
    while lo - 1 >= 0 and spanned(items(lo - 1, hi)) <= width:
        lo -= 1

    parts = items(lo, hi)
    while spanned(parts) > width:
        # Only the overflow notes can give way before the active label does.
        note = next((k for k in range(len(parts) - 1, -1, -1) if parts[k][0] is None), None)
        if note is None:
            break
        parts.pop(note)

    chunks: list[str] = []
    used = 0
    start = span = 0
    for position, (i, text) in enumerate(parts):
        if position:
            chunks.append(" " * gap)
            used += gap
        shown = ansi.width(text)
        if used + shown > width:
            text = ansi.ellipsis(text, max(0, width - used))
            shown = ansi.width(text)
        if i is None:
            chunks.append(f"{t.statusline_style}{text}{ansi.RESET}")
        elif i == index:
            start, span = used, shown
            chunks.append(f"{t.selected_completion_style}{text}{ansi.RESET}")
        else:
            chunks.append(f"{t.dim_style}{text}{ansi.RESET}")
        used += shown
    return ansi.pad("".join(chunks), width), start, span


def _tab_underline(start: int, span: int, width: int, t: _theme.Theme) -> str:
    """The ``line`` style's divider with a heavy bar under the active tab."""
    lead = max(0, min(start, width))
    mid = max(0, min(span, width - lead))
    tail = max(0, width - lead - mid)
    return (
        f"{t.divider_style}{ansi.repeat('─', lead)}{ansi.RESET}"
        f"{t.tag_style}{ansi.repeat('━', mid)}{ansi.RESET}"
        f"{t.divider_style}{ansi.repeat('─', tail)}{ansi.RESET}"
    )


#: Guide glyphs per ``guides=`` style: ancestor column, tee, last, blank
#: column, folded marker, open marker. All are three cells of prefix each.
_TREE_GLYPHS: dict[str, tuple[str, str, str, str, str, str]] = {
    "unicode": ("│  ", "├─ ", "└─ ", "   ", "▸ ", "▾ "),
    "ascii": ("|  ", "|- ", "`- ", "   ", "> ", "v "),
}


@dataclass
class _TreeNode:
    label: str
    depth: int
    parent: int | None
    expanded: bool
    is_last: bool
    children: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class TreeItem:
    """One node read out of a :class:`Tree`.

    ``index`` is the node's pre-order index -- the number a cursor holds --
    and ``children`` are their indices, so a folded branch is still reachable
    without opening it. A snapshot, so mutating the tree afterwards never
    changes an answer a host is already holding.
    """

    index: int
    label: str
    depth: int
    expanded: bool
    is_last: bool
    parent: int | None
    children: tuple[int, ...]


def _node_parts(node: object) -> tuple[str, list[object], bool]:
    """``(label, children, expanded)`` from a tuple or a label/children object."""
    if isinstance(node, (tuple, list)):
        parts = list(node)
        if not parts:
            return "", [], True
        label = parts[0]
        children = parts[1] if len(parts) > 1 and parts[1] is not None else []
        expanded = bool(parts[2]) if len(parts) > 2 else True
        return str(label), list(children), expanded
    label = getattr(node, "label", node)
    children = getattr(node, "children", None) or ()
    expanded = bool(getattr(node, "expanded", True))
    return str(label), list(children), expanded


class Tree:
    """A foldable tree for file trees, JSON trees and call graphs.

    Build from ``(label, children)`` tuples -- ``children`` may be omitted, a
    third item sets the initial fold state -- or from any object with
    ``label``, optional ``children`` and optional ``expanded``. Node indices
    are pre-order over *every* node, hidden ones included, so the cursor keeps
    naming the same node as branches open and close::

        tree = Tree([("src", [("ctx", [("term", [])]), "main.py"]), "README.md"])
        tree.toggle(1)              # close "ctx": index 1 is always "ctx"
        tree.rows(cols, cursor=2)   # index 2 is "term" even while hidden

    ``rows`` paints the visible nodes as exactly ``cols`` cells; ``expand``
    overrides fold state for one render only (``True`` all open, ``False`` all
    closed, an ``int`` opens everything shallower than that depth), and
    ``guides`` picks ``unicode`` (default), ``ascii`` or ``none`` (plain
    indentation, no connector glyphs).

    ``label``, ``is_expanded``, ``node``, ``children`` and ``has_children``
    read one node by index without going through ``flatten``, which only lists
    what is showing: a host drawing a preview of the selected node can see a
    folded branch's children too.
    """

    def __init__(self, nodes: Sequence[object]) -> None:
        self._nodes: list[_TreeNode] = []
        self._roots: list[int] = []
        self._build(list(nodes), None, 0)
        for index, node in enumerate(self._nodes):
            if node.parent is None:
                self._roots.append(index)
            else:
                self._nodes[node.parent].children.append(index)

    def _build(self, items: Sequence[object], parent: int | None, depth: int) -> None:
        for position, item in enumerate(items):
            label, children, expanded = _node_parts(item)
            index = len(self._nodes)
            self._nodes.append(
                _TreeNode(label, depth, parent, expanded, position == len(items) - 1)
            )
            self._build(children, index, depth + 1)

    def __len__(self) -> int:
        return len(self._nodes)

    def label(self, index: int) -> str:
        return self._nodes[index].label

    def is_expanded(self, index: int) -> bool:
        return self._nodes[index].expanded

    def has_children(self, index: int) -> bool:
        """Whether the node has children, whether or not they are showing."""
        return bool(self._nodes[index].children)

    def children(self, index: int) -> list[int]:
        """The node's child indices, in order, folded or not."""
        return list(self._nodes[index].children)

    def node(self, index: int) -> TreeItem:
        """A :class:`TreeItem` snapshot of one node -- label, depth and flags."""
        node = self._nodes[index]
        return TreeItem(
            index=index,
            label=node.label,
            depth=node.depth,
            expanded=node.expanded,
            is_last=node.is_last,
            parent=node.parent,
            children=tuple(node.children),
        )

    def toggle(self, index: int) -> bool:
        """Flip one node's fold state; a leaf keeps its state. Returns the state."""
        node = self._nodes[index]
        if node.children:
            node.expanded = not node.expanded
        return node.expanded

    def expand_all(self) -> None:
        for node in self._nodes:
            node.expanded = True

    def collapse_all(self) -> None:
        for node in self._nodes:
            node.expanded = False

    def _visible(self, is_open) -> list[int]:
        out: list[int] = []

        def walk(index: int) -> None:
            out.append(index)
            node = self._nodes[index]
            if node.children and is_open(node):
                for child in node.children:
                    walk(child)

        for root in self._roots:
            walk(root)
        return out

    def flatten(self) -> list[tuple[str, int, bool]]:
        """The visible nodes as ``(label, depth, is_last)``, top to bottom."""
        return [
            (self._nodes[index].label, self._nodes[index].depth, self._nodes[index].is_last)
            for index in self._visible(lambda node: node.expanded)
        ]

    def index_at(self, row: int) -> int | None:
        """The node index painted on visible ``row``, for hit testing."""
        visible = self._visible(lambda node: node.expanded)
        return visible[row] if 0 <= row < len(visible) else None

    def _prefix(self, index: int, guides: str) -> str:
        node = self._nodes[index]
        if guides == "none":
            return "  " * node.depth
        column, tee, last, blank, _closed, _open = _TREE_GLYPHS[guides]
        parts: list[str] = []
        parent = node.parent
        while parent is not None:
            parts.append(blank if self._nodes[parent].is_last else column)
            parent = self._nodes[parent].parent
        parts.reverse()
        return "".join(parts) + (last if node.is_last else tee)

    def _fold(self, index: int, guides: str, is_open) -> str:
        node = self._nodes[index]
        if not node.children:
            return "  "
        glyphs = _TREE_GLYPHS.get(guides, _TREE_GLYPHS["unicode"])
        return glyphs[5] if is_open(node) else glyphs[4]

    def rows(
        self,
        cols: int,
        *,
        expand: bool | int | None = None,
        cursor: int | None = None,
        guides: str = "unicode",
    ) -> list[str]:
        """The visible tree as rows of exactly ``cols`` cells.

        A label wider than its row is clipped with
        :func:`ctx.term.ansi.ellipsis`, so the guide columns never lose
        their alignment and a wide glyph is never halved. ``cursor`` styles
        one node's row with ``selected_completion_style``.
        """
        if guides not in ("unicode", "ascii", "none"):
            raise ValueError(f"Unknown tree guides {guides!r}. Choose from: unicode, ascii, none")
        t = _theme.current()
        width = max(0, int(cols))

        def is_open(node: _TreeNode) -> bool:
            if expand is None:
                return node.expanded
            if expand is True or expand is False:
                return bool(expand)
            return node.depth < int(expand)

        out: list[str] = []
        for index in self._visible(is_open):
            node = self._nodes[index]
            prefix = self._prefix(index, guides)
            fold = self._fold(index, guides, is_open)
            room = max(0, width - ansi.width(prefix) - ansi.width(fold))
            label = ansi.ellipsis(node.label, room)
            row = ansi.pad(ansi.clip(prefix + fold + label, width), width)
            if cursor is not None and index == cursor:
                row = f"{t.selected_completion_style}{row}{ansi.RESET}"
            out.append(row)
        return out


class Log:
    """A rolling scrollback pane for streamed tool output.

    ``append`` takes raw stream chunks and splits them on newlines, so a
    partial line can arrive in pieces and is shown as soon as it has cells.
    Completed lines live in a ring buffer of ``max_lines`` rows; the oldest
    lines are dropped (and counted) once it overflows. ``rows`` paints at most
    ``rows`` terminal rows of the tail, hard-wrapped -- log output is literal
    text, so a path or a traceback keeps its columns instead of reflowing at
    word breaks.

    Scrolling is measured in rows from the bottom, so a frozen view slides
    with new output instead of holding one line still. ``scroll_up`` freezes
    the pane (``at_bottom`` goes false), ``scroll_down`` back onto the last row
    and ``to_bottom`` resume follow mode. The offset stops at the oldest row:
    a log that fits the pane has nowhere to scroll and stays at the bottom.
    When the pane is scrolled up or the ring dropped lines, the first row
    becomes a dim ``… N earlier lines`` marker, which spends one of the rows
    the pane was given.
    """

    def __init__(self, *, rows: int = 10, max_lines: int = 1000) -> None:
        self._height = max(1, int(rows))
        self._max_lines = max(1, int(max_lines))
        self._lines: list[str] = []
        self._partial = ""
        self._dropped = 0
        self._offset = 0
        self._follow = True
        #: Wrapped rows counted by the last paint: scrolling past them is
        #: scrolling past the oldest line, so ``scroll_up`` stops here.
        self._painted_rows = 0

    @property
    def lines(self) -> list[str]:
        """The finished lines still in the ring, oldest first."""
        return list(self._lines)

    @property
    def height(self) -> int:
        """Rows the pane paints, as last set by its host."""
        return self._height

    @height.setter
    def height(self, rows: int) -> None:
        self._height = max(1, int(rows))

    @property
    def count(self) -> int:
        return len(self._lines)

    @property
    def dropped(self) -> int:
        """Lines evicted by the ring buffer."""
        return self._dropped

    @property
    def at_bottom(self) -> bool:
        """Whether the newest line is in view."""
        return self._offset == 0

    def append(self, text: str) -> None:
        """Feed a stream chunk: completed lines land in the ring at once."""
        if not text:
            return
        data = self._partial + text.replace("\r\n", "\n").replace("\r", "")
        if "\n" not in data:
            self._partial = data
            return
        pieces = data.split("\n")
        self._partial = pieces.pop()
        self._lines.extend(pieces)
        overflow = len(self._lines) - self._max_lines
        if overflow > 0:
            del self._lines[:overflow]
            self._dropped += overflow

    def _room(self) -> int:
        """Rows the pane can scroll back without leaving its content.

        The last paint measured them; before that the line count stands in,
        which is a floor rather than the answer whenever a line wraps and is
        settled by the next paint.
        """
        known = self._painted_rows or self.count + (1 if self._partial else 0)
        return max(0, known - self._height)

    def scroll_up(self, n: int = 1) -> None:
        """Scroll back ``n`` rows, stopping at the oldest row in the pane."""
        self._offset = min(self._offset + max(0, int(n)), self._room())
        self._follow = self._offset == 0

    def scroll_down(self, n: int = 1) -> None:
        self._offset = max(0, self._offset - max(0, int(n)))
        if self._offset == 0:
            self._follow = True

    def to_bottom(self) -> None:
        self._offset = 0
        self._follow = True

    def _flat(self, width: int) -> tuple[list[str], list[int]]:
        """Every line hard-wrapped to ``width``, and each line's first row.

        The wrap is memoized per line: a pane is painted again on every frame
        and every token, while the lines above the tail have not changed since
        the paint before. Re-wrapping the whole ring each time made a full
        thousand-line pane cost milliseconds a frame.
        """
        rows: list[str] = []
        starts: list[int] = []
        pending = [self._partial] if self._partial else []
        for line in (*self._lines, *pending):
            starts.append(len(rows))
            rows.extend(ansi.hard_wrap_cached(line, width))
        return rows, starts

    def rows(self, cols: int, *, follow: bool = True) -> list[str]:
        """At most the pane's height of rows, each exactly ``cols`` cells.

        ``follow=True`` honours the scroll offset; ``follow=False`` paints the
        tail regardless, for a snapshot or a preview.
        """
        width = max(0, int(cols))
        if width <= 0:
            return []
        t = _theme.current()
        body, starts = self._flat(width)
        total = len(body)
        self._painted_rows = total
        offset = min(self._offset, max(0, total - self._height)) if follow else 0
        if follow:
            # A paint is the authority on how far the pane can scroll, so the
            # offset it could not honour is dropped here rather than kept for
            # `at_bottom` to misreport.
            self._offset = offset
            self._follow = offset == 0
        end = max(0, total - offset)
        start = max(0, end - self._height)
        marker = (start > 0 or self._dropped > 0) and self._height >= 3
        if marker:
            start = max(0, end - max(0, self._height - 1))
        out = [ansi.pad(ansi.clip(row, width), width) for row in body[start:end]]
        if marker:
            hidden = self._dropped + bisect.bisect_left(starts, start)
            noun = "line" if hidden == 1 else "lines"
            note = f"… {hidden} earlier {noun}"
            out.insert(0, ansi.pad(ansi.clip(f"{t.dim_style}{note}{ansi.RESET}", width), width))
        return out


#: Sparkline ramps, low to high: eight eighths-blocks, then an ASCII fallback.
SPARK_BLOCKS = "▁▂▃▄▅▆▇█"
SPARK_ASCII = ".:-=+*#@"


def sparkline(
    values: Sequence[float | int | None], width: int, *, style: str | SparkStyle = "blocks"
) -> str:
    """A sparkline exactly ``width`` cells wide, normalised over the window.

    The newest ``width`` values are drawn (the tail), left-padded with spaces
    when there are fewer, so a streamed series grows in from the right edge.
    ``None`` and non-finite values read as a gap. A flat series sits on the
    lowest step rather than a middle one, so "nothing changed" looks flat.
    ``style`` is ``blocks`` (``▁▂▃▄▅▆▇█``) or ``ascii`` (``.:-=+*#@``); empty
    input returns ``""``.
    """
    ramps = {"blocks": SPARK_BLOCKS, "ascii": SPARK_ASCII}
    if style not in ramps:
        raise ValueError(f"Unknown sparkline style {style!r}. Choose from: blocks, ascii")
    ramp = ramps[style]
    cells = max(0, int(width))
    series = list(values)
    if not series or cells == 0:
        return ""
    series = series[-cells:]

    def level_of(value: float | int | None) -> float | None:
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    numbers = [n for n in (level_of(v) for v in series) if n is not None]
    glyphs: list[str] = []
    if numbers:
        low, high = min(numbers), max(numbers)
        span = high - low
        for value in series:
            number = level_of(value)
            if number is None:
                glyphs.append(" ")
            elif span <= 0:
                glyphs.append(ramp[0])
            else:
                step = int((number - low) / span * (len(ramp) - 1) + 0.5)
                glyphs.append(ramp[max(0, min(len(ramp) - 1, step))])
    else:
        glyphs = [" "] * len(series)
    return " " * (cells - len(glyphs)) + "".join(glyphs)


#: Seven-segment glyphs, three rows of three cells each (blank, top, middle,
#: bottom and both sides), the classic `` _ `` / ``|_|`` shape.
_SEVEN_SEGMENT: dict[str, tuple[str, str, str]] = {
    "0": (" _ ", "| |", "|_|"),
    "1": ("   ", "  |", "  |"),
    "2": (" _ ", " _|", "|_ "),
    "3": (" _ ", " _|", " _|"),
    "4": ("   ", "|_|", "  |"),
    "5": (" _ ", "|_ ", " _|"),
    "6": (" _ ", "|_ ", "|_|"),
    "7": (" _ ", "  |", "  |"),
    "8": (" _ ", "|_|", "|_|"),
    "9": (" _ ", "|_|", " _|"),
    "-": ("   ", " _ ", "   "),
    ".": ("   ", "   ", " . "),
    ",": ("   ", "   ", " , "),
    ":": ("   ", " . ", " . "),
    " ": ("   ", "   ", "   "),
}


def digits(number: object, *, style: str | DigitStyle = "plain") -> list[str]:
    """``number`` as display rows: one plain row or three seven-segment rows.

    ``style="plain"`` formats with thousands separators (``1,234.5``).
    ``style="seven"`` draws every digit, sign and separator as a three-row
    seven-segment glyph (``█``-free, box characters and spaces only) for a big
    counter or a clock. Characters with no glyph become blanks.
    """
    if style not in ("plain", "seven"):
        raise ValueError(f"Unknown digits style {style!r}. Choose from: plain, seven")
    try:
        text = f"{number:,}"  # type: ignore[call-overload]
    except (TypeError, ValueError):
        text = str(number)
    if style == "plain":
        return [text]
    glyphs = [_SEVEN_SEGMENT.get(char, _SEVEN_SEGMENT[" "]) for char in text]
    return ["".join(glyph[row] for glyph in glyphs).rstrip() for row in range(3)]
