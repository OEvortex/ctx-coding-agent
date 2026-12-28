# Changelog

All notable changes to ctx-term are documented in this file. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- **Breaking: menus now use one public API.** `Menu` and `MenuItem` are private implementation details; use `Picker` and `Option`. `Option` uses `description` and `tag` (formerly detail and metadata), and picker callbacks use `Result`. `Picker.render(cols)` is now pure; call `picker.mount(router, row=..., cols=...)` to wire mouse routing.
- **Breaking: stringly-typed APIs now use enums.** Picker results and actions, mouse actions and pointer kinds, render backends and color modes, shape and styling options, table styles, viewport alignment, layout direction/justify/align, and easing names are now `StrEnum` types; update callers and comparisons that used raw strings.
- **Breaking: mouse code moved out of `keys` into `mouse`.** `mouse.Event`, `parse`, `set_cell_size` and the SGR/urxvt/X10 report decoders now live in `ctx.term.mouse` (`from_sgr`, `from_urxvt`, `from_x10`). `keys.Decoder` still emits legacy `mouse:...` strings in string mode and `keys.Event` in structured mode. `ClickChain` is shared by the decoder and `Tracker` so click counting has one implementation. The duplicate `parse_mouse_event` parser was removed; use `parse`. `Router.add()` and `Region` use 0-based `col`/`row` names.
- **Breaking: public API names are shorter and module-qualified.** Mouse exports use `Event`, `Pointer`, `Router`, `Tracker`, `Region`, `parse`, `set_cell_size`, and `from_*`. Keys exports `Event`, `Decoder`, `parse`, `encode`, and `normalize`; fuzzy exports `match` and `filter`. `ansi` uses `ellipsis`, `trim_start`, `fit`, and `markup`; composer helpers use `wrap`, `caret`, `window`, `clamp`, `render`, and `prompt`; chrome helpers use `status`, `pill`, `chips`, and `input`; animation uses `resolve`. Menu row helpers are private, and menu results are `Result`.
- **Breaking: API renames and cleanup.** `Composer.take()` is now `Composer.split_at_cursor()`; `layout.overlay()` is now `layout.modal()`, alongside `layout.row()` and `layout.column()`. `Terminal.size()` returns the `TerminalSize(rows, cols)` named tuple. `graphics.render()` raises `ValueError` for an unknown backend instead of falling back to blocks. `ansi.style` delegates to `theme.style`.
- Shared graphics color compositing and squared-distance helpers moved into `ctx.term.graphics.palette` (`composite`, `distance`) instead of being duplicated by the braille and quadrant renderers. `ctx.term.graphics.blocks.has_truecolor` delegates to `ansi.truecolor(env)` instead of keeping a second implementation, and the LaTeX environment-name sets live only in `ctx.term.latex.environments`.

### Added

- **Centralized escape utilities** — `ctx.term.utility` is now the single home for terminal sequences and parser patterns: `Escape` covers ANSI, CSI, OSC and protocol sequences (hyperlinks, cursor control, editing, erase variants, SGR styles, terminal modes, reports, key sequences, palette/title/color OSC commands, DCS/APC/PM/SOS wrappers, color templates and graphics protocols), `Ascii` holds ASCII control characters, and shared patterns are exported alongside them.
- **Universal mouse control** — every mouse wire format (SGR 1006, urxvt 1015 and the X10/default 3-byte form) now decodes into one event model, with shift/alt/ctrl modifiers, hover (`1003` any-motion tracking), horizontal wheel, back/forward buttons, double/triple-click chains, and safe split-read/malformed recovery. `Terminal` requests `1000/1002/1003/1015/1006` (plus opt-in `1016` pixel coordinates with a cell-size probe), and the browser bridge emits the same mouse/paste modes. Kitty pointer shapes are available through `Terminal.set_pointer()` (OSC 22, capability-gated). A new `ctx.term.mouse` module provides `Tracker` for capture, drag thresholds, hover enter/leave and click chains. `Picker` hit-tests its rendered rows: `handle_mouse()` turns wheel reports into cursor movement and clicks into a selected/choose/toggle result using screen-origin offsets, so hosts do not duplicate picker geometry. `ctx.term.mouse.Router` adds paint-order hit routing: widgets register their painted rectangles and the topmost region under the pointer handles clicks and wheel reports, letting overlapping surfaces coexist instead of routing by fixed global priority. A decorator-friendly `menu.picker` / `Option` / `Picker` API wraps the same renderer and mouse handling: `@menu.picker(...)` turns a function into a picker, `@picker.option(...)` registers an option and handler, and `picker.mount(router, row=..., cols=...)` wires pointer routing after `render(cols)`. Dynamic pickers support `dynamic=True`/`refresh_on_open=True`, `picker.open()`, `picker.refresh()`, and `on_open`/`on_refresh` callbacks so provider-backed menus can update while preserving selection.

