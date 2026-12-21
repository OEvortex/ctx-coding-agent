# Widgets: composer, menu, viewport, chrome

Source: `composer.py`, `menu.py`, `viewport.py`, `chrome.py` in
`packages/term/src/ctx/term/`. Plain state plus row math. The host dispatches
keys and paints; see [painting.md](painting.md).

```python
from ctx.term import composer, menu, viewport, chrome
```

## `composer`

Functions first, for hosts that own their own scroll offset. Then the
`Composer` class, which does editing + history + scrolling itself.

Constants: `PROMPT = "❯ "`, `CONTINUATION = "  "`, `INDENT = 2`.

| Function | Returns |
|---|---|
| `wrap_input(text, cols, *, indent=2)` | `(start, end)` char ranges per visual row. Breaks at `\n` and at `cols - indent` cells. Always ≥ 1 row. |
| `caret_visual(text, cursor, cols, *, indent=2)` | `(row, 0-based column)` of the caret. |
| `caret_window(text, cursor, cols, max_rows, *, indent=2)` | `(total rows, caret row, first row keeping caret visible)`. |
| `clamp_scroll(text, cols, max_rows, scroll, *, indent=2)` | Scroll offset clamped to `[0, total - max_rows]`. |
| `prompt_row(label, cols)` | Dim label row for above the prompt, ellipsis-clipped. |

### `render_rows(text, cursor, cols, max_rows, *, secret=False, scroll=None, prompt=PROMPT, continuation=CONTINUATION, indent=INDENT, scrollbar=False)`

Returns `(rows, caret_row, caret_col)`. Always exactly `max_rows` rows,
blank-padded. First row gets `prompt`, the rest `continuation`.

- `scroll=None` follows the caret. A pinned `scroll` is clamped into
  range, and if the caret lands outside the window the caret row comes
  back **negative**. That's the "hide the cursor" signal.
- `secret=True` shows `"•" * len(text)`. Same length, so the caret stays
  put — but newlines are masked too, so a multi-line secret renders as
  one run of bullets.
- `scrollbar=True` puts `▲`/`▼`/`↕` in the last cell when content is
  off-screen.

### `class Composer(text="", cursor=0, history=[], scroll=0)` (`composer.py:295`)

Fields: `text`, `cursor` (char index), `history` (submitted prompts),
`scroll` (first visible row — an int with methods on it, see scrolling
below). Property: `empty`.

```python
box = composer.Composer()
box.set("hello")          # cursor to end by default
box.insert("!")
box.word_left(); box.backspace()
sent = box.submit()       # records history if worth recording, clears, returns text
rows, caret_row, caret_col = box.rows(cols, 3)
```

Reading: `take() -> (before, after)` split at the caret.

Editing — each one clears the history walk and unpins scrolling:

| Method | Notes |
|---|---|
| `set(text, cursor=None)` | Cursor defaults to end, clamped into range. |
| `insert(chunk)` | Caret advances past the chunk. |
| `backspace() -> bool` | `False` at position 0. |
| `delete() -> bool` | `False` at end of text. |
| `clear()` | Empties everything, scroll and draft included. |

Movement — each returns whether the caret moved, and unpins scrolling:

`move(delta)`, `left()`, `right()`, `line_start()`, `line_end()` (line =
`\n`-delimited), `word_left()`/`word_right()` (word chars are
`isalnum() or "_"`).

`move_row(delta, cols)` — Up/Down inside a wrapped buffer. Moves by
visual row and tries to keep the cell column. This is not history: the
host decides when Up/Down means history (usually: caret already on the
first/last visual row).

History:

- `submit()` — appends to `history` only if the text is non-blank after
  `strip()` and not a repeat of the last entry. Always clears and returns
  the text.
- `history_prev()` — first call saves the current buffer as the draft,
  then walks back.
- `history_next()` — walks forward; past the newest entry it restores the
  draft.

Scrolling. `box.scroll` is both the offset (a plain int — compare it,
assign it, do arithmetic) and the controls:

