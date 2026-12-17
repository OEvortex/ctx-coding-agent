"""Unified diff transcript block."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ctx.code.tui.blocks.base import Block, expanded
from ctx.code.tui.blocks.tools import _display_path
from ctx.term import ansi
from ctx.term import theme as _theme

DIFF_STYLES: tuple[str, ...] = ("minimal", "soft", "bar", "card", "split")
DIFF_STYLE_LABELS: dict[str, str] = {
    "minimal": "No gutter line, clean spacing (default)",
    "soft": "Soft full-width background tint",
    "bar": "Colored left ▎ accent bar",
    "card": "Rounded boxed card per file",
    "split": "Side-by-side two-column diff",
}
_diff_style: str = "minimal"

_BG_DEL_SOFT = "\x1b[48;2;58;24;28m"
_BG_ADD_SOFT = "\x1b[48;2;22;52;32m"


def diff_style() -> str:
    """Return the active diff UI style."""
    return _diff_style


def set_diff_style(style: str) -> str:
    """Set the active diff UI style."""
    global _diff_style
    normalized = style.strip().lower()
    if normalized not in DIFF_STYLES:
        valid = ", ".join(DIFF_STYLES)
        raise ValueError(f"Unknown diff style {style!r}. Choose from: {valid}")
    _diff_style = normalized
    return _diff_style


def _header_rule(path: str, width: int, t: Any) -> str:
    prefix = f"  {t.dim_style}── ± {ansi.RESET}{ansi.BOLD}{_display_path(path)}{ansi.RESET}"
    vis = ansi.width(prefix)
    fill = max(0, width - vis - 1)
    return ansi.clip_ellipsis(f"{prefix} {t.dim_style}{'─' * fill}{ansi.RESET}", width)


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
        style = diff_style()
        out: list[str] = []
        header = 0
        if style == "card":
            out.extend(self._card(lines, width, t))
            header = 1 if self.path else 0
            return self._fold(out, width, header, t)
        if style == "split":
            if self.path:
                out.append(_header_rule(self.path, width, t))
                header = 1
            out.extend(self._split(lines, width, t))
            return self._fold(out, width, header, t)

        if self.path:
            if style == "minimal":
                label = _display_path(self.path)
                out.append(
                    ansi.clip_ellipsis(
                        f"  {t.dim_style}± {ansi.RESET}{ansi.BOLD}{label}{ansi.RESET}", width
                    )
                )
            else:
                out.append(_header_rule(self.path, width, t))
            header = 1
        out.extend(self._unified(lines, width, t, style))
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

    def _unified(
        self, lines: list[tuple[str, str, str]], width: int, t: Any, style: str = "minimal"
    ) -> list[str]:
        """Render unified diff rows in minimal, soft, or bar style."""
        gw = _number_width(lines)
        # Gutter is gw + 7 ("  " + num + " │ " + sign + " "), or gw + 8 for bar.
        gutter_pad = 8 if style == "bar" else 7
        cw = max(width - (gw + gutter_pad), 8)
        out: list[str] = []
        for op, ln, text in lines:
            if op == "~":
                out.append(_unchanged_row(ln, gw, t, style))
                continue
            mark, fg, bg = _diff_look(op, t, style)
            for index, chunk in enumerate(_code_chunks(_escape_text(text), cw)):
                num = ln.rjust(gw) if index == 0 else " " * gw
                sign = mark if index == 0 else f"{t.dim_style}↪{ansi.RESET}"
                if style == "minimal":
                    # ``  206 │+ text``: the historical shape, and the one the
                    # stream-patch test pins.
                    gutter = f"{t.dim_style}  {num} │{ansi.RESET}{sign} "
                elif style == "bar":
                    bar = (
                        f"{t.diff_removed_marker_style}▎{ansi.RESET}"
                        if op == "-"
                        else f"{t.diff_added_marker_style}▎{ansi.RESET}"
                        if op == "+"
                        else " "
                    )
                    gutter = f"{t.dim_style}  {num} │{ansi.RESET}{bar}{sign} "
                else:  # soft
                    gutter = f"{t.dim_style}  {num} │{ansi.RESET} {sign} "

                if style == "soft" and bg:
                    pad = " " * max(0, cw - ansi.width(chunk))
                    out.append(f"{gutter}{bg}{fg}{chunk}{pad}{ansi.RESET}")
                else:
                    out.append(f"{gutter}{fg}{chunk}{ansi.RESET}")
        return out

    def _card(self, lines: list[tuple[str, str, str]], width: int, t: Any) -> list[str]:
        """Render diff inside a rounded box per file."""
        out: list[str] = []
        inner_w = max(20, width - 4)
        if self.path:
            header_txt = f" ± {_display_path(self.path)} "
            fill = max(0, inner_w - ansi.width(header_txt) - 1)
            rule = f"{t.dim_style}{'─' * fill}╮{ansi.RESET}"
            out.append(
                ansi.clip_ellipsis(
                    f"  {t.dim_style}╭─{ansi.RESET}{ansi.BOLD}{header_txt}{ansi.RESET}{rule}",
                    width,
                )
            )
        else:
            out.append(f"  {t.dim_style}╭{'─' * inner_w}╮{ansi.RESET}")

        gw = _number_width(lines)
        cw = max(inner_w - (gw + 6), 8)
        for op, ln, text in lines:
            if op == "~":
                count = int(ln) if ln.isdigit() else 0
                noun = "line" if count == 1 else "lines"
                msg = f" {'·' * min(3, gw)} │ {count} {noun} unchanged"
                pad = " " * max(0, inner_w - ansi.width(msg))
                out.append(f"  {t.dim_style}│{msg}{pad}│{ansi.RESET}")
                continue
            mark, fg, bg = _diff_look(op, t, "soft")
            for index, chunk in enumerate(_code_chunks(_escape_text(text), cw)):
                num = ln.rjust(gw) if index == 0 else " " * gw
                sign = mark if index == 0 else f"{t.dim_style}↪{ansi.RESET}"
                pad = " " * max(0, cw - ansi.width(chunk))
                body = (
                    f"{bg}{fg}{chunk}{pad}{ansi.RESET}" if bg else f"{fg}{chunk}{pad}{ansi.RESET}"
                )
                lead = f"  {t.dim_style}│{ansi.RESET} {t.dim_style}{num} │{ansi.RESET}"
                out.append(f"{lead} {sign} {body} {t.dim_style}│{ansi.RESET}")
        out.append(f"  {t.dim_style}╰{'─' * inner_w}╯{ansi.RESET}")
        return out

    def _split(self, lines: list[tuple[str, str, str]], width: int, t: Any) -> list[str]:
        """Render diff as a two-column side-by-side view."""
        out: list[str] = []
        col_w = max(20, (width - 5) // 2)
        gw = _number_width(lines)
        i = 0
        while i < len(lines):
            op, ln, text = lines[i]
            if op == "~":
                count = int(ln) if ln.isdigit() else 0
                noun = "line" if count == 1 else "lines"
                msg = f"··· {count} {noun} unchanged"
                out.append(f"  {t.dim_style}{msg.center(max(1, width - 2))}{ansi.RESET}")
                i += 1
                continue
            if op == " ":
                clean = _escape_text(text)
                txt = ansi.clip(clean, max(1, col_w - gw - 1))
                pad = " " * max(0, col_w - gw - 1 - ansi.width(txt))
                cell = f"{t.dim_style}{ln.rjust(gw)} {ansi.RESET}{t.diff_ctx_style}{txt}{pad}"
                row = f"  {cell}{ansi.RESET} {t.dim_style}│{ansi.RESET} {cell}{ansi.RESET}"
                out.append(row)
                i += 1
                continue
            dels: list[tuple[str, str]] = []
            adds: list[tuple[str, str]] = []
            while i < len(lines) and lines[i][0] == "-":
                dels.append((lines[i][1], _escape_text(lines[i][2])))
                i += 1
            while i < len(lines) and lines[i][0] == "+":
                adds.append((lines[i][1], _escape_text(lines[i][2])))
                i += 1
            code_w = max(1, col_w - gw - 3)
            for r in range(max(len(dels), len(adds))):
                if r < len(dels):
                    dl, dt = dels[r]
                    txt = ansi.clip(dt, code_w)
                    pad = " " * max(0, code_w - ansi.width(txt))
                    prefix = f"{t.dim_style}{dl.rjust(gw)} {ansi.RESET}{_BG_DEL_SOFT}"
                    left = f"{prefix}{t.diff_removed_style}- {txt}{pad}{ansi.RESET}"
                else:
                    left = " " * col_w
                if r < len(adds):
                    al, at = adds[r]
                    txt = ansi.clip(at, code_w)
                    pad = " " * max(0, code_w - ansi.width(txt))
                    prefix = f"{t.dim_style}{al.rjust(gw)} {ansi.RESET}{_BG_ADD_SOFT}"
                    right = f"{prefix}{t.diff_added_style}+ {txt}{pad}{ansi.RESET}"
                else:
                    right = " " * col_w
                out.append(f"  {left} {t.dim_style}│{ansi.RESET} {right}")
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


def _diff_look(op: str, t: Any, style: str = "minimal") -> tuple[str, str, str]:
    """The sign, text style and background for one diff line."""
    if op == "+":
        bg = _BG_ADD_SOFT if style == "soft" else ""
        return f"{t.diff_added_marker_style}+{ansi.RESET}", t.diff_added_style, bg
    if op == "-":
        bg = _BG_DEL_SOFT if style == "soft" else ""
        return f"{t.diff_removed_marker_style}-{ansi.RESET}", t.diff_removed_style, bg
    return " ", t.diff_ctx_style, ""


def _unchanged_row(count: str, gw: int, t: Any, style: str = "minimal") -> str:
    """The elision row for a run of unchanged lines above, between or below."""
    lines = int(count) if count.isdigit() else 0
    noun = "line" if lines == 1 else "lines"
    if style == "minimal":
        return f"{t.dim_style}  {' ' * gw}   ··· {lines} {noun} unchanged{ansi.RESET}"
    dots = "·" * min(3, gw)
    return f"{t.dim_style}  {dots.rjust(gw)} │ {lines} {noun} unchanged{ansi.RESET}"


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