- **Serve a TUI in the browser** — `ctx.term.web` adds `WebTerminal` (a
  `Terminal` drop-in whose screen is a browser), `WebServer`, and `serve()`.
  A stdlib-only HTTP/WebSocket server streams the app's ANSI frames to an
  xterm.js page and feeds keystrokes and resizes back; each WebSocket
  connection runs its own session, so tabs never share state. The page uses
  the WebGL renderer (2D canvas and DOM fallbacks), WebSocket sends disable
  Nagle so frames are not held for an ACK, and xterm.js plus its addons are
  bundled in `web_assets/` and served gzipped from the local server with a
  long cache lifetime, so the page loads without any CDN request. Any ctx.term
  app that accepts an injected terminal runs unchanged, and
  `examples/gallery.py --web` serves the gallery directly.

- **The built-in highlighter reads multi-line constructs** — a docstring or
  any triple-quoted string, a `/* ... */` block comment, a `@decorator`, and
  hex/binary/underscored/exponent numeric literals are now painted correctly.
  Block state travels from line to line (`_block_state`), so a fence can carry
  a docstring across several lines and pick up code again after the close;
  the per-line memo is keyed on `(line, state)`, so repeated lines with
  different block state cannot collide. Still no dependency: Pygments stays an
  optional `highlight` extra for hosts that want a grammar per language.

- **GenUI fetching** — `@Fetch(source, $target)` asks the *host* for data by
  name and writes the answer into a `$variable`; the renderer still never
  touches the network. The runtime drains it as a `fetch` action carrying
  `{"into": binding}`, and the host answers with `GenUI.resolve_fetch(source,
  value)` or `GenUI.fail_fetch(source, message)`. `fetch_pending` and
  `fetch_status(source)` report what is still owed, and a duplicate fetch of a
  source already in flight is dropped. `Query(source, loading?, fallback?)`
  now paints the loading node while pending, the fallback once settled, and the
  failure as a `⚠` caption instead of always rendering its fallback.
- **GenUI multi-step wizards** — `Steps($current, [Step(title, children?,
  description?), ...])` renders a `Step N of M` header and a checklist row per
  step (`●` done, `▸` current, `○` upcoming), with a description line under
  each and only the current step's children painted inline. Back/Next are
  ordinary `Button` + `@Set` actions. `Steps` is a binding component, so
  `validate()` catches a non-`$variable` first argument.
- **GenUI components** — `ProgressBar`, `Gauge`, `Stat`, `Heatmap`, `Diff`,
  `Log`, `Tree`/`TreeItem`, `Callout`, `Tabs`, `Accordion`, `Toggle`,
  `NumberStepper`, `Rating`, `MultiSelect`, `CopyButton`, `Form` submit
  action, plus the previously unadvertised `TextArea`, `Timer`,
  `Celebration`, `Flashcard`, `Carousel`, `Popover`, `Map`/`MapMarker`,
  `Svg`, `Image`, `YouTube`, `Query` and `Chart` `"column"`.
- **Chart options** — `stacked: true` stacks series into one bar per
  category with a legend; `height` renders multi-row line/area plots and
  taller scatter grids.
- **GenUI language** — expressions may span multiple lines while a bracket
  is open; arguments may be named (`Slider(value: $n, min: 1, max: 10)`).
- **GenUI functions** — `@SumBy`/`@AvgBy`/`@CountBy`/`@MinBy`/`@MaxBy`,
  `@SortBy`, `@Median`, `@Log`, `@Exp`, `@Truncate`, `@StartsWith`,
  `@EndsWith`, `@RelativeDate`, `@Weekday`; `@Format` gains `bytes` and
  `ordinal` styles plus many more currency symbols; `@Histogram` returns a
  `label` per bucket and accepts a `"percent"` format.