```python
box.scroll.up()          # pin the window 1 row up (amount=1 default)
box.scroll.down(3)       # 3 rows down
box.scroll.by(-2)        # signed delta
box.scroll.page.up()     # one screenful (view height, else 10)
box.scroll.page.down()
box.scroll.top()         # first row
box.scroll.bottom()      # last window
box.scroll.follow()      # unpin, follow the caret
box.scroll.reveal()      # scroll to caret unless pinned
box.scroll.pinned        # True while pinned away from the caret
box.scroll = 2           # assigning also pins
```

Default is following the caret. Any edit or caret move unpins.
`reveal()` scrolls unless pinned (a pinned window just gets clamped);
`follow()` unpins and scrolls.

All scroll methods return the new offset and take optional
`cols`/`max_rows`, falling back to the view remembered from the last
`rows()` call. `follow()` and `bottom()` raise `ValueError` if they have
neither. `by()` without dimensions pins an unbounded offset and clamps on
the next render.

`rows(cols, max_rows, *, secret=False, prompt=PROMPT, continuation=CONTINUATION, indent=INDENT, scrollbar=False)` renders with the composer's scroll state, updates `scroll` to what's actually shown, and remembers the view. Same negative-caret-row rule as `render_rows`.

## `menu` — picker (`menu.py`)

Header with count and range, then label / description / metadata rows,
metadata pinned right. Constants: `MENU_MAX_ROWS = 6`, `MENU_LABEL_GAP =
3`, `MENU_MIN_DESCRIPTION = 24`, `MIN_LABEL = 14`.

`MenuItem(label, detail="", metadata="", value="", id="", badge="", hint="")`.
`value` is what your callback gets; it defaults to `""`, so fall back to
`label` yourself when unset. `id` is the stable handle a refresh matches on
(`value`, then `label`, when unset), `badge` is a glyph in front of the label,
and `hint` is a right-aligned note that takes the column over `metadata` while
it is set. Groups, multi-select and incremental refresh have their own page:
[menu.md](menu.md).

| Function | Notes |
|---|---|
| `window(count, selected, max_rows)` | `(start, end)` visible range, edge-style scrolling. |
| `header(*, noun, count, start, end, cols, type_hint=False)` | Dim `"<noun> <count>"` plus `" · type to filter"` if asked; the `start+1–end` range goes right when the window is partial. |
| `column_widths(available, max_label, max_meta, reserved)` | Column widths for custom rows: label gets what it needs, metadata at most a third of the rest, label keeps `MIN_LABEL` before metadata may push it. `rows()` doesn't use this — it measures the shown items itself. |
| `rows(*, cols, items, selected, noun="Commands", type_hint=False, max_rows=6)` | Header, blank row, items. Selection is brightness only, no caret. Metadata only shows if it fits with `MENU_MIN_DESCRIPTION` kept for the description. Empty items or `cols <= 0` → `[]`. Delegates to `list_rows`. |
| `list_rows(*, cols, entries, selected=None, chosen=None, noun="Commands", type_hint=False, max_rows=6)` | Rows for `(header, None)` / `(None, item)` entries: a titled section row per group and the items under it. Never opens a window on a group header alone, pulls the header in with its first item, counts only items in the header range, and returns every content row exactly `cols` cells wide. `selected` is an item (identity), `chosen` a predicate that draws the multi-select tick. |
| `hint(*, cols, variants)` | First variant in the given order that fits `cols`; if none do, the **last** one (conventionally the shortest, like `"esc"`). |

### `class Menu(items=[], selected=0, query="", noun="Commands", filterable=True, type_hint=False, max_rows=6, multi=False, groups=None, chosen_keys=[])`

`selected` indexes the *filtered* items, so group headers are never cursor
targets. `groups=[("Models", items), ("Skills", items)]` draws titled
sections; `multi=True` turns the badge column into checkboxes. Full guide and
renders: [menu.md](menu.md).

