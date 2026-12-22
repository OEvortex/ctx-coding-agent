"""Performance budgets: a real regression fails, a loaded machine does not.

Each budget is a generous multiple of what the code costs on an idle machine
(the numbers in ``docs/performance.md``), so the suite notices an order of
magnitude -- a cache that stopped being used, a quadratic loop reintroduced --
and not a busy CI box.

The measurement is the *minimum* per-call time over a small number of calls.
A loaded core can only make a call slower, so the fastest call is the closest
thing to the code's own cost and the least flaky statistic available without
pinning a CPU frequency. Failure messages carry the measurement and the
budget so the next reader starts from a number.
"""

import sys
import time
from pathlib import Path

import pytest

#: The benchmark fixtures live next to the package, not inside it.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from benchmarks import corpus  # noqa: E402
from ctx.term import (  # noqa: E402
    ansi,
    canvas,
    chrome,
    diff,
    genui,
    latex,
    markdown,
    table,
    viewport,
)

COLS = 100


def per_call_us(fn, iterations: int) -> float:
    """The fastest single call, in microseconds, after two warm-up calls."""
    fn()
    fn()
    best = float("inf")
    for _ in range(iterations):
        started = time.perf_counter_ns()
        fn()
        best = min(best, time.perf_counter_ns() - started)
    return best / 1000.0


def _check(name: str, fn, iterations: int, budget_us: float) -> None:
    measured = per_call_us(fn, iterations)
    assert measured < budget_us, (
        f"{name} took {measured:.1f} us per call (budget {budget_us:.0f} us, "
        f"best of {iterations}); see packages/term/docs/performance.md"
    )


# -- fixtures the budgets are measured on ------------------------------------

_DOC = corpus.markdown_doc()
_FRAMES = corpus.canvas_frames()
_TABLE = corpus.table_cells()
_OLD, _NEW = corpus.diff_texts()
_PLAIN = (
    "the quick brown fox jumps over the lazy dog and keeps running past the gate "
    "until it reaches the far side of the field where it stops"
)
_STYLED = "the \x1b[1mquick\x1b[0m brown fox jumps over the \x1b[2mlazy\x1b[0m dog " * 4


def _painter_quiet():
    painter = canvas.Painter()
    rows = list(_FRAMES.rows)
    painter.paint(rows, _FRAMES.width)
    return lambda: painter.paint(list(_FRAMES.rows), _FRAMES.width)


def _painter_one_row():
    painter = canvas.Painter()
    painter.paint(list(_FRAMES.rows), _FRAMES.width)
    tick = [0]

    def frame():
        rows = list(_FRAMES.rows)
        tick[0] += 1
        rows[_FRAMES.dirty_index] = f"{_FRAMES.dirty_row} {tick[0]}"
        painter.paint(rows, _FRAMES.width)

    return frame


def _painter_all_new():
    painter = canvas.Painter()
    tick = [0]

    def frame():
        tick[0] += 1
        stamp = f"\x1b[2m{tick[0]}\x1b[0m "
        painter.paint([stamp + row for row in _FRAMES.rows], _FRAMES.width)

    return frame


def _streamed_unbroken_reply():
    """A live reply in one unbroken 20 KB paragraph, a token longer per frame.

    No blank line anywhere means no block boundary to split at: the whole
    paragraph is re-laid out per frame unless the wrap keeps the layout of
    what has settled. Measured ~2.0 ms here and 9.8-11.2 ms relaid from the
    start, which is what a live reply's frame cost.
    """
    words = [
        "the",
        "quick",
        "brown",
        "fox",
        "jumps",
        "over",
        "the",
        "lazy",
        "dog",
        "terminal",
        "row",
        "cell",
        "width",
        "render",
        "**bold**",
        "`code`",
        "*italic*",
    ]
    text = " ".join(words[index % len(words)] for index in range(3000))
    state = {"n": 0}

    def frame():
        # Each frame appends to the same paragraph, so the text is a prefix
        # extension of the last -- and never a text the wrap cache already
        # holds, which would measure a lookup instead of a layout.
        state["n"] += 1
        markdown.render(f"{text} {'x' * state['n']}", 120)

    return frame


def _cold_markdown():
    from ctx.term import cache

    def render():
        cache.bump_generation()
        ansi._wrap_cached.cache_clear()
        markdown.render(_DOC, COLS)

    return render


class _FixedBlock:
    """A block whose rows never change, like a reply that finished streaming."""

    kind = "text"

    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    def rows(self, width: int) -> list[str]:
        return self._lines

    def parts(self) -> tuple:
        return (len(self._lines),)

    def cacheable(self) -> bool:
        return True

    def signature(self) -> tuple:
        return (len(self._lines),)


