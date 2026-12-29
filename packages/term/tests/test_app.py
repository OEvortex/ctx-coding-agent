"""App runtime: lifecycle, focus, bindings, messages and timers."""

import pytest
from ctx.term import terminal
from ctx.term.app import App, ModalScreen, Screen
from ctx.term.binding import Binding
from ctx.term.events import Message
from ctx.term.widget import Widget
from ctx.term.widgets import Button, Label


class Ping(Message):
    pass


class Child(Widget):
    def __init__(self, name: str = "child") -> None:
        super().__init__(id=name)
        self.events: list[str] = []
        self.message_events: list[str] = []

    def on_mount(self) -> None:
        self.events.append("mount")

    def on_unmount(self) -> None:
        self.events.append("unmount")

    def on_ping(self, message: Message) -> None:
        self.message_events.append("child")
        if self.id == "stopper":
            message.stop()


class Root(Screen):
    def compose(self):
        self.child = Child()
        return [self.child]

    def on_ping(self, message: Message) -> None:
        self.message_events = getattr(self, "message_events", [])
        self.message_events.append("screen")


class Focusable(Widget):
    can_focus = True

    def on_focus(self, message: Message) -> None:
        self.events.append("focus")

    def on_blur(self, message: Message) -> None:
        self.events.append("blur")

    def __init__(self, name: str) -> None:
        super().__init__(id=name)
        self.events: list[str] = []


class FocusRoot(Screen):
    def compose(self):
        self.first = Focusable("first")
        self.second = Focusable("second")
        return [self.first, self.second]


def test_compose_and_mount_lifecycle():
    root = Root()
    app = App(root)
    assert root.mounted and root.app is app
    assert root.child.mounted and root.child.parent is root
    assert root.child.events == ["mount"]

    modal_child = Child()
    modal = ModalScreen()

    def compose():
        return [modal_child]

    modal.compose = compose
    results = []
    app.push_screen(modal, results.append)
    assert app.screen is modal
    assert modal_child.events == ["mount"]

    app.pop_screen("done")
    assert app.screen is root
    assert results == ["done"]
    assert modal_child.events == ["mount", "unmount"]
    assert root.child.mounted


def test_focus_moves_with_tab():
    root = FocusRoot()
    app = App(root)
    assert app.focus(root.first)
    assert app.focused is root.first
    assert root.first.has_focus

    assert app.handle_key("tab")
    assert app.focused is root.second
    assert root.first.events == ["focus", "blur"]
    assert root.second.events == ["focus"]

    assert app.handle_key("shift+tab")
    assert app.focused is root.first
    assert root.second.events == ["focus", "blur"]


def test_screen_lays_out_composed_children():
    class Composed(Screen):
        def compose(self):
            return [Label("composed screen", id="label")]

    root = Composed()
    App(root)
    assert any("composed screen" in row for row in root.render(30, 2))


def test_focus_skips_disabled_and_hidden_widgets():
    class Host(Screen):
        def compose(self):
            self.disabled = Button("no", disabled=True, id="disabled")
            self.hidden = Button("no", id="hidden", classes="hide")
            self.enabled = Button("yes", id="enabled")
            return [self.disabled, self.hidden, self.enabled]

    class Styled(App):
        CSS = ".hide { display: none; }"

    root = Host()
    app = Styled(root)
    assert not app.focus(root.disabled)
    assert not app.focus(root.hidden)
    assert app.focus_next()
    assert app.focused is root.enabled


def test_binding_actions_and_priority():
    class WidgetWithAction(Widget):
        can_focus = True
        BINDINGS = (Binding("x", "ping"),)

        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        def action_ping(self) -> None:
            self.calls += 1

    class BindingScreen(Screen):
        screen_calls = 0
        BINDINGS = (Binding("x", "screen_ping"),)

        def compose(self):
            self.widget = WidgetWithAction()
            return [self.widget]

        def action_screen_ping(self) -> None:
            self.screen_calls += 1

    root = BindingScreen()
    app = App(root)
    app.focus(root.widget)
    assert app.handle_key("x")
    assert root.widget.calls == 1
    assert root.screen_calls == 0


def test_message_bubbles_up_and_stops():
    root = Root()
    app = App(root)
    root.child.post_message(Ping())
    app.pump()
    assert root.child.message_events == ["child"]
    assert root.message_events == ["screen"]

    root.child.id = "stopper"
    root.child.post_message(Ping())
    app.pump()
    assert root.child.message_events == ["child", "child"]
    assert root.message_events == ["screen"]


def test_timers_fire_once_and_repeat():
    now = [0.0]
    app = App(clock=lambda: now[0])
    fired: list[str] = []

    app.call_later(1.0, lambda: fired.append("once"))
    app.tick()
    assert fired == []
    now[0] = 1.0
    app.tick()
    assert fired == ["once"]
    app.tick()
    assert fired == ["once"]

    app.call_every(1.0, lambda: fired.append("again"))
    now[0] = 2.0
    app.tick()
    now[0] = 3.0
    app.tick()
    assert fired == ["once", "again", "again"]


