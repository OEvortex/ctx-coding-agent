# ctx.term.genui — generative UI for the terminal

A model answers with a small declarative program instead of (or inside)
prose, and the host paints it as styled rows **while it streams**. This is
the terminal port of the "Intelligent UI" pattern: a fixed component
catalog, `$variables` for state, `@functions` for computation, and actions
for what the page cannot compute itself.

Pure stdlib, no terminal required to render: `render(source, cols)` is a
function of text and width, like `markdown.render`.

Widget text is untrusted — a `Text`/`Title`/`Caption`/`Label`/`Quote`/
`List`/`Badge`/`Link`/`Markdown` value can come straight from a model — so
every text projection is run through `ansi.sanitize_text` before the
renderer adds its own styling, and a `Link` target through
`ansi.sanitize_line`. A payload escape is dropped; the widget's own SGR and
OSC 8 are not.

## The language (OpenUI Lang 1.0 subset)

One assignment per line; `root` is the entry point and should be written
first so the shell appears immediately during streaming. References may be
used before they are defined (hoisting) — during streaming they render as
nothing until their definition arrives.

```text
root = Card([head, slider, total])
$years = 30
head = Title("Savings over " + $years + " years", "lg")
slider = Slider($years, 1, 50, 1, "Years")
total = Text(@Format(10000 * @Pow(1.05, $years), "currency", 0))
```

- Literals: strings (`"..."`, with `\n` escapes), numbers, `true`/`false`/`null`, arrays, objects (`{key: value}`).
- Operators: `+ - * / %`, comparisons, `&& || !`, ternary `cond ? a : b`, parentheses. `+` concatenates when either side is a string. Division by zero and other bad operations evaluate to `null`, never raise.
- `$name` is mutable state (defaults are literals); a plain `name` is a definition other statements reference. `list.field` extracts a field from every row.
- Components are calls with positional or named arguments: `Title("Hi", "lg")`, `Row([a, b], 2)`, `Slider(value: $n, min: 1, max: 10)`. An expression may span several lines while a bracket is open. See `system_prompt()` for the full terminal catalog.
- `@functions` compute; `@Each(list, "x", template)` maps a list (the loop variable exists **only** inside the template). A bad argument makes a call evaluate to `null`.
- Actions: `@Set($var, value)`, `@Reset($vars...)`, `@ToAssistant(msg, context?)`, `@CopyToClipboard(text)`, `@OpenUrl(url)`, `@Reveal(path)`, `@Export(text, filename)`, `@Prefill(text)`, `@Ask(text)`, combined with `Action([...])`. A `Button` with no action sends its label via `@ToAssistant`.

## API

| Symbol | Purpose |
|---|---|
| `GenUI(source="")` | One program under construction (see below). |
| `render(source, cols, *, streaming=False)` | Stateless one-shot paint. |
| `parse_mouse_event(event)` | `mouse:wheelup:10:5` → `("wheelup", row, col)` 0-based, or `None`. |
| `extract_segments(text)` | Split a markdown reply into `Segment("text" \| "genui", text, closed)` around ```` ```genui ```` fences; an unclosed final fence is still streaming. |
| `system_prompt(*, extra_rules=None)` | Full-program prompt (the model's whole reply is one program). Also shipped as a copy-paste file: [genui-prompt.md](genui-prompt.md). |
| `fence_prompt()` | Snippet for hosts that let the model mix prose with ```` ```genui ```` blocks. |
| `Segment` | Frozen dataclass: `kind`, `text`, `closed`. |
| `validate(source)` | Static checks: `[{"line", "message", "hint"}]` for parse errors, unreachable definitions, non-literal `$variable` defaults, unknown components/functions and editable widgets missing a `$binding`. Never evaluates. |

### `GenUI`

Plain state, host owns the loop — the same contract as `Menu`/`Composer`:

```python
ui = genui.GenUI()
ui.feed(chunk)                     # per streamed token chunk
rows = ui.render(width, streaming=True)   # display-only while streaming

# stream ended:
rows = ui.render(width, interactive=True)
while ui.handle_key(key):          # Tab/shift+tab cycle focus
    rows = ui.render(width, interactive=True)
    for action in ui.drain_actions():     # "@ToAssistant" / "copy" / "open_url"
        ...
```

