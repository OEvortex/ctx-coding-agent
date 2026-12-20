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

## Baseline and current (v1.4.0)

Two runs of `uv run python packages/term/benchmarks/bench.py --budget 0.5
--repeat 5`, Linux x86_64, CPython 3.13.14, 8 CPUs. µs per call, lower is
better. "Before" is the harness's first measurement at `34ec5015`, before any
optimisation; "after" is `f5f6cd7d`.

| case | before | after | |
| --- | ---: | ---: | --- |
| markdown.cold | 63641.6 | 58162.9 | 9% faster |
| markdown.warm | 26779.0 | 26522.9 | unchanged |
| canvas.quiet | 10.7 | 3.1 | 3.5x faster |
| canvas.one_dirty_row | 11.7 | 4.1 | 2.9x faster |
| canvas.all_new_rows | 31.5 | 30.7 | unchanged (nothing to reuse) |
| table.200x8@100 | 5222.7 | 3927.5 | 25% faster |
| diff.400_lines | 64930.3 | 61114.2 | 6% faster |
| latex.mixed | 377.9 | 389.2 | unchanged (not this package's code) |
| genui.parse+render | 3203.5 | 3262.4 | unchanged (not this package's code) |
| viewport.selected_text | 60.1 | 49.9 | 17% faster |
| viewport.hit_test | 1.3 | 1.3 | unchanged |

Three of those rows move without the optimisations touching them:
`markdown/`, `latex/`, `genui/`, `diff/` and `viewport/` belong to other
owners and were being edited in the same checkout. `table.200x8` is a mix (the
renderer was rewritten while the caches underneath it were measured). The
numbers that isolate this work are below.

### Attributable to the ansi and canvas layers

Measured with the same command, on the same fixtures, by swapping only the
`ctx.term.ansi` module for its `58afb25c` version in one process
(`markdown.render` on the 50 KB document, current `markdown/` code):

| path | old ansi | new ansi |
| --- | ---: | ---: |
| `markdown.render` cold | 65.4 ms | 56.9 ms |
| `markdown.render` warm | 28.6 ms | 28.1 ms |
| `ansi.wrap` plain paragraph | 22.2 µs | 3.8 µs |
| `ansi.wrap` styled paragraph, 90 cells | 24.0 µs | 18.6 µs |
| `ansi.wrap` styled paragraph, 360 cells | 97.9 µs | 74.6 µs |
| `ansi.sanitize_line` plain row | 4.4 µs | 0.2 µs |
| `ansi.sanitize_line` styled row | 9.7 µs | 3.7 µs |
| `ansi.width` x50 rows | 11.4 µs plain / 6.8 styled | 3.0 / 2.9 µs |
| `ansi.clip_ellipsis` x1600 table cells | 744 µs | 259 µs |
| `ansi.pad` x1600 table cells | 746 µs | 237 µs |
| `ansi.width` x50 rows (after the width memo was folded in) | 11.4 / 6.8 µs | 3.0 / 2.9 µs |
| canvas full 50x100 repaint | 19.8 µs | 17.1 µs |
| canvas quiet frame | 10.7 µs | 3.1 µs |
| canvas one-dirty-row frame | 11.7 µs | 4.1 µs |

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
| markdown reply, 50 KB @ 100 cols | 27304.0 µs | 153120.7 µs (rich) | 5.6x faster |
| table, 200x8 @ 100 cols | 4305.7 µs | 162979.0 µs (rich) | 37.9x faster |
| python code block highlight | 849.5 µs | 53971.7 µs (`rich.Syntax`) | 63.5x faster |
| full 50x100 frame | 19.8 µs (full + quiet) | 68486.8 µs (textual) | ~3500x faster |
| 5 frames, one row changed each | 35.5 µs | 218653.7 µs (textual) | ~6000x faster |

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
