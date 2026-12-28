"""Containers, scrolling, tabs, collapsibles, and overlays."""

from ctx.term import ansi
from ctx.term.app import App, Screen
from ctx.term.events import Key
from ctx.term.widget import Widget
from ctx.term.widgets import (
    Accordion,
    Button,
    Collapsible,
    Container,
    Grid,
    Horizontal,
    Input,
    Label,
    ModalContainer,
    Overlay,
    ScrollView,
    TabbedContent,
    Vertical,
    render_scrollbar,
)


class TextWidget(Widget):
    def __init__(self, text: str, **kwargs) -> None:
        super().__init__(**kwargs)
        self.text = text

    def render(self, cols: int, rows: int) -> list[str]:
        out = []
        for line in self.text.splitlines()[: max(0, rows)]:
            out.append(ansi.pad(ansi.clip(line, cols), cols))
        while len(out) < rows:
            out.append(" " * max(0, cols))
        return out


def _app_with(root: Screen, css: str = ""):
    class Styled(App):
        CSS = css

    return Styled(root)


def test_vertical_container_uses_css_heights_and_gap():
    class Root(Screen):
        def compose(self):
            self.v = Vertical(TextWidget("A1\nA2", id="a"), TextWidget("B", id="b"), gap=1)
            return [self.v]

    root = Root()
    _app_with(root, "#a { height: 2; } #b { height: 1; }")
    rows = root.v.render(10, 4)
    assert rows[0].strip() == "A1"
    assert rows[1].strip() == "A2"
    assert rows[2].strip() == ""
    assert rows[3].strip() == "B"


def test_horizontal_container_places_children_side_by_side():
    class Root(Screen):
        def compose(self):
            self.h = Horizontal(
                TextWidget("L", classes="left"), TextWidget("R", classes="right"), gap=1
            )
            return [self.h]

    root = Root()
    _app_with(root, ".left { width: 3; height: 1; } .right { width: 4; height: 1; }")
    rows = root.h.render(12, 1)
    assert rows[0].startswith("L   R")


def test_grid_places_items_in_columns():
    class Root(Screen):
        def compose(self):
            self.grid = Grid(
                TextWidget("A", id="a"),
                TextWidget("B", id="b"),
                TextWidget("C", id="c"),
                TextWidget("D", id="d"),
                columns=2,
                gap=1,
            )
            return [self.grid]

    root = Root()
    _app_with(root, "#a, #b, #c, #d { height: 1; }")
    rows = root.grid.render(11, 3)
    assert rows[0].startswith("A")
    assert "B" in rows[0]
    assert rows[2].startswith("C")
    assert "D" in rows[2]


def test_scrollbar_and_scrollview_scroll_content():
    bars = render_scrollbar(6, 3, 0)
    assert len(bars) == 3 and "█" in bars

    class Root(Screen):
        def compose(self):
            self.scroll = ScrollView(
                TextWidget("\n".join(f"L{i}" for i in range(6)), id="body"),
                content_height=6,
                id="scroll",
            )
            return [self.scroll]

    root = Root()
    _app_with(root, "#body { width: 20; } #scroll { padding: 0 0; }")
    rows = root.scroll.render(20, 3)
    assert "L0" in rows[0]
    assert "L1" in rows[1]
    assert "L2" in rows[2]
    assert any(row.rstrip().endswith("█") or row.rstrip().endswith("│") for row in rows)

    root.scroll.on_key(Key("down"))
    rows = root.scroll.render(20, 3)
    assert "L1" in rows[0]
    assert "L2" in rows[1]
    assert "L3" in rows[2]

    root.scroll.scroll_by(100)
    rows = root.scroll.render(20, 3)
    assert "L5" in rows[-1]


def test_tabbed_content_switches_active_child():
    class Root(Screen):
        def compose(self):
            self.tabs = TabbedContent(
                [
                    ("One", TextWidget("first", id="first")),
                    ("Two", TextWidget("second", id="second")),
                ]
            )
            return [self.tabs]

    root = Root()
    _app_with(root, "#first, #second { height: 1; }")
    rows = [ansi.strip_ansi(row) for row in root.tabs.render(30, 3)]
    assert any("One" in row and "Two" in row for row in rows)
    assert any("first" in row for row in rows)

    root.tabs.select(1)
    rows = [ansi.strip_ansi(row) for row in root.tabs.render(30, 3)]
    assert any("second" in row for row in rows)
    assert not any("first" in row for row in rows)


def test_visibility_hidden_keeps_layout_space():
    class Root(Screen):
        def compose(self):
            self.v = Vertical(TextWidget("ghost", id="ghost"), TextWidget("visible", id="visible"))
            return [self.v]

    root = Root()
    _app_with(root, "#ghost, #visible { height: 1; } #ghost { visibility: hidden; }")
    rows = [ansi.strip_ansi(row) for row in root.v.render(20, 2)]
    assert rows[0].strip() == ""
    assert "visible" in rows[1]


def test_collapsible_and_accordion():
    class Root(Screen):
        def compose(self):
            self.first = Collapsible("First", TextWidget("body-one", id="body1"), id="first")
            self.second = Collapsible("Second", TextWidget("body-two", id="body2"), id="second")
            self.accordion = Accordion(self.first, self.second, expanded=0)
            return [self.accordion]

    root = Root()
    _app_with(root, "#first, #second { height: 2; } #body1, #body2 { height: 1; }")
    rows = [ansi.strip_ansi(row) for row in root.accordion.render(24, 4)]
    assert any("▾ First" in row for row in rows)
    assert any("▸ Second" in row for row in rows)
    assert any("body-one" in row for row in rows)
    assert not any("body-two" in row for row in rows)

    root.accordion.expand(1)
    rows = [ansi.strip_ansi(row) for row in root.accordion.render(24, 4)]
    assert any("body-two" in row for row in rows)
    assert not any("body-one" in row for row in rows)

    root.first.collapsed = False
    root.first.toggle()
    assert root.first.collapsed


