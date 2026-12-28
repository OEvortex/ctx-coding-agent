"""Tabbed container widget."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .. import canvas, chrome, layout
from ..style import content_rect
from ..widget import Widget

__all__ = ["TabbedContent"]


class TabbedContent(Widget):
    """A tab strip over one active child widget."""

    def __init__(
        self, tabs: Sequence[tuple[str, Widget]], *, active: int = 0, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self._tabs = list(tabs)
        self.active = max(0, min(int(active), max(0, len(self._tabs) - 1)))
        self._focus_state: dict[int, bool] = {}

    def compose(self):
        return [widget for _, widget in self._tabs]

    def on_mount(self) -> None:
        for _label, widget in self._tabs:
            for node in widget.walk():
                self._focus_state[id(node)] = node.can_focus
        self._sync_focus()

    def select(self, index: int) -> None:
        if not self._tabs:
            return
        new = max(0, min(int(index), len(self._tabs) - 1))
        if new != self.active:
            previous = self._tabs[self.active][1]
            self.active = new
            if self.mounted:
                self._blur_inside(previous)
                self._sync_focus()
        self.refresh()

    def _blur_inside(self, widget: Widget) -> None:
        if self.app is None:
            return
        node = self.app.focused
        while node is not None:
            if node is widget:
                self.app.blur()
                return
            node = node.parent

    def _sync_focus(self) -> None:
        for index, (_label, widget) in enumerate(self._tabs):
            for node in widget.walk():
                original = self._focus_state.setdefault(id(node), node.can_focus)
                node.can_focus = original if index == self.active else False

    def render(self, cols: int, rows: int) -> list[str]:
        if not self._tabs:
            return [""] * max(0, rows)
        style = self.computed_style(width=cols)
        inner = content_rect(layout.Rect(0, 0, cols, rows), style)
        if inner.width <= 0 or inner.height <= 0:
            return [""] * max(0, rows)
        label_rows = chrome.tabs([label for label, _ in self._tabs], self.active, inner.width)
        body_height = max(0, inner.height - len(label_rows))
        active_widget = self._tabs[self.active][1]
        body_rows = active_widget.render_styled(inner.width, body_height) if body_height else []
        layers = [
            canvas.Layer(label_rows, inner.x, inner.y, inner.width, len(label_rows)),
            canvas.Layer(body_rows, inner.x, inner.y + len(label_rows), inner.width, body_height),
        ]
        return canvas.compose(layers, cols, rows)
