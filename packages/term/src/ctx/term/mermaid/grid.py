"""A character grid whose line cells merge into box-drawing glyphs.

Diagram renderers place exact glyphs (node boxes, labels, arrowheads) and draw
connectors as *masks* of the directions they run in. Overlapping connectors
merge -- two crossing lines become ``┼``, a T-junction ``┬`` -- so routes can
be drawn independently without either knowing about the other. Text and boxes
*lock* their cells: a connector passing under a label leaves the label alone.

The grid is dense rows of cells that grow on demand: one glyph slot, one mask
slot and one lock byte per cell, so painting and rendering are plain list
indexing with no per-cell dict lookups or width calls.
"""

from __future__ import annotations

from ctx.term import ansi

U, D, L, R = 1, 2, 4, 8

_GLYPHS = {
    0: " ",
    U: "│",
    D: "│",
    U | D: "│",
    L: "─",
    R: "─",
    L | R: "─",
    R | D: "┌",
    L | D: "┐",
    R | U: "└",
    L | U: "┘",
    U | D | R: "├",
    U | D | L: "┤",
    D | L | R: "┬",
    U | L | R: "┴",
    U | D | L | R: "┼",
}
_GLYPH_TABLE = tuple(_GLYPHS.get(mask, " ") for mask in range(16))

#: Arrowheads by the direction the edge is travelling.
ARROW = {D: "▼", U: "▲", R: "▶", L: "◀"}