- **GenUI actions** — `@Reveal(path)`, `@Export(text, filename)`,
  `@Prefill(text)`, `@Ask(text)`; `GenUI.notice` surfaces action feedback.
  `Action([...])` is now part of the validator's catalog, so a button that
  groups several steps is no longer reported as an unknown component.
- **GenUI runtime** — real text cursor editing in `Input`/`TextArea`
  (`left`/`right`/`home`/`end`/`delete`/`ctrl+u`, `paste:`), textarea
  newlines and line movement, `undo()`/`ctrl+z`, `save_state()`/`load_state()`.
- **GenUI tooling** — `validate(source)` static checks with hints and a
  `python -m ctx.term.genui [--check]` CLI.
- **GenUI in the `ctx` agent** — opt in with `ui.genui: true`; replies can
  emit fenced ```` ```genui ```` blocks (prompted by `fence_prompt()`),
  finished replies paint them in the transcript, and `ctrl+t` focuses/cycles
  an interactive program with keyboard and mouse routing, action handling
  (`@ToAssistant`, `@Export`, `@OpenUrl`, `@Prefill`) and state that
  survives until the next run.
- **`ctx.term.diff`** — a unified/card/split diff renderer over two texts or
  a unified patch, with folding, wrap, `@@` ranges and opt-in word emphasis;
  `render_rows` paints parsed diff triples for a windowed/streaming preview,
  and the `soft` and `bar` marking styles spend a cell from the text column so
  no row can pass `cols`.
- **Frame furniture** — `chrome.box`, `chrome.card`, `chrome.progress` and
  `chrome.spinner` (plus `chrome.SPINNER`), each exactly `cols` cells wide;
  `box` gains a `foot`/`foot_right` rule with a configurable `note_share`.
- **Chrome widgets** — `chrome.tabs` (windowed strip with `+N` overflow
  notes and a heavy underline), foldable `chrome.Tree`/`TreeItem` with stable
  pre-order indices and child accessors, rolling `chrome.Log` (ring buffer,
  follow/freeze scrolling), `chrome.sparkline` and `chrome.digits`.
- **Markdown tables** — a `ctx.term.table.render` renderer drives markdown
  tables (inline styling, delimiter-row alignment, proportional shrinking);
  cells in a shrunk table wrap by default and `wrap=False` cuts them with an
  ellipsis.
- **Markdown extras** — an image hook on `render`, footnotes and reference
  links resolved into a numbered block (references inside note bodies too),
  and a pluggable code highlighter (`set_highlighter`, `register_language`,
  `pygments_highlighter`, `highlight_line`).
- **`ctx.term.mermaid`** — a native text renderer for Mermaid diagrams with no
  browser, network or third-party dependency: `flowchart`/`graph` (TD/TB and
  LR/RL, the common node shapes, labelled edges, chains, `&` groups,
  self-loops, cycles and skipping edges routed through lanes) and
  `sequenceDiagram` (participants, solid and dashed arrows, self messages,
  notes, `autonumber`), drawn with box-drawing glyphs and sized to `cols`.
  `markdown` gains a fence-renderer hook (`register_fence`, `unregister_fence`,
  `fence_renderers`, `FenceRenderer`) with `mermaid` registered out of the box,
  so a ```` ```mermaid ```` fence becomes a diagram inside the `─ mermaid ─`
  panel and falls back to the code panel when the source is not understood.
- **Selection and clipboard** — `viewport.Selection` (begin/extend_to/clear,
  `selected_text()`, reverse-video `highlight`), `Selection.for_rows` over
  plain painted rows, viewport `hit_test`, and `clipboard.read_text`.
- **Keyboard protocol and bindings** — kitty keyboard protocol decode, push
  and encoding (`set_keyboard_protocol`, `parse`, `encode`,
  `canonical`), structured `Event` with modifier sets and focus events,
  and a `Bindings` registry that renders help rows.
- **Layout** — `layout.split` supports `cells`, `percent` and `fill` tracks
  (percentages scale down rather than overflow), `layout.measure`, and
  `layout.overlay` for modals; `canvas.compose` layers canvases.
- **Menu** — grouped sections with non-selectable headers, checkbox
  multi-select (`toggle`/`chosen`), per-item badges and right-aligned hints,
  plus `update`/`set_items` refresh helpers that keep the cursor on its item.