def test_overlay_centres_child_over_base():
    class Root(Screen):
        def compose(self):
            self.overlay = Overlay(
                TextWidget("over", id="over"),
                base=TextWidget("base", id="base"),
                width=4,
                height=1,
            )
            return [self.overlay]

    root = Root()
    _app_with(root, "#over, #base { height: 1; }")
    rows = root.overlay.render(10, 3)
    assert "base" in rows[0]
    assert "over" in rows[1]


def test_tabs_keep_focus_out_of_inactive_tabs():
    class Root(Screen):
        def compose(self):
            self.first = Input("one", id="one")
            self.second = Input("two", id="two")
            self.tabs = TabbedContent([("One", self.first), ("Two", self.second)])
            self.after = Button("after", id="after")
            return [self.tabs, self.after]

    root = Root()
    app = _app_with(root)
    assert app.focus(root.first)
    assert not root.second.can_focus
    assert app.handle_key("tab")
    assert app.focused is root.after
    root.tabs.select(1)
    assert not root.first.can_focus
    assert root.second.can_focus
    app.focus(root.first)
    root.tabs.select(0)
    app.focus(root.first)
    root.tabs.select(1)
    assert app.focused is None


def test_collapsible_space_toggles_and_hides_collapsed_children():
    class Root(Screen):
        def compose(self):
            self.inner = Input("in", id="inner")
            self.col = Collapsible("Body", self.inner, collapsed=True, id="col")
            self.after = Button("after", id="after")
            return [self.col, self.after]

    root = Root()
    app = _app_with(root)
    assert not root.inner.can_focus
    assert app.handle_key("tab")
    assert app.focused is root.col
    assert "› ▸" in ansi.strip_ansi(root.col.render(20, 1)[0])
    assert app.handle_key(" ")
    assert not root.col.collapsed
    assert root.inner.can_focus
    assert "▾" in ansi.strip_ansi(root.col.render(20, 1)[0])
    app.focus(root.inner)
    root.col.toggle()
    assert root.col.collapsed
    assert app.focused is None
    assert not root.inner.can_focus


def test_modal_traps_focus_and_escape_dismisses():
    class Root(Screen):
        def compose(self):
            self.background = Button("bg", id="bg")
            self.base = Button("behind", id="behind")
            self.inside = Button("inside", id="inside")
            self.overlay = ModalContainer(self.inside, base=self.base, id="modal")
            return [self.background, self.overlay]

    root = Root()
    app = _app_with(root)
    assert app.focused is root.inside
    assert not root.base.can_focus
    for _ in range(3):
        app.handle_key("tab")
        assert app.focused is root.inside
    app.handle_key("esc")
    assert root.overlay.parent is None
    assert root.children == [root.background]
    assert root.background.can_focus
    assert app.focused is root.background


def test_static_modal_takes_focus_so_escape_can_close_it():
    class Root(Screen):
        def compose(self):
            self.background = Button("bg", id="bg")
            self.overlay = ModalContainer(TextWidget("hello", id="text"), id="modal")
            return [self.background, self.overlay]

    root = Root()
    app = _app_with(root)
    assert app.focused is root.overlay
    assert not root.background.can_focus
    app.handle_key("esc")
    assert root.overlay.parent is None
    assert root.background.can_focus
    assert app.focused is root.background


def test_scrollview_scrolls_to_keep_focused_child_visible():
    class Root(Screen):
        def compose(self):
            self.inputs = [Input(f"i{i}", id=f"i{i}") for i in range(8)]
            self.body = Vertical(*self.inputs, id="body")
            self.scroll = ScrollView(self.body, content_height=8, id="scroll")
            return [self.scroll]

        def render(self, cols, rows):
            return self.scroll.render(cols, rows)

    root = Root()
    app = _app_with(
        root,
        "#scroll { height: 4; } #body { height: 8; } "
        "#i0, #i1, #i2, #i3, #i4, #i5, #i6, #i7 { height: 1; }",
    )
    root.render(20, 4)
    app.focus(root.inputs[5])
    assert root.scroll.offset == 2
    rows = [ansi.strip_ansi(row).strip() for row in root.render(20, 4)]
    assert "› i5" in rows[-1]
    app.focus(root.inputs[0])
    assert root.scroll.offset == 0


def test_container_uses_css_flex_direction_and_gap():
    class Root(Screen):
        def compose(self):
            self.row = Container(Label("a"), Label("b"), id="row")
            self.col = Container(Label("A"), Label("B"), id="col")
            return [self.row, self.col]

    root = Root()
    _app_with(root, "#row { flex-direction: row; } #col { gap: 1; }")
    row = [ansi.strip_ansi(line) for line in root.row.render(10, 1)]
    assert "a" in row[0] and "b" in row[0]
    col = [ansi.strip_ansi(line) for line in root.col.render(6, 3)]
    assert col[0].strip() == "A"
    assert col[1].strip() == ""
    assert col[2].strip() == "B"


def test_screen_single_child_fills_available_height():
    class Root(Screen):
        def compose(self):
            return [Vertical(Label("one"), Label("two"))]

    root = Root()
    _app_with(root)
    rows = [ansi.strip_ansi(row).strip() for row in root.render(20, 4)]
    assert rows[0] == "one"
    assert rows[1] == "two"
