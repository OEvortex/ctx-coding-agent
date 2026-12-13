"""Unified diff transcript block."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ctx.code.tui.blocks.base import Block, expanded
from ctx.code.tui.blocks.tools import _display_path
from ctx.term import ansi
from ctx.term import theme as _theme


@dataclass
class DiffOutput(Block):
    """A patch's diff in one column, with a ruler gutter and wrapped lines.

    Long lines wrap instead of being cut: a diff is the one place where the
    end of a line matters. A finished diff is folded to a preview behind
    ctrl+o (see :data:`DIFF_PREVIEW_ROWS`); a streaming one is not.
    """

    lines: list[tuple[str, str, str]] = field(default_factory=list)
    """List of (op, line_number, text) where op is '+', '-', or ' '."""
    path: str = ""
    """The file the lines belong to; empty when the block holds one file's diff."""
    #: The patch is still being written: the last row is left open with a caret.
    streaming: bool = False
    #: This section's share of the collapsed preview budget; ``None`` is the
    #: full :data:`DIFF_PREVIEW_ROWS`. A multi-file patch spends one budget
    #: across its sections in file order, so it prints one preview per patch,
    #: not one per file.
    preview_rows: int | None = None
    #: Its own kind, so spacing can keep it welded under the row that edited.
    kind: str = "diff"

    def rows(self, width: int) -> list[str]:
        if not self.lines:
            return []
        lines = self._with_caret() if self.streaming else self.lines
        t = _theme.current()
        out: list[str] = []
        header = 0
        if self.path:
            path = f"  {t.dim_style}± {_display_path(self.path)}{ansi.RESET}"
            out.append(ansi.clip_ellipsis(path, width))
            header = 1
        out.extend(self._unified(lines, width, t))
        return self._fold(out, width, header, t)

    def _fold(self, rows: list[str], width: int, header: int, t: Any) -> list[str]:
        """A finished diff's preview: the first rows, the rest behind ctrl+o.

        Collapsed, a patch prints :data:`DIFF_PREVIEW_ROWS` rendered diff rows
        (the ``± path`` header always prints) and a fold hint for the rest, so
        creating a long file does not flood the transcript and push the
        conversation off screen. Streaming is exempt: the arriving rows are
        the live preview, already capped where they are built.
        """
        if self.streaming or expanded():
            return rows
        shown = DIFF_PREVIEW_ROWS if self.preview_rows is None else max(0, self.preview_rows)
        if len(rows) - header <= shown:
            return rows
        hidden = len(rows) - header - shown
        hint = f"  {t.dim_style}… {hidden} more rows (ctrl+o to view){ansi.RESET}"
        return [*rows[: header + shown], ansi.clip_ellipsis(hint, width)]

    def _with_caret(self) -> list[tuple[str, str, str]]:
        """The rows so far, with a caret on the line the stream is still writing.

        The caret is the one mark that separates text that has arrived from text
        that is still coming. A line the stream has only reached the start of
        gets none: a bare caret under a ``+`` reads as an empty hunk line.
        """
        if not self.lines or not self.lines[-1][2]:
            return self.lines
        op, ln, text = self.lines[-1]
        return [*self.lines[:-1], (op, ln, text + STREAMING_CARET)]

    def _unified(self, lines: list[tuple[str, str, str]], width: int, t: Any) -> list[str]:
        """One column: ``  206 │- text``, wrapped under the code's own indent."""
        gw = _number_width(lines)
        # Two spaces, the number, " │" and the sign+space: the gutter is six
        # cells wider than the number, and a row one cell past `width` would
        # wrap the terminal and shift every row below it.
        cw = max(width - (gw + 6), 8)
        out: list[str] = []
        for op, ln, text in lines:
            if op == "~":
                out.append(_unchanged_row(ln, t))
                continue
            mark, style, bg = _diff_look(op, t)
            for index, chunk in enumerate(_code_chunks(_escape_text(text), cw)):
                if index == 0:
                    gutter = f"{t.dim_style}  {ln.rjust(gw)} │{ansi.RESET}{mark} "
                else:
                    gutter = f"{t.dim_style}  {' ' * gw} │{ansi.RESET}  "
                out.append(f"{gutter}{bg}{style}{chunk}{ansi.RESET}")
        return out


#: Rows of diff a finished patch prints before "ctrl+o to view" (the ``± path``
#: header row is printed on top of this budget, and a fold hint replaces the
#: rest). The budget is per patch, spent across its files in order. Long
#: enough for a small hunk with its context; short enough that a created file
#: cannot take over the transcript.
DIFF_PREVIEW_ROWS = 10

#: The cursor on a half-written row of a diff whose patch is still arriving.
STREAMING_CARET = "\u258f"


def _number_width(lines: list[tuple[str, str, str]]) -> int:
    return max((len(ln) for _op, ln, _text in lines if ln), default=1)


def _diff_look(op: str, t: Any) -> tuple[str, str, str]:
    """The sign, text style and background for one diff line."""
    if op == "+":
        return f"{t.diff_added_marker_style}+{ansi.RESET}", t.diff_added_style, "\x1b[48;5;22m"
    if op == "-":
        return f"{t.diff_removed_marker_style}-{ansi.RESET}", t.diff_removed_style, "\x1b[48;5;52m"
    return " ", t.diff_ctx_style, ""


def _unchanged_row(count: str, t: Any) -> str:
    """The elision row for a run of unchanged lines above, between or below."""
    lines = int(count) if count.isdigit() else 0
    noun = "line" if lines == 1 else "lines"
    return f"  {t.dim_style}⋯ {lines} {noun} unchanged{ansi.RESET}"


def _code_chunks(text: str, cw: int) -> list[str]:
    """Wrap code at ``cw``, hanging continuation rows under its own indent.

    Every row it returns fits in ``cw`` cells: an indent that ate the whole
    column, or a floor on the wrap width, would push the row past the terminal
    and wrap the frame itself.
    """
    body = text.lstrip(" ")
    indent = min(len(text) - len(body), max(cw // 2, 0), max(cw - 1, 0))
    if not body:
        return [""]
    budget = max(cw - indent, 1)
    chunks: list[str] = []
    for chunk in ansi.wrap(body, budget):
        # wrap() never splits a word that starts the row, so a long identifier
        # can still come back wider than the column; a diff row may not be.
        chunks.extend(ansi.hard_wrap(chunk, budget) if ansi.width(chunk) > budget else [chunk])
    hang = " " * indent
    return [hang + chunks[0], *(hang + chunk for chunk in chunks[1:])]


#: C0 and C1 controls except tab: file content is painted to the terminal here.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _escape_text(text: str) -> str:
    """Strip control characters and trailing whitespace from diff text.

    A diff is the one transcript row that paints a file's own bytes, so a file
    containing ``ESC[2J`` or an OSC title would otherwise clear the screen or
    spoof it -- and every width measurement counts those bytes as zero cells.
    """
    return _CONTROL_RE.sub("", text).rstrip()