- **`ansi.center` and `ansi.trim_start`** — cell-measured centring and
  keep-the-tail truncation that never splits a wide glyph and keeps open SGR
  state intact.
- **Humanisers** — `formatting.duration`, `bytes`, `percent`,
  `relative_time`, `ordinal`, `plural`, `count`, `shorten_path` and
  `truncate_words`, all measured in cells and free of I/O and colour.
- **Theme registry restored** — `VX_LIGHT`, `make_theme`, `list_themes`,
  `apply_named`, `set_theme_source` and a `resolve_theme` that honours
  `VX_THEME`/`COLORFGBG`, plus `theme.style()` and the `diff_added_bg_style`,
  `diff_removed_bg_style` and `diff_gutter_style` slots.
- **Terminal options** — alternate screen, mouse and focus control, plus
  `set_title`, `notify`, `set_progress`, `bell` and scrollback replay on exit.
- **Viewport scroll helpers** — `refollow`/`unfollow` and `scroll_to_block`
  alongside the follow flag, so a host can pin or release the tail.
- **Gallery demo** — `examples/gallery.py` exercises every renderer across
  eleven panes (including a mermaid pane with a flowchart, a sequence diagram
  and a fenced diagram), composed with `chrome` and `canvas.compose`.

### Changed

- **`ctx.term.genui` is a package** — the 4000-line module is split by stage of
  the pipeline: `parser`, `analysis`, `values`, `functions`, `aggregate`,
  `evaluator`, `widgets`, `style`, `layout`, `charts`, `renderer`, `runtime`,
  `segments`, `prompt`. The public API (`GenUI`, `Segment`, `render`,
  `extract_segments`, `parse_mouse_event`, `system_prompt`, `fence_prompt`)
  is unchanged.
- **Smoother GenUI streaming and interaction** — the tail line is tokenized
  incrementally and unparsed while its brackets are still open; definitions
  keep their value across renders until a `$variable` or referenced definition
  they read changes; text wrapping, measuring and `ansi.width`/`strip_ansi`
  are memoized. A streamed frame is ~2.5x cheaper and a hover repaint ~3x.
- **Hermetic test environment** — `packages/term/tests/conftest.py` pins
  `TERM`, `NO_COLOR` and the `VX_*`/`VTX_*` variables per test, so the suite
  no longer turns red under `TERM=dumb` or an inherited `NO_COLOR`.
- **Own line-diff algorithm** — `ctx.term.diff` replaced `difflib` with a
  layered aligner (common ends trimmed, unique-order fast path, bounded
  search as fallback) that keeps difflib's leftmost-longest alignment while
  handling a 5,000-row diff in milliseconds instead of seconds; a frozen
  parity corpus pins the output.
- **Renderer and measurement caches** — string width, clipping/padding,
  rendered tables, LaTeX conversion, ASCII fallback and inline-markdown plain
  runs are memoized; `canvas` reuses untouched rows by identity and a redraw
  builds its row moves once. Mermaid diagrams are memoized
  on `(source, cols, rule-glyph width)` in a 256-entry LRU, and framed fence
  panels in a 512-entry LRU keyed by language, body, `cols`, the active theme's
  dim style and the rule glyph's measured width (cleared when a fence renderer
  is registered or unregistered). A benchmark suite with performance budgets
  covers the hot paths.
- **Flowchart renderer rebuilt** — mermaid flowcharts now give every rank an
  equal-height band, reduce crossings before placing boxes and route edges
  orthogonally: bends are packed into one track per rank gap, arrowheads appear
  only at the target, back edges run up a dedicated channel to the right of the
  content and self-loops turn in a column reserved beside their box, labels
  wrap inside the box, and the diagram is centred. A width ladder (shrinking
  gaps, then tighter label wraps, then compact padding, then a single-cell
  widening so whole words survive) means any parseable graph now renders
  instead of returning `None`, which is reserved for unparseable source or
  `cols < 5`. The documented behaviour changed in `docs/mermaid.md`.
- **Sequence diagram fixes** — participants and lifelines stay inside `cols`
  (tiered gaps, `…` clipping, then a `+N` fold) instead of painting past the
  edge; `A->>B: label`-style self messages render instead of dropping the whole
  diagram; message labels wrap and centre inside their gap; `┼` is restored
  where a solid shaft crosses a lifeline; multi-line note boxes close on the
  right row; `Note over A,B` resolves aliases; `autonumber` honours its start
  and step.
