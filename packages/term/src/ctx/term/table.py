"""Columns of text that fit a terminal pane, exactly.

Tool output arrives tabular -- ``docker ps``, a pytest summary, any listing --
and a terminal wants it as rows no wider than the pane. This renderer is the
one place that happens: cells are measured in terminal cells (a CJK glyph or
an emoji take two, a tab is a tab stop), the narrowest a column may get is one
cell, and when the table is wider than the pane every column gives up cells
in proportion to its natural width, a cut cell ending in ``…`` on a glyph
boundary so a wide glyph is never halved.

Untrusted cell text (tool stdout, model output) goes through
:func:`ctx.term.ansi.sanitize_line` first: a screen-clearing ``ESC [ 2J`` or a
retitling OSC is dropped, while SGR colour and OSC 8 hyperlinks -- content
that only styles or links -- survive.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum

from ctx.term import ansi
from ctx.term import theme as _theme
from ctx.term.utility import Escape


class TableStyle(StrEnum):
    """Table border style."""

    LIGHT = "light"
    HEAVY = "heavy"
    ASCII = "ascii"
    NONE = "none"


#: Rule and separator glyphs per ``style=``: (vertical, horizontal, junction).
#: ``none`` draws no separators or header rule -- a plain aligned grid.
_BORDERS: dict[str, tuple[str, str, str]] = {
    "light": ("│", "─", "┼"),
    "heavy": ("┃", "━", "╋"),
    "ascii": ("|", "-", "+"),
    "none": (" ", "", ""),
}

#: The accepted ``style=`` values, in documentation order.
STYLES: tuple[str, ...] = tuple(_BORDERS)


def render(
    rows: Sequence[Sequence[str]],
    cols: int,
    *,
    headers: bool = False,
    align: str | Sequence[str] = "l",
    style: str | TableStyle = "light",
    theme: _theme.Theme | None = None,
    wrap: bool = True,
) -> list[str]:
    """``rows`` as terminal rows at most ``cols`` cells wide.

    The first row is a header when ``headers`` is true: it is painted bold and
    followed by a rule. ``align`` is one of ``"l"``/``"r"``/``"c"`` per column
    (``"left"``/``"right"``/``"center"`` too), given as a string of letters or
    a sequence, cycling when it is shorter than the table. ``style`` picks the
    separator glyphs and the header rule: ``light`` (default), ``heavy``,
    ``ascii``, or ``none``.

    No column grows past its natural width, so a narrow table stays narrow.
    When the natural widths do not fit, each column shrinks in proportion to
    its width. A shrunk cell then *wraps* its text at word boundaries over as
    many lines as it needs (``ansi.wrap``), rows grow taller and the cells
    beside a taller one are padded at the top, so content is never lost --
    only a glyph that cannot fit a one-cell column is cut, with a trailing
    ``…``. ``wrap=False`` keeps every cell on one line and cuts it with ``…``
    instead, which is right for dense numeric listings and machine output.

    A newline inside a cell is a hard line break. Every column keeps at least
    one cell plus one separator; if even that does not fit in ``cols``, the
    trailing columns are dropped rather than the row overflowing. Empty input
    returns ``[]``.
    """
    return [
        line
        for block in _blocks(
            rows, cols, headers=headers, align=align, style=style, theme=theme, wrap=wrap
        )
        for line in block
    ]


def _blocks(
    rows: Sequence[Sequence[str]],
    cols: int,
    *,
    headers: bool = False,
    align: str | Sequence[str] = "l",
    style: str | TableStyle = "light",
    theme: _theme.Theme | None = None,
    wrap: bool = True,
) -> list[list[str]]:
    """Each rendered row's lines, header and its rule leading when ``headers``."""
    if style not in _BORDERS:
        raise ValueError(f"Unknown table style {style!r}. Choose from: {', '.join(_BORDERS)}")
    width = max(1, int(cols))
    cells = [[_cell_text(cell) for cell in row] for row in rows]
    if not cells:
        return []
    ncols = max((len(row) for row in cells), default=0)
    if ncols == 0:
        return []

    vertical, across, junction = _BORDERS[style]
    grid = [row if len(row) == ncols else row + [""] * (ncols - len(row)) for row in cells]
    # A box-drawing glyph is East-Asian-Ambiguous: one cell here, two in a
    # terminal set to draw them wide. Measure it, do not assume.
    separator = ansi.width(vertical)
    # Every column keeps one cell plus one separator; past that, drop columns.
    kept = min(ncols, max(1, (width + 1) // (1 + separator)))
    available = width - (kept - 1) * separator
    naturals = [max(1, *_column_widths(grid, index)) for index in range(kept)]
    widths = _fit(naturals, available)
    aligns = _alignments(align, ncols)[:kept]

    t = theme or _theme.current()
    head = grid[0] if headers else None
    body = grid[1:] if headers else grid

    blocks: list[list[str]] = []
    if head is not None:
        blocks.append(
            _join(head, widths, aligns, t, separator=vertical, color=t.tag_style, wrap=wrap)
        )
        if across:
            rule = [f"{t.divider_style}{ansi.repeat(across, w)}{ansi.RESET}" for w in widths]
            blocks.append([f"{t.divider_style}{junction}{ansi.RESET}".join(rule)])
    for row in body:
        blocks.append(_join(row, widths, aligns, t, separator=vertical, color="", wrap=wrap))
    if style == "none":
        return [[line.rstrip() for line in block] for block in blocks]
    return blocks


def _column_widths(grid: list[list[str]], index: int) -> list[int]:
    """The width of every line of every cell in one column, at least one cell."""
    cells = [row[index] for row in grid]
    if not any("\n" in cell for cell in cells):
        return [ansi.width(cell) for cell in cells]
    return [ansi.width(line) for cell in cells for line in cell.split("\n")]


def _cell_text(cell: object) -> str:
    """One cell's text, sanitized, with a newline kept as a hard break."""
    text = cell if isinstance(cell, str) else ("" if cell is None else str(cell))
    if text.isprintable():
        # No escape, no control character, no tab and no newline: sanitizing
        # and re-joining it would hand back the string it already is.
        return text
    return "\n".join(_expand_tabs(part) for part in ansi.sanitize_text(text).split("\n"))


def _expand_tabs(text: str) -> str:
    """Turn each tab into the spaces it would occupy from this cell's start.

    A tab measures from the row's start, not the cell's, so a tab left in a
    cell would widen its row by a different amount than it measured here.
    """
    if "\t" not in text:
        return text
    parts = text.split("\t")
    out = [parts[0]]
    used = ansi.width(parts[0])
    for part in parts[1:]:
        jump = ansi.TAB_CELLS - (used % ansi.TAB_CELLS)
        out.append(" " * jump)
        out.append(part)
        used += jump + ansi.width(part)
    return "".join(out)


def _alignments(align: str | Sequence[str], ncols: int) -> list[str]:
    """One ``l``/``r``/``c`` per column, cycling a shorter spec."""
    spec = list(align) if isinstance(align, str) else [str(item) for item in align]
    keys: list[str] = []
    for item in spec:
        key = item.strip().lower()[:1]
        if key not in ("l", "r", "c"):
            raise ValueError(f"Unknown alignment {item!r}. Choose from: l, r, c")
        keys.append(key)
    if not keys:
        keys = ["l"]
    return [keys[index % len(keys)] for index in range(ncols)]


def _fit(naturals: list[int], available: int) -> list[int]:
    """Natural widths shrunk in proportion to fit ``available`` cells.

    Each column takes ``available * natural / total`` cells (never less than
    one, never more than it needs), and the cells integer division drops go to
    the columns with the largest remainders, so the widths sum to ``available``
    and no column is starved.
    """
    total = sum(naturals)
    if total <= available:
        return list(naturals)
    widths = [max(1, natural * available // total) for natural in naturals]
    spare = available - sum(widths)
    if spare < 0:
        # The one-cell floor can push the row past the pane; take the cells
        # back from the widest columns until it fits.
        excess = -spare
        while excess > 0:
            widest = max(range(len(widths)), key=lambda i: (widths[i], -i))
            if widths[widest] <= 1:
                break
            widths[widest] -= 1
            excess -= 1
        return widths
    order = sorted(range(len(naturals)), key=lambda i: (-(naturals[i] * available % total), i))
    while spare > 0:
        grew = False
        for index in order:
            if spare <= 0:
                break
            if widths[index] < naturals[index]:
                widths[index] += 1
                spare -= 1
                grew = True
        if not grew:
            break
    return widths


def _join(
    row: list[str],
    widths: list[int],
    aligns: list[str],
    t: _theme.Theme,
    *,
    separator: str,
    color: str,
    wrap: bool,
) -> list[str]:
    """One table row's lines: each cell wrapped, the shorter ones padded on top."""
    joiner = " " if separator == " " else f"{t.divider_style}{separator}{ansi.RESET}"
    cells = [row[index] if index < len(row) else "" for index in range(len(widths))]
    blocks = [_cell_lines(text, width, wrap) for text, width in zip(cells, widths, strict=True)]
    height = max(len(lines) for lines in blocks)
    out: list[str] = []
    for line_no in range(height):
        parts = [
            _padded(lines[line_no] if line_no < len(lines) else "", width, align, color)
            for lines, width, align in zip(blocks, widths, aligns, strict=True)
        ]
        out.append(joiner.join(parts))
    return out


def _cell_lines(text: str, width: int, wrap: bool) -> list[str]:
    """One cell's text as the lines it occupies at *width*.

    A newline is a hard break; with *wrap* each hard-break segment then
    wraps at word boundaries, and a word wider than the column is hard-split
    on a glyph boundary, as prose is. Only a glyph too wide for even an
    empty line (a CJK glyph in a one-cell column) is cut, with ``…``.
    """
    if not wrap:
        return [ansi.ellipsis(" ".join(text.split("\n")), width)]
    lines: list[str] = []
    for hard in text.split("\n"):
        if ansi.width(hard) <= width:
            lines.append(hard)
            continue
        wrapped = ansi.wrap_cached(hard, width) or [""]
        index = 0
        while index < len(wrapped):
            line = wrapped[index]
            # A wrapped line can end on a zero-width joiner, with the glyph
            # it joins starting the next one. The cell is measured with that
            # glyph joined on (it would cost nothing there), so leaving the
            # joiner at the end would make this row measure a cell short.
            while line.endswith("\u200d") and index + 1 < len(wrapped):
                index += 1
                line += wrapped[index]
            lines.append(ansi.ellipsis(line, width))
            index += 1
    return lines or [""]


def _padded(text: str, width: int, align: str, color: str) -> str:
    """``text`` cut or padded to exactly ``width`` cells, aligned and styled."""
    body = ansi.ellipsis(text, width)
    gap = width - ansi.width(body)
    if gap > 0:
        left = 0 if align == "l" else gap if align == "r" else gap // 2
        body = " " * left + body + " " * (gap - left)
    if color:
        return f"{color}{body}{ansi.RESET}"
    # A cell carrying its own SGR must not style the padding or the next cell.
    return f"{body}{ansi.RESET}" if Escape.ESC in body else body