def test_default_quit_binding_and_commands():
    app = App()
    assert app.handle_key("ctrl+c")
    assert app.should_exit
    assert any(binding.action == "quit" for binding in app.commands())


def test_pushed_modal_screen_traps_tab_until_popped():
    class Focus(Widget):
        can_focus = True

    class Root(Screen):
        def compose(self):
            return [Focus(id="a"), Focus(id="b")]

    class Modal(ModalScreen):
        def compose(self):
            return [Focus(id="m1"), Focus(id="m2")]

    root = Root()
    app = App(root)
    app.focus(root.children[1])
    app.push_screen(Modal())
    assert app.focused is not None and app.focused.id == "m1"
    app.handle_key("tab")
    assert app.focused is not None and app.focused.id == "m2"
    app.handle_key("tab")
    assert app.focused is not None and app.focused.id == "m1"
    app.pop_screen()
    assert app.focused is not None and app.focused.id == "a"


def test_binding_keys_match_what_the_decoder_reports():
    from ctx.term import keys

    class Keys(Widget):
        can_focus = True
        BINDINGS = (
            Binding("space", "increment"),
            Binding("ctrl+shift+left", "word"),
            Binding("escape", "cancel"),
            Binding("return", "submit"),
        )

        def __init__(self) -> None:
            super().__init__()
            self.calls: list[str] = []

        def action_increment(self) -> None:
            self.calls.append("increment")

        def action_word(self) -> None:
            self.calls.append("word")

        def action_cancel(self) -> None:
            self.calls.append("cancel")

        def action_submit(self) -> None:
            self.calls.append("submit")

    class Host(Screen):
        def compose(self):
            self.widget = Keys()
            return [self.widget]

    root = Host()
    app = App(root)
    app.focus(root.widget)
    decoder = keys.Decoder()
    for payload, event in ((b" ", " "), (b"\x1b[1;6D", "shift+ctrl+left"), (b"\r", "enter")):
        events = decoder.feed(payload)
        assert events == [event]
        app.handle_event(events[0])
    app.handle_event("esc")
    assert root.widget.calls == ["increment", "word", "submit", "cancel"]


class FakeTerm:
    def __init__(self, *, early: bytes = b"", size: tuple[int, int] = (24, 80)) -> None:
        self.early_input = early
        self._size = size
        self.eof = True
        self.title = ""
        self.writes: list[str] = []

    def set_title(self, title: str) -> None:
        self.title = title

    def read_available(self) -> bytes:
        return b""

    def size(self) -> tuple[int, int]:
        return self._size

    def write(self, data: str) -> None:
        self.writes.append(data)


def test_run_terminal_delivers_resize_to_every_widget():
    resizes: list[tuple[str, int, int]] = []

    class Node(Widget):
        def on_resize(self, message) -> None:
            resizes.append((self.id or "", message.cols, message.rows))

    class Host(Screen):
        def compose(self):
            self.node = Node(id="node")
            return [self.node]

    app = App(Host())
    assert app._run_terminal(FakeTerm()) == 0
    assert resizes == [("node", 80, 24)]


def test_run_terminal_delivers_resize_to_nested_children():
    resizes: list[tuple[str, int, int]] = []

    class Node(Widget):
        def on_resize(self, message) -> None:
            resizes.append((self.id or "", message.cols, message.rows))

    class Parent(Widget):
        def compose(self):
            return [Node(id="child")]

        def on_resize(self, message) -> None:
            resizes.append((self.id or "", message.cols, message.rows))

    class Host(Screen):
        def compose(self):
            return [Parent(id="parent")]

    app = App(Host())
    assert app._run_terminal(FakeTerm(size=(30, 120))) == 0
    assert resizes == [("parent", 120, 30), ("child", 120, 30)]


def test_idle_wait_parks_on_the_terminal_for_at_most_one_tick():
    app = App()
    timeouts: list[float] = []

    class Waiting:
        def _wait_readable(self, timeout: float) -> bool:
            timeouts.append(timeout)
            return True

    app._idle_wait(Waiting())
    assert len(timeouts) == 1
    assert 0.0 < timeouts[0] <= 0.02
    # A pending timer that fires sooner than the tick bounds the wait too.
    app.set_timer(0.005, lambda: None)
    timeouts.clear()
    app._idle_wait(Waiting())
    assert len(timeouts) == 1
    assert timeouts[0] <= 0.005


def test_run_terminal_decodes_early_input_from_startup_probe():
    seen: list[str] = []

    class Node(Widget):
        can_focus = True

        def on_key(self, message) -> None:
            seen.append(message.key)

    class Host(Screen):
        def compose(self):
            self.node = Node()
            return [self.node]

        def on_mount(self) -> None:
            self.node.focus()

    app = App(Host())
    term = FakeTerm(early=b"ab")
    assert app._run_terminal(term) == 0
    assert seen == ["a", "b"]
    assert term.early_input == b""


def test_run_refuses_a_dumb_terminal(monkeypatch):
    monkeypatch.setenv("TERM", "dumb")
    with pytest.raises(terminal.TerminalError, match="TERM=dumb"):
        App().run()