- **Faster transcript rendering** — `ansi.wrap_cached` resumes a wrap from a
  saved prefix-boundary state, so a long unbroken reply re-lays only its new
  tail; `code_panel` memoizes per-line highlighting and row layout keyed by
  language, theme, box width and grammar version, so a growing open fence costs
  only its new lines; `html` caches merged styles per (matched rules, inline
  style) instead of rebuilding them per node; `chrome.Log.rows`,
  `viewport.visible` and selection painting, and `table` got the same
  treatment.
- **Faster stylesheet, paint and composer paths** — `Stylesheet.style_for`
  reuses its node map across a frame that retints every node (200-widget frame
  651 ms → 22 ms); `App` parks on the terminal descriptor for its idle tick
  instead of a flat 20 ms sleep (input latency ~20 ms → ~0); markdown inline
  parsing resumes from the last settled position for a growing paragraph; the
  code-fence highlighter memoizes its per-line block state;
  `ansi.width_upto` stops measuring a row once it overflows and `canvas._fit`
  uses it; and `composer.render` wraps the prompt once per frame instead of
  three times.

### Fixed
- **Terminal helpers survive non-fd streams and bad environments** —
  `Terminal.read_available()` no longer raises `ValueError` when stdin has no
  usable file descriptor, `Terminal.size()` catches the same error from the
  `TIOCGWINSZ` ioctl, and `LINES`/`COLUMNS` are parsed defensively when a
  shell exports malformed values. `write()` tolerates a missing stdout, and a
  host-ignored signal (`SIG_IGN`) is no longer forced to terminate the
  process; `SIGINT` joins the cleanup handlers.
- **Windows raw input actually disables QuickEdit** — the console input mode
  sets `ENABLE_EXTENDED_FLAGS`, which is what makes clearing QuickEdit and
  insert mode take effect and stops a console click from pausing input.
- **Alt+Unicode keys split across reads** — the key decoder no longer consumes
  the ESC before a multi-byte character is complete; a truncated sequence times
  out to `alt+U+FFFD` instead of silently losing the chord.
- **Clipboard survives non-UTF-8 locales and Windows PowerShell CRLF** — copy
  tools receive UTF-8 text regardless of the host locale, Windows paste strips
  the CRLF PowerShell appends, non-ASCII Windows copies carry their base64
  payload on stdin (avoiding the command-line length limit), and Windows image
  reads load `System.Drawing` in an STA PowerShell.
- **Emoji and ZWJ sequences wrap at their real cell width** — VS16 promotion
  and ZWJ gluing are counted in `ansi.wrap` like `ansi.width` already did, so
  rendered markdown/HTML rows no longer exceed the terminal width. Switching
  the ambiguous-width policy now clears cached layout rows across every term
  layer.
- **Graphics detection stays silent on dumb terminals** — `graphics.detect`
  no longer writes its cell/DA1/kitty probe to a `TERM=dumb` screen where the
  escapes would be printed as garbage.
- **Browser bridge parity** — `WebTerminal` gained `probe_ambiguous()` and
  sanitises titles/notifications; the page refits via `ResizeObserver` and
  focuses xterm on tap/click for mobile keyboards, and `WebServer.url`
  resolves `0.0.0.0` binds to a clickable localhost URL.
- **Syntax highlighting was effectively invisible** — both built-in themes
  painted keywords, strings, numbers, functions and operators in near-identical
  greys, the highlighter ignored the `function_style`, `variable_style` and
  `operator_style` slots entirely, and the single-char `*` comment prefix
  matched mid-line, so `a * b` in C/C++/Java and unknown-language blocks turned
  the rest of the line into a comment. Both palettes now give every token class
  a distinct colour, the highlighter paints function names (identifiers before
  `(`), operator runs and inline `/* … */` comments (closing at `*/`), and `*`
  continues a comment only at the start of a line.
- **`format_tokens` keeps the unit a count deserves** — the helper already had
  the full `k`/`M`/`B`/`T` ladder, but the callers that draw context sizes
  bypassed it with their own `f"{n // 1000}k"`, so a 4M-token window read as
  `4096k`. `format_tokens` is now the one formatter behind the footer's
  count, the model picker's context facts, the sidebar's tokens/sec and the
  compaction card, so `4_194_304` reads `4M` and `4_961_000` reads `4.7M`.

