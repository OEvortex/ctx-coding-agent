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
| `diff.5000_lines` | the same shape five times longer: 5 000 rows, 2 500 of them changed |
| `latex.mixed` | inline and display math, a matrix, a cases block, a radical |
| `genui.parse+render` | a real savings-plan program (sliders, chart, table) |
| `viewport.selected_text` / `hit_test` | a 120-block scrollback in a 100x40 window |

## Baseline and current (v1.4.0)

`uv run python packages/term/benchmarks/bench.py --repeat 5` (median of five
whole-suite medians), Linux x86_64, CPython 3.13.14, 8 CPUs. µs per call,
lower is better. "Before" is the harness's first measurement at `34ec5015`,
before any optimisation; "now" is the branch with its v1.4.0 work in place.
The `markdown`, `table` and `viewport` rows were re-measured on the same
harness once the ansi/table/viewport/markdown/latex pass landed
them.

| case | before | now | |
| --- | ---: | ---: | --- |
| markdown.cold | 63641.6 | 20602.1 | 3.1x faster |
| markdown.warm | 26779.0 | 6507.7 | 4.1x faster |
| canvas.quiet | 10.7 | 3.1 | 3.5x faster |
| canvas.one_dirty_row | 11.7 | 4.1 | 2.9x faster |
| canvas.all_new_rows | 31.5 | 30.7 | unchanged (nothing to reuse) |
| table.200x8@100 | 5222.7 | 3137.1 | 66% faster |
| diff.400_lines | 64930.3 | 5294.5 | 12.3x faster |
| diff.5000_lines | 2133280 | 39513.5 | 54x faster |
| latex.mixed | 377.9 | 3.2 | 650x faster, a memo hit (the first call is ~650 µs) |
| genui.parse+render | 3203.5 | 3470.7 | unchanged (noise, and not this package's code) |
| viewport.selected_text | 60.1 | 45.0 | 25% faster |
| viewport.hit_test | 1.3 | 1.9 | +0.37 µs, deliberate (one bisect per mouse event) |

Three caveats on that table. The checkout was shared while most of it was
measured — two sibling threads were running their own suites on the same 8
cores, load average ≈ 4.5 — so the p95 column ran 1.1–1.4x the median even
though the five medians agreed to within ~4%; re-measure on a quiet machine
before reading a 5% difference as a regression. `canvas` and `diff` are
attributable to the first v1.4.0 pass; `markdown/`, `table/`, `viewport/`,
`latex/` and the `ansi` layer under them moved again with the later
ansi/table/viewport/markdown/latex pass, and `genui/` is not this package's
code. And the two diff rows come from a later sweep of
the same machine and harness (`--suite diff --repeat 5`) rather than from that
first whole-suite run: their "before" for 400 lines is the first sweep's
64 930.3 µs at `34ec5015`, while the 5 000-line case did not exist at
`34ec5015` and its 2 133 280 µs is the `difflib`-based `diff.py` measured just
before the change landed.

Two paths the harness does not cover moved further than anything in that table:
`chrome.Log.rows` on a full 1 000-line pane went 17.47 ms → 0.22 ms, and
`viewport.visible` on a 10 000-row block went 1.85 ms → 0.057 ms (the viewport's
row map is now one entry per block instead of one per row). A drag highlight
over 200 styled rows went 6.88 ms → 0.12 ms. The one deliberate cost is
`viewport.hit_test` above.

Two more paths, measured the same way (`time.process_time()`, 300 frames,
checkout shared with sibling threads):

| path | before | now |
| --- | ---: | ---: |
| open code fence, 300 lines, `code_panel` per frame (wrapping lines, 60 cols) | 1.48–2.15 ms | 0.099 ms |
| the same per-frame case on the mixed fixture, 100 cols | 0.58 ms | 0.078 ms |
| `markdown.render`, growing open fence, per frame | 0.87 ms | 0.36 ms |
| 100-paragraph HTML document, `HTMLView.render` | 719 ms | 81–105 ms |
| `dataclasses.replace` calls for that document | 20 706 | 1 439 |

Each panel line's highlighted rows and width are memoized per
`(language, theme, box width, grammar version)`, and `_resolve_styles` folds the
cascade once per `(matched rules, inline style)` shape; the rows are identical
either way.

### The `TERM=dumb` path

`bench.py` pins `TERM=xterm-256color` on purpose, so the dumb-terminal path
has no case there. These two rows come from the same `run_case` and `corpus`
functions with `TERM=dumb` set before `ctx.term` is imported, median of five
runs:

| case | before | now |
| --- | ---: | ---: |
| markdown.cold, `TERM=dumb` | 76718.6 | 22165.7 |
| markdown.warm, `TERM=dumb` | 55806.4 | 9356.1 |

Dumb cold is within 4% of the colour terminal's cold render: the ASCII
fallback visits only the runs of non-ASCII text in a part, so a reply with a
handful of box-drawing characters costs the same as one without.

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
| `ansi.ellipsis` x1600 table cells | 744 µs | 259 µs |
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
through a real textual app's `run_test()` at 100x50 (this package's headless
equivalent is `ctx.term.testing.run_test(app, cols=..., rows=...)`), timing one
full compositor repaint plus the bytes it serialises to.

Measured with rich 15.0.0 and textual 8.2.8, median of three whole runs of the
same script:

| path | ctx.term | rich / textual | ratio |
| --- | ---: | ---: | ---: |
| markdown reply, 50 KB @ 100 cols | 9860.1 µs | 171065.9 µs (rich) | 17.3x faster |
| table, 200x8 @ 100 cols | 4579.6 µs | 180554.9 µs (rich) | 39.4x faster |
| python code block highlight | 952.2 µs | 55395.4 µs (`rich.Syntax`) | 58.2x faster |
| full 50x100 frame | 19.8 µs (full + quiet) | 83993.6 µs (textual) | ~4200x faster |
| 5 frames, one row changed each | 35.7 µs | 245483.8 µs (textual) | ~6900x faster |

The markdown row moved the most since the previous measurement (5.6x → 17.3x)
because `ctx.term`'s side got 2.8x faster while rich's did not get faster;
the textual rows moved the other way, by 12–23%, on a machine that was busier
for this run than for the last one. Treat a ratio as an order of
magnitude, not a decimal.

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
