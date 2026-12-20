#!/usr/bin/env python
"""Time the ctx.term paths an agent TUI actually paints.

    uv run python packages/term/benchmarks/bench.py
    uv run python packages/term/benchmarks/bench.py --suite canvas --budget 1.0
    uv run python packages/term/benchmarks/bench.py --repeat 5 --json

Each case is a callable the harness warms and then repeats; the table reports
median and p95 microseconds per call, calls per second, and the process's peak
RSS. ``--repeat`` runs the whole suite several times and keeps the median of
the per-case medians, which is what strips a single noisy run out of the
comparison.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ctx.term import ansi, cache, canvas, diff, genui, latex, markdown, table

from benchmarks import corpus
from benchmarks.harness import Stats, pin_environment, report, run_case

PINNED = pin_environment()
DOC = corpus.markdown_doc()
FRAMES = corpus.canvas_frames()
TABLE_ROWS = corpus.table_cells()
DIFF_OLD, DIFF_NEW = corpus.diff_texts()
#: The same shape five times longer: 5 000 rows, 2 500 of them changed.
WIDE_OLD, WIDE_NEW = corpus.diff_texts(seed=11, changed=2500)
VIEWPORT = corpus.viewport_fixture()
COLS = 100


@dataclass(frozen=True)
class Case:
    name: str
    suite: str
    fn: Callable[[], object]
    #: Long calls need fewer samples, and a fixed iteration count keeps a
    #: "cold" case cold instead of letting repeats warm the cache.
    max_iters: int = 2000
    warmup: int = 3
    #: A quiet frame answers ``""`` by design: that is the fast path working.
    may_be_empty: bool = False


def _cold_markdown() -> list[str]:
    # A fresh reply: nothing in either cache has this text yet.
    cache.bump_generation()
    ansi._wrap_cached.cache_clear()
    return markdown.render(DOC, COLS)


def _warm_markdown() -> list[str]:
    return markdown.render(DOC, COLS)


def _quiet_frame() -> str:
    return painter.paint(list(FRAMES.rows), FRAMES.width)


def _one_dirty_row() -> str:
    rows = list(FRAMES.rows)
    rows[FRAMES.dirty_index] = next(spinner)
    return painter.paint(rows, FRAMES.width)


def _all_new_rows() -> str:
    rows = [next(spinner) + row for row in FRAMES.rows]
    return painter.paint(rows, FRAMES.width)


class _Spinner:
    """Rows that change every frame, the way a ticking clock or spinner does."""

    _frames = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def __init__(self) -> None:
        self.index = 0

    def __iter__(self) -> _Spinner:
        return self

    def __next__(self) -> str:
        frame = self._frames[self.index % len(self._frames)]
        self.index += 1
        return f"\x1b[2m{frame}\x1b[0m "


painter = canvas.Painter()
spinner = _Spinner()


def _table_render() -> list[str]:
    return table.render(TABLE_ROWS, COLS, headers=True)


def _diff_render() -> list[str]:
    return diff.render(DIFF_OLD, DIFF_NEW, COLS)


def _wide_diff_render() -> list[str]:
    return diff.render(WIDE_OLD, WIDE_NEW, COLS)


def _latex_convert() -> str:
    return latex.preprocess_latex(corpus.LATEX)


def _genui_render() -> list[str]:
    return genui.render(corpus.GENUI, 80)


def _selected_text() -> str:
    viewport = VIEWPORT.viewport
    viewport.selection.begin(2, 0)
    viewport.selection.extend_to(20, 40)
    return viewport.selection.selected_text()


def _hit_test() -> object:
    return VIEWPORT.viewport.hit_test(20, 40)


def cases() -> list[Case]:
    # A painter needs a previous frame before "one row changed" means anything.
    _quiet_frame()
    return [
        Case("markdown.cold", "markdown", _cold_markdown, max_iters=40),
        Case("markdown.warm", "markdown", _warm_markdown, max_iters=200),
        Case("canvas.quiet", "canvas", _quiet_frame, max_iters=400, may_be_empty=True),
        Case("canvas.one_dirty_row", "canvas", _one_dirty_row, max_iters=2000),
        Case("canvas.all_new_rows", "canvas", _all_new_rows, max_iters=2000),
        Case("table.200x8@100", "table", _table_render, max_iters=200),
        Case("diff.400_lines", "diff", _diff_render, max_iters=60),
        Case("diff.5000_lines", "diff", _wide_diff_render, max_iters=8),
        Case("latex.mixed", "latex", _latex_convert, max_iters=300),
        Case("genui.parse+render", "genui", _genui_render, max_iters=400),
        Case("viewport.selected_text", "viewport", _selected_text, max_iters=4000),
        Case("viewport.hit_test", "viewport", _hit_test, max_iters=4000),
    ]


def _median_of(values: list[float]) -> float:
    return statistics.median(values)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", action="append", help="only these suites (repeatable)")
    parser.add_argument("--budget", type=float, default=0.25, help="seconds per case")
    parser.add_argument("--repeat", type=int, default=1, help="whole-suite repeats")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    selected = [case for case in cases() if not args.suite or case.suite in args.suite]
    if not selected:
        parser.error("no case matched --suite")

    runs: list[list[Stats]] = []
    for _ in range(max(1, args.repeat)):
        runs.append(
            [
                run_case(
                    case.name,
                    case.fn,
                    budget_s=args.budget,
                    warmup=case.warmup,
                    max_iters=case.max_iters,
                )
                for case in selected
            ]
        )
    if len(runs) == 1:
        stats = runs[0]
    else:
        stats = [
            Stats(
                name=column.name,
                iters=sum(item.iters for item in column_items),
                median_us=_median_of([item.median_us for item in column_items]),
                p95_us=_median_of([item.p95_us for item in column_items]),
                best_us=min(item.best_us for item in column_items),
            )
            for column, *column_items in zip(*runs, strict=True)
        ]

    if args.json:
        print(
            json.dumps(
                [
                    {
                        "case": item.name,
                        "median_us": round(item.median_us, 3),
                        "p95_us": round(item.p95_us, 3),
                        "best_us": round(item.best_us, 3),
                        "ops_per_s": round(item.ops_per_s, 1),
                        "iters": item.iters,
                    }
                    for item in stats
                ],
                indent=2,
            )
        )
    else:
        title = f"ctx.term benchmarks ({len(DOC)} bytes of markdown, {PINNED['TERM']})"
        print(report(stats, title=title))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
