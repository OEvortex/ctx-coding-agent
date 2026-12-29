"""Markdown, scrollable markdown, and diff widgets."""

from __future__ import annotations

from typing import Any

from .. import diff as _diff
from .. import markdown as _markdown
from ..events import Message
from ..reactive import reactive
from ..widget import Widget
from .basic import _fit

__all__ = ["Diff", "Markdown", "MarkdownViewer"]


class Markdown(Widget):
    text = reactive("")
    streaming = reactive(False)

    def __init__(self, text: str = "", *, streaming: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.text = text
        self.streaming = streaming

    def render(self, cols: int, rows: int) -> list[str]:
        return _fit(_markdown.render(str(self.text), cols, streaming=self.streaming), cols, rows)


class MarkdownViewer(Widget):
    can_focus = True
    text = reactive("")
    streaming = reactive(False)

    def __init__(self, text: str = "", *, streaming: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.text = text
        self.streaming = streaming
        self.offset = 0
        self._view_height = 0
        self._total = 0

    def render(self, cols: int, rows: int) -> list[str]:
        content = _markdown.render(str(self.text), cols, streaming=self.streaming)
        self._total = len(content)
        self._view_height = max(1, rows)
        limit = max(0, self._total - self._view_height)
        self.offset = max(0, min(self.offset, limit))
        visible = content[self.offset : self.offset + self._view_height]
        return _fit(visible, cols, rows)

    def scroll_by(self, delta: int) -> None:
        limit = max(0, self._total - self._view_height)
        self.offset = max(0, min(self.offset + delta, limit))
        self.refresh()

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key in ("up", "k"):
            self.scroll_by(-1)
        elif key in ("down", "j"):
            self.scroll_by(1)
        elif key == "pageup":
            self.scroll_by(-max(1, self._view_height - 1))
        elif key == "pagedown":
            self.scroll_by(max(1, self._view_height - 1))
        elif key == "home":
            self.offset = 0
            self.refresh()
        elif key == "end":
            self.offset = max(0, self._total - self._view_height)
            self.refresh()
        else:
            return
        message.stop()


class Diff(Widget):
    old = reactive("")
    new = reactive("")
    path = reactive("")
    style = reactive("unified")

    def __init__(
        self,
        old: str = "",
        new: str = "",
        *,
        path: str = "",
        style: str = "unified",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.old = old
        self.new = new
        self.path = path
        self.style = style

    def render(self, cols: int, rows: int) -> list[str]:
        out = _diff.render(
            str(self.old), str(self.new), cols, path=str(self.path) or None, style=self.style
        )
        return _fit(out, cols, rows)
