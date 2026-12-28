# API reference — index

Every public symbol in `ctx-term`, with links to the page that documents
it. Conventions used on those pages:

- Signatures are exact, defaults included.
- "Rows" means `list[str]`, one styled string per terminal row, not
  padded to a fixed width unless a function says so.
- `cols`/`width`/`height` are terminal cells, not characters.
- Names starting with `_` are private. That includes most of `latex`
  (`convert`, `environments`, `tex`, `symbols`, `boxes`, `ascii`),
  `mermaid.flowchart` internals, and `graphics.png._require_pillow`. Private names can change any time.
- One import is enough: `import ctx.term as term`, then `term.markdown`,
  `term.canvas`, and so on. Submodules load on first touch.
  `from ctx.term import markdown` works too.

## Modules

| Module | Page | Public symbols |
|---|---|---|
| `ctx.term.terminal` | [terminal.md](terminal.md) | `Terminal`, `TerminalError`, `TerminalSize`, `keyboard_protocol_supported`, `pointer_shapes_supported` |
| `ctx.term.app` | [runtime.md](runtime.md) | `App`, `Screen`, `ModalScreen` |
| `ctx.term.widget` | [runtime.md](runtime.md) | `Widget` |
| `ctx.term.reactive` | [runtime.md](runtime.md) | `Reactive`, `reactive` |
| `ctx.term.style` | [style.md](style.md) | `Style`, `Stylesheet`, `theme_variables`, `content_rect`, `item_for` |
| `ctx.term.widgets` | [controls.md](controls.md) | containers, scrolling, adapters, display/input/selection widgets, and widget messages |
| `ctx.term.events` | [runtime.md](runtime.md) | `Message`, `Key`, `Mouse`, `Resize`, `Mount`, `Unmount`, `Focus`, `Blur`, `ScreenResume`, `ScreenSuspend`, `handler_name` |
| `ctx.term.binding` | [runtime.md](runtime.md) | `Binding`, `BindingSpec`, `as_binding` |
| `ctx.term.timer` | [runtime.md](runtime.md) | `Timer` |
| `ctx.term.worker` | [runtime.md](runtime.md) | `Worker`, `WorkerDone`, `WorkerFailed`, `WorkerCancelled` |
| `ctx.term.testing` | [testing.md](testing.md) | `Pilot`, `run_test` |
| `ctx.term.devtools` | [testing.md](testing.md) | `inspector`, `render_tree`, `DevConsole` |
| `ctx.term.web` | [web.md](web.md) | `WebTerminal`, `WebServer`, `serve` |
| `ctx.term.keys` | [keys.md](keys.md) | `Decoder`, `Event`, `Bindings`, `parse`, `encode`, `normalize`, `set_keyboard_protocol` |
| `ctx.term.mouse` | [mouse.md](mouse.md) | `MouseAction`, `PointerKind`, `Event`, `parse`, `set_cell_size`, `Tracker`, `Pointer`, `Router`, `Region`, `ClickChain`, `from_sgr`, `from_urxvt`, `from_x10` |
| `ctx.term.clipboard` | [terminal.md](terminal.md#clipboard-clipboardpy) | `copy_text`, `read_text`, `read_image`, `capture_tool`, `paste_commands` |
| `ctx.term.canvas` | [painting.md](painting.md) | `Painter`, `Layer`, `compose` |
| `ctx.term.anim` | [anim.md](anim.md) | `FrameClock`, `Tween`, `Timeline`, `Spring`, `Oscillator`, easing functions |
| `ctx.term.cache` | [painting.md](painting.md#cache-cachepy) | `generation`, `bump_generation`, `Revisioned` |
| `ctx.term.theme` | [painting.md](painting.md#theme) | `Theme`, `SyntaxPalette`, `SwarmPalette`, `VX_DARK`, `VX_LIGHT`, `current`, `style`, `apply_theme`, `apply_named`, `resolve_theme`, `list_themes`, `set_theme_source`, `make_theme`, `color_enabled`, `reduced_motion` |
| `ctx.term.utility` | [text-and-layout.md](text-and-layout.md) | `Escape`, `Ascii`, shared patterns |
| `ctx.term.ansi` | [text-and-layout.md](text-and-layout.md) | `RESET`…`TAB_CELLS`, `style`, `dim`, `tag`, `strip_ansi`, `sanitize_text`, `sanitize_line`, `char_width`, `width`, `set_ambiguous`, `ambiguous`, `ambiguous_pinned`, `clip`, `ellipsis`, `trim_start`, `center`, `pad`, `repeat`, `fit`, `wrap`, `hard_wrap`, `wrap_cached`, `hard_wrap_cached`, `mark_matches`, `osc8`, `link_at`, `markup`, `fg`, `bg`, `truecolor` |
| `ctx.term.layout` | [text-and-layout.md](text-and-layout.md#layout--flex-and-grid-in-cells) | `Rect`, `Item`, `row`, `column`, `flex`, `grid`, `grid_tracks`, `measure`, `split`, `modal` |
| `ctx.term.fuzzy` | [text-and-layout.md](text-and-layout.md#fuzzy-fuzzypy) | `match`, `filter`, `NO_MATCH` |
| `ctx.term.formatting` | [text-and-layout.md](text-and-layout.md#formatting-formattingpy) | `format_tokens`, `plain_line`, `duration`, `bytes`, `percent`, `relative_time`, `ordinal`, `plural`, `count`, `shorten_path`, `truncate_words` |
| `ctx.term.composer` | [widgets.md](widgets.md) | `PROMPT`, `CONTINUATION`, `INDENT`, `wrap`, `caret`, `window`, `clamp`, `render`, `prompt`, `Composer`, `Scroll` |
| `ctx.term.menu` | [menu.md](menu.md) | `MENU_MAX_ROWS`, `MENU_LABEL_GAP`, `MENU_MIN_DESCRIPTION`, `MIN_LABEL`, `Option`, `Picker`, `Result`, `picker` |
| `ctx.term.viewport` | [widgets.md](widgets.md#viewport--block-transcript-viewportpy) | `Block`, `Fold`, `Spacing`, `Pinned`, `MakeFold`, `Viewport`, `Selection`, `Scroll` |
| `ctx.term.chrome` | [chrome.md](chrome.md) | `rule`, `status`, `pill`, `chips`, `input`, `frame`, `box`, `card`, `progress`, `spinner`, `SPINNER`, `tabs`, `Tree`, `Log`, `sparkline`, `digits` |
| `ctx.term.table` | [table.md](table.md) | `render`, `STYLES` |
| `ctx.term.markdown` | [markdown.md](markdown.md) | `render`, `code_panel`, `highlight_line`, `register_language`, `unregister_language`, `languages`, `set_highlighter`, `pygments_highlighter`, `register_fence`, `unregister_fence`, `fence_renderers`, `Grammar`, `Highlighter`, `FenceRenderer`, `ImageRenderer`, `RULE_WIDTH` |
| `ctx.term.diff` | [diff.md](diff.md) | `render`, `render_patch`, `render_rows`, `STYLES`, `DEFAULT_CONTEXT`, `ADDED_TINT`, `REMOVED_TINT` |
| `ctx.term.genui` | [genui.md](genui.md) | `GenUI`, `Segment`, `render`, `extract_segments`, `system_prompt`, `fence_prompt`, `validate` |
| `ctx.term.html` | [html.md](html.md) | `render`, `HTMLView`, `CSS`, `HTML`, `raw`, `b`, `i`, `u`, `s`, `mark`, `small`, `code`, `span`, `link` |
| `ctx.term.latex` | [latex.md](latex.md) | `render`, `preprocess_latex`, `render_display`, `DISPLAY_BREAK` |
| `ctx.term.mermaid` | [mermaid.md](mermaid.md) | `render` |
| `ctx.term.graphics` | [graphics.md](graphics.md) | `Caps`, `detect`, `render`, `load`, `DEFAULT_CELL`, `RGBA`, plus submodules `png`, `blocks`, `quadrants`, `braille`, `gif`, `palette`, `protocols`, `font`, `alpha` |
| `ctx.term` | [README.md](README.md) | `__version__` (from package metadata; currently `"2.0.1"`) |

## Exceptions

| Exception | Raised by |
|---|---|
| `TerminalError` (`RuntimeError`) | `Terminal.enter()` when there's no usable TTY/console (`terminal.py:499`) |
| `ValueError` | `apply_named()` on an unregistered theme; `box.scroll.follow()`/`bottom()` (composer) and `vp.scroll.up()` etc. (viewport) with no dimensions and no prior render; `layout.flex()` on a bad `direction`; `graphics.render()` on an unknown backend; `HTML(**sections)` on an unknown section; `png.encode()` on a wrong-length buffer; `png.scale()` on a zero/negative target |
| `PNGError` (`ValueError`) | `png.decode()` on bytes Pillow can't open |
| `GIFError` (`ValueError`) | `gif.decode()` on non-GIF or frameless data |
| `ImportError` | graphics codec/resize calls without Pillow. The message names the `graphics` extra. |

## Environment variables

All of them. The `VX_`/`VTX_` spellings are what the code reads.

| Variable | Read by | Effect |
|---|---|---|
| `VX_THEME` | `theme.resolve_theme` | Pin: `light`/`vx-light`/`*-light` → light built-in; any other non-empty value → dark. Unset → `COLORFGBG`, then dark. |
| `COLORFGBG` | `theme.resolve_theme` | Last `;`-field ≥ 7 → light. Unparseable → dark. |
| `NO_COLOR` | `theme.color_enabled`, latex styling | Non-empty → `apply_theme` strips every style slot to `""`. An empty value is ignored (no-color.org). |
| `FORCE_COLOR`, `CLICOLOR_FORCE` | `theme.color_enabled` | Any value but `0` forces colour on, beating `NO_COLOR` and `TERM=dumb`. |
| `TERM=dumb` | `theme.color_enabled`, latex | No colour escapes, ASCII math — unless `FORCE_COLOR` says otherwise. |
| `VX_REDUCED_MOTION` | `theme.reduced_motion` | Non-empty and not `0`/`false`/`off`/`no` → reduced motion. |
| `VX_POINTER_SHAPES` | `terminal.pointer_shapes_supported` | `1`/`true`/`on`/`yes` forces pointer shapes on, `0`/`false`/`off`/`no` forces them off; else terminal detection. |
| `VX_AMBIGUOUS_WIDTH` | `ansi.ambiguous` | `wide`/`double`/`2` → ambiguous glyphs are 2 cells; `narrow`/`single`/`1` → 1 cell. Beats the locale check, loses to `set_ambiguous`. |
| `LC_ALL`, `LC_CTYPE`, `LANG` | `ansi.ambiguous` | First set value with language `ja`/`zh`/`ko` → ambiguous-wide. |
| `LINES`, `COLUMNS` | `Terminal.size` fallback | Last resort before the 24×80 default. |
| `VX_LATEX_UNICODE` | `latex` | Off only for `0`/`false`/`no`/`ascii`; anything else → Unicode math. |
| `NO_UNICODE`, `ASCII_ONLY` | `latex` | Presence → ASCII math. Checked below `VX_LATEX_UNICODE`. |
| `VX_LATEX_STYLE` | `latex.convert` | Set (not `0`/`false`/`no`/`off`) → dim fraction/radical styling in the linear converter. Unset → TTY only, never with `NO_COLOR`/`TERM=dumb`. |
| `VTX_GFX` | `graphics.detect` | `blocks`/`quadrants`/`braille`/`sixel`/`kitty`/`iterm` forces that backend (`source="forced"`). `auto` or unset → probe, then env hints. |
| `TERM`, `TERM_PROGRAM`, `KITTY_WINDOW_ID`, `TMUX`, `COLORTERM` | `graphics.detect`, `blocks.has_truecolor` | Capability hints. See [graphics.md](graphics.md) (`Caps`/`detect`). |
| `WAYLAND_DISPLAY`, `XDG_SESSION_TYPE` | `clipboard` | Pick `wl-copy`/`wl-paste` over the X11 tools. |
| `TERMUX_VERSION` | `clipboard` | Prefer `termux-clipboard-set`/`-get`; a Termux clipboard tool that fails still falls through to the piped copy. |
