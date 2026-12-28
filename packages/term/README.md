<div align="center">

<img src="logo.png" alt="ctx-term" width="120">

# ctx-term

**A product-neutral terminal-UI toolkit for Python.**

[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-Apache_2.0-green.svg)](../../LICENSE)
[![Core dependencies](https://img.shields.io/badge/core-stdlib_only-2ea44f)](pyproject.toml)
[![GitHub](https://img.shields.io/badge/GitHub-ctx--coding--agent-181717?logo=github)](https://github.com/OEvortex/ctx-coding-agent)

</div>

---

`ctx-term` owns the parts of a terminal interface that are not about any one
product: raw-mode input and key decoding, cell-accurate text layout, a
diffing canvas, flex/grid cell allocation, neutral widgets (composer, picker,
viewport, chrome), and the markdown / HTML / LaTeX / image renderers that turn
source text into styled rows.

It is the foundation under the `ctx-agent` TUI, but it is deliberately
standalone: the core is **standard-library only** and imports neither the
agent, nor a CLI, nor any application configuration. Applications that only
need the foundation can depend on `ctx-term` alone.

## Features

- **Cross-platform raw terminal** — POSIX `termios`/`tty` and the Windows VT
  console (Win32 via `ctypes`), with bracketed paste, mouse reporting,
  alternate screen, terminal resizing, and an ambiguous-width probe.
- **Diffing canvas** — absolute-row painting that rewrites only changed rows,
  emits nothing for quiet frames, and wraps each repaint in synchronized
  output (DEC 2026) where the terminal supports it.
- **Cell-accurate text** — display widths (including wide, combining, and
  ambiguous-width glyphs), word wrapping, clipping, and SGR styling.
- **Neutral widgets** — an editable text composer with built-in scrolling for
  large buffers, a fuzzy-filterable picker menu, a block viewport, and the
  chrome (rules, status lines, chips, pills, boot frames) a terminal UI is
  assembled from. Widgets are plain state; the host owns the event loop and
  painting.
- **Flex/grid layout** — allocate terminal-cell rectangles with flex rows and
  columns or grid tracks, then paint each widget into its rectangle.
- **Renderers** — Markdown; an HTML + CSS subset (including flex/grid layout
  and structural pseudo-classes) rendered to styled rows; LaTeX math,
  including display grids for matrices, cases, aligned systems, and radicals;
  Mermaid flowcharts and sequence diagrams as box-drawing text;
  generated diffs in unified, card and side-by-side shapes (theme-tinted,
  wrap-aware, with folded unchanged runs); generative UI (a model-streamed
  declarative program with `$variables`, `@functions` and keyboard-operated
  inputs, painted incrementally as it streams); and optional image cells
  (half-block, quadrant, braille) via Pillow.
- **Theming** — two built-in palettes (vx-dark / vx-light) plus a host palette
  hook.

## Installation

Requires Python 3.12 or newer.

```bash
pip install ctx-term

# Optional: image codecs/resizing for ctx.term.graphics
pip install "ctx-term[graphics]"
```

The core toolkit has no third-party dependencies: everything except image
rendering runs on the standard library alone.

From a source checkout of the Ctx repository:

```bash
pip install packages/term
```

## Quick start

Paint one frame through a `Terminal` and the diffing `Painter`. The painter
returns `""` when nothing changed, so quiet frames cost nothing:

```python
from ctx.term import ansi, canvas, composer, terminal, theme

term = terminal.Terminal()
painter = canvas.Painter()
box = composer.Composer()
box.set("hello")

with term:
    _rows, cols = term.size()
    render_rows, caret_row, caret_col = box.rows(cols, 3)
    frame = [f"{theme.current().hint_style}hello{ansi.RESET}", *render_rows]
    term.write(painter.paint(frame, cols, cursor=(1 + caret_row, caret_col)))
```

Turn raw stdin bytes into key events with the incremental decoder (printable
characters, `enter`, `up`, `ctrl+c`, `alt+<key>`, mouse and bracketed-paste
events):

```python
from ctx.term import keys

decoder = keys.Decoder()
events = decoder.feed(b"hi\x1b[A")  # ['h', 'i', 'up']
```

The renderers and layout engine need no terminal at all:

```python
from ctx.term import html, layout, menu

rows = html.render("<p>Hello <b>world</b></p>", 80)

rects = layout.row([2, layout.Item(2, grow=1)], 10, gap=1)
# [Rect(x=0, y=0, width=2, height=1), Rect(x=3, y=0, width=7, height=1)]

picker = menu.Picker("Models", [menu.Option("model-a"), menu.Option("model-b")])
picker_rows = picker.render(80)
```

## Platform support

| Platform | Terminal backend |
| --- | --- |
| Linux, macOS, BSD (POSIX) | `termios` / `tty` / `select` |
| Windows 10+ | Win32 console with VT input/output (Windows Terminal or modern conhost) |

A TUI needs a real terminal: stdin must be a TTY, served by an ANSI/VT100-
compatible emulator with a Unicode-capable font. Features such as mouse
reporting, bracketed paste, synchronized output, and the cursor-position
probe degrade gracefully on terminals that do not support them. When there
is no TTY (pipes, CI, redirected output), hosts should offer a
non-interactive mode — `Terminal.enter()` raises `TerminalError` with a
hint to that effect in `ctx-term` consumers such as `ctx -p`.

## Documentation

Full documentation lives in [`docs/`](docs/README.md), written as a
per-module API reference (signatures, parameters, return values, and
examples for every public symbol):

- [API reference index](docs/api-reference.md) — every public symbol, exception, and environment variable in one index
- [Terminal & clipboard](docs/terminal.md), [keys](docs/keys.md), [painting](docs/painting.md), [text & layout](docs/text-and-layout.md)
- [Widgets](docs/widgets.md), [menu](docs/menu.md), [chrome](docs/chrome.md)
- [Markdown](docs/markdown.md), [HTML](docs/html.md), [LaTeX](docs/latex.md), [Mermaid](docs/mermaid.md), [diffs](docs/diff.md), [tables](docs/table.md), [generative UI](docs/genui.md) and [its system prompt](docs/genui-prompt.md), [graphics](docs/graphics.md)
- [Gallery](docs/gallery.md) — every renderer on one screen, with captured frames
- [Performance](docs/performance.md) — the benchmark harness, its fixtures, and measured before/after numbers, against `rich` and `textual` too

## Modules

| Module | Responsibility |
| --- | --- |
| [`terminal`](src/ctx/term/terminal.py) | Raw mode (POSIX termios or Windows VT console), bracketed keys, window size, alternate screen |
| [`app`](src/ctx/term/app.py) | `App`, `Screen`, `ModalScreen`, focus, bindings, timers, and message dispatch |
| [`widget`](src/ctx/term/widget.py) | Retained `Widget` base with compose/mount lifecycle and focus hooks |
| [`reactive`](src/ctx/term/reactive.py) | Reactive properties, validators, and watchers |
| [`style`](src/ctx/term/style.py) | Widget CSS matching, theme variables, box model, and layout items |
| [`widgets`](src/ctx/term/widgets/__init__.py) | Containers, adapters, display/input/selection widgets, and widget messages |
| [`events`](src/ctx/term/events.py) | Message and input event classes with handler-name dispatch |
| [`binding`](src/ctx/term/binding.py) | Key-to-action bindings for widgets, screens, and apps |
| [`timer`](src/ctx/term/timer.py) | One-shot and repeating runtime timers |
| [`worker`](src/ctx/term/worker.py) | Background worker threads, cancellation, and completion messages |
| [`testing`](src/ctx/term/testing.py) | Headless `Pilot`, key/mouse injection, widget queries, and snapshots |
| [`devtools`](src/ctx/term/devtools.py) | Widget-tree inspection and a small in-app debug console |
| [`keys`](src/ctx/term/keys.py) | stdin bytes → key events, including all three mouse wire encodings |
| [`mouse`](src/ctx/term/mouse.py) | Pointer routing: capture, drag threshold, hover transitions and click chains |
| [`ansi`](src/ctx/term/ansi.py) | Cell widths, wrapping, clipping, SGR styles |
| [`utility`](src/ctx/term/utility.py) | Terminal escape sequences, ASCII controls, and patterns |
| [`canvas`](src/ctx/term/canvas.py) | Absolute-row painting, changed-row diff |
| [`anim`](src/ctx/term/anim.py) | Easing, tweens, timelines, springs and an adaptive frame clock for host-owned animation loops |
| [`cache`](src/ctx/term/cache.py) | Paint generation and revisioning |
| [`layout`](src/ctx/term/layout.py) | Flex row/column and grid track allocation as cell rectangles |
| [`composer`](src/ctx/term/composer.py) | Text wrapping, caret placement, built-in scrolling, editable `Composer` |
| [`menu`](src/ctx/term/menu.py) | Picker item/window/rows, decorator-friendly `Picker` over `Option` |
| [`viewport`](src/ctx/term/viewport.py) | Block row cache, scroll anchor, search, visible window |
| [`web`](src/ctx/term/web.py) | Serve a TUI in the browser: a `Terminal`-compatible `WebTerminal`, stdlib HTTP/WebSocket server and xterm.js page |
| [`chrome`](src/ctx/term/chrome.py) | Rules, status line, chips, centred pill, composer block, boot frame, titled boxes and cards, progress bar, spinner, tab strip, tree, log pane, sparkline, big digits |
| [`theme`](src/ctx/term/theme.py) | vx-dark / vx-light palettes and a host palette hook |
| [`markdown`](src/ctx/term/markdown/__init__.py) | Headings, lists, fences, quotes, tables, inline styles |
| [`diff`](src/ctx/term/diff.py) | Unified, card and split rows for a file-to-file or patch diff |
| [`table`](src/ctx/term/table.py) | Rows of cells that fit a pane: columns shrink in proportion, cells cut on a glyph boundary |
| [`genui`](src/ctx/term/genui/__init__.py) | Generative UI: streaming parser/evaluator for model-composed programs (`Col`/`Slider`/`Chart`…), cell renderer, keyboard runtime, fenced-segment split, system prompts — a package, one module per stage ([docs](docs/genui.md#package-layout)) |
| [`html`](src/ctx/term/html/__init__.py) | HTML + CSS subset — including flex/grid layout and pseudo-classes — rendered to rows |
| [`latex`](src/ctx/term/latex/__init__.py) | TeX math converted and laid out as a grid (matrices, cases, aligned, display radicals) |
| [`mermaid`](src/ctx/term/mermaid/__init__.py) | Native text renderer for Mermaid flowcharts and sequence diagrams (registered as a markdown fence renderer) |
| [`graphics`](src/ctx/term/graphics/__init__.py) | Half-block, quadrant, braille, and pixel-protocol (sixel/kitty/iTerm2) image cells, GIFs (optional; requires the `graphics` extra) |
| [`fuzzy`](src/ctx/term/fuzzy.py) | Subsequence matching for completions and pickers |
| [`clipboard`](src/ctx/term/clipboard.py) | OSC 52 and platform-native copy |
| [`formatting`](src/ctx/term/formatting.py) | Token/size counts, durations, percentages, relative times, ordinals, plurals, path shortening, word truncation |

## Design principles

- **Standard library first.** The core build depends on nothing; optional
  image support is isolated behind the `graphics` extra.
- **Product-neutral.** No imports from an agent, CLI, or application config —
  hosts compose the primitives into their own interface.
- **Plain-state widgets.** Composer, menu, and viewport hold data, not
  paint loops; hosts render them through the shared canvas.
- **Terminal cells, honestly.** Layout and CSS subsets allocate cells and
  style text; they do not pretend to be a browser box model.
- **Cheap quiet frames.** Unchanged frames emit no output at all.

## Development

`ctx-term` is developed in the [Ctx monorepo](https://github.com/OEvortex/ctx-coding-agent).
Project rules for humans and agents live in the repository `AGENTS.md`. In
short, run from the repository root:

```bash
uv run ruff format .
uv run ruff check .
uv run ty check .
uv run python -m pytest packages/term/tests/test_<area>.py
```

Run the test files relevant to your change rather than the full suite.

```text
packages/term/
├── src/ctx/term/   # toolkit modules
├── tests/          # unit tests per module
└── pyproject.toml
```

## License

Licensed under the [Apache License 2.0](../../LICENSE). Part of the
[Ctx](https://github.com/OEvortex/ctx-coding-agent) project.
