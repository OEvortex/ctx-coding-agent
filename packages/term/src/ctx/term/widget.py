"""Retained widget base for the ctx.term application runtime."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, ClassVar

from .binding import Binding, BindingSpec, as_binding
from .events import Message

if TYPE_CHECKING:
    from .app import App

__all__ = ["Widget"]


class Widget:
    """A node in a mounted widget tree."""

    can_focus: bool = False
    BINDINGS: ClassVar[tuple[BindingSpec, ...]] = ()

    def __init__(self, *, id: str | None = None, classes: str | Iterable[str] = "") -> None:
        self.id = id
        self.classes = set(classes.split()) if isinstance(classes, str) else set(classes)
        self.parent: Widget | None = None
        self.app: App | None = None
        self.children: list[Widget] = []
        self.mounted = False
        self.has_focus = False

    def compose(self) -> Iterable[Widget]:
        return ()

    def on_mount(self) -> None:
        pass

    def on_unmount(self) -> None:
        pass

    def on_focus(self, message: Message) -> None:
        pass

    def on_blur(self, message: Message) -> None:
        pass

    def on_key(self, message: Message) -> None:
        pass

    def on_mouse(self, message: Message) -> None:
        pass

    def on_resize(self, message: Message) -> None:
        pass

    def bindings(self) -> list[Binding]:
        return [as_binding(spec) for spec in self.BINDINGS]

    def computed_style(self, *, width: int | None = None):
        if self.app is not None:
            return self.app.stylesheet.style_for(self, width=width)
        from .style import Style

        return Style()

    @property
    def styles(self):
        return self.computed_style()

    def render(self, cols: int, rows: int) -> list[str]:
        return [""] * max(0, rows)

    def render_styled(self, cols: int, rows: int) -> list[str]:
        from .style import apply_style

        return apply_style(self.render(cols, rows), self.computed_style(width=cols), cols)

    def add_class(self, class_name: str) -> None:
        self.classes.add(class_name)
        self.refresh()

    def remove_class(self, class_name: str) -> None:
        self.classes.discard(class_name)
        self.refresh()

    def toggle_class(self, class_name: str) -> bool:
        if class_name in self.classes:
            self.classes.remove(class_name)
            self.refresh()
            return False
        self.classes.add(class_name)
        self.refresh()
        return True

    def has_class(self, class_name: str) -> bool:
        return class_name in self.classes

    def post_message(self, message: Message) -> None:
        if self.app is None:
            raise RuntimeError("Widget is not mounted")
        self.app.post_message(message, self)

    def focus(self) -> bool:
        if self.app is None:
            return False
        return self.app.focus(self)

    def blur(self) -> None:
        if self.app is not None:
            self.app.blur(self)

    def refresh(self, *, layout: bool = False) -> None:
        if self.app is not None:
            self.app.refresh(layout=layout)

    def walk(self) -> Iterable[Widget]:
        yield self
        for child in self.children:
            yield from child.walk()

    def query(self, selector: str) -> list[Widget]:
        from .html.selectors import _parse_selector, _split_commas
        from .style import _node_map

        parsed = [
            selected
            for piece in _split_commas(selector)
            if (selected := _parse_selector(piece)) is not None
        ]
        if not parsed:
            return []
        root = self
        while root.parent is not None:
            root = root.parent
        _root_node, nodes = _node_map(root)
        found: list[Widget] = []
        for widget in self.walk():
            node = nodes.get(id(widget))
            if node is not None and any(selected.matches(node) for selected in parsed):
                found.append(widget)
        return found

    def query_one(self, selector: str) -> Widget:
        found = self.query(selector)
        if not found:
            raise LookupError(f"no widget matches {selector!r}")
        return found[0]

    def _mount(self, app: App, parent: Widget | None) -> None:
        self.app = app
        self.parent = parent
        self.mounted = True
        self.children = list(self.compose())
        for child in self.children:
            child._mount(app, self)
        self.on_mount()

    def _unmount(self) -> None:
        for child in self.children:
            child._unmount()
        self.on_unmount()
        self.children = []
        self.mounted = False
        self.has_focus = False
        self.parent = None
        self.app = None

    def __repr__(self) -> str:
        name = type(self).__name__
        ident = f"#{self.id}" if self.id else ""
        return f"<{name}{ident}>"