| Method | Notes |
|---|---|
| `filtered()` | All items if query empty or `filterable=False`; else fuzzy over `f"{label} {detail}"`, ranked inside each group. Metadata is not searched. |
| `entries()` | Draw order for a renderer that wants its own layout: `(header, None)` and `(None, item)` pairs. |
| `current()` | Selected item, clamped; `None` when the filtered list is empty. |
| `move(delta) -> bool` / `up()` / `down()` | Clamped movement across items, straight past group headers. `False` on empty (and `selected` resets to 0). |
| `set_query(q)` | Sets query; the cursor stays on the same item while it survives the filter, else clamps. Clearing the query puts it back. |
| `update(id, label=None, *, detail=None, badge=None, hint=None, metadata=None) -> bool` | Change one row in place, keeping the cursor. `False` for a key that is not in the list. |
| `set_items(items, *, groups=None)` | Replace the list (or the sections), keeping the cursor on the same item key. Without `groups`, items keep the section they were in. |
| `toggle(index=None) -> bool` | Multi-select: flip the row (default the cursor) and return whether it is chosen now. |
| `chosen()` / `chosen_items()` / `is_chosen(item)` / `clear_chosen()` | The ticked values, the ticked items, a predicate, and a reset. Keys survive a refresh. |
| `render(cols)` | Rows for the filtered list; noun becomes `"<noun> · <query>"` while querying. `[]` when nothing matches. Type hint only shows while the query is empty. |

## `viewport` — block transcript (`viewport.py`)

Owns a list of blocks, caches their rows, holds your place while text
streams in, prunes to a history limit, and does search. Host supplies
three things: `spacing`, `pinned`, `fold`.

### Blocks

A block is anything with this shape (`viewport.py:28`). No base class
needed; `cache.Revisioned` is the usual starting point.

```python
class Block(Protocol):
    kind: str
    def rows(self, width: int) -> list[str]: ...
    def parts(self) -> tuple[Any, ...]: ...
    def cacheable(self) -> bool: ...
    def signature(self) -> tuple | int: ...
```

