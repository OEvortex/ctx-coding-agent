# Changelog

All notable changes to ctx-term are documented in this file. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.1.0] - 2026-12-29

### Added

- **Retained application runtime and widget library** — `ctx.term` now includes
  an app/screen lifecycle, focus and message dispatch, bindings, timers, workers,
  reactive properties, CSS styling and layout containers, scroll views, tabs,
  overlays, controls, data/rich widgets, headless `Pilot` testing helpers, and
  devtools. Interactive examples cover widgets, Mermaid, and LaTeX rendering.
- **Unified mouse input** — SGR 1006, urxvt 1015, and X10 mouse reports decode
  into one event model with modifiers, hover, horizontal wheel, back/forward
  buttons, click chains, and malformed-read recovery. `Tracker` adds drag,
  hover, and click tracking; `Router` adds paint-order hit testing; pickers
  expose hit-tested row selection through the public `Picker`/`Option` API.
- **Browser terminal** — `ctx.term.web` provides `WebTerminal`, `WebServer`, and
  `serve()`. A stdlib WebSocket bridge streams ANSI frames to a bundled xterm.js
  page and returns keys and resize events, with one isolated session per
  connection.
- **Mermaid and Markdown support** — native text flowcharts and sequence
  diagrams render from fenced `mermaid` blocks, with a pluggable Markdown fence
  renderer. Markdown also gains table rendering, image hooks, footnotes,
  reference links, and pluggable code highlighting.
- **GenUI** — added `@Fetch`/`Query`, multi-step `Steps`, a broad component
  catalog, chart options, richer functions and actions, multi-line expressions,
  named arguments, text editing, undo, state persistence, validation, and a
  `python -m ctx.term.genui` checker.
- **Layout, chrome, and data display** — `chrome.box`/`card`/`progress`/`spinner`,
  tabs, trees, logs, sparklines, digits, diff renderers, measurement helpers,
  theme selection, terminal controls, keyboard protocol support, and viewport
  scroll/clipboard helpers.
- **Centralized escape definitions** — `ctx.term.utility` exports `Escape` and
  `Ascii` constants and shared terminal patterns for consistent ANSI handling.

### Changed

- **Breaking — public API cleanup** — menu APIs now use `Picker`, `Option`, and
  `Result`; mouse parsing lives in `ctx.term.mouse`; renderer, mouse, layout,
  picker, and animation options use `StrEnum` values; shorter module-qualified
  names replace legacy aliases.
- **Performance** — memoized width, style, rendering, highlighting, table,
  LaTeX, Mermaid, and diff paths; incremental streaming layout and markdown
  parsing; cached stylesheet node maps and terminal input parking now keep
  frames responsive at large widget counts and long transcripts.
- **Rendering quality** — rebuilt Mermaid flowcharts and tightened sequence
  diagrams, replaced `difflib` with a faster diff aligner, and improved HTML,
  canvas, chart, table, and GenUI rendering.
- **Internal structure** — split GenUI into stage-focused modules and
  consolidated shared graphics compositing, measurement, and LaTeX environment
  definitions.

### Fixed

- **Terminal robustness** — handle non-file-descriptor streams, broken
  `LINES`/`COLUMNS`, Windows QuickEdit, split Alt+Unicode input, non-UTF-8
  locales, Windows clipboard CRLF handling, dumb terminals, malformed CSI
  sequences, and `SIGINT` cleanup.
- **Unicode and layout** — correct emoji/ZWJ wrapping, ambiguous-width cache
  invalidation, ellipsis measurement, wide-glyph wrapping in narrow columns,
  open-style cleanup, and diff overflow clipping.
- **Safety and rendering** — sanitize control sequences in HTML, LaTeX, GenUI,
  and canvas output; restore visible syntax highlighting; fix `NO_COLOR`
  semantics; correct log scrolling, copy/join behavior, nested lists, markup
  styling, and malformed input handling.
- **Browser parity** — add ambiguity probing, sanitize titles and
  notifications, refit on resize, and make local bind URLs directly clickable.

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