class Grid:
    """Rows of cells: explicit glyphs on top of merged connector masks."""

    def __init__(self) -> None:
        self._glyphs: list[list[str | None]] = []
        self._masks: list[list[int]] = []
        self._locked: list[bytearray] = []
        #: Last column written per row; ``-1`` when the row is untouched, so
        #: rendering never scans past a row's rightmost cell.
        self._row_end: list[int] = []
        self._cap = 0
        self._max_x = -1
        self._wide = False

    def reserve(self, cols: int, rows: int) -> None:
        """Pre-size the grid so painting does not grow it row by row."""
        if cols > self._cap:
            cap = max(cols, self._cap)
            extra = cap - self._cap
            self._cap = cap
            pad = [None] * extra
            zeros = [0] * extra
            locks = bytes(extra)
            for row, masks, lock in zip(self._glyphs, self._masks, self._locked, strict=True):
                row.extend(pad)
                masks.extend(zeros)
                lock.extend(locks)
        need = rows - len(self._glyphs)
        if need > 0:
            cap = self._cap
            self._glyphs.extend([None] * cap for _ in range(need))
            self._masks.extend([0] * cap for _ in range(need))
            self._locked.extend(bytearray(cap) for _ in range(need))
            self._row_end.extend([-1] * need)

    def _ensure_cols(self, x: int) -> None:
        if x < self._cap:
            return
        cap = max(x + 1, self._cap * 2, 16)
        extra = cap - self._cap
        self._cap = cap
        pad = [None] * extra
        zeros = [0] * extra
        locks = bytes(extra)
        for row, masks, lock in zip(self._glyphs, self._masks, self._locked, strict=True):
            row.extend(pad)
            masks.extend(zeros)
            lock.extend(locks)

    def _ensure_rows(self, y: int) -> None:
        rows = len(self._glyphs)
        if y < rows:
            return
        cap = self._cap
        blanks = [None] * cap
        while len(self._glyphs) <= y:
            self._glyphs.append(list(blanks))
            self._masks.append([0] * cap)
            self._locked.append(bytearray(cap))
            self._row_end.append(-1)

    def put(self, x: int, y: int, ch: str) -> None:
        """Write one exact glyph and lock the cell."""
        if x >= self._cap:
            self._ensure_cols(x)
        if y >= len(self._glyphs):
            self._ensure_rows(y)
        self._glyphs[y][x] = ch
        self._locked[y][x] = 1
        if x > self._row_end[y]:
            self._row_end[y] = x
        if x > self._max_x:
            self._max_x = x

    def put_text(self, x: int, y: int, text: str) -> int:
        """Write a plain string starting at *x*; returns the column after it."""
        text = text.expandtabs(1)
        if text.isascii() and text.isprintable():
            end = x + len(text)
            if end - 1 >= self._cap:
                self._ensure_cols(end - 1)
            if y >= len(self._glyphs):
                self._ensure_rows(y)
            self._glyphs[y][x:end] = text
            self._locked[y][x:end] = b"\x01" * len(text)
            if end - 1 > self._row_end[y]:
                self._row_end[y] = end - 1
            if end - 1 > self._max_x:
                self._max_x = end - 1
            return end
        for ch in text:
            if ch == "\n":
                continue
            size = ansi.char_width(ch)
            if size != 1:
                self._wide = True
            if size == 0:
                prev = x - 1
                if 0 <= prev < self._cap and y < len(self._glyphs):
                    prior = self._glyphs[y][prev]
                    if prior is not None:
                        self._glyphs[y][prev] = prior + ch
                continue
            if x + size > self._cap:
                self._ensure_cols(x + size - 1)
            if y >= len(self._glyphs):
                self._ensure_rows(y)
            self._glyphs[y][x] = ch
            self._locked[y][x] = 1
            if size == 2:
                self._glyphs[y][x + 1] = ""
                self._locked[y][x + 1] = 1
            if x + size - 1 > self._row_end[y]:
                self._row_end[y] = x + size - 1
            if x + size - 1 > self._max_x:
                self._max_x = x + size - 1
            x += size
        return x

    def put_run(self, y: int, x0: int, x1: int, ch: str) -> None:
        """Write one glyph across the inclusive column range on row *y*."""
        if x1 < x0:
            x0, x1 = x1, x0
        if x1 >= self._cap:
            self._ensure_cols(x1)
        if y >= len(self._glyphs):
            self._ensure_rows(y)
        count = x1 - x0 + 1
        self._glyphs[y][x0 : x1 + 1] = [ch] * count
        self._locked[y][x0 : x1 + 1] = b"\x01" * count
        if x1 > self._row_end[y]:
            self._row_end[y] = x1
        if x1 > self._max_x:
            self._max_x = x1

    def put_column(self, x: int, y0: int, y1: int, ch: str) -> None:
        """Write one glyph down the inclusive row range at column *x*."""
        if y1 < y0:
            y0, y1 = y1, y0
        if x >= self._cap:
            self._ensure_cols(x)
        if y1 >= len(self._glyphs):
            self._ensure_rows(y1)
        glyphs, locked, ends = self._glyphs, self._locked, self._row_end
        for y in range(y0, y1 + 1):
            glyphs[y][x] = ch
            locked[y][x] = 1
            if x > ends[y]:
                ends[y] = x
        if x > self._max_x:
            self._max_x = x

    def text_width(self, text: str) -> int:
        return ansi.width(text)

    def connect(self, x: int, y: int, mask: int) -> None:
        """Add connector directions to a cell; locked cells are untouched."""
        if not mask:
            return
        if x >= self._cap:
            self._ensure_cols(x)
        if y >= len(self._glyphs):
            self._ensure_rows(y)
        if not self._locked[y][x]:
            self._masks[y][x] |= mask
            if x > self._row_end[y]:
                self._row_end[y] = x
            if x > self._max_x:
                self._max_x = x

    def vline(self, x: int, y0: int, y1: int) -> None:
        """Vertical segment through the inclusive range *y0*..*y1*."""
        if y1 < y0:
            y0, y1 = y1, y0
        for y in range(y0, y1 + 1):
            mask = (D if y < y1 else 0) | (U if y > y0 else 0)
            self.connect(x, y, mask)

    def hline(self, y: int, x0: int, x1: int) -> None:
        """Horizontal segment through the inclusive range *x0*..*x1*."""
        if x1 < x0:
            x0, x1 = x1, x0
        for x in range(x0, x1 + 1):
            mask = (R if x < x1 else 0) | (L if x > x0 else 0)
            self.connect(x, y, mask)

    def arrow(self, x: int, y: int, direction: int, ch: str | None = None) -> None:
        """An arrowhead at (x, y) pointing in *direction*."""
        self.connect(x, y, direction)
        self.put(x, y, ch or ARROW[direction])

    def render(self, cols: int) -> list[str]:
        """Grid rows, trailing blanks stripped, clipped to *cols*."""
        if not self._glyphs:
            return []
        table = _GLYPH_TABLE
        rows: list[str] = []
        for glyphs, masks, end in zip(self._glyphs, self._masks, self._row_end, strict=True):
            if end < 0:
                rows.append("")
                continue
            cells: list[str] = []
            append = cells.append
            for i in range(end + 1):
                ch = glyphs[i]
                append(table[masks[i]] if ch is None else ch)
            rows.append("".join(cells).rstrip())
        while rows and not rows[-1]:
            rows.pop()
        while rows and not rows[0]:
            rows.pop(0)
        if cols > 0 and (self._wide or self._max_x >= cols or ansi.char_width("─") != 1):
            rows = [ansi.clip(row, cols) for row in rows]
        return rows
