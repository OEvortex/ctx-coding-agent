# Text, layout, fuzzy, formatting

Source: `ansi.py`, `utility.py`, `layout.py`, `fuzzy.py`, `formatting.py` in
`packages/term/src/ctx/term/`. Pure functions on strings and cell counts.
No terminal, no painting.

```python
from ctx.term import ansi, utility, layout, fuzzy, formatting
```

## `utility` — terminal escape sequences and patterns

`utility.Escape` is the single `StrEnum` for ANSI, CSI, OSC and protocol
sequences used across the package. `utility.Ascii` holds ASCII control
characters. Parameterised values are format templates:

```python
from ctx.term.utility import Ascii, Escape

assert Escape.RESET == "\x1b[0m"
assert Ascii.BEL == "\x07"
assert Escape.HYPERLINK_CLOSE == "\x1b]8;;\x1b\\"
assert Escape.CURSOR_POSITION.format(2, 3) == "\x1b[2;3H"
```

Shared compiled patterns such as `ANSI_RE`, `OSC_RE`, `ANY_ESCAPE_RE`,
`SGR_RE`, `CELL_SIZE_RE`, `CPR_RE`, `DA1_RE`, and `KITTY_CAPS_RE` live in the
same module. `ansi.RESET`, `ansi.BOLD`, `canvas` sync/cursor values and terminal
mode strings all reference this enum.

## `ansi` — widths, clipping, wrapping

### Constants

`RESET` (`\x1b[0m`), `BOLD`, `DIM_OFF` (`\x1b[22m`, turns bold/dim off
without touching colour), `ITALIC`/`ITALIC_OFF`, `UNDERLINE`/
`UNDERLINE_OFF`, `REVERSE`/`REVERSE_OFF`, `TAB_CELLS = 8`.

`style(name)` returns a theme slot by name (`ansi.style("dim_style")`).
`dim()` and `tag()` are `style("dim_style")` and `style("tag_style")`.

### `char_width(ch) -> int` and `width(text) -> int`

`char_width` is the authority, memoized. `width` is what you call on
styled text.

| Code points | Cells |
|---|---|
| ASCII, most other characters | 1 |
| Non-spacing/enclosing marks (`Mn`/`Me`, incl. combining class 0), U+200B/C/D, U+2060, U+20E3 (keycap), U+FEFF, variation selectors, skin tones, Hangul medial/final jamo, tag characters (U+E0000–U+E007F) | 0 |
| Invisible format controls (`Cf`): directional marks, isolates, interlinear annotations | 0 |
| Visible format controls: soft hyphen, Arabic number/sign marks, Syriac abbreviation mark | 1 (or ambiguous policy) |
| East-Asian `W`/`F` | 2 |
| East-Asian `A` (ambiguous: `·`, `─`, `│`, `●`, `→`) | 2 or 1, depending on policy below |

`width()` strips CSI/OSC escapes first, then handles three things
`char_width` alone doesn't: a tab jumps to the next multiple of 8
(`width("a\tb") == 9`), VS16 (U+FE0F) promotes the previous character to
2 cells, and ZWJ (U+200D) glues the next glyph into the current one's
cells. Plain ASCII without tabs takes a `len()` fast path.

```python
ansi.width("hello")  # 5
ansi.width("你好")  # 4
ansi.width("\x1b[1mhi\x1b[0m")  # 2
ansi.strip_ansi("\x1b[1mhi\x1b[0m")  # 'hi'
```

### Ambiguous-width policy

Most terminals draw ambiguous glyphs (`─`, `│`) in one cell. Some draw
them in two, which doubles every rule you print. `ansi.py:236` decides:

1. `set_ambiguous(True/False)` — an explicit pin. Hosts set this
   from `Terminal.probe_ambiguous()`. Pass `None` to unpin.
2. `VX_AMBIGUOUS_WIDTH`: `wide`/`double`/`2`, or `narrow`/`single`/`1`.
3. Locale: first set of `LC_ALL`/`LC_CTYPE`/`LANG` with language
   `ja`/`zh`/`ko` → wide. An `LC_CTYPE=C.UTF-8` that Python's C-locale
   coercion (or `uv run`) injects is skipped when `LANG` is set, so a
   requested-but-uninstalled CJK locale is not misread as narrow.
4. Narrow.

`ambiguous_pinned()` tells you whether 1 or 2 already decided it, so
you know whether a probe is worth running. `ambiguous()` forces a
fresh decision (it re-reads env/locale each call; only `char_width`
results are cached, and pinning clears that cache).

