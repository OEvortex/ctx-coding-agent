"""Small developer inspection helpers for ctx.term widgets."""

from __future__ import annotations

from typing import Any

from . import ansi
from .widget import Widget

__all__ = ["DevConsole", "inspector", "render_tree"]


def render_tree(widget: Widget, *, indent: int = 0) -> list[str]:
    """A readable snapshot of the mounted widget tree."""
    details = []
    if widget.id:
        details.append(f"#{widget.id}")
    if widget.classes:
        details.append("." + ".".join(sorted(widget.classes)))
    suffix = f" {' '.join(details)}" if details else ""
    focus = " *" if widget.has_focus else ""
    lines = [f"{'  ' * indent}{type(widget).__name__}{suffix}{focus}"]
    for child in widget.children:
        lines.extend(render_tree(child, indent=indent + 1))
    return lines


def inspector(app: Any) -> str:
    """Render the active screen tree as text."""
    return "\n".join(render_tree(app.screen))


class DevConsole(Widget):
    """A small in-memory log pane for debugging an app."""

    def __init__(self, *, max_lines: int = 200, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.max_lines = max(1, int(max_lines))
        self.lines: list[str] = []

    def append(self, message: object) -> None:
        for line in str(message).splitlines() or [""]:
            self.lines.append(line)
        if len(self.lines) > self.max_lines:
            del self.lines[: len(self.lines) - self.max_lines]
        self.refresh()

    def clear(self) -> None:
        self.lines.clear()
        self.refresh()

    def render(self, cols: int, rows: int) -> list[str]:
        visible = self.lines[-rows:] if rows > 0 else []
        out = [ansi.pad(ansi.clip(row, cols), cols) for row in visible]
        while len(out) < rows:
            out.append(" " * max(0, cols))
        return out
