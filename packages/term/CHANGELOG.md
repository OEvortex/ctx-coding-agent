# Changelog

All notable changes to ctx-term are documented in this file. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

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
  a unified patch, with folding, wrap, `@@` ranges and opt-in word emphasis.
- **Frame furniture** — `chrome.box`, `chrome.card`, `chrome.progress` and
  `chrome.spinner` (plus `chrome.SPINNER`), each exactly `cols` cells wide.
- **Humanisers** — `formatting.duration`, `bytes`, `percent`,
  `relative_time`, `ordinal`, `plural`, `count`, `shorten_path` and
  `truncate_words`, all measured in cells and free of I/O and colour.
- **Theme registry restored** — `VX_LIGHT`, `make_theme`, `list_themes`,
  `apply_named`, `set_theme_source` and a `resolve_theme` that honours
  `VX_THEME`/`COLORFGBG`, plus `theme.style()` and the `diff_added_bg_style`,
  `diff_removed_bg_style` and `diff_gutter_style` slots.
- **Terminal options** — alternate screen, mouse and focus control, plus
  `set_title`, `notify`, `set_progress`, `bell` and scrollback replay on exit.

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

### Fixed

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