### Clipping, padding, fitting

| Function | What it does |
|---|---|
| `clip(text, limit)` | At most `limit` cells, cut on a unit boundary — never splits a wide glyph, a tab stop, or a ZWJ sequence. If the cut lands inside a style or OSC 8 link, the closer is appended so the rest of the string can't restyle whatever follows. `limit <= 0` → `""`. |
| `ellipsis(text, limit)` | Fits → unchanged. Otherwise the mark is measured (`…` costs 2 cells in an ambiguous-wide terminal): `limit` too narrow → `""`, exact fit → `"…"`, else `clip(text, limit - mark) + "…"`. |
| `trim_start(text, limit)` | The mirror of `ellipsis`: the last `limit` cells with a leading `…`, so a path keeps its file name. Styling or a hyperlink open at the cut is re-opened on the tail. A cut inside a cluster drops the orphaned joiner/mark rather than hanging it after `…`. Fits → unchanged; a limit too narrow for the mark → `""`. |
| `center(text, width)` | Leading spaces so `text` sits in the middle of `width` cells; the trailing cells are the caller's to fill. Text wider than `width` is trimmed, never overflowed. |
| `pad(text, target)` | Spaces to `target` cells. Never clips. |
| `repeat(ch, cells)` | Fill `cells` cells with `ch`: `cells // char_width(ch)` copies plus spaces for the remainder. Use this for rules, not `"─" * cols`. |
| `fit(widths, available, *, minimum=3)` | Shrink columns into `available` cells, widest first. Floors are `min(minimum, width)`; empty columns count as 1. Returns widths, `[]` for none, or `None` when the floors don't fit. |

```python
ansi.clip("\x1b[1mhello world\x1b[0m", 5)  # '\x1b[1mhello\x1b[0m'
ansi.ellipsis("hello world", 8)  # 'hello w…'
ansi.trim_start("src/ctx/term/ansi.py", 12)  # '…erm/ansi.py'
ansi.center("hi", 6)  # '  hi'
ansi.repeat("─", 10)  # 10 glyphs narrow, 5 glyphs + 5 spaces wide-ambiguous
ansi.fit([20, 5, 5], 20)  # [10, 5, 5]
ansi.fit([20, 5], 5)  # None (floors 3+3 > 5)
```

### Wrapping

- `wrap(text, limit)` — word wrap by paragraphs. Empty paragraph → one
  `""` row. SGR state in effect at a break is re-emitted on the next row,
  including rows split out of an over-long word. A word longer than the
  row hard-splits on unit boundaries. `limit <= 0` → `[text]`.
- `hard_wrap(text, limit)` — character-wise, for code and paths. Escapes
  are copied with zero width and never split across rows; each row
  re-opens the SGR still in effect there. Newlines start a new row.
- `wrap_cached` / `hard_wrap_cached` — memoized versions, tuples back,
  treat as read-only. The cache keys on the styled text, so a theme
  change gives different keys, not stale rows.

### Links and highlighting

- `osc8(url, text)` — OSC 8 hyperlink around `text`. URL is sanitized
  (printable, no ESC/backslash); nothing left → `text` returned plain.
- `link_at(text, col)` — destination covering display column `col`, or
  `None`. Columns follow `width()`'s accounting: tabs, ZWJ clusters and
  VS16 promotion land where the terminal paints them.
- `mark_matches(text, spans)` — reverse-video `(start, end)`
  character spans (indices into the escape-stripped text) with SGR 27
  off-switches, so colours around the match survive.

### `markup(text)` (`ansi.py:826`)

`[dim]x[/dim]` → ANSI. Attributes: `bold dim italic underline blink
reverse strike`. Named colours all collapse to the theme's `dim_style`
code — the palettes are monochrome on purpose. `[term-code]` is the
inline-code slot. Unknown tags and unmatched closers pass through
literally. Unclosed openers style to the end of the string.

Hex tags parse: `[#ff0000]x[/#ff0000]` becomes a colour SGR through
`ansi.fg`. A `[color=#…]` tag, with the `=` in it, still comes out literal —
the tag regex has no `=` arm.

### Colour capability (`ansi.fg`, `ansi.bg`, `ansi.colors`)

`colors()` reports the best colour depth the environment advertises:
`1 << 24` when `COLORTERM` is `truecolor`/`24bit` or `TERM` contains
`direct`; `256` for a `256color` TERM or a modern emulator (`kitty`,
`wezterm`, `ghostty`, `alacritty`, `foot`, `vte`, and similar
`TERM_PROGRAM`s); otherwise the basic `16`.

