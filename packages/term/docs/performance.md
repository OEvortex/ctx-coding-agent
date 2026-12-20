# Performance

`ctx.term` exists to paint an agent transcript on the same thread that is
streaming tokens, so the numbers that matter are microseconds per painted row
and milliseconds per re-rendered reply. This page is the measurement: the
harness that produces it, the fixtures it uses, what the numbers were at the
start of the v1.4.0 line, and how they compare with `rich` and `textual`.

## Running the harness

```bash
# the whole suite, default 0.25 s budget per case
uv run python packages/term/benchmarks/bench.py

# one area, longer per case, five whole-suite repeats (median of medians)
uv run python packages/term/benchmarks/bench.py --suite canvas --budget 1.0 --repeat 5

# machine-readable
uv run python packages/term/benchmarks/bench.py --json

# under pytest: smoke checks, or the real measurement
uv run pytest packages/term/benchmarks -q
uv run pytest packages/term/benchmarks --bench
```

The harness (`packages/term/benchmarks/harness.py`) warms each case, then calls
it until a per-case time budget is spent, and reports the **median** (a steady
session) and the **p95** (a loaded machine). Peak RSS comes from `getrusage`
after the run. Nothing in the suite imports pytest or third-party code, and
`harness.pin_environment()` pins `TERM=xterm-256color`, the `VX_DARK` theme and
narrow ambiguous widths, so a developer shell with `TERM=dumb` benchmarks the
same paths as CI instead of the ASCII fallback.

Fixtures (`packages/term/benchmarks/corpus.py`) are generated from fixed seeds:

| case | fixture |
| --- | --- |
| `markdown.cold` / `markdown.warm` | a ~50 KB markdown reply at 100 cols; cold bumps the render generation and clears the wrap cache first |
| `canvas.quiet` | 50 rows x 100 cells, repainted unchanged (the idle tick) |
| `canvas.one_dirty_row` | the same frame with one row replaced by a spinner row |
| `canvas.all_new_rows` | every row new (a fully streamed reply) |
| `table.200x8@100` | a 200-row, 8-column tool listing squeezed into 100 cells |
| `diff.400_lines` | a 400-line change with surrounding context |
| `latex.mixed` | inline and display math, a matrix, a cases block, a radical |
| `genui.parse+render` | a real savings-plan program (sliders, chart, table) |
| `viewport.selected_text` / `hit_test` | a 120-block scrollback in a 100x40 window |

## Baseline (v1.4.0, at `34ec5015`)

`uv run python packages/term/benchmarks/bench.py`, Linux x86_64, CPython 3.13.14,
8 CPUs. µs per call, lower is better.

| case | median | p95 |
| --- | ---: | ---: |
| markdown.cold | 63641.6 | 63997.6 |
| markdown.warm | 26779.0 | 28844.3 |
| canvas.quiet | 10.7 | 11.0 |
| canvas.one_dirty_row | 11.7 | 13.3 |
| canvas.all_new_rows | 31.5 | 34.7 |
| table.200x8@100 | 5222.7 | 5594.5 |
| diff.400_lines | 64930.3 | 65057.1 |
| latex.mixed | 377.9 | 423.7 |
| genui.parse+render | 3203.5 | 3968.0 |
| viewport.selected_text | 60.1 | 70.5 |
| viewport.hit_test | 1.3 | 1.4 |

## Against the state of the art

`rich` and `textual` are not dependencies of `ctx-term` and never will be (the
package is stdlib-only behind the `graphics` extra). They were installed into a
throwaway virtualenv purely to be measured against:

```bash
uv venv ~/.capy/work/.venv-bench --python 3.13
uv pip install --python ~/.capy/work/.venv-bench/bin/python rich textual
uv pip install --python ~/.capy/work/.venv-bench/bin/python -e packages/term

cd /home/vortex/Desktop/CODEBASE/Projects/Agent/VTX
TERM=xterm-256color ~/.capy/work/.venv-bench/bin/python ~/.capy/work/compare_sota.py
```

Both libraries render the *same* fixtures from `benchmarks/corpus.py` at the
same width, through the same timer: `rich` into a `Console(file=StringIO(),
width=100, force_terminal=True, color_system="truecolor")`, and `textual`
through a real `App.run_test()` at 100x50, timing one full compositor repaint
plus the bytes it serialises to.

Measured with rich 15.0.0 and textual 8.2.8:

| path | ctx.term | rich / textual | ratio |
| --- | ---: | ---: | ---: |
| markdown reply, 50 KB @ 100 cols | 27674.0 µs | 161779.0 µs (rich) | 5.8x faster |
| table, 200x8 @ 100 cols | 5530.8 µs | 165477.0 µs (rich) | 29.9x faster |
| python code block highlight | 825.7 µs | 54568.3 µs (`rich.Syntax`) | 66.1x faster |
| full 50x100 frame | 33.4 µs (full + quiet) | 67929.9 µs (textual) | ~2000x faster |
| 5 frames, one row changed each | 80.3 µs | 221534.5 µs (textual) | ~2700x faster |

Read those ratios with three caveats:

* **Different work.** `rich` builds a full styled-segment tree and a Console
  pipeline before writing; `ctx.term` returns rows. The comparison is honest
  per *call* but rich is doing more: it will happily render constructs our
  markdown renderer does not know (and vice versa).
* **Textual is a whole app, not a row painter.** Its per-frame number includes
  widget layout and compositing for a running application; the incremental case
  is slower still because a `Static.update` repaints the whole widget -- Textual
  has no row-level diff, which is exactly the thing `canvas.Painter` is built
  around. Compare it as "what a frame costs that framework", not as "Textual is
  slow".
* **Where rich/textual win.** Not measured here because there is no equivalent
  path: rich's `Live`/`Progress` render instrumentation and its Markdown
  dialect coverage are broader; textual gives you focus, screens and a widget
  protocol that this package deliberately does not. `ctx.term` competes on
  per-frame and per-render cost, not on breadth.

Nothing measured was slower than the alternative. The paths with no counterpart
(`diff`, `genui`, canvas frame diffing) are compared only against our own
baseline, in the table above.

## Regression budgets

`packages/term/tests/test_perf.py` holds generous per-operation ceilings with
the measured value in the failure message, so a real regression fails the suite
while a loaded machine does not: the budgets sit 5-20x above the measured
numbers and the tests assert a *per-call* ceiling rather than an absolute wall
clock.
