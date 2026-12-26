"""Every ctx.term renderer on one screen, switchable with a key.

Eleven panes, each one a module of the toolkit: rendered markdown (headings,
nested lists, a table that shrinks, footnotes, a highlighted code block,
untrusted tool output), Mermaid flowcharts and a sequence diagram drawn as
box-drawing text, a ``ctx.term.diff`` card and split of a real patch, a
``ctx.term.table`` of mixed-width data, ``chrome`` boxes/tabs/progress with a
composed overlay, a ``formatting`` humaniser sampler beside
``chrome.sparkline`` and ``chrome.digits``, a grouped multi-select ``menu``, a
``genui`` page, the logo through ``graphics`` when Pillow is installed, a
foldable ``chrome.Tree`` of files and a ``chrome.Log`` streaming a simulated
tool output.

The frame itself is built from the library it shows: the tab strip is
``chrome.tabs``, a pane with columns is laid out by ``layout.split``, and the
chrome pane floats a card over a body with ``layout.overlay`` and
``canvas.compose`` rather than splicing rows.

    uv run python packages/term/examples/gallery.py
    uv run python packages/term/examples/gallery.py --cols 100 --rows 30
    uv run python packages/term/examples/gallery.py --capture            # 11 plain frames

At the default 100 columns the tab strip is windowed -- eight labels plus a
``+3`` for the rest -- and every pane is still one key away; ``--cols 150``
fits all eleven (the eleventh tab has no digit, it is reached with
``n``/``p``).

Keys: ``1``..``9`` and ``0`` for the first ten panes (or ``n``/``p`` to walk
all eleven) switch panes,
arrows and PgUp/PgDn scroll one; in *files* the arrows move the tree cursor and
``enter``/``space`` folds the node under it; in *stream* PgUp freezes the log
and PgDn walks back onto its tail; letters filter the menu and ``space``
toggles a row; ``tab`` focuses a genui widget; in *markdown* ``v`` starts a text
selection (``Viewport``/``Selection``), the arrows extend it, ``y`` copies it
through ``clipboard`` and ``esc`` clears it before ``esc`` quits; ``q``,
``esc`` and ``ctrl+c`` quit.

**Screen mode.** The demo takes the alternate screen and leaves mouse reporting
off. The frame is a fixed grid (``--cols``/``--rows`` or the terminal's own
size), so it needs the screen the alt buffer gives it; mouse stays off because
this is a reading demo first -- with reporting off, the terminal's own
drag-select copies the markdown straight out of the frame -- and every pane is
driven from the keyboard anyway. ``Terminal.exit`` is in a ``finally``, so
``q``, ``esc``, ``ctrl+c``, stdin closing and an exception all restore the
tty, mouse mode, bracketed paste and the cursor.

**Capture mode.** ``--capture`` prints one frame per pane -- eleven of them, in
tab order -- as plain text at the requested size: no colour, every row padded
to ``--cols`` cells, and the same bytes on every run (the stream starts from
its seed, not a clock). It is what ``docs/gallery.md`` and
``tests/test_gallery.py`` read, and it needs no tty. ``--styled`` keeps the
SGR/OSC-8 escapes so the escape-sanitising test can prove untrusted content
never smuggles a screen-clearing sequence through.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ctx.term import (
    ansi,
    canvas,
    chrome,
    clipboard,
    diff,
    formatting,
    layout,
    markdown,
    menu,
    mermaid,
    table,
    terminal,
    theme,
    viewport,
)
from ctx.term import keys as keys_mod
from ctx.term.genui import GenUI

#: The panes, in tab order: ``(name, tab label, module it exercises)``.
PANES: tuple[tuple[str, str, str], ...] = (
    ("markdown", "markdown", "ctx.term.markdown"),
    ("mermaid", "mermaid", "ctx.term.mermaid"),
    ("diff", "diff", "ctx.term.diff"),
    ("table", "table", "ctx.term.table"),
    ("chrome", "chrome", "ctx.term.chrome"),
    ("numbers", "numbers", "ctx.term.formatting + chrome.sparkline/digits"),
    ("menu", "menu", "ctx.term.menu"),
    ("genui", "genui", "ctx.term.genui"),
    ("graphics", "graphics", "ctx.term.graphics"),
    ("files", "files", "ctx.term.chrome.Tree"),
    ("stream", "stream", "ctx.term.chrome.Log + chrome.sparkline/digits"),
)

#: The key that jumps to each pane, in tab order: ``0`` is the tenth.
#: Panes past the tenth are reached with ``n``/``p``.
_KEY_ORDER = "1234567890"

#: Every pane ``--capture`` prints, in tab order: one frame each.
CAPTURE_PANES: tuple[str, ...] = tuple(name for name, _label, _module in PANES)

#: Quitting keys.
QUIT_KEYS = frozenset({"q", "esc", "ctrl+c"})

#: Seconds between spinner frames (the host owns the clock).
SPIN_INTERVAL = 0.09

#: Seconds between lines of the simulated tool stream.
STREAM_INTERVAL = 0.08

#: Seconds of stream already in the log when a frame is first painted, so
#: ``--capture`` prints the same bytes on every run.
STREAM_SEED = 44

#: The logo ``graphics`` paints, relative to this file.
LOGO = Path(__file__).resolve().parent.parent / "logo.png"

#: What a host renders but must never execute: a tool's raw stdout. Only the
#: SGR colour in it is meant to survive; the screen clear, the retitling OSC,
#: the DCS and the bell are the escape hole this pane keeps shut.
UNTRUSTED = (
    "untrusted tool output \x1b[2J\x1b]0;PWNED\x07\x1b[?25l"
    " \x1b[31mthis red survives\x1b[0m and nothing else does"
)

MARKDOWN = f"""## Rows, all the way down

