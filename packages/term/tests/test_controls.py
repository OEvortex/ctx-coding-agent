"""Core display, input, and selection widgets."""

from ctx.term.app import App, Screen
from ctx.term.events import Key, Message
from ctx.term.widgets import (
    Button,
    Checkbox,
    Digits,
    Input,
    Label,
    ListView,
    LoadingIndicator,
    OptionList,
    ProgressBar,
    RadioSet,
    Rule,
    Select,
    Slider,
    Sparkline,
    Static,
    Switch,
    TextArea,
)


class Host(Screen):
    def __init__(self, widget):
        super().__init__()
        self.widget = widget
        self.received: list[tuple[str, object]] = []

    def compose(self):
        return [self.widget]

    def on_pressed(self, message: Message) -> None:
        self.received.append(("pressed", message.control))

    def on_changed(self, message: Message) -> None:
        self.received.append(("changed", message.control))

    def on_submitted(self, message: Message) -> None:
        self.received.append(("submitted", message.control))

    def on_option_selected(self, message: Message) -> None:
        self.received.append(("selected", message.control))


def _mount(widget):
    host = Host(widget)
    app = App(host)
    return app, host


def test_display_widgets_render():
    assert any("hello" in row for row in Label("hello").render(20, 1))
    assert any("world" in row for row in Static("world").render(20, 1))
    assert "─" in Rule().render(10, 1)[0]
    assert len(Digits(42, style="seven").render(10, 3)) == 3
    assert any(c in " ▁▂▃▄▅▆▇█" for c in Sparkline([1, 2, 3]).render(5, 1)[0])
    bar = ProgressBar(0.5).render(10, 1)[0]
    assert "█" in bar and "░" in bar
    indicator = LoadingIndicator()
    before = indicator.render(4, 1)[0]
    indicator.advance()
    after = indicator.render(4, 1)[0]
    assert before != after


def test_input_edits_and_submits():
    field = Input("ab")
    app, host = _mount(field)
    assert app.focus(field)
    app.handle_key("c")
    assert field.value == "abc"
    app.handle_key("backspace")
    assert field.value == "ab"
    app.handle_key("left")
    app.handle_key("x")
    assert field.value == "axb"
    app.handle_key("enter")
    app.pump()
    assert host.received[-1] == ("submitted", field)
    assert ("changed", field) in host.received
    assert Input(placeholder="type here").render(20, 1)[0].strip() == "type here"


def test_textarea_supports_multiline_editing():
    area = TextArea("a")
    app, _host = _mount(area)
    app.focus(area)
    app.handle_key("enter")
    app.handle_key("b")
    assert area.value == "a\nb"
    rows = area.render(10, 2)
    assert "a" in rows[0] and "b" in rows[1]


def test_button_checkbox_and_switch_toggle():
    button = Button("Go")
    app, host = _mount(button)
    app.focus(button)
    app.handle_key("enter")
    app.pump()
    assert host.received == [("pressed", button)]

    box = Checkbox("Remember", value=False)
    app, host = _mount(box)
    app.focus(box)
    app.handle_key("space")
    app.pump()
    assert box.value is True
    assert host.received[-1] == ("changed", box)
    assert "x" in box.render(20, 1)[0]

    switch = Switch("Enabled", value=False)
    app, _host = _mount(switch)
    app.focus(switch)
    app.handle_key("space")
    assert switch.value is True
    assert "●" in switch.render(20, 1)[0]


def test_slider_keys_clamp_and_fire_changes():
    slider = Slider(50, minimum=0, maximum=100, step=10, label="Level")
    app, host = _mount(slider)
    app.focus(slider)
    app.handle_key("right")
    app.pump()
    assert slider.value == 60
    assert host.received[-1] == ("changed", slider)
    app.handle_key("end")
    assert slider.value == 100
    app.handle_key("right")
    assert slider.value == 100


def test_option_list_and_listview_selection():
    options = OptionList(["one", "two", "three"])
    app, host = _mount(options)
    app.focus(options)
    app.handle_key("down")
    assert options.selected_value == "two"
    app.handle_key("enter")
    app.pump()
    assert host.received[-1] == ("selected", options)

    listing = ListView(["a", "b"])
    assert listing.selected == 0
    listing.select(1)
    assert listing.selected_value == "b"


def test_radio_set_and_select_controls():
    radio = RadioSet([("Alpha", "a"), ("Beta", "b")], selected=0)
    app, host = _mount(radio)
    app.focus(radio)
    app.handle_key("down")
    app.pump()
    assert radio.value == "b"
    assert host.received[-1] == ("changed", radio)
    assert "●" in radio.render(20, 2)[1]

    selector = Select([("One", 1), ("Two", 2)], active=0)
    app, host = _mount(selector)
    app.focus(selector)
    assert "One" in selector.render(20, 1)[0]
    app.handle_key("enter")
    assert selector.expanded
    app.handle_key("down")
    assert selector.active == 1
    assert selector.value == 1
    app.handle_key("enter")
    app.pump()
    assert selector.value == 2
    assert host.received[-1] == ("selected", selector)


def test_direct_key_messages_stop():
    box = Checkbox("x")
    app, _host = _mount(box)
    message = Key("space")
    box.on_key(message)
    assert message.is_stopped
    app.pump()
    assert box.value is True


def test_input_accepts_bracketed_paste():
    field = Input("ab")
    app, host = _mount(field)
    app.focus(field)
    app.handle_key("paste:XY")
    app.pump()
    assert field.value == "abXY"
    assert ("changed", field) in host.received
    app.handle_key("home")
    app.handle_key("paste:line1\nline2")
    assert field.value == "line1 line2abXY"

    area = TextArea("a")
    app, _host = _mount(area)
    app.focus(area)
    app.handle_key("paste:p\nq")
    assert area.value == "ap\nq"
    rows = area.render(10, 3)
    assert rows[0].startswith("ap")
    assert rows[1].startswith("q")


def test_option_list_and_radio_set_scroll_to_keep_selection_visible():
    options = OptionList(["o0", "o1", "o2", "o3", "o4"])
    app, host = _mount(options)
    app.focus(options)
    for _ in range(4):
        app.handle_key("down")
    rows = [row.strip() for row in options.render(10, 3)]
    assert rows == ["o2", "o3", "› o4"]
    app.handle_key(" ")
    app.pump()
    assert options.selected == 4
    assert host.received[-1] == ("selected", options)

    radio = RadioSet(["r0", "r1", "r2", "r3", "r4"])
    app, _host = _mount(radio)
    app.focus(radio)
    for _ in range(4):
        app.handle_key("down")
    rows = [row.strip() for row in radio.render(10, 3)]
    assert rows[-1] == "(●) r4"


def test_select_expanded_scrolls_to_keep_active_visible():
    selector = Select(["Alpha", "Beta", "Gamma", "Delta"])
    app, _host = _mount(selector)
    app.focus(selector)
    app.handle_key("enter")
    for _ in range(3):
        app.handle_key("down")
    rows = [row.strip() for row in selector.render(12, 3)]
    assert "Gamma" in rows[1]
    assert "› Delta" in rows[2]
    assert all("Alpha" not in row for row in rows)