- `is_complete` — parses with no skipped lines and every reference resolves.
- `errors` — skipped (half-written) lines, `line N: ...`. Empty when complete.
- `state` — the `$variables`, readable/writable by the host if it must.
- `focusables` — widgets registered by the most recent `render`, in order.
- `handle_key(key)` — one `ctx.term.keys` event; returns `True` if consumed. Arrows operate the focused widget (slider/stepper/rating step, choice selection, multiselect cursor), Tab cycles focusables, typing edits a focused `Input`/`TextArea` with a real cursor (`left`/`right`/`home`/`end`/`delete`/`ctrl+u`, `paste:<text>`), `enter` inserts a newline in a `TextArea` and cycles on an `Input`, `ctrl+z` undoes the last state change, Enter/Space activates. Unfocused keys return `False` so the host's composer keeps them.
- `activate()` — run the focused widget's action.
- `handle_mouse(action, row, col)` — one mouse report in the rendered
  frame's coordinates (see `parse_mouse_event`): clicking focuses and
  applies the widget under the cell (sliders take their value from the
  column and drag while held, segmented/radio/select pick the clicked
  option, buttons/pressable/checkbox activate, inputs focus), `move`
  hovers (and drags a held slider), wheel steps the widget under the
  pointer. Returns whether the widget consumed it.
- `drain_actions()` — `[{"kind", "text", "context"}]` in order. Kinds: `assistant`, `copy`, `open_url`, `reveal`, `export` (context is the filename), `prefill`, `ask`. `copy` is also written to the terminal clipboard immediately; the rest are the host's to act on.
- `notice` / `clear_notice()` — a short status message set by the last action (`✓ Copied to clipboard`, `↓ Exported out.csv`, …), painted as the last row while set.
- `undo()` — restore state from before the last change (kept for the last 50 changes).
- `save_state()` / `load_state(state)` — deep-copy the `$state` snapshot for persistence and restore it later.
- `reset_state()` — restore every `$variable` to its declared default (what `@Reset` does per-variable).

## Terminal adaptations (vs. the web reference)

| Web | Terminal here |
|---|---|
| Mouse click / hover | Keyboard focus ring (`▸`), `Tab`/`Shift-Tab`, arrows, Space/Enter, typing |
| Pixels, CSS flex | Terminal cells via `ansi` widths; `Row` scales/truncates, `wrap` packs lines |
| `Map` (MapLibre) | Numbered place list with coordinates + `A → B` route line |
| `SearchImage` / `Image` | `[image: subject]` placeholder (no network fetches from a renderer) |
| `Chart` (canvas) | ASCII bars grouped by series (stacked bars with `stacked: true`), sparklines for line/area and a multi-row `height` plot, `*` scatter grid, stacked proportion bar + legend for pie/donut |
| `ProgressBar` / `Gauge` / `Stat` / `Heatmap` | Block progress bar, marker dial, label+value+delta, shaded intensity grid |
| `Diff` / `Log` / `Tree` / `Callout` | Unified diff colors, level-colored log lines, box-drawing tree, colored side-bar callout |
| `Tabs` / `Accordion` / `Toggle` / `NumberStepper` / `Rating` / `MultiSelect` / `CopyButton` / `Form` | Interactive widgets driven by `$bindings` and actions, with keyboard and mouse |
| `Svg` / `HtmlView` / `YouTube` | Caption / text stub — contents the terminal cannot honestly run are labelled, not executed |
| `Carousel` / `Popover` / `Flashcard` | Flattened to their content (no scroll-snap, hover or flip) |
| Empty coloured `Box` (progress bar) | One row of `█` at the requested width |
| `height: 64` (px) | At most 12 rows (~16px per row), never a screenful of blanks |

Unsupported components/functions degrade to their first content argument
and are recorded, never raised — a finished answer must always paint.

## Package layout

`ctx.term.genui` is a package with one module per stage of the pipeline, so a
change lands in one file and a stack trace names the stage:

