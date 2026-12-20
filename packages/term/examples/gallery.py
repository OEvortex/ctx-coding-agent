"""Every ctx.term renderer on one screen, switchable with a key.

Eight panes, each one a module of the toolkit: rendered markdown (headings,
nested lists, a table that shrinks, footnotes, a highlighted code block,
untrusted tool output), a ``ctx.term.diff`` card and split of a real patch, a
``ctx.term.table`` of mixed-width data, ``chrome`` boxes/progress/spinner, a
``formatting`` humaniser sampler, a grouped multi-select ``menu``, a ``genui``
page, and the logo through ``graphics`` when Pillow is installed.

The frame itself is built from the library it shows: the tab strip is
``chrome.tabs``, a pane with columns is laid out by ``layout.split``, and the
chrome pane floats a card over a body with ``layout.overlay`` and
``canvas.compose`` rather than splicing rows.

    uv run python packages/term/examples/gallery.py
    uv run python packages/term/examples/gallery.py --cols 100 --rows 30
    uv run python packages/term/examples/gallery.py --capture            # 3 plain frames

Keys: ``1``..``8`` or ``n``/``p`` switch panes, arrows and PgUp/PgDn scroll,
letters filter the menu, ``space`` toggles a menu row, ``tab`` focuses a genui
widget, ``q``/``esc``/``ctrl+c`` quit.

**Screen mode.** The demo takes the alternate screen and leaves mouse reporting
off. The frame is a fixed grid (``--cols``/``--rows`` or the terminal's own
size), so it needs the screen the alt buffer gives it; mouse stays off because
this is a reading demo first -- with reporting off, the terminal's own
drag-select copies the markdown straight out of the frame -- and every pane is
driven from the keyboard anyway. ``Terminal.exit`` is in a ``finally``, so
``q``, ``esc``, ``ctrl+c``, stdin closing and an exception all restore the
tty, mouse mode, bracketed paste and the cursor.

**Capture mode.** ``--capture`` prints exactly three frames (markdown, diff,
table) as plain text at the requested size: no colour, every row padded to
``--cols`` cells. It is what ``docs/gallery.md`` and
``tests/test_gallery.py`` read, and it needs no tty. ``--styled`` keeps the
SGR/OSC-8 escapes so the escape-sanitising test can prove untrusted content
never smuggles a screen-clearing sequence through.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ctx.term import (
    ansi,
    canvas,
    chrome,
    diff,
    formatting,
    layout,
    markdown,
    menu,
    table,
    terminal,
    theme,
)
from ctx.term import keys as keys_mod
from ctx.term.genui import GenUI

#: The panes, in tab order: ``(name, tab label, module it exercises)``.
PANES: tuple[tuple[str, str, str], ...] = (
    ("markdown", "markdown", "ctx.term.markdown"),
    ("diff", "diff", "ctx.term.diff"),
    ("table", "table", "ctx.term.table"),
    ("chrome", "chrome", "ctx.term.chrome"),
    ("numbers", "numbers", "ctx.term.formatting"),
    ("menu", "menu", "ctx.term.menu"),
    ("genui", "genui", "ctx.term.genui"),
    ("graphics", "graphics", "ctx.term.graphics"),
)

#: The key that jumps to each pane, in tab order.
_KEY_ORDER = "12345678"

#: The three panes ``--capture`` prints, in order.
CAPTURE_PANES: tuple[str, ...] = ("markdown", "diff", "table")

#: Quitting keys.
QUIT_KEYS = frozenset({"q", "esc", "ctrl+c"})

#: Seconds between spinner frames (the host owns the clock).
SPIN_INTERVAL = 0.09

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
    "markdown": "untrusted output keeps its colour and loses every escape",
    "diff": "card, split and unified from one module",
    "table": "columns shrink in proportion, cells wrap",
    "chrome": "the spinner advances by itself",
    "numbers": "pure helpers, no colour, no I/O",
    "menu": "letters filter · space toggles",
    "genui": "tab focuses a widget · arrows change it",
    "graphics": "half blocks, two pixels per cell",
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
    _cache: dict[tuple[str, int, int, int], list[str]] = field(default_factory=dict, repr=False)

    # -- panes -------------------------------------------------------------

    def content(self, name: str) -> list[str]:
        """A pane's rows, rebuilt only when its inputs changed."""
        stamp = self.tick if name == "chrome" else self.version
        key = (name, self.cols, stamp, self.rows)
        cached = self._cache.get(key)
        if cached is None:
            self._cache = {key: getattr(self, f"_pane_{name}")(self.cols)}
            cached = self._cache[key]
        return cached

    def _pane_markdown(self, cols: int) -> list[str]:
        return [
            self._caption("ctx.term.markdown · render(text, cols)"),
            *markdown.render(MARKDOWN, cols),
        ]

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
        rows = [self._caption("ctx.term.formatting · one home for the humanisers")]
        rows += table.render(
            [["helper", "input", "output"], *[[h, i, o] for h, i, o in NUMBERS]],
            cols,
            headers=True,
            align="lll",
        )
        return rows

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
                [f"{_KEY_ORDER[index]} {label}" for index, (_n, label, _m) in enumerate(PANES)],
                self.index(),
                cols,
            ),
            *visible,
            self._footer(cols),
        ]
        return [ansi.pad(ansi.clip(row, cols), cols) for row in out[:rows]]

    def body(self, cols: int, height: int) -> list[str]:
        """The pane's rows for the frame body: ``height`` rows of ``cols`` cells."""
        content = self.content(self.pane)
        scroll = self.scroll.get(self.pane, 0)
        scroll = max(0, min(scroll, max(0, len(content) - height)))
        self.scroll[self.pane] = scroll
        self.hidden = len(content) - scroll - height
        visible = list(content[scroll : scroll + height])
        return visible + [""] * (height - len(visible))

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
        left = f"{HINTS[name]} · 1-8 / n p panes · q quits"
        right = "all rows" if self.hidden <= 0 else f"↓ {self.hidden} more"
        return chrome.status_line(cols=cols, left=left, right=right)

    # -- key handling ------------------------------------------------------

    def index(self) -> int:
        for index, (name, _label, _module) in enumerate(PANES):
            if name == self.pane:
                return index
        return 0

    def select(self, name: str) -> None:
        if name != self.pane:
            self.pane = name
            self.version += 1
            self.dirty = True

    def cycle(self, delta: int) -> None:
        self.select(PANES[(self.index() + delta) % len(PANES)][0])

    def handle(self, event: str) -> bool:
        """One key event; ``False`` means quit."""
        if event in QUIT_KEYS:
            return False
        if len(event) == 1 and event.isdigit() and 1 <= int(event) <= len(PANES):
            self.select(PANES[int(event) - 1][0])
            return True
        if event in ("n", "]"):
            self.cycle(1)
            return True
        if event in ("p", "["):
            self.cycle(-1)
            return True
        if event in ("pageup", "pagedown", "home", "end"):
            page = max(1, self.rows - 6)
            delta = {"pageup": -page, "pagedown": page, "home": -(10**6), "end": 10**6}[event]
            self._scroll(delta)
            return True
        if self._pane_key(event):
            return True
        if event in ("up", "down"):
            self._scroll(-1 if event == "up" else 1)
        return True

    def _pane_key(self, event: str) -> bool:
        if self.pane == "menu":
            return self._menu_key(event)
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
    """Exactly three frames as text, headed so a test can split them."""
    out: list[str] = []
    for index, name in enumerate(CAPTURE_PANES, start=1):
        gallery = Gallery(cols=cols, rows=rows, pane=name)
        out.append(f"--- frame {index}/{len(CAPTURE_PANES)}: {name} {cols}x{rows} ---")
        for row in gallery.frame():
            out.append(row if styled else ansi.strip_ansi(row))
    return "\n".join(out)


