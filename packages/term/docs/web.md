# Serving a TUI in the browser

`ctx.term.web` runs a ctx.term app in a browser tab. It is the textual-serve
shape: the app paints ANSI to a `WebTerminal` instead of the tty, the server
ships those bytes over a WebSocket, and the page renders them with xterm.js and
sends keystrokes back. No dependencies beyond the standard library; xterm.js
and its addons ship in the package (`web_assets/`) and are served locally with
gzip and a long cache lifetime, so the page needs no network and reloads fast.

## Quick start

```python
import time

from ctx.term import web


def session(term):
    term.set_title("hello")
    term.write("\x1b[2J\x1b[HType something (ctrl+c in the page quits)\r\n")
    while not term.eof:
        for byte in term.read_available():
            if byte == 3:
                return
        term.write("> ")
        time.sleep(0.05)


web.serve(session, port=8000)
```

Open `http://127.0.0.1:8000/`. Each browser connection runs its own `session(term)`,
so two tabs get independent state. Closing the tab sets `term.eof`; resize the
window and `term.size()` follows.

The gallery demo has a flag for it:

```bash
uv run python packages/term/examples/gallery.py --web --port 8000
```

## API

- `web.WebTerminal` — a `Terminal` stand-in: `enter`, `exit`, `write`,
  `read_available`, `size`, `eof`, `set_title`, `bell`, plus `feed`, `resize`,
  `close`, `attach` for the server side. Use it as a context manager like
  `Terminal`.
- `web.WebServer(session, host=..., port=..., cols=..., rows=..., title=...)` —
  `start()`, `wait()`, `stop()`, and `.url`; `port=0` picks a free port.
- `web.serve(session, ...)` — create a `WebServer`, print the URL and block
  until interrupted; `open_browser=True` opens the tab.

## Protocol

The page connects to `/ws` as a WebSocket. Server → client frames are UTF-8
text of raw ANSI output; client → server frames are JSON
`{"type": "input", "data": "..."}` and `{"type": "resize", "cols": n, "rows": n}`.

## Limits

xterm.js renders SGR, 256/truecolour, OSC 8 links, mouse reporting and
alternate screen; sixel and the kitty graphics protocol are not available, so
image output must use the half-block/quadrant/braille path in
`ctx.term.graphics`. The kitty keyboard protocol is not negotiated; keys arrive
as classic escape sequences.