def _viewport_rebuild():
    """A 4 000-row transcript repainted: the window is mapped again per frame.

    The row map used to be a tuple per row, rebuilt on every frame; it is one
    entry per block now. Measured 24-44 us here and 780 us before, so this
    budget fails an order-of-magnitude regression without being flaky.
    """
    vp = viewport.Viewport()
    vp.add(_FixedBlock([f"row {index} of a long finished transcript" for index in range(4000)]))
    vp.visible(COLS, 40)

    def frame():
        vp.touch()
        vp.visible(COLS, 40)

    return frame


def _selection_highlight():
    """A drag over 200 rows: the overlay over the same styled rows each frame."""
    rows = [f"\x1b[31mrow {index} with some words on it\x1b[0m" for index in range(200)]
    selection = viewport.Selection.for_rows(rows)
    selection.begin(0, 0)
    selection.extend_to(199, 5)
    selection.highlight(rows)
    return lambda: selection.highlight(rows)


def _log_rows():
    """A full 1 000-line tool pane repainted, as every streamed token repaints it."""
    log = chrome.Log(rows=20, max_lines=1000)
    for index in range(1000):
        log.append(f"2026-12-22 12:00:00 INFO tool output line {index} with its text\n")
    log.rows(COLS)
    return lambda: log.rows(COLS)


#: (name, factory for the callable, iterations, budget in microseconds).
BUDGETS = [
    ("canvas quiet frame 50x100", _painter_quiet, 200, 120.0),
    ("canvas one-dirty-row frame", _painter_one_row, 200, 150.0),
    # Every row carries a fresh stamp, so this fixture never repeats a row and
    # always takes the uncached path: 50 rows of ANSI at ~7 us each. Measured
    # 316-520 us (best of 100, fresh process) on the reference machine, i.e.
    # the old 500 us ceiling sat inside the noise; 3x the 360 us median still
    # fails an order-of-magnitude regression.
    ("canvas all-new-rows frame", _painter_all_new, 100, 1200.0),
    ("ansi.wrap plain paragraph", lambda: lambda: ansi.wrap(_PLAIN, 40), 200, 120.0),
    ("ansi.wrap styled paragraph", lambda: lambda: ansi.wrap(_STYLED, 40), 100, 600.0),
    (
        "ansi.sanitize_line styled row",
        lambda: lambda: ansi.sanitize_line("\x1b[1;31mnever reset, styled row\x1b[0m"),
        500,
        120.0,
    ),
    (
        "ansi.clip_ellipsis styled cell",
        lambda: lambda: ansi.clip_ellipsis("\x1b[2ma table cell\x1b[0m", 12),
        500,
        60.0,
    ),
    (
        "table.render 200x8 @100",
        lambda: lambda: table.render(_TABLE, COLS, headers=True),
        5,
        60000.0,
    ),
    ("markdown.render 50KB cold", _cold_markdown, 3, 600000.0),
    # One 20 KB unbroken paragraph, grown per frame: the shape a live reply
    # has. Measured ~2.0 ms; re-laying the whole paragraph per frame put it at
    # 9.8-11.2 ms, which this budget still fails.
    ("markdown.render live unbroken frame", _streamed_unbroken_reply, 5, 6000.0),
    ("markdown.render 50KB warm", lambda: lambda: markdown.render(_DOC, COLS), 3, 400000.0),
    ("diff.render 400 lines", lambda: lambda: diff.render(_OLD, _NEW, COLS), 3, 600000.0),
    ("latex.preprocess mixed", lambda: lambda: latex.preprocess_latex(corpus.LATEX), 20, 8000.0),
    ("genui.parse+render", lambda: lambda: genui.render(corpus.GENUI, 80), 5, 40000.0),
    # The viewport rebuilds its row map on every painted frame. Measured 24-44
    # us for 4 000 rows; a tuple per row instead of one entry per block put it
    # at ~780 us, which this fails.
    ("viewport.visible 4000 rows", _viewport_rebuild, 50, 400.0),
    # A drag highlights the same rows every frame. Measured ~140 us for 200
    # rows; without the memo on the glyph walk and the overlay it was 8 ms.
    ("selection.highlight 200 rows", _selection_highlight, 20, 2000.0),
    # A full log pane is re-wrapped per paint unless each line's wrap is
    # memoised. Measured ~220 us; re-wrapping the ring made it 20 ms.
    ("chrome.Log.rows 1000 lines", _log_rows, 20, 3000.0),
]


@pytest.mark.parametrize(
    ("name", "factory", "iterations", "budget_us"), BUDGETS, ids=[item[0] for item in BUDGETS]
)
def test_budget(name, factory, iterations, budget_us):
    _check(name, factory(), iterations, budget_us)