def run_live(gallery: Gallery) -> int:
    """Take the screen and read keys until the user quits."""
    term = terminal.Terminal(alternate_screen=True, mouse=False)
    try:
        term.enter()
    except terminal.TerminalError as exc:
        print(f"gallery: {exc}", file=sys.stderr)
        return 1
    decoder = keys_mod.KeyDecoder()
    painted = 0.0
    try:
        term.set_title("ctx.term gallery")
        while True:
            height, width = term.size() or (gallery.rows, gallery.cols)
            if not gallery.fixed and (width, height) != (gallery.cols, gallery.rows):
                gallery.cols, gallery.rows = max(24, width), max(10, height)
                gallery.dirty = True
            now = time.monotonic()
            if gallery.dirty or (gallery.pane == "chrome" and now - painted >= SPIN_INTERVAL):
                gallery.tick = int(now / SPIN_INTERVAL)
                gallery.dirty = False
                painted = now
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
        help="print three frames as plain text (no tty needed) and exit",
    )
    parser.add_argument(
        "--styled", action="store_true", help="with --capture, keep SGR colour and OSC 8 links"
    )
    args = parser.parse_args(argv)
    cols, rows = max(24, args.cols), max(10, args.rows)
    if args.capture:
        print(capture_text(cols, rows, styled=args.styled))
        return 0
    if os.environ.get("TERM") == "dumb" or not (sys.stdin.isatty() and sys.stdout.isatty()):
        gallery = Gallery(cols=cols, rows=rows)
        print("\n".join(ansi.strip_ansi(row) for row in gallery.frame()))
        return 0
    gallery = Gallery(cols=cols, rows=rows, fixed=True)
    return run_live(gallery)


if __name__ == "__main__":
    raise SystemExit(main())
