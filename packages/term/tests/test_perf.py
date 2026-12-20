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
from ctx.term import ansi, canvas, diff, genui, latex, markdown, table  # noqa: E402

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


def _cold_markdown():
    from ctx.term import cache

    def render():
        cache.bump_generation()
        ansi._wrap_cached.cache_clear()
        markdown.render(_DOC, COLS)

    return render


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
    ("markdown.render 50KB warm", lambda: lambda: markdown.render(_DOC, COLS), 3, 400000.0),
    ("diff.render 400 lines", lambda: lambda: diff.render(_OLD, _NEW, COLS), 3, 600000.0),
    ("latex.preprocess mixed", lambda: lambda: latex.preprocess_latex(corpus.LATEX), 20, 8000.0),
    ("genui.parse+render", lambda: lambda: genui.render(corpus.GENUI, 80), 5, 40000.0),
]


@pytest.mark.parametrize(
    ("name", "factory", "iterations", "budget_us"), BUDGETS, ids=[item[0] for item in BUDGETS]
)
def test_budget(name, factory, iterations, budget_us):
    _check(name, factory(), iterations, budget_us)
