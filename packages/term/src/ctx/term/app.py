"""Application runtime for ctx.term widgets and screens."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from typing import Any, ClassVar

from . import anim as _anim
from . import clipboard as _clipboard
from . import keys as keys_mod
from . import terminal
from .binding import Binding, BindingSpec, as_binding
from .canvas import Painter
from .events import (
    Blur,
    Focus,
    Key,
    Message,
    Mouse,
    Notification,
    Resize,
    ScreenResume,
    ScreenSuspend,
    handler_name,
)
from .style import Stylesheet
from .timer import Timer
from .widget import Widget
from .widgets.containers import Container
from .worker import Worker, WorkerCancelled, WorkerDone, WorkerFailed

__all__ = ["App", "ModalScreen", "Screen"]


def _normalize_key(key: str) -> str:
    """The canonical chord spelling for a key name or decoder string.

    ``" "``, ``"space"`` and ``"shift+ctrl+left"``/``"ctrl+shift+left"`` name
    the same key, so a binding and the decoder's event meet on one spelling.
    """
    try:
        return keys_mod.normalize(key)
    except ValueError:
        return key


class Screen(Container):
    """A widget tree that fills the application viewport."""

    modal = False


class ModalScreen(Screen):
    modal = True


class App:
    """Owns the screen stack, focus, messages, bindings and timers."""

    TITLE: str = "ctx-term"
    CSS: ClassVar[str] = ""
    BINDINGS: ClassVar[tuple[BindingSpec, ...]] = (Binding("ctrl+c", "quit"),)

    def __init__(
        self, screen: Screen | None = None, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._clock = clock
        self._queue: deque[tuple[Any, Message]] = deque()
        self._timers: set[Timer] = set()
        self._screens: list[Screen] = []
        self._callbacks: dict[int, Callable[[Any], None]] = {}
        self._focused: Widget | None = None
        self._exit = False
        self._size: tuple[int, int] | None = None
        self._workers: set[Worker] = set()
        self._notifications: list[Notification] = []
        self.painter = Painter()
        self.dirty = True
        #: Bumped whenever a repaint may carry a new computed style, so the
        #: stylesheet can keep its widget map across a frame that retints
        #: every node (focus, classes, disabled state, screen stack).
        self._style_revision = 0
        self.stylesheet = Stylesheet(self.CSS)
        self._screens.append(screen or Screen())
        self._screens[0]._mount(self, None)
        self.on_mount()

    @property
    def screen(self) -> Screen:
        return self._screens[-1]

    @property
    def screen_stack(self) -> tuple[Screen, ...]:
        return tuple(self._screens)

    @property
    def focused(self) -> Widget | None:
        return self._focused

    @property
    def should_exit(self) -> bool:
        return self._exit

    @property
    def size(self) -> tuple[int, int] | None:
        return self._size

    @property
    def notifications(self) -> tuple[Notification, ...]:
        return tuple(self._notifications)

    def on_mount(self) -> None:
        pass

    def on_unmount(self) -> None:
        pass

    def bindings(self) -> list[Binding]:
        result: list[Binding] = []
        seen: set[str] = set()
        for layer in self._binding_layers(priority=True) + self._binding_layers(priority=False):
            for spec in getattr(layer, "BINDINGS", ()):
                binding = as_binding(spec)
                if binding.key not in seen:
                    seen.add(binding.key)
                    result.append(binding)
        return result

    def commands(self) -> list[Binding]:
        return [binding for binding in self.bindings() if binding.show]

    def post_message(self, message: Message, target: Widget | None = None) -> None:
        if message.sender is None:
            message.sender = target or self
        self._queue.append((target or self, message))

    def pump(self) -> None:
        while self._queue and not self._exit:
            target, message = self._queue.popleft()
            self._dispatch_now(target, message)

    def tick(self, now: float | None = None) -> None:
        self.pump()
        current = self._clock() if now is None else now
        for timer in tuple(self._timers):
            timer._tick(current)
            if timer.done:
                self._timers.discard(timer)

    def set_timer(
        self, delay: float, callback: Callable[[], None], *, repeat: bool | int = False
    ) -> Timer:
        timer = Timer(self, delay, callback, repeat=repeat, clock=self._clock)
        self._timers.add(timer)
        return timer

    def call_later(self, delay: float, callback: Callable[[], None]) -> Timer:
        return self.set_timer(delay, callback)

    def call_every(self, delay: float, callback: Callable[[], None]) -> Timer:
        return self.set_timer(delay, callback, repeat=True)

    def refresh(self, *, layout: bool = False) -> None:
        self.dirty = True
        self._style_revision += 1

    def notify(self, message: str, *, title: str = "", severity: str = "info") -> Notification:
        notification = Notification(message, title=title, severity=severity)
        self._notifications.append(notification)
        self.post_message(notification)
        self.refresh()
        return notification

    def run_worker(self, work, *, name: str | None = None, on_done=None, on_error=None) -> Worker:
        worker = Worker(self, work, name=name, on_done=on_done, on_error=on_error)
        self._workers.add(worker)
        worker.start()
        return worker

    def _worker_finished(self, worker: Worker) -> None:
        self._workers.discard(worker)
        if worker.cancelled:
            self.post_message(WorkerCancelled(worker))
            return
        if worker.error is not None:
            if worker.on_error is not None:
                worker.on_error(worker.error)
            self.post_message(WorkerFailed(worker, worker.error))
            return
        if worker.on_done is not None:
            worker.on_done(worker.result)
        self.post_message(WorkerDone(worker, worker.result))

    def animate(
        self,
        widget: Widget,
        attribute: str,
        target: float,
        *,
        duration: float = 0.25,
        easing: str = "quad_out",
        on_done=None,
    ) -> Timer:
        start = float(getattr(widget, attribute))
        tween = _anim.Tween(start, target, float(duration), easing=easing)
        started = self._clock()
        handle: Timer | None = None

        def step() -> None:
            elapsed = self._clock() - started
            setattr(widget, attribute, tween.at(elapsed))
            if elapsed >= duration and handle is not None:
                handle.stop()
                if on_done is not None:
                    on_done()

        handle = self.call_every(0.016, step)
        return handle

    def copy_text(self, text: str) -> None:
        _clipboard.copy_text(text)

    def paste_text(self) -> str | None:
        return _clipboard.read_text()

    def exit(self) -> None:
        self._exit = True

    def action_quit(self) -> None:
        self.exit()

    def handle_event(self, event: str) -> bool:
        if event.startswith("mouse:"):
            return self._dispatch_now(self._focused or self.screen, Mouse(event))
        return self.handle_key(event)

    def handle_key(self, key: str) -> bool:
        if self._handle_binding(key, priority=True):
            return True
        message = Key(key)
        called = self._dispatch_now(self._focused or self.screen, message)
        if message.is_stopped:
            return True
        if self._handle_binding(key, priority=False):
            return True
        if key == "tab":
            return self.focus_next()
        if key == "shift+tab":
            return self.focus_previous()
        return called

    def focus(self, widget: Widget) -> bool:
        if not self._can_focus(widget):
            return False
        if self._focused is widget:
            return True
        if self._focused is not None:
            previous = self._focused
            previous.has_focus = False
            self._dispatch_now(previous, Blur())
            previous.refresh(layout=True)
        self._focused = widget
        widget.has_focus = True
        self._dispatch_now(widget, Focus())
        widget.refresh(layout=True)
        return True

    def blur(self, widget: Widget | None = None) -> None:
        target = self._focused if widget is None else widget
        if target is None or target is not self._focused:
            return
        target.has_focus = False
        self._focused = None
        self._dispatch_now(target, Blur())
        target.refresh(layout=True)

    def focus_next(self) -> bool:
        return self._cycle_focus(1)

    def focus_previous(self) -> bool:
        return self._cycle_focus(-1)

    def push_screen(self, screen: Screen, callback: Callable[[Any], None] | None = None) -> Screen:
        if self._focused is not None:
            self.blur()
        self._dispatch_now(self.screen, ScreenSuspend())
        screen._mount(self, None)
        self._screens.append(screen)
        if callback is not None:
            self._callbacks[id(screen)] = callback
        self._dispatch_now(screen, ScreenResume())
        self.focus_next()
        self.refresh()
        return screen

    def pop_screen(self, result: Any = None) -> Any:
        if len(self._screens) <= 1:
            return None
        screen = self._screens.pop()
        if self._focused is not None and self._is_descendant(self._focused, screen):
            self.blur()
        screen._unmount()
        self._dispatch_now(self.screen, ScreenResume())
        callback = self._callbacks.pop(id(screen), None)
        if callback is not None:
            callback(result)
        if self._focused is None:
            self.focus_next()
        self.refresh()
        return result

    def run(self) -> int:
        if terminal._term_is_dumb():
            raise terminal.TerminalError(
                "TERM=dumb has no escape parser; a full-screen app cannot run here "
                "(render a plain frame instead)"
            )
        with terminal.Terminal(alternate_screen=True) as term:
            return self._run_terminal(term)

    def serve(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8000,
        cols: int = 100,
        rows: int = 30,
        title: str | None = None,
    ):
        from . import web

        def session(term) -> int:
            return self._run_terminal(term)

        return web.WebServer(
            session, host=host, port=port, cols=cols, rows=rows, title=title or self.TITLE
        ).start()

    def _run_terminal(self, term: Any) -> int:
        decoder = keys_mod.Decoder()
        try:
            term.set_title(self.TITLE)
            early = getattr(term, "early_input", b"")
            if early:
                term.early_input = b""
                for event in decoder.feed(early):
                    self.handle_event(event)
            while not self._exit:
                self.tick()
                for event in decoder.feed(term.read_available()):
                    self.handle_event(event)
                size = term.size()
                if size is not None and size != self._size:
                    self._size = size
                    rows, cols = size
                    self.stylesheet.cols = max(1, cols)
                    self._notify_resize(cols, rows)
                    self.dirty = True
                if self.dirty:
                    self.dirty = False
                    size = term.size() or self._size
                    if size is not None:
                        rows_count, cols = size
                        self.stylesheet.cols = max(1, cols)
                        rows = self.screen.render_styled(cols, rows_count)
                        term.write(self.painter.paint(rows, cols))
                if term.eof:
                    break
                self._idle_wait(term)
            return 0
        except KeyboardInterrupt:
            return 0
        finally:
            self.on_unmount()

    def _idle_wait(self, term: Any) -> None:
        """Wait for input or the next timer, for at most one 20 ms tick.

        The loop used to sleep a flat 20 ms, so a keystroke that landed just
        after the read waited out the rest of the tick. A terminal that can
        wait on its descriptor wakes on the key itself; the timeout still
        bounds how long a resize can go unnoticed.
        """
        timeout = 0.02
        now = self._clock()
        for timer in self._timers:
            if timer.active:
                timeout = min(timeout, max(0.0, timer._next - now))
        waiter = getattr(term, "_wait_readable", None)
        if callable(waiter):
            waiter(timeout)
        else:
            time.sleep(timeout)

    def _notify_resize(self, cols: int, rows: int) -> None:
        message = Resize(cols, rows)
        message.sender = self
        for widget in self.screen.walk():
            handler = getattr(widget, "on_resize", None)
            if callable(handler):
                handler(message)
        handler = getattr(self, "on_resize", None)
        if callable(handler):
            handler(message)

    def _cycle_focus(self, step: int) -> bool:
        focusables = [widget for widget in self.screen.walk() if self._can_focus(widget)]
        if not focusables:
            return False
        if self._focused in focusables:
            index = (focusables.index(self._focused) + step) % len(focusables)
        else:
            index = 0 if step > 0 else -1
        return self.focus(focusables[index])

    def _can_focus(self, widget: Widget) -> bool:
        if not widget.can_focus or not widget.mounted or getattr(widget, "disabled", False):
            return False
        node: Widget | None = widget
        while node is not None:
            if node.computed_style().hidden:
                return False
            node = node.parent
        return True

    def _handle_binding(self, key: str, *, priority: bool | None = None) -> bool:
        chord = _normalize_key(key)
        modes = (True, False) if priority is None else (priority,)
        for mode in modes:
            for layer in self._binding_layers(priority=mode):
                for spec in getattr(layer, "BINDINGS", ()):
                    binding = as_binding(spec)
                    if (
                        _normalize_key(binding.key) == chord
                        and binding.priority == mode
                        and self._invoke_action(binding.action, layer)
                    ):
                        return True
        return False

    def _invoke_action(self, action: str, source: Any) -> bool:
        method_name = "action_" + action.replace(".", "_").replace("-", "_")
        if source is self:
            chain: list[Any] = [self]
        else:
            chain = [source]
            if isinstance(source, Widget):
                node = source.parent
                while node is not None:
                    chain.append(node)
                    node = node.parent
            chain.append(self)
        for target in chain:
            method = getattr(target, method_name, None)
            if callable(method):
                method()
                return True
        return False

    def _binding_layers(self, *, priority: bool) -> list[Any]:
        chain: list[Any] = []
        node = self._focused
        while node is not None:
            chain.append(node)
            node = node.parent
        order = [self, self.screen, *chain] if priority else [*chain, self.screen, self]
        result: list[Any] = []
        seen: set[int] = set()
        for layer in order:
            if id(layer) not in seen:
                seen.add(id(layer))
                result.append(layer)
        return result

    def _dispatch_now(self, target: Any, message: Message) -> bool:
        if message.sender is None:
            message.sender = target
        called = False
        name = handler_name(message)
        node = target
        while node is not None:
            handler = getattr(node, name, None)
            if callable(handler):
                handler(message)
                called = True
            if message.is_stopped or not message.bubble:
                break
            node = node.parent if isinstance(node, Widget) else None
        if target is not self and message.bubble and not message.is_stopped:
            handler = getattr(self, name, None)
            if callable(handler):
                handler(message)
                called = True
        return called

    @staticmethod
    def _is_descendant(widget: Widget, ancestor: Widget) -> bool:
        node: Widget | None = widget
        while node is not None:
            if node is ancestor:
                return True
            node = node.parent
        return False
