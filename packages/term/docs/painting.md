# Painting: canvas, cache, theme

Source: `canvas.py`, `cache.py`, `theme.py` in
`packages/term/src/ctx/term/`. You build a full frame as row strings,
`canvas` works out the smallest escape sequence that makes the screen
match, `cache` says when rows are stale, `theme` holds the colours.

```python
from ctx.term import canvas, cache, theme
```

## `canvas.Painter` (`canvas.py:104`)

One instance per screen. `paint()` returns `""` when nothing changed —
quiet frames shouldn't cost a write.

```python
p = canvas.Painter()
p.paint(["hi"], 5)                    # '\x1b[?2026h\x1b[1;1Hhi   \x1b[?2026l'
p.paint(["hi"], 5)                    # ''  (unchanged)
p.paint(["hi!"], 5, cursor=(0, 3))   # changed-only row + caret placement
```

### `paint(rows: list[str], cols: int, cursor: tuple[int, int] | None = None) -> str` (`canvas.py:127`)

| Parameter | Description |
|---|---|
| `rows` | Full frame, one styled string per row. |
| `cols` | Width in cells. Every row is clipped/padded to exactly this. |
| `cursor` | 0-based `(row, col)`, clamped into the frame. `None` hides the cursor. |

Rules:

- Rows are written at absolute positions (`ESC[<n>;1H`) and padded to full
  width. No newlines, ever — painting can't scroll the screen, which is
  what keeps the composer on the bottom row. `Terminal` turns autowrap off
  for the same reason (see [terminal.md](terminal.md)).
- A non-empty frame is wrapped in DEC 2026 synchronized output. Terminals
  that don't know it ignore it.
- Full repaint on: first paint, after `reset()`, height change, width
  change. Otherwise only changed rows go out.
- The caret is re-placed whenever any row was repainted (each row write
  leaves the cursor in that row's last cell) or when it moved.
- Cursor show/hide is emitted on transitions only. The painter starts out
  assuming hidden, matching what `Terminal.enter()` leaves behind.
- Row clipping/padding is memoized per row string (16 384-entry LRU). The
  key is the row itself, so a theme change — different escapes in the row —
  misses the cache instead of serving stale colours.

### `reset() -> None`

Forget the last frame. Next `paint()` is a full repaint.

## `canvas.compose` — layers (`canvas.py:230`)

A host that draws a modal, a drawer or a badge over its frame used to splice
rows by hand. `compose` does it in cells: it paints ordered `Layer`s onto one
frame and returns rows that are already exactly `cols` wide, so the painter
still diffs them and a composed frame costs the same as a plain one.

```python
from ctx.term import canvas

frame = canvas.compose([
    canvas.Layer(base_rows),                                    # 0,0 — full screen
    canvas.Layer(modal_rows, x=16, y=1, opaque=True),           # the dialog
    canvas.Layer([" REC "], x=70, y=0, opaque=False),           # ornament on top
])
painter.paint(frame, cols)
```

### `Layer(rows, x=0, y=0, width=None, height=None, opaque=True)` (`canvas.py:201`)

| Field | Description |
|---|---|
| `rows` | The layer's own rows, styled strings. |
| `x`, `y` | Top-left corner in cells. Negative is legal — the layer is clipped, not moved. |
| `width` | Box width in cells; defaults to the widest row. |
| `height` | Box height in rows; defaults to the row count. A box taller than its rows has blank rows of its own. |
| `opaque` | `True` (default): the layer owns every cell of its box, so its blanks clear what is underneath. `False`: only cells whose glyph is not a space are painted. |

### `compose(layers, cols=None, rows=None) -> list[str]` (`canvas.py:230`)

Later layers win. `cols`/`rows` default to the smallest frame that holds every
layer box, so a full-screen base needs no explicit size. Rules:

- **Clipping is per cell, never per byte.** A layer partly off any edge
  contributes only the cells inside the frame. A two-cell glyph that would be
  half-covered becomes **one space** in that layer — the cell it would have
  shared is blanked rather than showing half a glyph and shifting the rest of
  the row by one.
- **Measurement goes through `ansi`**, never `len()`, and a window cut out of
  a row re-opens whatever SGR (or OSC 8 link) was active at the cut and closes
  it at the end, so neither the base's colour leaks into the layer nor the
  layer's into the base.
- **Tabs** inside a layer are expanded to the stops they advance over, measured
  from the start of the layer's own row — the same measure the painter pads by.
- **Cost**: the frame is memoized for the last few stacks and every row window
  is memoized per (row, start, width), so a stack that did not change composes
  in 6.8 µs for a 50x100 frame; a first composition of 5000 styled cells is
  289 µs, and a modal row ticking costs 11.3 µs end to end including the
  painter's diff.

A centred modal over a transcript (box-drawn, CJK underneath, `overlay` from
[text-and-layout.md](text-and-layout.md) supplies the stack):

```text
The build finished in 12s. 三つのテストが失敗しました。
  ✓ distilled 1,╭─ confirm ──────────╮
  ✗ 日本語のログ│ 重试失败的构建？   │ても長い行
Ask: should I re│  [y] yes   [n] no  │
                ╰────────────────────╯
又、別の質問があります。
```

Clipped at 24 columns, the modal loses its right edge. Its left edge falls
inside こ, which is two cells wide: the cell it would have half-covered is
blanked, so the row shows a space after `日本語のログ行は` and the modal starts
on the next cell instead of the frame tearing by one:

```text
日本語のログ行は ╭─ note
second line      │ 中文
```

A transparent layer paints only its own glyphs, so a reverse-video badge
replaces the row's tail without clearing the rest of it:

```python
badge = canvas.Layer([" \x1b[7m DONE \x1b[0m "], x=19, y=0, opaque=False)
canvas.compose([canvas.Layer(["◐ running   pytest -q"]), badge], 28)
```

```text
◐ running   pytest -qDONE
```

Runs of a transparent layer are self-contained: each carries the styling open
where it starts and closes it, so an ornament cannot colour the cells around
it.

## `cache` (`cache.py`)

Rendered rows depend on the block's fields and on globals (active theme,
expansion state). Two counters cover that: a per-block revision and a
global generation.

