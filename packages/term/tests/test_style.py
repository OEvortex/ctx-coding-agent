"""Widget CSS, selector matching, box model, and layout item conversion."""

from ctx.term import ansi, layout
from ctx.term.app import App, Screen
from ctx.term.style import Style, Stylesheet, apply_style, content_rect, item_for, theme_variables
from ctx.term.utility import Escape
from ctx.term.widget import Widget


class Panel(Widget):
    pass


CSS = """
:root { --accent: #123456; }
Screen { padding: 1 2; }
#main {
    width: 50%;
    min-width: 20;
    max-width: 60;
    height: 8;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    align-items: center;
    gap: 1 2;
    border: 1 solid #ff0000;
    overflow: hidden;
}
.active {
    color: var(--accent);
    background-color: #112233;
    font-weight: bold;
    text-decoration: underline;
}
#main.active {
    margin: 1 1;
    padding: 1 2;
}
.hide { display: none; }
.ghost { visibility: hidden; }
"""


class StyledApp(App):
    CSS = CSS


class Root(Screen):
    def compose(self):
        self.panel = Panel(id="main", classes="active")
        return [self.panel]


def test_widget_css_matches_selectors_and_box_model():
    root = Root()
    StyledApp(root)
    style = root.panel.computed_style(width=100)

    assert style.width == 50
    assert style.height == 8
    assert style.display == "flex"
    assert style.flex_direction == "column"
    assert style.justify_content == "space-between"
    assert style.align_items == "center"
    assert style.row_gap == 1
    assert style.col_gap == 2
    assert style.border == 1
    assert style.border_color == "#ff0000"
    assert style.overflow == "hidden"
    assert style.bold and style.underline
    assert style.fg == "#123456"
    assert style.bg == "#112233"
    assert (style.mt, style.mr, style.mb, style.ml) == (1, 1, 1, 1)
    assert (style.pt, style.pr, style.pb, style.pl) == (1, 2, 1, 2)

    assert root.panel.styles.width == 40


def test_width_uses_available_space_and_min_max():
    root = Root()
    StyledApp(root)
    assert root.panel.computed_style(width=80).width == 40
    assert root.panel.computed_style(width=140).width == 60


def test_display_and_visibility_rules():
    class Hidden(Widget):
        pass

    class HiddenRoot(Screen):
        def compose(self):
            self.hidden = Hidden(classes="hide")
            self.ghost = Hidden(classes="ghost")
            return [self.hidden, self.ghost]

    root = HiddenRoot()
    StyledApp(root)
    assert root.hidden.computed_style().hidden
    assert root.ghost.computed_style().hidden


def test_content_rect_and_item_for():
    root = Root()
    StyledApp(root)
    style = root.panel.computed_style(width=100)
    inner = content_rect(layout.Rect(0, 0, 50, 8), style)
    assert (inner.x, inner.y, inner.width, inner.height) == (4, 3, 42, 2)

    item = item_for(style, width=80, height=20)
    assert item.width == 50
    assert item.height == 8
    assert item.grow == 0.0
    assert item.shrink == 1.0


def test_theme_variables_are_available():
    variables = theme_variables()
    assert "--selected-completion-style" in variables
    assert "--accent" in variables


def test_explicit_custom_variables():
    sheet = Stylesheet(".box { color: var(--mine); }", variables={"--mine": "#abcdef"})
    widget = Widget(classes="box")
    assert sheet.style_for(widget).fg == "#abcdef"


def test_screen_selector_and_inherited_text_style():
    class Child(Widget):
        pass

    class SubScreen(Screen):
        def compose(self):
            self.child = Child()
            return [self.child]

    class ThemedApp(App):
        CSS = "Screen { color: #ff0000; } Widget { background-color: #112233; }"

    root = SubScreen()
    ThemedApp(root)
    assert root.computed_style().fg == "#ff0000"
    assert root.child.computed_style().fg == "#ff0000"
    assert root.child.computed_style().bg == "#112233"


def test_apply_style_paints_ansi_text_attributes():
    rows = apply_style(["hi"], Style(fg="#ff0000", bold=True), 4)
    assert ansi.strip_ansi(rows[0]) == "hi  "
    assert Escape.BOLD in rows[0]
    assert rows[0].endswith(Escape.RESET)
    hidden = apply_style(["secret"], Style(visibility="hidden"), 4)
    assert ansi.strip_ansi(hidden[0]) == "    "


def test_apply_style_aligns_and_pads_with_or_without_text_styles():
    centered = apply_style(["hi"], Style(fg="#ff0000", align="center"), 10)[0]
    assert ansi.strip_ansi(centered) == "    hi    "
    right = apply_style(["hi"], Style(align="right"), 10)[0]
    assert right == "        hi"
    centered_plain = apply_style(["hi"], Style(align="center"), 10)[0]
    assert centered_plain == "    hi    "


def test_apply_style_aligns_text_a_widget_already_padded():
    rows = apply_style(["hi        "], Style(align="center"), 10)
    assert ansi.strip_ansi(rows[0]) == "    hi    "
    assert ansi.width(rows[0]) == 10
    right = apply_style(["\x1b[31mhi\x1b[0m        "], Style(align="right"), 10)[0]
    assert ansi.strip_ansi(right) == "        hi"
    assert ansi.width(right) == 10


def test_theme_variables_refresh_when_the_theme_changes(monkeypatch):
    from dataclasses import replace

    from ctx.term import theme

    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("CLICOLOR_FORCE", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    old = theme.current()
    try:
        theme.apply_theme(replace(theme.VX_DARK, selected_completion_style="\x1b[31m"))
        sheet = Stylesheet("Widget { color: var(--accent); }")
        widget = Widget()
        assert sheet.style_for(widget).fg == "\x1b[31m"
        theme.apply_theme(replace(theme.VX_DARK, selected_completion_style="\x1b[32m"))
        assert sheet.style_for(widget).fg == "\x1b[32m"
    finally:
        theme.apply_theme(old)