- **GenUI no longer resets when a streamed fence closes** — a half-received
  closing fence (one or two backticks) is no longer treated as program text,
  so the segment keeps growing instead of shrinking and making the host
  restart the program (and throw away the user's `$state`).
- **Escape hole closed** — HTML text, attributes and pseudo content, LaTeX,
  GenUI `Text`/`Markdown`/`Link`, and every canvas row now pass through
  `ansi.sanitize_text`, so a control byte in file or model output cannot reach
  the terminal.
- **Renderer fixes** — nested-list indenting, ANSI-aware `hard_wrap`, markup no
  longer leaking a closed tag's style, overlapping `mark_matches` spans merged,
  canvas ghost rows after a shorter frame, an HTML width floor below 20
  columns, grapheme-aware composer wrapping, the graphics probe sent to the
  terminal's output, and GenUI pages that render nothing now report why.
- **`NO_COLOR` semantics** — an empty `NO_COLOR` is ignored (per
  no-color.org) and `FORCE_COLOR`/`CLICOLOR_FORCE` override it.
- **`set_ambiguous` left the string-width cache warm** — it cleared the
  per-character width cache but not `_width_cached`, so every string measured
  before the change kept reporting its old width until it was evicted.
- **Dates keep their time and day** — GenUI date parsing accepts a datetime
  before a date, and `@AddMonths`/date arithmetic keeps the time component and
  clamps the day for shorter months instead of raising.
- **Malformed CSI no longer crashes kitty decoding** — an incomplete or
  invalid sequence falls back to legacy decoding instead of raising.
- **GenUI `@Concat`** — joins a nested list's items and renders joined text
  instead of a list repr; unknown calls inside it are reported.
- **Log scrolling clamps to the pane** — paging a log stops at the oldest row
  the pane can show instead of walking off its content, and `at_bottom`
  reports follow truthfully after the clamp.
- **Copy joins wrapped rows once** — a copied soft-wrapped continuation drops
  the renderer's indent so the join owns its single space, while a row ending
  or starting on box-drawing cells is treated as a frame and keeps its line.
- **Dumb terminals stay clean** — `TERM=dumb` takes no alternate screen, sends
  no mouse/focus/paste/clear bytes and issues no ambiguity probe.
- **Ellipsis width** — `ellipsis` measures the ellipsis at its rendered
  width, and streaming parse tolerates partial strings and trailing commas in
  list/call arguments.
- **Blank rows, open styles and diff overflow** — a wide glyph in a one-cell
  column no longer emits a blank row (`wrap("漢字", 1)`), canvas rows no
  longer leave a style or OSC 8 link open past their last row, and
  `diff.render_rows` and the diff renderers clip to `cols` below about 12
  columns instead of overflowing and wrapping the pane.

## [2.0.1] - 2026-12-10

### Changed

- **Incremental streaming GenUI rendering** — parses only changed source lines
  and reuses painted rows when the definition tree is unchanged, reducing work
  on successive streamed frames.
- **Terminal mouse drag reporting** — enables button-motion tracking so hosts can
  respond to held-drag events.


### Changed

- **Silent `except Exception: pass` now logs** — the GenUI parser/painter's
  best-effort catches (a bad component argument making a call null, a failed
  clipboard copy) report at debug level with `exc_info=True` instead of being
  swallowed. `ruff`'s `S110`/`S112` reject silent handlers, and `BLE001` marks
  the remaining intentional broad catches (genui, keys, latex, terminal) with an
  explicit `# noqa` reason.
- **Mouse reporting now includes drag** — the terminal enables button-motion
  tracking (`?1002h`) alongside the click mode, so a held-drag arrives as
  `mouse:move:...` events a host can drive resizing and other direct
  manipulation with.
- **Streaming `GenUI` renders incrementally** — parse results are memoized per
  source line and the painted rows are cached against the definition tree, so a
  streamed chunk only re-parses the lines that changed and a frame whose tree is
  unchanged reuses its rows instead of re-evaluating and repainting the page. On
  the demo program, late-stream frames drop from ~10 ms to under 1 ms; only
  complete lines are memoized, so a half-written streaming tail cannot bloat the
  cache.