- `fg(color, *, bold=False)` / `bg(color)` emit truecolor, `38;5;N`/`48;5;N`,
  or the nearest of the basic 16 (`30`–`37`/`90`–`97`, `40`–`47`/`100`–`107`).
- Under `NO_COLOR` (or `TERM=dumb`, unless `FORCE_COLOR`/`CLICOLOR_FORCE`
  wins, matching `theme.color_enabled()`) they emit nothing — `fg` keeps a
  bare bold when asked. `style.apply_style` inherits this, so CSS colours
  disappear while bold/underline/italic stay.

## `layout` — flex and grid in cells

Geometry only. You get `Rect`s, you paint into them yourself. `layout.py:28`
exports `Item`, `Rect`, `flex`, `column`, `row`, `grid`,
`grid_tracks`.

```python
layout.row([2, layout.Item(2, grow=1)], 10, gap=1)
# [Rect(x=0, y=0, width=2, height=1), Rect(x=3, y=0, width=7, height=1)]
layout.grid_tracks("10ch 1fr 2fr", 40)  # [10, 10, 20]
```

### `Rect(x=0, y=0, width=0, height=0)` (frozen)

`right`/`bottom` properties. `inset(*, x=0, y=0)` shrinks from both
sides, clamped at 0.

### `Item` (frozen, `layout.py:56`)

| Field | Default | Notes |
|---|---|---|
| `width`, `height` | `0` | Natural size. |
| `grow` | `0.0` | Free space shared in this proportion. |
| `shrink` | `1.0` | Shrink weight is `shrink × base size`. |
| `basis` | `None` | Flex base; `None` means width (row) or height (column). |
| `min_width` | `0` | Floor on the **main axis, both directions**. In a column it floors the height — `column([Item(height=1, min_width=3), Item(height=5)], 10, height=4)` gives the first item height 3. |
| `max_width` | `None` | Horizontal only. Column heights are unbounded. |
| `order` | `0` | Placement order. Rects still come back in input order. |
| `col_start`, `col_end`, `row_start`, `row_end` | `None` | 1-based grid lines. Span is `end − start` when both set. |
| `col_span`, `row_span` | `1` | Grid spans when no end line. |

Plain ints work anywhere an `Item` does, and convert to
`Item(width=int, height=1)`. In a row that's the item's width. In a
column it's the cross-axis width (invisible under the default `stretch`)
with height 1 — `column([2, 3], 10, gap=1)` gives two height-1
full-width rects. Use `Item(height=…)` for columns.

### Flex

```python
row(items, width, *, gap=0, row_gap=None, justify="flex-start",
         align="stretch", wrap=False) -> list[Rect]
column(items, width, *, height=None, gap=0, justify="flex-start",
            align="stretch") -> list[Rect]
flex(items, width, height=None, *, direction="row", gap=0, row_gap=None,
     column_gap=None, justify="flex-start", align="stretch", wrap=False) -> list[Rect]
```

- `row`: left to right in `width`. `wrap=True` sends overflowing
  items (measured at basis size, before grow/shrink) to a new line,
  `row_gap` rows apart (`row_gap=None` → use `gap`). Line height is the
  tallest item on it; `stretch` (the default `align`) makes every item
  that tall.
- `column`: top to bottom, `width` wide. `height=None` → exactly as
  tall as the items plus gaps. `align` is horizontal here.
- `flex`: `direction` is `row`, `row-reverse`, `column`, or
  `column-reverse`. Anything else raises `ValueError`. Reversals return
  rects in input order.
- Distribution is CSS-like: grow by `grow`, shrink by `shrink × base`,
  bounded by min/max, capped items leave the pool each round. Then
  `justify` spreads what's left.

Vocabulary:

| Parameter | Values |
|---|---|
| `justify` | `flex-start`/`start`/`left`, `flex-end`/`end`/`right`, `center`, `space-between`, `space-around`, `space-evenly`. Unknown → `flex-start`. |
| `align` | `stretch`, `flex-start`/`start`/`top`/`left`, `flex-end`/`end`/`bottom`/`right`, `center`, `baseline` (= `flex-start`). Unknown → `stretch`. |

### `grid_tracks(template, width, *, gap=0, auto_widths=None) -> list[int]`

Fixed and percent tracks take cells first. `fr` tracks, and `auto`
tracks with no measurement in `auto_widths`, share the rest.