| Function | Description |
|---|---|
| `generation() -> int` | Current paint generation, starts at 0. Rows built under an older one are stale. |
| `bump_generation() -> None` | Say "global render state changed". `theme.apply_theme()` and `Viewport.invalidate()` call it. Call it yourself if you mutate something blocks read while drawing. |

`Revisioned` (`cache.py:31`) is the per-object version:

- Assigning an attribute bumps `_rev` unless the new value **is** the
  object already stored. Identity, not equality — same object, no bump;
  equal copy, bump.
- In-place mutation of a container is invisible to `_rev`. If a render
  depends on list contents, fold them into your own `signature()`.
- `signature() -> tuple` returns `(_rev,)`. Override it to include
  whatever else matters.

The `Viewport` cache keys on `(identity, width, generation, signature)`.
Details in [widgets.md](widgets.md#blocks).

## `theme`

Two built-ins, both frozen dataclasses of SGR strings: `VX_DARK`
(`name="vx-dark"`, the default) and `VX_LIGHT` (`name="vx-light"`).

```python
theme.current().name            # 'vx-dark'
theme.apply_named("light").name # 'vx-light'
theme.list_themes()        # [('vx-dark', 'vx dark'), ('vx-light', 'vx light')]
```

### `Theme` fields (`theme.py:70`)

`name: str`, `light: bool`, then one SGR slot per role: `divider_style`,
`hint_style`, `statusline_style`, `tag_style`, `subtitle_style`,
`system_notice_label_style`, `system_notice_text_style`, `dim_style`,
`warning_style`, `green_style`, `red_style`, `diff_added_style`,
`diff_removed_style`, `diff_ctx_style`, `diff_added_marker_style`,
`diff_removed_marker_style`, `approval_button_active_style`,
`approval_button_inactive_style`, `tooltip_style`,
`selected_completion_style`, `permission_auto_style`,
`user_card_marker_style`, `user_card_accent_style`, `inline_code_open`,
`inline_code_close`, `task_completed_open`, `tool_stdout_style`,
`tool_stderr_style`, `link_style`. Plus `syntax: SyntaxPalette` and
`swarm: SwarmPalette`, then three defaulted diff slots:
`diff_added_bg_style`, `diff_removed_bg_style`, `diff_gutter_style`.
They default to `""`, which means "no opinion": `ctx.term.diff` then falls
back to its own `ADDED_TINT`/`REMOVED_TINT` and to `dim_style` for the
line-number column, so a hand-built `Theme(...)` written before these slots
existed still paints exactly what it used to. A theme that sets
`diff_gutter_style` to the same value as `dim_style` also gets the old bytes:
the renderer only re-emits the escape when the two differ.

Each slot is a complete escape, e.g. `"\x1b[38;5;255m"`. Append
`ansi.RESET` yourself. Note `green_style`/`red_style` are grey in both
built-ins (`252` dark, `238` light). The chromatic slots in vx-dark are
the diff colours, `link_style` (`117`), the swarm palette and the `syntax`
palette.

`SyntaxPalette` (`theme.py:20`): `keyword_style`, `string_style`,
`number_style`, `comment_style`, `function_style`, `variable_style`,
`operator_style`. Both built-in themes give them distinct colours (dark:
keyword `141`, string `114`, number `215`, comment `243`, function `117`,
variable `252`, operator `245`; light: `91`, `28`, `130`, `243`, `25`,
`235`, `240`). The markdown highlighter uses keywords, strings, numbers,
comments, function names (identifiers before `(`) and operators;
`variable_style` is left for host highlighters.

`SwarmPalette` (`theme.py:31`): `accent`, `working`, `blocked`, `waiting`,
`killed`, `ok`, `fail`, `clock`, one colour per tool family (`bash`,
`read`, `edit`, `search`, `web`, `task`, `board`, `tool`), and `people`
(one colour per board member, chosen by name so it doesn't move between
frames). It exists because a dashboard needs several accents at once, and
state colours that stay coloured even where `green`/`red` are grey.

### Functions

`current() -> Theme` — the active theme. `VX_DARK` until `apply_theme()`
runs. Renderers read `theme.current().<slot>` directly; that's the whole
mechanism.

`apply_theme(theme: Theme | None = None) -> Theme` (`theme.py:546`) — set
the active theme (`None` re-resolves from the environment), return it.
Two side effects: if colours are disabled, every slot is emptied
(`syntax` field by field, `swarm.people` becomes `()`), and the paint
generation is bumped so cached rows rebuild. Use this, not a bare
assignment, when the palette changes.

`style(role: str, *, bold: bool = False) -> str` (`theme.py:442`) — a
slot by name, optionally bolded: `theme.style("dim_style", bold=True)`.
Use it instead of prefixing `\x1b[1m` by hand — on a no-colour terminal
the slot is `""` and the result stays empty, where a hand-written prefix
would spend a bold escape nobody asked to see.

`apply_named(name: str) -> Theme` (`theme.py:417`) — switch by id.
Lowercased first. `dark`/`vx-dark`/`default`/`""` → dark,
`light`/`vx-light` → light. Anything else is a host theme id, and an
unknown one raises `ValueError("Unknown theme: <name>")`.

`resolve_theme() -> Theme` (`theme.py:497`) — resolve without applying:
`VX_THEME` pin first (`light`/`vx-light`/anything ending `-light` → light,
any other non-empty value → dark), then `COLORFGBG` (last `;`-field ≥ 7 →
light, unparseable → dark), then dark. Note this is not the same rule as
`apply_named`: `VX_THEME=foo-light` selects light, but
`apply_named("foo-light")` raises unless a host theme has that name.

`list_themes() -> list[tuple[str, str]]` — the two built-ins as
`(id, label)`, plus whatever the host listing returns. A listing that
raises contributes nothing.

`color_enabled() -> bool` (`theme.py:463`) — `FORCE_COLOR`/
`CLICOLOR_FORCE` win first (any value but `0`), then a non-empty
`NO_COLOR` (`NO_COLOR=""` is ignored, per no-color.org), then
`TERM=dumb`. There is no `isatty` test: whether stdout is a terminal is
the host's decision. Layout doesn't change; only the escapes go away, at
`apply_theme` time.

`reduced_motion() -> bool` — `True` if `VX_REDUCED_MOTION` is set to
something other than `0`/`false`/`off`/`no`.

`set_theme_source(lookup, listing=None) -> None` (`theme.py:294`) —
register host palettes. `lookup(id) -> dict | None` maps an id to a
colours dict; `listing() -> [(id, label)]` feeds pickers. Exceptions from
either are swallowed at call time.

`make_theme(theme_id: str, colors: dict) -> Theme | None`
(`theme.py:309`) — build a `Theme` from a host colours dict (`#rrggbb`
values → truecolor SGR). Empty dict → `None`. Roles: `fg` (default
`#e5e7eb`), `dim` (`#6b7280`), `muted` (=dim), `accent` (=fg), `title`
(=accent), `error` (=fg), `success` (=`diff_added`), `notice` (=muted),
`border` (=dim), `diff_added` (`#00c853`), `diff_removed` (`#ff1744`),
`diff_added_bg`/`diff_removed_bg` (the built-in tints, picked by `bg`
luminance), `selected`,
`info`, `warning`, `markdown_code`, and a `syntax` sub-dict. `light` is
whether `bg` luminance is over 0.5. The swarm palette borrows these roles.