The viewport calls `rows`, `cacheable`, `signature`, and reads `kind`.
It never calls `parts()` — that's for the host's block layer (the Ctx
TUI's blocks return their sub-blocks from it).

Cache entries key on `id(block)` plus identity, width, generation, and
signature. A streamed token re-renders one block, not the transcript.
`cacheable() == False` blocks are never stored. `touch()` rebuilds the
window from cache; `invalidate()` also bumps the paint generation, so
everything re-renders (theme switches, global toggles).

`Fold` is the pruned-rows marker protocol: a block with a mutable
`dropped: int`. The viewport updates it with the cumulative count.

Hooks (`viewport.py:49`):

| Hook | Signature | Default |
|---|---|---|
| `spacing` | `(prev_kind: str \| None, kind: str) -> int` blank rows before a block | 0 |
| `pinned` | `(block) -> bool` leading blocks pinned above the tail | none |
| `fold` | `(dropped_rows: int) -> Fold` marker factory, called with the cumulative total | `None` = prune silently, count still kept |

### `class Viewport(*, spacing=None, pinned=None, fold=None)` (`viewport.py:441`)

Public state: `blocks`, `scroll`, `history_rows` (0 = unlimited),
`dropped_rows`, `fold`, `follow`, `unseen`, `search`, `search_matches`,
`search_index`. `_pinned_rows` is 2, private.

Content:

- `add(block)` — append, mark dirty. Doesn't yank the view; `_rebuild`
  moves the anchor by the growth instead.
- `remove(block) -> bool` — by identity, evicts the cache entry too.
- `clear()` — everything, search included.
- `tail()` — last block or `None`.
- `lines(width)` / `total(width)` — all rows; rebuilds when dirty or the
  width changed.
- `limit_history(rows)` — 0 keeps everything. Pruning is lazy (next
  rebuild) and never drops pinned leading blocks, the fold marker, or the
  tail block. Without a `fold` factory, rows still drop and count.
- `touch()` / `invalidate()` — see cache notes above.

Window and scrolling. `scroll == 0` is the tail (`follow=True`). Scrolled
up, new rows below move the anchor and bump `unseen` instead of sliding
what you're reading. Pruned rows above shift indices but aren't counted
as growth. A width change doesn't hold the anchor at all.

- `visible(width, height) -> list[str]` — exactly `height` rows
  (`height` clamped to ≥ 1). Last row is always blank (the gap above the
  divider). On overflow the pinned head (2 rows) stays put above the tail.
- Scrolling is on the offset itself, same as the composer. `vp.scroll`
  is the rows-back-from-tail int; the methods move it:

  ```python
  vp.scroll.up()          # 1 row into history (amount=1 default)
  vp.scroll.down(3)       # 3 rows toward the tail
  vp.scroll.by(-2)        # signed delta, positive = back into history
  vp.scroll.page.up()     # height - 2 rows back
  vp.scroll.page.down()
  vp.scroll.bottom()      # back to the tail, `unseen` cleared
  ```

  Each takes optional `width`/`height`, falling back to the last
  `visible()` call. With neither, `ValueError`. All clamp through one
  formula.

  The viewport carries the same moves as plain methods for hosts that never
  touch the offset, plus the two that need the block list:

  | Call | What it does |
  |---|---|
  | `vp.page_up()` / `vp.page_down()` | One screenful (`height - 2` rows), same as `vp.scroll.page.*`. |
  | `vp.to_top()` / `vp.to_bottom()` | First row / the tail (`unseen` cleared). |
  | `vp.scroll_to_block(index \| block, align="top")` | Bring a block's first row to `"top"`, `"center"` or `"bottom"` of the scrolling area. Negative indexes count from the end; `False` when the block has no rows (pruned or empty); `ValueError` for an unknown `align`. Pinned rows are frame: `"top"` puts the block directly under them. |
  | `vp.at_bottom` | Whether the tail is on screen. |
  | `vp.unfollow()` / `vp.refollow()` | Stop sticking to the tail (new rows hold the view) / jump back and stick (`follow` on, `unseen` cleared). |

  `follow` is the same flag the tail paints from: it turns itself off when the
  reader scrolls up -- by any of these, by `scroll.up()` or by a mouse wheel
  handler that sets `scroll` -- and back on the moment the window reaches the
  bottom again. That is the whole contract a streaming chat host needs:
  append blocks, gate the paint on `vp.follow`, and read `vp.at_bottom` to
  decide whether to show a "jump to latest" chip.

  Every helper leaves the window mapping in step: `hit_test`, `doc_point` and
  `v.window` answer for what the next `visible()` paints, not for the frame
  before the scroll.

Cells, the pointer, and selection:

- `v.window` (`viewport.py:804`) — read-only tuple with one entry per visible
  row: the transcript row painted there, or `None` for blank padding, the
  footer gap and the spacing between blocks. This is the mapping a mouse
  handler needs; it is kept in step with `visible()`, so a hit test and the
  frame on screen cannot disagree.
- `doc_row(row)` (`viewport.py:814`) — the transcript row painted at visible
  `row`, or `None` when nothing is.
- `doc_point(row, col)` (`viewport.py:827`) — `(doc_row, cell)` for a visible
  cell. `col` is a cell column, so a click past the end of a short line lands
  at the end of that line. Requires a size: `ValueError` when neither
  `visible()` nor `hit_test()` has run at this width/height, the same rule
  `scroll.up()` follows.
- `hit_test(row, col, *, width=None, height=None)` (`viewport.py:849`) —
  `(block, local_row, local_col)` for a visible cell, the block's own
  coordinates so wrapped rows and tall blocks need no arithmetic at the call
  site. `None` for out-of-range coordinates, the footer gap, spacing and the
  blank padding under short content.

  ```python
  block, local_row, local_col = vp.hit_test(mouse_row, mouse_col)
  ```

### `v.selection` — a drag selection (`viewport.py:223`)

A viewport owns one `Selection` (`v.selection`, `viewport.py:489`). `begin`
and `extend_to` take the **visible** coordinates a mouse event carries and
settle them into transcript coordinates immediately, so scrolling afterwards
moves the window under the selection instead of dragging the selection off
its text.

| Member | What it does |
|---|---|
| `begin(row, col) -> bool` | Start at a visible cell; `False` when nothing is there (blank padding, a gap). Raises `ValueError` before any `visible()`. |
| `extend_to(row, col) -> bool` | Drag the far corner; clamps past the ends. `False` before a `begin`. |
| `to(row, col) -> bool` | The same, under the name a drag handler likes. |
| `clear()` | Drop it. |
| `active -> bool` | A click with no drag is not a selection. |
| `anchor` / `cursor -> tuple[int, int] \| None` | The two `(doc_row, cell)` corners, in drag order. |
| `span -> tuple[tuple[int, int], tuple[int, int]] \| None` | `(start, end)` in transcript order, whichever way the drag went. |
| `selected_text() -> str` | Plain, clipboard-ready text. |
| `highlight(rows) -> list[str]` | Style-stack overlay for rows about to be painted (see *Composing highlights* below). |
| `styles` | The `(on, off)` SGR stack; `None` picks the defaults for the terminal's colour mode. |

```python
vp.selection.begin(mouse_row, mouse_col)        # left press
vp.selection.to(mouse_row, mouse_col)           # drag
clipboard.copy_text(vp.selection.selected_text())   # ctrl+shift+c / release
rows = vp.selection.highlight(vp.visible(cols, height))   # before painting
```

`highlight` accepts either `visible(w, h)` or `lines(w)` rows and maps them
itself. A glyph is selected iff its first cell falls inside `[start, end)`,
and the whole glyph then joins the selection, so an edge in the middle of a
two-cell glyph leaves that glyph out entirely: no row changes width and no
glyph is split. The overlay toggles reverse video (`7`/`27`, as
`ansi.mark_matches` does), so the row keeps its own colours.

Rows carry no wrap flag, so `selected_text()` decides the joiner between two
rows geometrically: a different block, a non-consecutive row, a row with room
to spare, or a row ending on box-drawing cells (a fence, a rule) joins with a
newline; a soft wrap joins with nothing, or with the one space the renderer
dropped. A soft-wrapped **code** line whose continuation starts with a short
token can therefore be taken for a newline -- the honest limit of inferring
wrap from geometry.

#### A selection with no viewport — `Selection.for_rows(rows, *, styles=None)`

A pane painted from its own rows -- a markdown reply, a diff, a table -- has no
viewport under it, so there is no window to settle a point through: what is
painted on row `n` is row `n`. `Selection.for_rows` builds the same object over
that list, and `begin`/`extend_to` take the row and cell the click landed on.

```python
rows = ["the quick brown fox", "jumps over the lazy dog"]
sel = Selection.for_rows(rows)
sel.begin(0, 4)         # True
sel.extend_to(1, 9)     # True
sel.selected_text()     # 'quick brown fox\njumps ove'
sel.span                # ((0, 4), (1, 9))
sel.highlight(rows)     # the same rows with the selection lit
```

The highlight keeps the rows at their input width, and the fallback is the same
one a viewport selection uses: reverse video on a colour terminal, underline
under `NO_COLOR` (`'the \x1b[4mquick brown fox\x1b[24m'`). `begin` past the last
row is `False` -- nothing is there -- and the list is read live, so a pane that
reuses one list (`rows[:] = new`) keeps its selection across frames. Rows carry
no wrap flag, so **every** boundary copies as a newline: the one thing a
viewport selection can do that this cannot is tell a soft wrap from a new row.

Selection and search highlights **compose**. Both paint through a style stack
rather than one escape: the layer reads which attributes the row already has
lit at that cell and picks the first stack entry that adds something new.

| Layer | Colour terminal | `NO_COLOR` / `TERM=dumb` |
|---|---|---|
| Selection | reverse video, `bold+underline` where reverse is taken | underline |
| Search match | reverse video, underline where reverse is taken | bold |

So a search hit inside a selection keeps its reverse and the selection turns
bold+underline over it; a selection edge on a row that is already reversed
(diff rows, a title bar) still reads because it lands as underline; and a
match outside a selection is plain reverse. Rows never change width -- the
overlay only inserts escapes, a glyph is covered when its first cell is in the
span, and the match's character offsets are converted to cells first so a wide
glyph in front of a hit cannot shift it.

```python
rows = vp.highlights(vp.visible(cols, height))   # hits first, then the selection
```

`vp.highlights(rows)` is the one call that does both in the order that keeps
both visible; `vp.highlight(rows)` (hits) and `vp.selection.highlight(rows)`
(selection) still work alone, and compose in either order. Override either
stack with `vp.selection.styles = ((on, off), ...)` or `vp.match_styles`,
where each entry is an `(SGR on, SGR off)` pair tried in order. With
`NO_COLOR` the fallback is attribute-only (underline, bold): visible in a
monochrome terminal, and the only part a consumer that strips all SGR loses.

Search:

- `set_search(query, width)` — case-insensitive over `ansi.strip_ansi`
  rows. `search_matches` is `(row, start, end)` spans into the plain row;
  recomputed on every rebuild. Blank query clears.
- `search_next(delta, width, height)` — cycles (`n`/`N`), scrolls the
  match into view, returns it or `None`.
- `highlight(rows)` — marks matches on screen. Only works on the exact list
  last returned by `visible()`; any other length and it hands the rows back
  unchanged. `match_styles` overrides its `(on, off)` stack.
- `highlights(rows)` — `highlight` then `vp.selection.highlight`, so search
  hits and the selection both stay visible.

## `chrome` — frame furniture (`chrome.py`)

Colours from `theme`, widths measured in cells via `ansi`. No product
words in here; you supply those.

| Function | What it does |
|---|---|
| `rule(cols)` | `─` across the full width in `divider_style`, via `ansi.repeat` so cell count is right even in ambiguous-wide terminals. |
| `status_line(*, cols, left, right="")` | Left text clipped (statusline style), right note dim and pinned right, padded to `cols`. If the note doesn't fit beside the left text, the note is dropped and the left side takes the whole row. |
| `centered_pill(label, *, cols, uri=None)` | `" label "` in `tooltip_style`, centred, space-padded to full width. `uri` wraps it in OSC 8. Label clipped to `cols - 2` first. |
| `chip_row(chips, *, cols, hint="", marker="⧉ ")` | Chips joined by two spaces, then the dim hint after three spaces. Two-space left inset, clipped to `cols`. |
| `input_block(text, cursor, *, cols, max_rows, prompt=None, above=(), secret=False, scroll=None)` | Rule, optional prompt label, your `above` rows, composer. Returns `(rows, caret)` with caret inside the block, or `None` when a pinned scroll hides it. |
| `frame(head, foot, *, rows)` | Exactly `rows` rows: head clipped to make room for the foot, blank-filled between. Foot taller than `rows` gets its tail cut. |
| `box(body, cols, *, title=None, right=None, style="round", theme=None)` | `body` rows inside a frame exactly `cols` cells wide. `title` and `right` share the top rule — title first, note pinned to the right end (`╭─ Plan ────── 2/3 ─╮`), either may be omitted and both are `ansi.clip_ellipsis`-clipped. `style` picks the corners: `round` (default), `heavy`, `ascii`, or `none` (drops the frame and returns the body alone). Borders paint in `divider_style`, the title bold (`tag_style`), the note dim. Below three columns it degrades to a rule, the clipped rows, and a rule. |
| `card(body, cols, *, title=None, right=None, style="round", theme=None)` | A `box` with breathing room: one blank row inside each edge and a one-cell body inset. Extra rows, never extra width — still exactly `cols`. |
| `progress(fraction, cols, *, filled="█", empty="░")` | A meter exactly `cols` cells wide (`████░░░░`). `fraction` is out of one and clamps to `0..1`; a NaN reads empty. Laid out with `ansi.repeat`, so a wide glyph still totals `cols`. |
| `spinner(frame, *, reduced=None)` | `SPINNER[frame % len(SPINNER)]`, the ten-frame braille wheel. `reduced=True` holds the first frame still; `None` reads `theme.reduced_motion()` (`VX_REDUCED_MOTION`). |

Constant: `SPINNER`, the ten braille frames (`⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏`).

Typical assembly: `chrome.frame(transcript, chrome.input_block(...)[0], rows=height)` into `canvas.Painter`.

```python
# ╭─ Checks ─────────────────────────── 2/2 ─╮
# │tests 1051 passed                         │
# │ruff + ty clean                           │
# ╰──────────────────────────────────────────╯
chrome.box(["tests 1051 passed", "ruff + ty clean"], 44, title="Checks", right="2/2")
# ████████░░░░░░░░░░░░ 20
chrome.progress(0.4, 20)
chrome.spinner(3)                      # fourth frame; frozen on frame 0 under reduced motion
```