| Module | Owns |
|---|---|
| `parser.py` | Source text → `_Program` of expression nodes: tokenizer, recursive-descent parser, the per-line cache and `_TailLine` (incremental tokenizing of the line a stream is still growing). |
| `analysis.py` | AST walks: which `$variables` / definitions a node reads, and whether it calls a nondeterministic `@function`. Cached per parse node. |
| `values.py` | `_Binding` (a live `$variable` argument), coercions (`_str`, `_is_number`, `_num`, dates) and node accessors (`_arg`, `_kids_of`, `_is_comp`). |
| `functions.py` | The `@function` catalog `_FUNCTIONS`, `_NONDET_FUNCS`, and the scalar/text/date/list functions. |
| `aggregate.py` | The row-shaping `@functions`: `@GroupBy`, `@Pivot`, `@Bucket`, `@Histogram`, `@Stats`, `@Sort`, `@Filter`, `@Top`, `@Between`, `@Cumulative`, `@MovingAvg`. |
| `evaluator.py` | `_Evaluator` (expression evaluation against `$state`) and `_EvalMemo` (per-definition values kept across renders until an input moves). Actions evaluate to `_ActionStep`, never run here. |
| `widgets.py` | `_Ctx` (one paint pass: width, focus, origins, collected focusables) and `_Focusable` (a widget's hit region, binding, track/segment geometry). |
| `style.py` | Icon glyphs and `Color` → SGR resolution. |
| `layout.py` | Memoized text projections (`_plain`, `_wrap_styled`, `_natural_width`) and `Col`/`Row` placement (`_col_rows`, `_row_rows`, `_zip_row`). |
| `charts.py` | `Table` and `Chart` (bar/column, line/area spark, scatter, pie/donut). |
| `renderer.py` | `_Renderer.component`: the component catalog dispatch; turns an evaluated tree into styled rows and registers widgets with `_Ctx`. |
| `runtime.py` | `GenUI` (streaming, render cache, keys, mouse, actions), `parse_mouse_event`, `render`. |
| `segments.py` | `Segment`, `extract_segments` (fenced ```` ```genui ```` blocks in a reply). |
| `prompt.py` | `_SIGNATURES` and the prompts generated from it (`system_prompt`, `fence_prompt`). |
| `params.py` | Argument names for named-argument calls, resolved into positional slots before evaluation. |
| `validate.py` | `validate(source)` static checks and author hints. |
| `__main__.py` | `python -m ctx.term.genui file.genui [--cols N] [--check]` preview/check CLI. |

Where to look when something is wrong:

- **A component renders wrong** → `renderer.py`; its data (table/chart) → `charts.py`.
- **A `@function` returns null or the wrong number** → `functions.py` or `aggregate.py`.
- **A value is stale after state changes** → `evaluator.py` (`_EvalMemo._dirty`).
- **A frame is slow** → `parser.py` (`_TailLine`, `_parse_program`), the
  evaluator memo, or the projection caches in `layout.py`.
- **Text wrapping/measurement is slow** → `layout.py` and `ansi.width`.

## CLI

```bash
uv run python -m ctx.term.genui reply.genui --cols 80   # render finished rows
uv run python -m ctx.term.genui reply.genui --check      # validate, exit 1 on problems
cat reply.genui | uv run python -m ctx.term.genui        # read stdin
```

## Host integration

`ctx-term` stays product-neutral, and the `ctx` agent wires genui in as an
opt-in: set `ui.genui: true` in the config to add `fence_prompt()` to the
system prompt. Finished replies with fenced ```` ```genui ```` blocks render
those programs instead of code panels; `ctrl+t` focuses and cycles the
interactive programs in the transcript, routing keys and mouse reports to
`GenUI` until `esc` (or a new run) leaves focus. `@ToAssistant` submits the
next turn, `@Export` writes inside the working directory, `@OpenUrl` opens the
link, `@Prefill`/`@Ask` fill the composer. A different host wires the same
three pieces:

1. **Prompt**: add `system_prompt()` (whole-reply mode) or
   `fence_prompt()` (mixed prose + ```` ```genui ```` blocks) to the
   agent's instructions, gated by a setting so plain chat stays plain.
2. **Block**: split the streamed reply with `extract_segments`; render
   prose as markdown as before and each program through a persistent
   `GenUI` fed only the newly streamed suffix, so `$state` survives
   across frames and key/mouse presses.
3. **Keys/mouse**: pick a focus gesture that does not steal the composer
   (e.g. a toggle key onto the latest finished interactive answer);
   while focused, route keys to `handle_key` and mouse reports (via
   `parse_mouse_event`) to `handle_mouse` first, let unconsumed input
   fall through to the composer, and turn drained actions into effects:
   `@ToAssistant` submits the next turn, `@CopyToClipboard` notices,
   `@OpenUrl` opens the browser. Starting a new run should exit focus.

## Demo

`examples/genui_demo.py` streams a built-in reply (prose + a savings
calculator exercising every interactive widget: sliders, segmented
control, radio group, select, checkbox, text input, pressable card, icon
and regular buttons, chart and table) character by character in a real
terminal, then hands you the mouse and keys — click/drag/wheel widgets,
hover highlights, wheel or PgUp/PgDn scrolls — no model or API key involved:

```bash
uv run python packages/term/examples/genui_demo.py            # live, interactive
uv run python packages/term/examples/genui_demo.py --static 80  # finished frame only
uv run python packages/term/examples/genui_demo.py --speed 3 --source reply.txt
```