One call turns a reply into rows: **bold**, *italic*, `inline code`, a
[link](https://github.com/Oevortex/ctx-coding-agent) and a footnote[^grid].

### Nested lists

- every renderer paints rows
  - markdown goes through `ansi.wrap`
  - tables shrink by column, never overflow
- widths are terminal cells, never bytes

- [x] streaming replies
- [ ] emoji width tables

| rect | module | why it is here |
|:-----|:-------|---------------:|
| heading | `markdown` | one bold row, no gutter |
| footnote | `markdown` | numbered, collected at the end |
| code | `markdown` + theme | one keyword set per fence language |

```python
def frame(text: str, cols: int) -> list[str]:
    return markdown.render(text, cols)
```

> A quote keeps a hanging indent when it wraps, and its footnote follows it[^indent].

**Untrusted output.** {UNTRUSTED}

[^grid]: The terminal is a grid, and every glyph is measured before it is drawn.
[^indent]: Hanging indents are two cells on this theme.
"""

#: The "before" and "after" a card diff paints: one formatter, made exact.
OLD_TEXT = """\
def elapsed(start: float, now: float) -> str:
    return f"{now - start:.1f}s"
"""

NEW_TEXT = """\
def elapsed(start: float, now: float) -> str:
    seconds = now - start
    if seconds < 60:
        return f"{seconds:.1f}s"
    return f"{int(seconds // 60)}m{int(seconds % 60):02d}s"
"""

#: A real patch from this branch (``92ad2d42``), painted in split style.
REAL_PATCH = """\
diff --git a/packages/term/src/ctx/term/keys.py b/packages/term/src/ctx/term/keys.py
index 75a7b4d8..4df675be 100644
--- a/packages/term/src/ctx/term/keys.py
+++ b/packages/term/src/ctx/term/keys.py
@@ -612,6 +612,8 @@ def _kitty_functional(seq: str) -> KeyEvent | None:

 def _kitty_sequence(seq: str) -> KeyEvent | None:
     \"\"\"A ``CSI`` parameter string in either kitty form, or None to fall back.\"\"\"
+    if not seq:  # the matcher reports a malformed CSI as an empty parameter set
+        return None
     if seq.endswith("u"):
         return _kitty_key(seq)
     return _kitty_functional(seq)
"""

#: The mermaid pane's flowchart: a cycle, a decision and labelled branches.
MERMAID_FLOW = """\
flowchart TD
  A[Prompt] --> B{Route}
  B -->|code| C[Edit]
  B -->|chat| D[Reply]
  D --> A
"""

#: The mermaid pane's sequence diagram: numbering, a dashed reply and a note.
MERMAID_SEQ = """\
sequenceDiagram
  autonumber
  participant U as User
  participant S as Server
  U->>S: request
  S-->>U: stream
  Note over U,S: one connection
"""

#: The mermaid pane's fence, rendered through ``markdown.render``.
MERMAID_FENCE = """\
```mermaid
flowchart LR
  A[read] --> B[parse] --> C[paint]
```
"""

#: Mixed-width rows for the table pane: prose, CJK, a path, numbers, and one
#: identifier with nowhere to break.
WORKERS: list[list[str]] = [
    ["worker", "state", "cells", "elapsed"],
    ["markdown.render", "green", "1,565", "12.4s"],
    ["viewport · hit_test", "green", "41", "0.8s"],
    ["グラフ描画 (jp)", "queued", "7", "—"],
    ["tui/blocks/diff.py", "blocked", "303", "2m 09s"],
    ["bench · canvas.quiet", "green", "3.1 µs", "0.1s"],
    ["x", "green", "1", "0s"],
    ["a_very_long_identifier_with_no_breaks_at_all_anywhere_in_it", "green", "88", "1m"],
    [UNTRUSTED, "queued", "0", "—"],
]

#: The files pane's tree: nested tuples, a third item folding a node, a CJK
#: filename to prove a wide glyph is measured, not counted.
FILES: list[object] = [
    (
        "packages",
        [
            (
                "term",
                [
                    (
                        "src",
                        [
                            (
                                "ctx",
                                [("term", ["ansi.py", "chrome.py", "layout.py", "viewport.py"])],
                            )
                        ],
                    ),
                    ("tests", ["test_chrome.py", "test_gallery.py", "test_selection.py"]),
                    ("examples", ["gallery.py", "genui_demo.py"]),
                    "pyproject.toml",
                ],
            ),
            ("code", ["app.py", "tui"]),
        ],
    ),
    ("docs", ["gallery.md", "api-reference.md", "日本語のノート.md"], False),
    "README.md",
]

#: The simulated tool output the stream pane streams, one line per tick. Past
#: the script a steady drain keeps arriving, so follow mode always has news.
STREAM_SCRIPT: tuple[str, ...] = (
    "$ ctx run 'uv run pytest packages/term/tests -q'",
    "packages/term/tests/test_ansi.py ............            [  4%]",
    "packages/term/tests/test_canvas.py ..........            [  8%]",
    "packages/term/tests/test_chrome.py ..................   [ 14%]",
    "packages/term/tests/test_compose.py .......              [ 17%]",
    "packages/term/tests/test_diff.py ....................    [ 23%]",
    "packages/term/tests/test_layout.py ..........            [ 27%]",
    "packages/term/tests/test_markdown.py ................   [ 33%]",
    "packages/term/tests/test_selection.py ......             [ 36%]",
    "  · worker 2/4 · 1,204 rows · 3.1 µs/row · no dirty rows",
    "packages/term/tests/test_table.py .....                  [ 40%]",
    "packages/term/tests/test_viewport.py ............        [ 45%]",
    "packages/term/tests/test_gallery.py ....                 [ 48%]",
    "  · canvas.compose: 12 layers, 0 ghost rows",
    "packages/term/tests/test_genui.py ..........             [ 53%]",
    "packages/term/tests/test_terminal.py .......             [ 56%]",
    "  · full_screen=True · alternate screen restored on exit",
    "packages/term/tests/test_clipboard.py ...                [ 59%]",
    "packages/term/tests/test_fuzzy.py ........               [ 63%]",
    "packages/term/tests/test_keys.py .................       [ 68%]",
    "packages/term/tests/test_latex.py .......                [ 71%]",
    "packages/term/tests/test_theme.py .....                  [ 74%]",
    "packages/term/tests/test_formatting.py ......            [ 78%]",
    "packages/term/tests/test_layout.py ..........            [ 82%]",
    "packages/term/tests/test_perf.py ...                     [ 84%]",
    "packages/term/tests/test_public_api.py ......            [ 87%]",
    "packages/term/tests/test_gallery.py ....                 [ 90%]",
    "  · 1,697 passed · 0 failed · 0.94 s",
    "$ ctx run 'uv run ruff check .'",
    "All checks passed!",
    "$ ctx run 'uv run ty check .'",
    "All checks passed!",
    "$ ctx run 'uv run python packages/term/examples/gallery.py'",
    "gallery: alternate screen · 90x26 · 10 panes",
    "  · repaint 41 µs · 0 dirty rows · canvas.compose hit",
)

#: Frame latencies the numbers pane's sparkline draws, in milliseconds.
LATENCIES: tuple[float, ...] = (
    12.4,
    11.8,
    13.1,
    19.6,
    17.2,
    14.0,
    12.9,
    12.2,
    24.7,
    31.4,
    22.8,
    15.1,
    13.6,
    12.8,
    12.1,
    11.9,
    18.3,
    16.4,
    13.2,
    12.6,
)

#: Rows drained per second the stream pane's sparkline draws.
DRAIN: tuple[int, ...] = (3, 5, 4, 9, 12, 7, 6, 8, 14, 11, 9, 15, 18, 12, 10, 9, 13, 16, 11, 8)


def stream_line(index: int) -> str:
    """Line ``index`` of the simulated stream: the script, then a steady drain."""
    if index < len(STREAM_SCRIPT):
        return STREAM_SCRIPT[index]
    step = index - len(STREAM_SCRIPT) + 1
    return f"  · drain {step:>3} · {(step * 37) % 900 + 100} rows · {(step * 7) % 9 + 200} µs"


#: ``formatting`` helper, the input it got, and what it returned.
NUMBERS: list[tuple[str, str, str]] = [
    ("duration", "0.42", formatting.duration(0.42)),
    ("duration", "95", formatting.duration(95)),
    ("duration", "3725", formatting.duration(3725)),
    ("bytes", "1536", formatting.bytes(1536)),
    ("bytes", "41828352", formatting.bytes(41828352)),
    ("percent", "0.734", formatting.percent(0.734)),
    ("relative_time", "now - 210 s", formatting.relative_time(1000.0, 1210.0)),
    ("ordinal", "3", formatting.ordinal(3)),
    ("plural", "1 file", formatting.plural(1, "file")),
    ("plural", "2 file", formatting.plural(2, "file")),
    ("count", "12 rows", formatting.count(12, "row")),
    ("format_tokens", "1536", formatting.format_tokens(1536)),
    (
        "shorten_path",
        "/home/vortex/…/term/examples/gallery.py",
        formatting.shorten_path(
            "/home/vortex/Desktop/CODEBASE/Projects/Agent/VTX/packages/term/examples/gallery.py",
            34,
            home="/home/vortex",
        ),
    ),
    (
        "truncate_words",
        "the rows wrap at a word boundary",
        formatting.truncate_words("the rows wrap at a word boundary", 20),
    ),
    ("plain_line", "**bold** and `code`", formatting.plain_line("**bold** and `code`")),
]

#: The genui program the pane paints; ``Tab`` moves focus, arrows change values.
GENUI_PROGRAM = """\
root = Card([head, body, note], "outline", 1, 2)
$commits = 14
head = Row([
  Title("Release readiness", "lg"),
  Badge("live", "success")
], 2, "center", "between")
slider = Slider($commits, 1, 40, 1, "Commits landed", "")
bar = ProgressBar(@Clamp($commits * 2.5, 0, 100), 100, "Test pass rate", true)
stats = Row([
  Stat("Suite", "1565 green"),
  Stat("Skipped", "1"),
  Stat("Changed", "files: " + $commits)
], 3, "center", "between")
chart = Chart("bar", [
  {week: "W1", green: 1180},
  {week: "W2", green: 1302},
  {week: "W3", green: 1441},
  {week: "W4", green: 1565}
], "week", ["green"], "number", false, 4)
body = Col([slider, bar, stats, chart], 1)
note = Callout("info", "Try it", [
  Text("Tab moves focus, arrows change the slider.", "sm")
])
"""

#: The one hint line each pane puts in the footer.
HINTS = {
    "markdown": "v selects · y copies · untrusted output keeps its colour",
    "mermaid": "flowcharts and sequence diagrams, drawn as text",
    "diff": "card, split and unified from one module",
    "table": "columns shrink in proportion, cells wrap",
    "chrome": "the spinner advances by itself",
    "numbers": "pure helpers, no colour, no I/O",
    "menu": "letters filter · space toggles",
    "genui": "tab focuses a widget · arrows change it",
    "graphics": "half blocks, two pixels per cell",
    "files": "↑↓ move · enter/space fold · the preview follows",
    "stream": "a line every 80 ms · PgUp freezes · PgDn follows",
}


def _menu_items() -> menu.Menu:
    """A grouped, multi-select picker, the shape a model picker wants."""
    return menu.Menu(
        groups=[
            (
                "Models",
                [
                    menu.MenuItem("claude-sonnet", "fast, 200k ctx", "default", badge="●"),
                    menu.MenuItem("claude-opus", "deepest reasoning, slower", "1/3"),
                    menu.MenuItem("gpt-5", "balanced generalist", "2/3"),
                    menu.MenuItem("grok-4", "long context, cheap", "3/3"),
                ],
            ),
            (
                "Skills",
                [
                    menu.MenuItem("ctx-release-publish", "tag, PyPI, GitHub release"),
                    menu.MenuItem("ctx-tmux-test", "drive ctx through tmux"),
                    menu.MenuItem("gh-stack", "stacked pull requests"),
                ],
            ),
        ],
        noun="Tools",
        multi=True,
        max_rows=10,
    )


class _Rows:
    """Rows as a block: how the gallery hands a pane's paint to a ``Viewport``."""

    kind = "gallery"

    def __init__(self, rows: list[str]) -> None:
        self._rows = list(rows)

    def rows(self, width: int) -> list[str]:
        return list(self._rows)

    def parts(self) -> tuple:
        return ()

    def cacheable(self) -> bool:
        return True

    def signature(self) -> tuple:
        return (len(self._rows), self._rows[0] if self._rows else "")


@dataclass
class Gallery:
    """One frame's worth of state: the pane, the scroll, the menu, the genui."""

    cols: int = 100
    rows: int = 30
    pane: str = "markdown"
    tick: int = 0
    #: Bumped whenever interactive state changes so cached pane rows rebuild.
    version: int = 0
    #: Whether the frame needs repainting at all.
    dirty: bool = True
    #: ``--cols``/``--rows`` were given: never track the terminal's size.
    fixed: bool = False
    #: Rows the footer says the pane's window is hiding below it.
    hidden: int = 0
    scroll: dict[str, int] = field(default_factory=dict)
    picker: menu.Menu = field(default_factory=_menu_items)
    ui: GenUI = field(default_factory=lambda: GenUI(GENUI_PROGRAM))
    #: The files pane's tree, the visible row the cursor sits on.
    tree: chrome.Tree = field(default_factory=lambda: chrome.Tree(FILES))
    tree_row: int = 8
    #: Lines of the simulated stream that have been appended so far.
    stream_pos: int = STREAM_SEED
    #: The markdown pane as a viewport, so its own ``Selection`` does the copy.
    reader: viewport.Viewport | None = field(default=None, repr=False)
    _reader_cols: int = 0
    #: The column the selection's arrow keys extend along.
    select_col: int = 0
    #: What the last selection key did, for the footer.
    notice: str = ""
    _log: chrome.Log | None = field(default=None, repr=False)
    _log_height: int = 0
    _cache: dict[tuple[str, int, int, int], list[str]] = field(default_factory=dict, repr=False)

    # -- panes -------------------------------------------------------------

    def content(self, name: str) -> list[str]:
        """A pane's rows, rebuilt only when its inputs changed."""
        stamp = self.tick if name == "chrome" else self.version
        key = (name, self.width, stamp, self.height)
        cached = self._cache.get(key)
        if cached is None:
            self._cache = {key: getattr(self, f"_pane_{name}")(self.width)}
            cached = self._cache[key]
        return cached

    def _pane_markdown(self, cols: int) -> list[str]:
        return [
            self._caption("ctx.term.markdown · render(text, cols)"),
            *markdown.render(MARKDOWN, cols),
        ]

    def _pane_mermaid(self, cols: int) -> list[str]:
        rows = [
            self._caption(
                "ctx.term.mermaid · render(source, cols) · flowchart with a cycle and labels"
            ),
            *(mermaid.render(MERMAID_FLOW, cols) or []),
            "",
            self._caption("sequenceDiagram · autonumber, dashed reply, a note"),
            *(mermaid.render(MERMAID_SEQ, cols) or []),
            "",
            self._caption("the same diagrams arrive as a ```mermaid fence in markdown.render"),
            *markdown.render(MERMAID_FENCE, cols),
        ]
        return rows

    def _pane_diff(self, cols: int) -> list[str]:
        rows = [self._caption("ctx.term.diff · render(old, new, cols, style='card')")]
        rows += diff.render(
            OLD_TEXT,
            NEW_TEXT,
            cols,
            path="packages/term/src/ctx/term/formatting.py",
            style="card",
            emphasis=True,
        )
        rows += ["", self._caption("render_patch(..., style='split') · a real commit on v1.4.0")]
        rows += diff.render_patch(REAL_PATCH, cols, style="split")
        rows += ["", self._caption("render(old, new, cols) · the default, unified")]
        rows += diff.render(OLD_TEXT, NEW_TEXT, cols, path="formatting.py")
        return rows

    def _pane_table(self, cols: int) -> list[str]:
        rows = [self._caption("ctx.term.table · headers=True, align='lrlr', wrap=True")]
        rows += table.render(WORKERS, cols, headers=True, align="lrlr")
        rows += ["", self._caption("wrap=False · a dense listing cuts each cell with …")]
        rows += table.render(WORKERS, cols, headers=True, align="lrlr", wrap=False)
        narrow = max(24, cols - 28)
        rows += ["", self._caption(f"the same rows at {narrow} cells: columns shrink, cells wrap")]
        rows += table.render(WORKERS, narrow, headers=True, align="lrlr")
        return rows

    def _pane_chrome(self, cols: int) -> list[str]:
        t = theme.current()

        def panels(width: int) -> list[str]:
            rows = [
                self._caption("ctx.term.chrome · box / card / progress"),
                *chrome.box(
                    [
                        "title and right note share the top rule,",
                        "foot and foot_right the bottom one,",
                        "and every row is exactly cols cells.",
                    ],
                    width,
                    title="chrome.box",
                    right="2/3",
                    foot="three body rows",
                    foot_right="round",
                ),
                "",
                *chrome.card(
                    [
                        f"{t.tag_style}1,565 tests green{ansi.RESET} in packages/term",
                        f"{t.dim_style}card() adds room box() leaves out{ansi.RESET}",
                    ],
                    width,
                    title="chrome.card",
                    right="inset",
                    foot="one blank row each edge",
                ),
                "",
            ]
            for label, fraction in (("build", 0.72), ("tests", 0.98), ("docs", 0.31)):
                meter = chrome.progress(fraction, max(8, min(20, width - 24)))
                rows.append(
                    f"{t.dim_style}{label:<7}{ansi.RESET}{meter} {formatting.percent(fraction):>4}"
                )
            wheel = " ".join(chrome.spinner(index, reduced=False) for index in range(10))
            rows.append(f"{t.dim_style}{'spinner':<8}{ansi.RESET}{wheel}")
            return rows

        def strip(width: int) -> list[str]:
            rows = [
                self._caption("chrome.tabs · style='line'"),
                *chrome.tabs(["1 markdown", "2 diff", "3 table"], 1, width),
                "",
                self._caption("style='box' adds a frame"),
                *chrome.tabs(["outline", "card", "split"], 0, width, style="box"),
                "",
                self._caption("layout.overlay → canvas.compose"),
            ]
            base = [f"{t.dim_style}{'·' * max(1, width)}{ansi.RESET}" for _ in range(5)]
            modal = chrome.card(
                [f"{t.tag_style}a card on top{ansi.RESET}", "placed at x=2, y=1"],
                max(12, min(width - 6, 34)),
                title="canvas.compose",
            )
            layers = layout.overlay(base, modal, x=2, y=1)
            rows += canvas.compose(layers, width, len(base))
            rows += [
                "",
                chrome.status_line(cols=width, left="chrome.status_line", right="right note"),
                chrome.chip_row(["tree", "log", "tabs"], cols=width, hint="chrome.chip_row"),
                chrome.centered_pill(
                    "chrome.centered_pill — clickable",
                    cols=width,
                    uri="https://github.com/Oevortex/ctx-coding-agent",
                ),
            ]
            return rows

        return self._columns(cols, [("panels", "56%", panels), ("strip", None, strip)])

    def _pane_numbers(self, cols: int) -> list[str]:
        data = [["helper", "input", "output"], *[[h, i, o] for h, i, o in NUMBERS]]

        def helpers(width: int) -> list[str]:
            return [
                self._caption("ctx.term.formatting · one home for the humanisers"),
                *table.render(data, width, headers=True, align="lll", wrap=False),
            ]

        def glyphs(width: int) -> list[str]:
            t = theme.current()
            bar = max(6, width - 2)
            return [
                self._caption("chrome.sparkline · blocks"),
                chrome.sparkline(LATENCIES, bar),
                self._caption("chrome.sparkline · ascii"),
                chrome.sparkline(DRAIN, bar, style="ascii"),
                "",
                self._caption("chrome.digits · seven"),
                *(f"{t.tag_style}{row}{ansi.RESET}" for row in chrome.digits(1565, style="seven")),
                "",
                self._caption("chrome.digits · plain"),
                *(f"{t.tag_style}{row}{ansi.RESET}" for row in chrome.digits(41828.5)),
            ]

        return self._columns(cols, [("helpers", "64%", helpers), ("glyphs", None, glyphs)])

    def _pane_files(self, cols: int) -> list[str]:
        tree = self.tree
        visible = tree.flatten()
        self.tree_row = max(0, min(self.tree_row, len(visible) - 1))
        node = tree.index_at(self.tree_row) if visible else None
        label, depth, _is_last = visible[self.tree_row] if visible else ("", 0, True)
        # A node has children when the next visible row sits a level deeper.
        following = visible[self.tree_row + 1] if self.tree_row + 1 < len(visible) else None
        # A node is folded when the tree says so, open when a deeper row follows
        # it, and a leaf otherwise: the tree exposes no "has children" question.
        if node is not None and not tree.is_expanded(node):
            folded = "folded"
        elif following is not None and following[1] > depth:
            folded = "open"
        else:
            folded = "—"

        def tree_column(width: int) -> list[str]:
            return [
                self._caption("ctx.term.chrome.Tree · one folded node"),
                *tree.rows(width, cursor=node),
            ]

        def preview(width: int) -> list[str]:
            t = theme.current()
            rows = [
                self._caption("the node under the cursor"),
                *chrome.box(
                    [
                        f"{t.tag_style}{label}{ansi.RESET}",
                        "",
                        f"{t.dim_style}depth{ansi.RESET}      {depth}",
                        f"{t.dim_style}fold{ansi.RESET}       {folded}",
                        f"{t.dim_style}tree{ansi.RESET}       {len(tree)} nodes",
                        f"{t.dim_style}visible{ansi.RESET}    {len(visible)} rows",
                    ],
                    width,
                    title=label,
                    right=f"{self.tree_row + 1}/{len(visible)}",
                    foot="chrome.box",
                ),
            ]
            return rows

        return self._columns(cols, [("tree", "48%", tree_column), ("preview", None, preview)])

    def _pane_stream(self, cols: int) -> list[str]:
        t = theme.current()
        log = self.log_view()

        def tail(width: int) -> list[str]:
            return [
                self._caption(f"ctx.term.chrome.log · follow {'on' if log.at_bottom else 'off'}"),
                *log.rows(width),
            ]

        def meter(width: int) -> list[str]:
            bar = max(6, width - 2)
            return [
                self._caption("rows/s"),
                chrome.sparkline(DRAIN, bar),
                "",
                self._caption("lines in the ring"),
                *(
                    f"{t.tag_style}{row}{ansi.RESET}"
                    for row in chrome.digits(log.count, style="seven")
                ),
                "",
                f"{t.dim_style}dropped{ansi.RESET}  {log.dropped}",
                f"{t.dim_style}follow{ansi.RESET}   {'on' if log.at_bottom else 'off'}",
            ]

        rows = self._columns(cols, [("log", "72%", tail), ("meter", None, meter)])
        if log.at_bottom:
            return rows
        badge = chrome.box(
            [f"{t.tag_style}⏸ frozen{ansi.RESET}", "PgDn to follow"], 16, title="follow"
        )
        layers = layout.overlay(rows, badge, x=max(0, cols - 18), y=1)
        return canvas.compose(layers, cols, len(rows))

    def log_view(self) -> chrome.Log:
        """The stream pane's log, replayed when the frame's body resizes."""
        height = max(1, self.body_rows - 1)
        if self._log is None or self._log_height != height:
            log = chrome.Log(rows=height)
            for index in range(self.stream_pos):
                log.append(stream_line(index) + "\n")
            self._log, self._log_height = log, height
        return self._log

    def advance(self) -> None:
        """Append one line of the simulated stream (live mode only)."""
        self.log_view().append(stream_line(self.stream_pos) + "\n")
        self.stream_pos += 1
        self.version += 1

    def period(self) -> float | None:
        """Seconds between self-driven repaints, or ``None`` for a key-driven pane."""
        return {"chrome": SPIN_INTERVAL, "stream": STREAM_INTERVAL}.get(self.pane)

    def _pane_menu(self, cols: int) -> list[str]:
        items = self.picker
        chosen = ", ".join(items.chosen_keys) or "nothing yet"
        query = items.query or "—"
        return [
            self._caption("ctx.term.menu · groups, badges, multi-select, fuzzy filter"),
            *menu.list_rows(
                cols=cols,
                entries=items.entries(),
                selected=items.current(),
                chosen=items.is_chosen,
                noun=items.noun,
                type_hint=True,
                max_rows=items.max_rows,
            ),
            "",
            f"{theme.current().dim_style}query{ansi.RESET}  {query}",
            f"{theme.current().dim_style}chosen{ansi.RESET} {chosen}",
        ]

    def _pane_genui(self, cols: int) -> list[str]:
        try:
            return self.ui.render(cols, interactive=True)
        except ValueError as exc:  # a program still mid-stream cannot paint
            return [f"{theme.current().dim_style}genui: {exc}{ansi.RESET}"]

    def _pane_graphics(self, cols: int) -> list[str]:
        caption = self._caption("ctx.term.graphics · logo.png on the blocks backend")
        try:
            from ctx.term.graphics import blocks, png
        except ImportError:  # pragma: no cover - package is one unit
            return [caption, "graphics module unavailable in this install"]
        try:
            pixels = png.load(str(LOGO), cache=False)
        except ImportError:
            return [
                caption,
                "",
                "Pillow is not installed, so the image cannot be decoded.",
                "Install the extra to see it painted in half blocks:",
                "",
                "    uv pip install 'ctx-term[graphics]'",
            ]
        except (OSError, ValueError) as exc:
            return [caption, "", f"logo.png could not be read: {exc}"]
        width = pixels[0]
        height = pixels[1]
        cell_cols = max(8, min(44, cols - 8))
        cell_rows = max(4, min(22, self.rows - 10))
        mode = blocks.MODE_TRUE if blocks.has_truecolor() else blocks.MODE_256
        try:
            image = blocks.render(pixels, cell_cols, cell_rows, mode=mode)
        except ImportError:
            return [caption, "", "Pillow is needed to resize; install 'ctx-term[graphics]'."]
        meta = f"{width}x{height} px · half blocks · {mode} colour"
        return [caption, f"{theme.current().dim_style}{meta}{ansi.RESET}", "", *image]

    def _caption(self, text: str) -> str:
        t = theme.current()
        return f"{t.dim_style}— {text}{ansi.RESET}"

    # -- frame -------------------------------------------------------------

    def frame(self) -> list[str]:
        """Exactly ``rows`` rows of exactly ``cols`` cells: the whole screen."""
        cols, rows = self.width, self.height
        body_height = self.body_rows
        self.hidden = 0
        visible = self.body(cols, body_height)
        out = [
            chrome.status_line(
                cols=cols,
                left="ctx.term gallery",
                right=f"{cols}x{rows} · alternate screen · mouse off",
            ),
            *chrome.tabs(
                [
                    f"{_KEY_ORDER[index] if index < len(_KEY_ORDER) else '·'} {label}"
                    for index, (_n, label, _m) in enumerate(PANES)
                ],
                self.index(),
                cols,
            ),
            *visible,
            self._footer(cols),
        ]
        return [ansi.pad(ansi.clip(row, cols), cols) for row in out[:rows]]

    def body(self, cols: int, height: int) -> list[str]:
        """The pane's rows for the frame body: ``height`` rows of ``cols`` cells."""
        if self.pane == "markdown":
            return self._markdown_body(cols, height)
        content = self.content(self.pane)
        scroll = self.scroll.get(self.pane, 0)
        scroll = max(0, min(scroll, max(0, len(content) - height)))
        self.scroll[self.pane] = scroll
        self.hidden = len(content) - scroll - height
        visible = list(content[scroll : scroll + height])
        return visible + [""] * (height - len(visible))

    def markdown_reader(self) -> viewport.Viewport:
        """The markdown pane as a ``Viewport``, so its own ``Selection`` copies.

        The viewport is handed a window as tall as its whole transcript, so the
        point a selection is given is a transcript row outright and
        ``Selection.highlight`` runs over the full rows; the frame slices the
        window it shows out of that list, and every row is still ``cols`` cells.
        """
        cols = self.width
        if self.reader is None or self._reader_cols != cols:
            reader = viewport.Viewport()
            reader.add(_Rows(self._pane_markdown(cols)))
            rows = reader.lines(cols)
            reader.visible(cols, len(rows) + 1)
            self.reader, self._reader_cols = reader, cols
        return self.reader

    def _markdown_body(self, cols: int, height: int) -> list[str]:
        reader = self.markdown_reader()
        rows = reader.selection.highlight(reader.lines(cols))
        scroll = self.scroll.get("markdown", 0)
        scroll = max(0, min(scroll, max(0, len(rows) - height)))
        self.scroll["markdown"] = scroll
        self.hidden = len(rows) - scroll - height
        window = rows[scroll : scroll + height]
        return window + [""] * (height - len(window))

    def _select_key(self, event: str) -> bool:
        """``v`` starts a selection, the arrows drag its far corner, ``y`` copies."""
        reader = self.markdown_reader()
        selection = reader.selection
        scroll = self.scroll.get("markdown", 0)
        if event == "v":
            selection.begin(scroll, 0)
            self.select_col = 0
            self.notice = ""
            self.dirty = True
            return True
        if event == "y":
            text = selection.selected_text()
            self.notice = self._copy(text) if text else "nothing selected yet"
            self.dirty = True
            return True
        if selection.anchor is None or event not in ("up", "down", "left", "right"):
            return False
        row = selection.cursor[0] if selection.cursor else scroll
        self.select_col += {"left": -1, "right": 1}.get(event, 0)
        self.select_col = max(0, self.select_col)
        row += {"up": -1, "down": 1}.get(event, 0)
        row = max(0, min(row, len(reader.lines(self.width)) - 1))
        selection.extend_to(row, self.select_col)
        self._reveal(row)
        self.notice = ""
        self.dirty = True
        return True

    def _copy(self, text: str) -> str:
        """Copy through ``ctx.term.clipboard``: OSC 52 and a tool, then read it back."""
        tool = next(
            (command for command in clipboard.paste_commands() if shutil.which(command[0])), None
        )
        if tool is None:
            return f"{len(text)} chars · no clipboard tool to copy with"
        clipboard.copy_text(text)
        if text[:24] in (clipboard.read_text() or ""):
            return f"copied {len(text)} chars · read back from the clipboard"
        return f"copied {len(text)} chars"

    def _clear_selection(self) -> bool:
        """``esc`` drops the selection; ``False`` lets it quit as it always did."""
        if self.pane != "markdown":
            return False
        selection = self.markdown_reader().selection
        if selection.anchor is None:
            return False
        selection.clear()
        self.notice = "selection cleared"
        self.dirty = True
        return True

    def _selection_status(self) -> str:
        """The footer's note: how much is selected, or what the last key did."""
        if self.pane != "markdown":
            return ""
        if self.notice:
            return self.notice
        selection = self.markdown_reader().selection
        if selection.active:
            count = len(selection.selected_text())
            return f"selection: {count} chars · y copies · esc clears"
        if selection.anchor is not None:
            return "selecting · arrows extend · esc clears"
        return ""

    @property
    def width(self) -> int:
        return max(24, self.cols)

    @property
    def height(self) -> int:
        return max(10, self.rows)

    @property
    def body_rows(self) -> int:
        """Rows between the tab strip and the footer: status, tabs, footer take four."""
        return max(1, self.height - 4)

    def _columns(
        self,
        cols: int,
        parts: Sequence[tuple[str, layout.Track, Callable[[int], list[str]]]],
        *,
        gap: int = 2,
    ) -> list[str]:
        """Lay named columns of rows side by side inside one ``layout.split``.

        Each column is drawn at the width ``layout.split`` gave it, clipped and
        padded back to that width, so a pane with columns still spends exactly
        ``cols`` cells per row.
        """
        rects = dict(layout.split(cols, [(name, track) for name, track, _draw in parts], gap=gap))
        drawn = [(rects[name], draw(rects[name].width)) for name, _track, draw in parts]
        height = max((len(rows) for _rect, rows in drawn), default=0)
        out: list[str] = []
        for index in range(height):
            cells = [
                ansi.pad(
                    ansi.clip(rows[index] if index < len(rows) else "", rect.width), rect.width
                )
                for rect, rows in drawn
            ]
            out.append(ansi.pad((" " * gap).join(cells), cols))
        return out

    def _footer(self, cols: int) -> str:
        name = PANES[self.index()][0]
        left = f"{HINTS[name]} · 1-9 0 / n p panes · q quits"
        right = "all rows" if self.hidden <= 0 else f"↓ {self.hidden} more"
        return chrome.status_line(cols=cols, left=left, right=self._selection_status() or right)

    # -- key handling ------------------------------------------------------

    def index(self) -> int:
        for index, (name, _label, _module) in enumerate(PANES):
            if name == self.pane:
                return index
        return 0

    def select(self, name: str) -> None:
        if name != self.pane:
            self.pane = name
            self.notice = ""
            self.version += 1
            self.dirty = True

    def cycle(self, delta: int) -> None:
        self.select(PANES[(self.index() + delta) % len(PANES)][0])

    def handle(self, event: str) -> bool:
        """One key event; ``False`` means quit."""
        if event == "esc" and self._clear_selection():
            return True
        if event in QUIT_KEYS:
            return False
        if len(event) == 1 and event.isdigit():
            slot = (int(event) - 1) % 10
            if slot < len(PANES):
                self.select(PANES[slot][0])
            return True
        if event in ("n", "]"):
            self.cycle(1)
            return True
        if event in ("p", "["):
            self.cycle(-1)
            return True
        if self._pane_key(event):
            return True
        if event in ("pageup", "pagedown", "home", "end"):
            page = max(1, self.rows - 6)
            delta = {"pageup": -page, "pagedown": page, "home": -(10**6), "end": 10**6}[event]
            self._scroll(delta)
            return True
        if event in ("up", "down"):
            self._scroll(-1 if event == "up" else 1)
        return True

    def _pane_key(self, event: str) -> bool:
        if self.pane == "menu":
            return self._menu_key(event)
        if self.pane == "files":
            return self._files_key(event)
        if self.pane == "stream":
            return self._stream_key(event)
        if self.pane == "markdown":
            return self._select_key(event)
        if self.pane == "genui":
            try:
                consumed = self.ui.handle_key(event)
            except ValueError:  # a program that is still streaming cannot be driven
                return False
            if consumed:
                self.version += 1
                self.dirty = True
            return consumed
        return False

    def _files_key(self, event: str) -> bool:
        """Arrows walk the visible rows, enter and space fold the one under them."""
        visible = self.tree.flatten()
        if not visible:
            return False
        if event in ("up", "down"):
            step = 1 if event == "down" else -1
            self.tree_row = max(0, min(self.tree_row + step, len(visible) - 1))
            self._reveal(1 + self.tree_row)
        elif event in ("enter", "space", " "):
            node = self.tree.index_at(self.tree_row)
            if node is None:
                return False
            self.tree.toggle(node)
        else:
            return False
        self.version += 1
        self.dirty = True
        return True

    def _reveal(self, row: int) -> None:
        """Scroll the pane so content ``row`` sits inside the reader's window."""
        height = self.body_rows
        scroll = self.scroll.get(self.pane, 0)
        if row < scroll:
            self.scroll[self.pane] = row
        elif row >= scroll + height:
            self.scroll[self.pane] = row - height + 1

    def _stream_key(self, event: str) -> bool:
        """PgUp freezes the log, PgDn walks back onto its tail and follows again."""
        log = self.log_view()
        page = max(1, self.body_rows - 2)
        if event == "pageup":
            log.scroll_up(page)
        elif event == "pagedown":
            log.scroll_down(page)
        elif event == "up":
            log.scroll_up(1)
        elif event == "down":
            log.scroll_down(1)
        elif event == "home":
            log.scroll_up(10**6)
        elif event == "end":
            log.to_bottom()
        else:
            return False
        self.version += 1
        self.dirty = True
        return True

    def _menu_key(self, event: str) -> bool:
        items = self.picker
        if event in ("up", "down"):
            items.up() if event == "up" else items.down()
        elif event in ("space", "enter", " "):
            items.toggle()
        elif event == "backspace":
            if not items.query:
                return False
            items.set_query(items.query[:-1])
        elif len(event) == 1 and event.isprintable() and event != " ":
            items.set_query(items.query + event)
        else:
            return False
        self.version += 1
        self.dirty = True
        return True

    def _scroll(self, delta: int) -> None:
        name = self.pane
        content = len(self.content(name))
        height = self.body_rows
        limit = max(0, content - height)
        self.scroll[name] = max(0, min(self.scroll.get(name, 0) + delta, limit))
        self.dirty = True


def paint(rows: list[str]) -> str:
    """Cursor-home-and-draw for a full frame.

    Each row is cleared *before* it is painted: a trailing ``K`` would erase
    the row's last cell, because that is where the cursor ends up after a row
    that fills the width.
    """
    return "".join(f"\x1b[{index + 1};1H\x1b[K{row}" for index, row in enumerate(rows))


def capture_text(cols: int, rows: int, *, styled: bool = False) -> str:
    """One frame per pane as text, headed so a test can split them.

    Two runs of the same command print the same bytes: nothing in a frame
    reads the clock or the environment, so the stream pane starts from its
    seed rather than a timer and ``docs/gallery.md`` has a stable fixture.
    """
    out: list[str] = []
    for index, name in enumerate(CAPTURE_PANES, start=1):
        gallery = Gallery(cols=cols, rows=rows, pane=name)
        out.append(f"--- frame {index}/{len(CAPTURE_PANES)}: {name} {cols}x{rows} ---")
        for row in gallery.frame():
            out.append(row if styled else ansi.strip_ansi(row))
    return "\n".join(out)


def run_live(gallery: Gallery, term: Any = None) -> int:
    """Take the screen and read keys until the user quits.

    ``term`` is an injected endpoint (a :class:`ctx.term.web.WebTerminal`);
    when omitted a real :class:`Terminal` is opened for the loop.
    """
    owned = term is None
    if owned:
        term = terminal.Terminal(alternate_screen=True, mouse=False)
        try:
            term.enter()
        except terminal.TerminalError as exc:
            print(f"gallery: {exc}", file=sys.stderr)
            return 1
    decoder = keys_mod.KeyDecoder()
    painted = time.monotonic()
    try:
        term.set_title("ctx.term gallery")
        while True:
            height, width = term.size() or (gallery.rows, gallery.cols)
            if not gallery.fixed and (width, height) != (gallery.cols, gallery.rows):
                gallery.cols, gallery.rows = max(24, width), max(10, height)
                gallery.dirty = True
            now = time.monotonic()
            period = gallery.period()
            if period is not None and now - painted >= period:
                gallery.tick = int(now / SPIN_INTERVAL)
                gallery.advance()
                gallery.dirty = True
                painted = now
            if gallery.dirty:
                gallery.dirty = False
                term.write(paint(gallery.frame()))
            for event in decoder.feed(term.read_available()):
                if not gallery.handle(event):
                    return 0
            if term.eof:
                return 0
            time.sleep(0.02)
    except KeyboardInterrupt:  # pragma: no cover - raw mode reports ctrl+c as a key
        return 0
    finally:
        if owned:
            term.exit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gallery", description="Every ctx.term renderer on one screen."
    )
    parser.add_argument("--cols", type=int, default=100, help="fixed frame width (default 100)")
    parser.add_argument("--rows", type=int, default=30, help="fixed frame height (default 30)")
    parser.add_argument(
        "--capture",
        action="store_true",
        help="print one frame per pane as plain text (no tty needed) and exit",
    )
    parser.add_argument(
        "--styled", action="store_true", help="with --capture, keep SGR colour and OSC 8 links"
    )
    parser.add_argument("--web", action="store_true", help="serve the gallery in a browser")
    parser.add_argument("--port", type=int, default=8000, help="with --web, port to listen on")
    args = parser.parse_args(argv)
    cols, rows = max(24, args.cols), max(10, args.rows)
    if args.capture:
        print(capture_text(cols, rows, styled=args.styled))
        return 0
    if args.web:
        from ctx.term import web

        def session(term: web.WebTerminal) -> int:
            return run_live(Gallery(cols=cols, rows=rows), term=term)

        web.serve(session, port=args.port, title="ctx.term gallery")
        return 0
    if os.environ.get("TERM") == "dumb" or not (sys.stdin.isatty() and sys.stdout.isatty()):
        gallery = Gallery(cols=cols, rows=rows)
        print("\n".join(ansi.strip_ansi(row) for row in gallery.frame()))
        return 0
    gallery = Gallery(cols=cols, rows=rows, fixed=True)
    return run_live(gallery)


if __name__ == "__main__":
    raise SystemExit(main())