| Token | Meaning |
|---|---|
| `10ch`, `10px`, `10` | 10 cells |
| `2em`, `2rem` | 4 cells (horizontal em = 2 cells in this module) |
| `50%` | half of `width` |
| `1fr`, `2fr` | weighted share of the remainder |
| `auto` | `auto_widths[i]` if given, else a weight-1 flex track |
| `repeat(3, 1fr)` | expanded 3 times |
| `repeat(auto-fill, 8ch)` | `max(1, (width + gap) // (fixed + gap))` copies, `fixed` = first fixed inner token, 0 if none |
| `minmax(5ch, 12ch)` | the **max** bound only: `12` |

### `grid(items, width, *, columns=1, gap=0, row_gap=None, column_gap=None, align_items="stretch", justify_items=None) -> list[Rect]`

`columns` is a template string, a count (equal `1fr` tracks), or explicit
widths (read as `ch`). Items auto-place in row order, `order` honoured,
explicit `col_start`/`row_start` and spans honoured. An `auto` track
measures the single-column items in it; spanning items contribute
`ceil(width / span)`. Rows are as tall as their tallest item.
`justify_items` defaults to `align_items`. Non-stretch items keep their
own size (0 = fill) aligned in the cell.

### `measure(text) -> int` (`layout.py:711`)

The natural width of a thing in cells: the widest line, measured with
`ansi.width`, so escapes and two-cell glyphs count correctly. `""` is 0.

```python
layout.measure("日本語")  # 6
layout.measure("a\nbbbb\ncc")  # 4
```

### `split(cols, tracks, *, gap=0, y=0, height=1) -> list[tuple[str, Rect]]` (`layout.py:796`)

One row cut into named tracks, left to right. A track is `(name, width)`;
entries may be bare widths (named by index).

| Track | Cells |
|---|---|
| `30`, `"30ch"`, `"30px"` | 30 |
| `"50%"` | half of what the earlier tracks left |
| `None`, `"fill"` | whatever is left, split evenly among fill tracks |

Percentages all resolve against the space remaining after the fixed tracks,
so `50%` next to a `30` at 80 columns is 25 and not 40. Anything awkward
degrades instead of raising: a track wider than the window is clipped,
percentages summing past 100% are scaled to fit, `"0%"` is zero cells, and
the widths plus gaps add up to exactly `cols` whenever a fill track is
present.

```python
layout.split(80, [("a", 30), ("b", "50%"), ("c", None)])
# [('a', Rect(x=0, y=0, width=30, height=1)),
#  ('b', Rect(x=30, y=0, width=25, height=1)),
#  ('c', Rect(x=55, y=0, width=25, height=1))]
```

The same three tracks at every width a real terminal is seen at — `a` is a
fixed 30, `b` is half of what is left, `c` fills:

| cols | `a` | `b` | `c` |
| ---: | --- | --- | --- |
| 80 | 0 + 30 | 30 + 25 | 55 + 25 |
| 40 | 0 + 30 | 30 + 5 | 35 + 5 |
| 20 | 0 + 20 | 20 + 0 | 20 + 0 |
| 1 | 0 + 1 | 1 + 0 | 1 + 0 |

At 40 the fixed track still wins its 30 and the two flexible columns share
the 10 left over; below that there is nothing to share, the fixed track is
clipped to the window, and every track still starts inside the frame. No
width ever sums past 80/40/20/1.

### `modal(base, modal, *, cols=None, rows=None, x=None, y=None, width=None, height=None, opaque=True) -> list[Layer]` (`layout.py:833`)

The `canvas.compose` input for a modal over a full-screen base: the base as a
layer at `0,0` the size of the frame, the modal centred on it (anchored to
the top-left corner when it is too big to centre). `cols`/`rows` default to
the base's own size, `width`/`height` to the modal's `measure` and its row
count.

```python
base = [
    "The build finished in 12s. 三つのテストが失敗しました。",
    "  ✓ distilled 1,204 files",
    "  ✗ 日本語のログ行はここに続きます、とても長い行",
    "Ask: should I retry?",
    "",
    "又、別の質問があります。",
]
modal = [
    "╭─ confirm ──────────╮",
    "│ 重试失败的构建？   │",
    "│  [y] yes   [n] no  │",
    "╰────────────────────╯",
]
print("\n".join(canvas.compose(layout.modal(base, modal))))
```

```text
The build finished in 12s. 三つのテストが失敗しました。
  ✓ distilled 1,╭─ confirm ──────────╮
  ✗ 日本語のログ│ 重试失败的构建？   │ても長い行
Ask: should I re│  [y] yes   [n] no  │
                ╰────────────────────╯
又、別の質問があります。
```

