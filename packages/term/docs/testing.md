# Testing and developer tooling

Source: `testing.py`, `devtools.py` in `packages/term/src/ctx/term/`.

## Headless testing

`Pilot` drives an `App` synchronously without opening a terminal:

```python
from ctx.term.app import App
from ctx.term.testing import run_test

app = App()
with run_test(app, cols=80, rows=24) as pilot:
    pilot.press("tab")
    pilot.mouse("mouse:click:10:5")
    pilot.resize(100, 30)
    assert "hello" in pilot.snapshot()
```

Methods:

- `press(key)` / `mouse(event)` — inject input
- `pump()` / `tick()` — process messages and timers
- `resize(cols, rows)` — trigger a resize event
- `query(selector)` / `query_one(selector)` — find widgets by selector
- `screen_rows()` / `snapshot(colored=False)` / `wait_for_paint(timeout=0.0)` —
  capture rendered output; `wait_for_paint` pumps queued messages and waits for
  background workers up to `timeout`

`run_test` sizes the app to the given `cols`/`rows`, so `app.size` and
`app.stylesheet.cols` agree with the rendered cells. `tick(now)` fires timers
against the app's clock; pass a clock to `App(clock=...)` to drive time
manually.

`Widget.query(selector)` and `Widget.query_one(selector)` work on the retained
widget tree using the same selector parser as the CSS engine.

## Developer tools

- `devtools.render_tree(widget)` — readable widget tree lines
- `devtools.inspector(app)` — active screen tree as text
- `devtools.DevConsole` — in-memory log widget with `append()` and `clear()`

## Snapshots and headless demos

`scripts/tui_snapshot.py` runs a command in a pty, replays the captured ANSI
stream through a small terminal emulator, and writes a PNG:

```bash
uv run python scripts/tui_snapshot.py --wait 2 --out snap.png --raw snap.raw \
    -- uv run python packages/term/examples/mermaid_demo.py
uv run python scripts/tui_snapshot.py --from-raw snap.raw --out snap.png
```

`--keys` injects input before the capture ends (for example `--keys n` to switch
diagrams). The demos' `--capture` flag (`mermaid_demo.py --capture`,
`latex_demo.py --capture`) prints plain text without a terminal, so it also
works in CI and with plain `python` when the package is on `sys.path`.
