"""Scrolling containers and reusable scrollbars."""

from __future__ import annotations

from typing import Any

from .. import canvas, layout
from ..events import Message
from ..style import content_rect
from ..widget import Widget

__all__ = ["ScrollView", "Scrollbar", "render_scrollbar"]


def render_scrollbar(
    total: int, visible: int, offset: int, *, track: str = "│", thumb: str = "█"
) -> list[str]:
    """Vertical scrollbar cells for ``visible`` rows."""
    if visible <= 0:
        return []
    if total <= visible:
        return [" "] * visible
    size = max(1, round(visible * visible / total))
    start = round(offset / max(1, total - visible) * (visible - size))
    return [thumb if start <= row < start + size else track for row in range(visible)]


class Scrollbar:
    """Reusable vertical scrollbar renderer."""

    def __init__(self, *, track: str = "│", thumb: str = "█") -> None:
        self.track = track
        self.thumb = thumb

    def render(self, total: int, visible: int, offset: int) -> list[str]:
        return render_scrollbar(total, visible, offset, track=self.track, thumb=self.thumb)


class ScrollView(Widget):
    """Scroll one child widget inside a clipped viewport."""

    can_focus = True

    def __init__(
        self,
        content: Widget | None = None,
        *,
        content_height: int | None = None,
        scrollbar: Scrollbar | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.content = content
        self.content_height = content_height
        self.scrollbar = scrollbar or Scrollbar()
        self.offset = 0
        self._visible = 0
        self._total = 0
        self._render_size: tuple[int, int] | None = None

    def compose(self):
        return [self.content] if self.content is not None else ()

    def render(self, cols: int, rows: int) -> list[str]:
        style = self.computed_style(width=cols)
        inner = content_rect(layout.Rect(0, 0, cols, rows), style)
        if self.content is None or inner.width <= 0 or inner.height <= 0:
            return [""] * max(0, rows)
        content_height = self.content_height
        if content_height is None:
            content_height = self.content.computed_style(width=inner.width).height or inner.height
        scrollable = content_height > inner.height
        content_width = max(1, inner.width - (1 if scrollable else 0))
        render_height = max(inner.height, content_height)
        content_rows = self.content.render_styled(content_width, render_height)
        total = max(content_height, len(content_rows))
        self._visible = inner.height
        self._total = total
        self._render_size = (content_width, render_height)
        limit = max(0, total - inner.height)
        self.offset = max(0, min(self.offset, limit))
        window = content_rows[self.offset : self.offset + inner.height]
        layers = [canvas.Layer(window, inner.x, inner.y, content_width, inner.height)]
        if scrollable:
            bars = self.scrollbar.render(total, inner.height, self.offset)
            layers.append(canvas.Layer(bars, inner.x + content_width, inner.y, 1, inner.height))
        return canvas.compose(layers, cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key in ("up", "k"):
            self.scroll_by(-1)
        elif key in ("down", "j"):
            self.scroll_by(1)
        elif key in ("pageup",):
            self.scroll_by(-max(1, self._visible - 1))
        elif key in ("pagedown",):
            self.scroll_by(max(1, self._visible - 1))
        elif key == "home":
            self.offset = 0
            self.refresh()
        elif key == "end":
            self.offset = max(0, self._total - self._visible)
            self.refresh()
        else:
            return
        message.stop()

    def on_mouse(self, message: Message) -> None:
        event = getattr(message, "event", "")
        if "wheelup" in event:
            self.scroll_by(-1)
            message.stop()
        elif "wheeldown" in event:
            self.scroll_by(1)
            message.stop()

    def on_focus(self, message: Message) -> None:
        self._reveal_focus(getattr(message, "sender", None))

    def _reveal_focus(self, widget: Widget | None) -> None:
        if self.content is None or widget is None or widget is self:
            return
        position = self._content_position(widget)
        if position is None:
            return
        top, height = position
        if height <= 0:
            height = 1
        limit = max(0, self._total - self._visible)
        offset = self.offset
        if top < offset:
            offset = top
        elif top + height > offset + self._visible:
            offset = top + height - self._visible
        offset = max(0, min(offset, limit))
        if offset != self.offset:
            self.offset = offset
            self.refresh()

    def _content_position(self, widget: Widget) -> tuple[int, int] | None:
        content = self.content
        if self._render_size is None or content is None:
            return None
        chain: list[Widget] = []
        node: Widget | None = widget
        while node is not None and node is not content:
            chain.append(node)
            node = node.parent
        if node is not content:
            return None
        chain.append(content)
        chain.reverse()
        width, height = self._render_size
        x = y = 0
        for index in range(len(chain) - 1):
            ancestor = chain[index]
            child = chain[index + 1]
            rects = getattr(ancestor, "child_rects", None)
            if rects is None:
                return None
            match = next((rect for node_w, rect in rects(width, height) if node_w is child), None)
            if match is None:
                return None
            x += match.x
            y += match.y
            width, height = match.width, match.height
        return y, height

    def scroll_by(self, delta: int) -> None:
        limit = max(0, self._total - self._visible)
        self.offset = max(0, min(self.offset + delta, limit))
        self.refresh()

    def scroll_to(self, offset: int) -> None:
        limit = max(0, self._total - self._visible)
        self.offset = max(0, min(offset, limit))
        self.refresh()
