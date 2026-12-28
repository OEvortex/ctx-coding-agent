"""Runtime polish: workers, notifications, focus styles, animation, web."""

from __future__ import annotations

import threading

from ctx.term import clipboard
from ctx.term.app import App, Screen
from ctx.term.events import Notification
from ctx.term.reactive import reactive
from ctx.term.widget import Widget


class Focusable(Widget):
    can_focus = True


class FocusRoot(Screen):
    def compose(self):
        self.box = Focusable(classes="box")
        return [self.box]


def test_focus_pseudo_class_styles_widget():
    class StyledApp(App):
        CSS = ".box { border: 0; } .box:focus { border: 1; }"

    root = FocusRoot()
    app = StyledApp(root)
    assert root.box.computed_style().border == 0
    assert app.focus(root.box)
    assert root.box.computed_style().border == 1
    app.blur()
    assert root.box.computed_style().border == 0


def test_worker_runs_and_reports_result():
    app = App()
    worker = app.run_worker(lambda: 42)
    assert worker.join(1.0) == 42
    assert worker.done
    app.pump()
    assert not app._workers


def test_worker_failure_is_captured():
    def fail() -> int:
        raise ValueError("boom")

    app = App()
    worker = app.run_worker(fail)
    assert worker.join(1.0) is None
    assert isinstance(worker.error, ValueError)
    app.pump()


def test_worker_cancellation():
    app = App()
    started = threading.Event()
    release = threading.Event()

    def work() -> int:
        started.set()
        release.wait(1.0)
        return 7

    worker = app.run_worker(work)
    assert started.wait(1.0)
    worker.cancel()
    release.set()
    worker.join(1.0)
    assert worker.cancelled
    assert worker.result is None
    app.pump()


def test_notifications_and_callbacks():
    events: list[Notification] = []

    class NotifyingApp(App):
        def on_notification(self, message: Notification) -> None:
            events.append(message)

    app = NotifyingApp()
    app.notify("Saved", title="Done", severity="success")
    assert app.notifications[-1].message == "Saved"
    assert app.notifications[-1].severity == "success"
    app.pump()
    assert len(events) == 1 and events[0].title == "Done"


def test_animation_uses_clock_and_reaches_target():
    now = [0.0]
    app = App(clock=lambda: now[0])

    class Value(Widget):
        value = reactive(0.0)

    value = Value()
    app.animate(value, "value", 10.0, duration=0.1)
    now[0] = 0.05
    app.tick()
    assert 0.0 < value.value < 10.0
    now[0] = 0.1
    app.tick()
    assert value.value == 10.0


def test_clipboard_wrappers(monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(clipboard, "copy_text", lambda text: copied.append(text))
    monkeypatch.setattr(clipboard, "read_text", lambda: "from clipboard")
    app = App()
    app.copy_text("hello")
    assert copied == ["hello"]
    assert app.paste_text() == "from clipboard"


def test_web_server_starts_and_stops():
    app = App()
    server = app.serve(port=0)
    try:
        assert server.url.startswith("http://127.0.0.1:")
    finally:
        server.stop()