The modal's blanks clear what they cover — the box is opaque by default —
and the CJK rows underneath are cut on glyph boundaries. See
[painting.md](painting.md#canvascompose--layers-canvaspy230) for what
composition does at the edges, and for `opaque=False`.

## `fuzzy` (`fuzzy.py`)

Subsequence matching ported from pi-mono, scores flipped so higher wins.

`match(query, text) -> (score, positions)`. Case-insensitive.
Empty query → `(1.0, [])`. Not a subsequence → `(0.0, ())` (`NO_MATCH`).
A contiguous substring is tried first — greedy walking anchors
`"claude-opus-5"` on the `c` in *anthropic* and never reaches the real
run. Scoring: consecutive steps pay +5 and escalating, a match starting
at a word boundary (`-_./:` or space before it, or position 0) pays +10,
gaps cost 2/cell, late positions 0.1/cell. Covering exactly one token
pays +100, where token edges are only whitespace, `/`, `:` — a `-`/`.`/
`_` continues an identifier, so `"claude-opus-5"` inside
`"claude-opus-5-fast"` gets no bonus.

```python
fuzzy.match("opus", "anthropic/claude-opus-5")  # (32.6, (17, 18, 19, 20))
```

`filter(items, query, get_text)` splits the query on whitespace
and `/`, every token must match, scores sum, sort is descending with
ties keeping input order. Empty query → `list(items)` unchanged.

`menu.Picker` filters on each option's label and description — tags aren't searched.

## `formatting` (`formatting.py`)

Pure, I/O-free, colour-free. Words are measured in cells with `ansi.width`,
so a helper that shortens a CJK string shortens what the terminal draws.

| Function | Reads as | Notes |
|---|---|---|
| `format_tokens(n)` | `"940"`, `"1k"`, `"1.5k"`, `"33k"`, `"1M"`, `"1.1M"` | 1024-based, one decimal, trailing `.0` dropped. |
| `bytes(n, *, suffix="B")` | `"0 B"`, `"940 B"`, `"1 KB"`, `"1.5 KB"`, `"2.4 MB"` | Same ladder as `format_tokens`, but spelled `KB`/`MB`/`GB`/`TB`. A negative keeps its sign. |
| `duration(seconds)` | `"0.4s"`, `"9.9s"`, `"12s"`, `"1m 23s"`, `"2h 05m"`, `"3d 4h"` | Under ten seconds keeps one decimal; above that, whole units. Seconds unpadded (`1m 5s`), minutes inside an hour zero-padded (`2h 05m`). Negatives and `0` read `"0s"`. |
| `percent(fraction, digits=0)` | `"42%"`, `"42.3%"` | Out of one. Negatives clamp to `0%`; above one is kept (`150%`); `inf` → `100%`, `nan` → `0%`. |
| `relative_time(then, now)` | `"now"`, `"5m ago"`, `"in 2h"` | Epoch seconds. Under a second either way is `"now"`; units floor (`119s` → `1m`); past ends `" ago"`, future starts `"in "`. |
| `ordinal(n)` | `"1st"`, `"2nd"`, `"3rd"`, `"4th"` | Last-two-digits rule, so `11th`–`13th` are right. A negative keeps its sign. |
| `plural(n, word, plural_word=None)` | `"turn"` / `"turns"` | Noun only. `n == 1` keeps `word`; otherwise `plural_word`, or a regular plural (`-y` → `-ies`, `s`/`x`/`z`/`ch`/`sh` → `-es`). Irregulars must be passed. |
| `count(n, word, plural_word=None)` | `"0 lines"`, `"1 line"`, `"1000 tokens"` | `plural` with the number in front; a whole number drops its `.0`. |
| `shorten_path(path, width, home=None)` | `"~/…/term"`, `"…/code.py"` | At most `width` cells, most-specific end kept: `~` first, then leading segments behind `…/`, then the tail behind `…`. Never splits a wide glyph or ZWJ cluster; `width <= 0` → `""`; a `width` narrower than the measured `…` → `""`. |
| `truncate_words(text, width)` | `"the quick…"` | Cuts between words to `width` cells, with the measured ellipsis cost (two cells in ambiguous-wide terminals); an over-wide first word is clipped inside itself. |

`plain_line(text)` — one line of markdown flattened to its words: code-span
contents kept, other `*`/`_` markers stripped. A line with no `*`, `_`, or
backtick is returned as-is.
