# Application runtime

Source: `app.py`, `widget.py`, `events.py`, `binding.py`, `timer.py` in
`packages/term/src/ctx/term/`.

The runtime is the high-level layer above the existing terminal, canvas and
widget primitives. It owns the screen stack, focus, messages, bindings and
timers while still painting through `canvas.Painter`.

```python
from ctx.term.app import App, Screen
from ctx.term.binding import Binding
from ctx.term.widget import Widget


class Counter(Widget):
    can_focus = True
    BINDINGS = (Binding("space", "increment"),)

    def __init__(self) -> None:
        super().__init__()
        self.value = 0

    def action_increment(self) -> None:
        self.value += 1


class Main(Screen):
    def compose(self):
        self.counter = Counter()
        return [self.counter]


app = App(Main())
app.focus(app.screen.counter)
app.handle_key("space")
assert app.screen.counter.value == 1
```

## `App`

- `App(screen=None, *, clock=time.monotonic)`
- Screen stack: `push_screen(screen, callback=None)`, `pop_screen(result=None)`
- Focus: `focus(widget)`, `blur(widget=None)`, `focus_next()`, `focus_previous()`
- Input: `handle_key(key)`, `handle_event(event)`
- Messages: `post_message(message, target=None)`, `pump()`
- Timers: `set_timer(delay, callback, repeat=False)`, `call_later()`, `call_every()`
- Workers: `run_worker(work, on_done=..., on_error=...)`
- Notifications: `notify(message, title=..., severity=...)`
- Animation: `animate(widget, attribute, target, duration=...)`
- Clipboard: `copy_text(text)`, `paste_text()`
- Web: `serve(host=..., port=...)`
- Bindings: `bindings()`, `commands()`
- Lifecycle: `run()`, `exit()`, `refresh()`

`ModalScreen` is a marker on the screen stack; pushing one makes it the active
screen, so Tab focus traversal (`focus_next()`/`focus_previous()`) already
stays inside it and `pop_screen()` returns to the screen beneath. It carries no
implicit Esc binding: dismissing it is the host's choice (bind `esc` to an
action calling `pop_screen(result)`) so a confirmation screen can require an
explicit answer. In-tree modal overlays that trap focus and dismiss on Esc are
`ModalContainer` in `widgets/overlay.py`.

## `Widget`

Widgets form a retained tree with `parent`, `children`, `app`, `compose()`,
`on_mount()`, `on_unmount()`, `on_focus()`, `on_blur()`, `on_key()`,
`on_mouse()`, `post_message()`, `focus()`, `blur()`, `refresh()`, and
`walk()`. A widget can opt into focus with `can_focus = True`. Class helpers
`add_class()`, `remove_class()`, `toggle_class()` and `has_class()` manage
selector metadata for the upcoming style engine.

```python
from ctx.term.reactive import reactive
from ctx.term.widget import Widget


class Counter(Widget):
    count = reactive(0)

    def watch_count(self, old: int, new: int) -> None: ...
```

Reactive properties support `default_factory`, `validate_<name>()` and
`watch_<name>(old, new)` hooks, and trigger `refresh()` when a mounted widget
changes.

`ctx.term.widgets` provides adapters around the existing primitives:
`ComposerWidget`, `PickerWidget`, `ViewportWidget`, and `RowsWidget`.

## Messages and events

`events.py` provides `Message`, `Key`, `Mouse`, `Resize`, `Mount`, `Unmount`,
`Focus`, `Blur`, `ScreenResume`, and `ScreenSuspend`. Handler names are derived
from the message class: `Ping` calls `on_ping`. Messages bubble from a widget
through its parents to the screen and app unless `stop()` is called.

## Terminal and environment capabilities

`App.run()` needs a terminal with an escape parser: on `TERM=dumb` it raises
`TerminalError` instead of painting escape-laden frames into a dumb terminal,
and on a non-tty stdin `Terminal.enter()` raises the same error. Hosts handle
it by printing a plain frame (both `examples/gallery.py` and
`examples/widget_demo.py` fall back to a captured, ANSI-stripped frame when
`TERM=dumb` or stdin/stdout is not a tty). `serve()` is unaffected — the web
terminal paints through its own transport.

Colour follows the environment through `theme.color_enabled()`:
`FORCE_COLOR`/`CLICOLOR_FORCE` (any value but `0`) win, then a non-empty
`NO_COLOR`, then `TERM=dumb`. The default active theme starts plain under
`NO_COLOR`/`TERM=dumb` even if the host never calls `theme.apply_theme()`, so
widgets that read `theme.current()` slots emit no colour there.
`ansi.fg`/`ansi.bg` pick truecolor when `COLORTERM` is `truecolor`/`24bit` or
`TERM` contains `direct`, and the nearest xterm-256 index otherwise.

Window-level escapes and input protocols are advertised by environment, not
probed: `terminal.keyboard_protocol_supported()` and
`terminal.pointer_shapes_supported()` read `TERM`, `TERM_PROGRAM`,
`KITTY_WINDOW_ID` and the `VX_KEYBOARD_PROTOCOL`/`VX_POINTER_SHAPES`
overrides; `Terminal(keyboard_protocol=True)` pushes `CSI > 31 u` on enter and
pops `CSI < u` on exit only where supported. Mouse, focus and bracketed paste
are enabled by `Terminal` in both screen modes (and skipped entirely on
`TERM=dumb`); see `keys.md` and `mouse.md` for the decode side.

## Bindings and timers

`Binding(key, action, description="", show=True, priority=False)` maps a key
to an `action_<name>` method on the focused widget, screen or app. `Timer`
objects returned by `set_timer` support `pause()`, `resume()`, and `stop()`.
