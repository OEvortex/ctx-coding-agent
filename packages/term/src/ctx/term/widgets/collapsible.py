"""Collapsible and accordion widgets."""

from __future__ import annotations

from typing import Any

from .. import ansi, canvas, layout
from ..events import Message
from ..reactive import reactive
from ..style import content_rect
from ..widget import Widget
from .containers import Container, Vertical

__all__ = ["Accordion", "Collapsible"]


class Collapsible(Container):
    """A titled container whose body can be folded away."""

    can_focus = True
    collapsed = reactive(False)

    def __init__(
        self, title: str, *children: Widget, collapsed: bool = False, **kwargs: Any
    ) -> None:
        super().__init__(*children, **kwargs)
        self.title = title
        self.collapsed = collapsed
        self._focus_state: dict[int, bool] = {}

    def on_mount(self) -> None:
        for child in self.children:
            for node in child.walk():
                self._focus_state[id(node)] = node.can_focus
        self._sync_focus()

    def watch_collapsed(self, _old: bool, value: bool) -> None:
        if self.mounted:
            if value:
                self._blur_inside()
            self._sync_focus()

    def toggle(self) -> None:
        self.collapsed = not self.collapsed

    def _blur_inside(self) -> None:
        if self.app is None:
            return
        node = self.app.focused
        while node is not None and node is not self:
            if node.parent is self:
                self.app.blur()
                return
            node = node.parent

    def _sync_focus(self) -> None:
        for child in self.children:
            for node in child.walk():
                original = self._focus_state.setdefault(id(node), node.can_focus)
                node.can_focus = False if self.collapsed else original

    def render(self, cols: int, rows: int) -> list[str]:
        style = self.computed_style(width=cols)
        inner = content_rect(layout.Rect(0, 0, cols, rows), style)
        if inner.width <= 0 or inner.height <= 0:
            return [""] * max(0, rows)
        marker = "▸" if self.collapsed else "▾"
        focus = "›" if self.has_focus else " "
        header = ansi.ellipsis(f"{focus} {marker} {self.title}", inner.width)
        layers = [canvas.Layer([header], inner.x, inner.y, inner.width, 1)]
        if not self.collapsed and inner.height > 1:
            body = layout.Rect(inner.x, inner.y + 1, inner.width, inner.height - 1)
            body_rows = self._paint_children(self.children, body, style, cols, rows)
            layers.insert(0, canvas.Layer(body_rows, 0, 0, cols, rows))
        return canvas.compose(layers, cols, rows)

    def on_key(self, message: Message) -> None:
        if getattr(message, "key", "") in ("enter", "space", " "):
            self.toggle()
            message.stop()


class Accordion(Vertical):
    """A vertical stack of collapsibles where one section stays open."""

    def __init__(self, *items: Collapsible, expanded: int | None = None, **kwargs: Any) -> None:
        super().__init__(*items, **kwargs)
        self.expanded = expanded
        self._initial_expanded = expanded

    def on_mount(self) -> None:
        if self._initial_expanded is not None:
            self.expand(self._initial_expanded)

    def expand(self, index: int) -> None:
        if not self.children:
            return
        index = max(0, min(int(index), len(self.children) - 1))
        self.expanded = index
        for position, child in enumerate(self.children):
            if isinstance(child, Collapsible):
                child.collapsed = position != index
        self.refresh()

    def collapse(self) -> None:
        self.expanded = None
        for child in self.children:
            if isinstance(child, Collapsible):
                child.collapsed = True
        self.refresh()
