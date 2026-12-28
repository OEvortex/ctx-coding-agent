"""Pilot testing helpers, widget queries, snapshots, and devtools."""

import importlib.util
import time
from pathlib import Path
from typing import cast

import pytest
from ctx.term import ansi
from ctx.term.app import App, Screen
from ctx.term.devtools import DevConsole, inspector, render_tree
from ctx.term.events import Message, Resize
from ctx.term.testing import Pilot, run_test
from ctx.term.widget import Widget
from ctx.term.widgets import Input, Label, Vertical
from ctx.term.worker import WorkerDone


class Demo(Screen):
    def __init__(self):
        super().__init__()
        self.events: list[str] = []

    def compose(self):
        self.field = Input("ab", id="name")
        self.label = Label("Hello", id="greeting")
        self.box = Vertical(self.field, self.label, id="box")
        return [self.box]

    def render(self, cols: int, rows: int) -> list[str]:
        return self.box.render(cols, rows)

    def on_mouse(self, message: Message) -> None:
        self.events.append(getattr(message, "event", ""))


def test_pilot_queries_keys_and_snapshot():
    screen = Demo()
    app = App(screen)
    with run_test(app, cols=20, rows=4) as pilot:
        assert pilot.query("#name") == [screen.field]
        assert pilot.query_one("Input") is screen.field
        assert pilot.query(".missing") == []
        app.focus(screen.field)
        pilot.press("c")
        assert screen.field.value == "abc"
        text = pilot.snapshot()
        assert "abc" in text
        assert "Hello" in text
        assert len(pilot.screen_rows()) == 4
        pilot.mouse("mouse:click:1:1")
        pilot.pump()
        assert screen.events
        pilot.resize(30, 5)
        assert (pilot.cols, pilot.rows) == (30, 5)
        assert pilot.wait_for_paint()


def test_query_supports_selector_lists():
    screen = Demo()
    _ = App(screen)
    assert screen.query("Input, Label") == [screen.field, screen.label]
    assert screen.query("Button, Label") == [screen.label]
    assert screen.query("Input, .missing") == [screen.field]


def test_pilot_resize_notifies_nested_widgets():
    class Resizable(Widget):
        def __init__(self):
            super().__init__()
            self.sizes: list[tuple[int, int]] = []

        def on_resize(self, message: Message) -> None:
            resize = cast(Resize, message)
            self.sizes.append((resize.cols, resize.rows))

    class ResizeScreen(Screen):
        def __init__(self):
            super().__init__()
            self.sizes: list[tuple[int, int]] = []

        def compose(self):
            self.child = Resizable()
            return [Vertical(self.child)]

        def on_resize(self, message: Message) -> None:
            resize = cast(Resize, message)
            self.sizes.append((resize.cols, resize.rows))

    screen = ResizeScreen()
    app = App(screen)
    pilot = Pilot(app)
    pilot.resize(40, 8)
    assert screen.sizes == [(40, 8)]
    assert screen.child.sizes == [(40, 8)]


def test_query_one_raises_for_missing_widget():
    screen = Demo()
    app = App(screen)
    try:
        screen.query_one("#nope")
    except LookupError:
        pass
    else:
        raise AssertionError("query_one should raise")
    _ = app


def test_inspector_and_dev_console():
    screen = Demo()
    app = App(screen)
    app.focus(screen.field)
    tree = render_tree(app.screen)
    joined = "\n".join(tree)
    assert "Demo" in joined
    assert "Input #name" in joined
    assert "*" in joined
    assert "Input" in inspector(app)

    console = DevConsole(max_lines=2)
    console.append("one\ntwo\nthree")
    rows = console.render(10, 2)
    assert all("one" not in row for row in rows)
    assert any("three" in row for row in rows)
    console.clear()
    assert all(not ansi.strip_ansi(row).strip() for row in console.render(10, 2))


def test_pilot_can_be_constructed_directly():
    screen = Demo()
    app = App(screen)
    pilot = Pilot(app, cols=10, rows=3)
    assert app.size == (3, 10)
    assert app.stylesheet.cols == 10
    assert len(pilot.screen_rows()) == 3


def test_wait_for_paint_waits_for_worker_messages():
    class WorkerScreen(Screen):
        def compose(self):
            self.status = Label("idle", id="status")
            return [self.status]

    class WorkerApp(App):
        def on_worker_done(self, message: WorkerDone) -> None:
            cast(WorkerScreen, self.screen).status.text = str(message.result)

    app = WorkerApp(WorkerScreen())

    def slow() -> str:
        time.sleep(0.05)
        return "done"

    app.run_worker(slow)
    with run_test(app, cols=20, rows=2) as pilot:
        rows = pilot.wait_for_paint(timeout=2.0)
    assert "done" in "\n".join(rows)


def test_snapshot_keeps_styles_when_requested():
    screen = Demo()
    with run_test(App(screen), cols=20, rows=4) as pilot:
        rows = pilot.screen_rows()
        colored = pilot.snapshot(colored=True)
        plain = pilot.snapshot()
    assert colored == "\n".join(rows)
    assert plain == "\n".join(ansi.strip_ansi(row) for row in rows)


def test_tui_snapshot_uses_standard_xterm_palette(monkeypatch):
    pytest.importorskip("PIL")
    script = Path(__file__).resolve().parents[3] / "scripts" / "tui_snapshot.py"
    monkeypatch.syspath_prepend(str(script.parent))
    module = importlib.import_module("tui_snapshot")
    assert module.xterm256(1) == module.BASIC[1]
    assert module.xterm256(4) == module.BASIC[4]
    assert module.xterm256(9) == module.BRIGHT[1]
    assert module.xterm256(12) == module.BRIGHT[4]

    screen = module.Screen(1, 1)
    screen.feed("\x1b[38;5;1mX\x1b[0m")
    assert screen.grid[0][0].fg == module.BASIC[1]
