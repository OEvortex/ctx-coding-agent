"""Unified diff transcript block."""

from __future__ import annotations

from dataclasses import dataclass, field

from ctx.code.tui.blocks.base import Block
from ctx.term import diff as _diff

DIFF_STYLES: tuple[str, ...] = ("minimal", "soft", "bar", "card", "split")
DIFF_STYLE_LABELS: dict[str, str] = {
    "minimal": "No gutter line, clean spacing (default)",
    "soft": "Soft full-width background tint",
    "bar": "Colored left ▎ accent bar",
    "card": "Rounded boxed card per file",
    "split": "Side-by-side two-column diff",
}
#: This block's names for the library's shapes: ``minimal`` is the one-column
#: shape the transcript has always painted.
_LIBRARY_STYLES: dict[str, str] = {
    "minimal": "unified",
    "soft": "soft",
    "bar": "bar",
    "card": "card",
    "split": "split",
}
_diff_style: str = "minimal"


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


#: The cursor on a half-written row of a diff whose patch is still arriving.
STREAMING_CARET = "\u258f"


@dataclass
class DiffOutput(Block):
    """A patch's diff in one column, with a ruler gutter and wrapped lines.

    Long lines wrap instead of being cut: a diff is the one place where the
    end of a line matters. A patch always prints its whole diff: it is the
    record of what the tool changed, not a preview to be unfolded.
    """

    lines: list[tuple[str, str, str]] = field(default_factory=list)
    """List of (op, line_number, text) where op is '+', '-', or ' '."""
    path: str = ""
    """The file the lines belong to; empty when the block holds one file's diff."""
    #: The patch is still being written: the last row is left open with a caret.
    streaming: bool = False
    #: Its own kind, so spacing can keep it welded under the row that edited.
    kind: str = "diff"

    def rows(self, width: int) -> list[str]:
        if not self.lines:
            return []
        # The style is module state, not a field, so it rides in the memo key
        # beside the revision the viewport validates with.
        style = _LIBRARY_STYLES[diff_style()]
        # Row count too: a streamed patch appends to ``lines`` in place.
        memo = self._recall(width, style, len(self.lines))
        if memo is not None:
            return memo
        lines = self._with_caret() if self.streaming else self.lines
        return self._remember(
            width,
            _diff.render_rows(lines, width, path=self.path or None, style=style),
            style,
            len(self.lines),
        )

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
