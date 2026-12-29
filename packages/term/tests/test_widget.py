"""Widget foundation: reactive properties, class helpers and adapters."""

from ctx.term import menu
from ctx.term.app import App, Screen
from ctx.term.reactive import reactive
from ctx.term.viewport import Viewport
from ctx.term.widget import Widget
from ctx.term.widgets import ComposerWidget, PickerWidget, RowsWidget, ViewportWidget


class Counter(Widget):
    count = reactive(0)

    def __init__(self) -> None:
        super().__init__()
        self.watches: list[tuple[int, int]] = []

    def validate_count(self, value: int) -> int:
        return max(0, int(value))

    def watch_count(self, old: int, new: int) -> None:
        self.watches.append((old, new))


class Bag(Widget):
    items = reactive(default_factory=list)


class Block:
    kind = "text"

    def rows(self, width: int) -> list[str]:
        return ["hello from the viewport"]

    def parts(self) -> tuple:
        return ()

    def cacheable(self) -> bool:
        return False

    def signature(self) -> int:
        return id(self)


def test_reactive_defaults_watchers_and_validation():
    first = Counter()
    second = Counter()
    assert first.count == 0
    first.count = 5
    assert first.count == 5
    assert first.watches == [(0, 5)]
    first.count = 5
    assert first.watches == [(0, 5)]
    first.count = -3
    assert first.count == 0
    assert first.watches == [(0, 5), (5, 0)]
    assert second.count == 0

    a = Bag()
    b = Bag()
    a.items.append("x")
    assert b.items == []


def test_reactive_supports_one_arg_watchers_and_private_validators():
    class Compact(Widget):
        value = reactive(0)

        def __init__(self) -> None:
            super().__init__()
            self.seen: list[int] = []

        def _validate_value(self, value: int) -> int:
            return max(0, int(value))

        def watch_value(self, value: int) -> None:
            self.seen.append(value)

    widget = Compact()
    widget.value = -2
    widget.value = 3
    assert widget.value == 3
    assert widget.seen == [3]


def test_reactive_change_invalidates_mounted_widget():
    class Root(Screen):
        def compose(self):
            self.counter = Counter()
            return [self.counter]

    root = Root()
    app = App(root)
    app.dirty = False
    root.counter.count = 7
    assert app.dirty
    assert root.counter.watches == [(0, 7)]


def test_widget_class_helpers():
    widget = Widget()
    widget.add_class("active")
    assert widget.has_class("active")
    assert widget.toggle_class("active") is False
    assert not widget.has_class("active")
    assert widget.toggle_class("active") is True
    widget.remove_class("active")
    assert not widget.has_class("active")


def test_adapters_render_existing_primitives():
    composer = ComposerWidget()
    composer.composer.set("draft")
    assert any("draft" in row for row in composer.render(20, 2))

    picker = PickerWidget(menu.Picker("Models", [menu.Option("alpha"), menu.Option("beta")]))
    rows = picker.render(30, 4)
    assert any("alpha" in row for row in rows)

    viewport = Viewport()
    viewport.add(Block())
    viewport_widget = ViewportWidget(viewport)
    assert any("hello from the viewport" in row for row in viewport_widget.render(40, 3))

    rows_widget = RowsWidget(lambda cols, rows: ["one", "two"])
    assert rows_widget.render(10, 2) == ["one", "two"]
