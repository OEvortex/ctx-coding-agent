"""Overlay and modal containers."""

from __future__ import annotations

from typing import Any

from .. import canvas, layout
from ..binding import Binding
from ..style import content_rect
from ..widget import Widget

__all__ = ["ModalContainer", "Overlay"]


class Overlay(Widget):
    """Paint an overlay widget centred above an optional base widget."""

    def __init__(
        self,
        overlay: Widget,
        *,
        base: Widget | None = None,
        width: int | None = None,
        height: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.base = base
        self.overlay = overlay
        self.width = width
        self.height = height

    def compose(self):
        return [widget for widget in (self.base, self.overlay) if widget is not None]

    def render(self, cols: int, rows: int) -> list[str]:
        style = self.computed_style(width=cols)
        inner = content_rect(layout.Rect(0, 0, cols, rows), style)
        if inner.width <= 0 or inner.height <= 0:
            return [""] * max(0, rows)
        base_rows = (
            self.base.render_styled(inner.width, inner.height) if self.base is not None else []
        )
        overlay_style = self.overlay.computed_style(width=inner.width)
        overlay_width = (
            self.width
            if self.width is not None
            else overlay_style.width
            if overlay_style.width is not None
            else max(1, inner.width // 2)
        )
        overlay_height = (
            self.height
            if self.height is not None
            else overlay_style.height
            if overlay_style.height is not None
            else max(1, inner.height // 2)
        )
        overlay_rows = self.overlay.render_styled(overlay_width, overlay_height)
        layers = layout.modal(
            base_rows,
            overlay_rows,
            cols=inner.width,
            rows=inner.height,
            width=overlay_width,
            height=overlay_height,
        )
        # Shift the modal layers into the content box.
        shifted = [
            canvas.Layer(
                layer.rows,
                inner.x + layer.x,
                inner.y + layer.y,
                layer.width,
                layer.height,
                layer.opaque,
            )
            for layer in layers
        ]
        return canvas.compose(shifted, cols, rows)


class ModalContainer(Overlay):
    modal = True
    BINDINGS = (Binding("esc", "dismiss"),)

    def action_dismiss(self) -> None:
        self.dismiss()

    def dismiss(self) -> None:
        app = self.app
        if app is None:
            return
        node = app.focused
        while node is not None:
            if node is self:
                app.blur()
                break
            node = node.parent
        parent = self.parent
        self._unmount()
        if parent is not None:
            parent.children = [child for child in parent.children if child is not self]
        app.focus_next()
        app.refresh()

    def on_mount(self) -> None:
        self._saved_focus: list[tuple[Widget, bool]] = []
        if self.base is not None:
            for node in self.base.walk():
                self._saved_focus.append((node, node.can_focus))
                node.can_focus = False
            self._blur_base()
        root = self
        while root.parent is not None:
            root = root.parent
        for node in root.walk():
            if self._is_within(node, self):
                continue
            self._saved_focus.append((node, node.can_focus))
            node.can_focus = False
        target = self._first_focusable()
        self.can_focus = target is None
        if self.app is not None and not self._focus_inside():
            self.app.focus(target if target is not None else self)

    def _is_within(self, widget: Widget, ancestor: Widget) -> bool:
        node: Widget | None = widget
        while node is not None:
            if node is ancestor:
                return True
            node = node.parent
        return False

    def _first_focusable(self) -> Widget | None:
        for widget in self.overlay.walk():
            if widget.can_focus and not getattr(widget, "disabled", False):
                return widget
        return None

    def _focus_inside(self) -> bool:
        if self.app is None:
            return False
        return self.app.focused is not None and self._is_within(self.app.focused, self)

    def on_unmount(self) -> None:
        for node, original in getattr(self, "_saved_focus", []):
            node.can_focus = original

    def _blur_base(self) -> None:
        if self.app is None:
            return
        node = self.app.focused
        while node is not None:
            if node is self.base:
                self.app.blur()
                return
            node = node.parent
