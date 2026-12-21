# diff: unified, card and split rows

Source: `diff.py` in `packages/term/src/ctx/term/`. Two texts (or a unified
patch) in, rows out. The line diff is this module's own, and it paints the rows
`difflib` would have picked for the same two files: rows no alignment can
reshuffle are trimmed off each end, a pair of inputs whose alignment has only
one possible answer is read off in a single pass, and only a genuinely ambiguous
repeat reaches a leftmost-longest search -- `difflib`'s own recursion, because
that is the shape this module has always painted -- under a cap of candidate
pairs, past which it keeps the runs it has proved and the rest of the text
paints as one replace. `ctx.term.ansi` measures every cell, `ctx.term.theme`
colours.

```python
from ctx.term import diff
```

| Symbol | What it is |
|---|---|
| `render(old, new, cols, *, path=None, style="unified", context=3, emphasis=False, styles=None)` | Rows for the change from `old` to `new`. `[]` when nothing changed. |
| `render_patch(patch, cols, *, style="unified", context=3, emphasis=False, styles=None)` | Rows for a unified diff, exactly what `git diff` emits. Handles several files, renames, binary stubs. |
| `render_rows(rows, cols, *, path=None, style="unified", styles=None, emphasis=False)` | Rows for a diff a host already holds line by line, as `(op, number, text)` triples. |
| `STYLES` | `("unified", "card", "split", "soft", "bar")`. |
| `DEFAULT_CONTEXT` | `3`. |
| `ADDED_TINT`, `REMOVED_TINT` | The two `soft`/`card` background tints used when the active theme leaves `diff_added_bg_style`/`diff_removed_bg_style` empty. |

`cols` is the full width the rows are painted into. `context` is how many
unchanged rows show either side of a change; the rest fold into a
`··· N unchanged lines` row above, between and below the hunks.

## The styles

All five styles share that one line diff and differ only in the frame painted
around it: `unified`, `card` and `split` are the same rows arranged three ways
-- one column, one box per file, and old beside new -- while `soft` and `bar`
are two variants of `unified` that also mark each changed row, for a host whose
`/diff` command offers more than one look.

### `unified` — one column

```
  ± src/viewport.py
      ··· 1 line unchanged
  2 │
  3 │
  4 │  def rebuild(self, width):
  5 │-     self._rows = rows
  5 │+     if self.scroll > 0:
  6 │+         self.scroll = max(0, self.scroll + len(rows) -
    │↪         len(self._rows))
  6 │      self._width = width
  7 │      return self
```

`render(old, new, 64, path="src/viewport.py")`. The gutter is one number
column as wide as the largest number in the diff, sized per file. A removal
shows its old number, an addition its new one. A row too long for the column
wraps: the number prints once, the continuation rows carry `↪` instead of a
marker, and a two-cell glyph is never cut in half.

A second hunk adds `@@ -a,b +c,d @@` range rows; a single-hunk diff prints
none, because there is nothing to disambiguate.

### `card` — the same rows in a box

```
  ╭─ ± src/viewport.py ────────────────────────────────────────╮
  │ · │ 1 line unchanged                                       │
  │ 2 │                                                        │
  │ 3 │                                                        │
  │ 4 │   def rebuild(self, width):                            │
  │ 5 │ -     self._rows = rows                                │
  │ 5 │ +     if self.scroll > 0:                              │
  │ 6 │ +         self.scroll = max(0, self.scroll + len(rows) │
  │   │ ↪         - len(self._rows))                           │
  │ 6 │       self._width = width                              │
  │ 7 │       return self                                      │
  ╰────────────────────────────────────────────────────────────╯
```

`style="card"`. Every row — border, fold and body — is exactly `cols` wide.
Changed rows carry the soft tint behind their text.

### `split` — old | new

```
  ── ± src/viewport.py ─────────────────────────────────────────
                       ··· 1 line unchanged
  2                             │ 2
  3                             │ 3
  4   def rebuild(self, width): │ 4   def rebuild(self, width):
  5 -     self._rows = rows     │ 5 +     if self.scroll > 0:
                                │ 6 +         self.scroll =
                                │   ↪         max(0,
                                │   ↪         self.scroll +
                                │   ↪         len(rows) -
                                │   ↪         len(self._rows))
  6       self._width = width   │ 7       self._width = width
  7       return self           │ 8       return self
```

`style="split"`. Each side keeps its own line numbers; a change group pairs
removals with additions row by row, and a side with nothing to show is blank
padding. Long lines wrap inside their column.

### `soft` — a tint behind each changed row

```
  ── ± src/viewport.py ─────────────────────────────────────────
   4 │       def rebuild(self, width):
   5 │ -         self._rows = rows
   5 │ +         if self.scroll > 0:
   6 │ +             self.scroll = max(0, self.scroll +
     │ ↪             len(rows) - len(self._rows))
  ·· │ 12 lines unchanged
  19 │ +         self.scroll = 0
```

`style="soft"`. A changed row's whole column is painted with its added or
removed tint out to the row's width, so a short line still reads as a block;
an unchanged row keeps the plain column. The marking cell before the sign is
always spent, so context and changed rows line up.

### `bar` — a one-cell accent

```
  ── ± src/viewport.py ─────────────────────────────────────────
   4 │       def rebuild(self, width):
   5 │▎-         self._rows = rows
   5 │▎+         if self.scroll > 0:
   6 │▎+             self.scroll = max(0, self.scroll +
     │▎↪             len(rows) - len(self._rows))
  ·· │ 12 lines unchanged
  19 │▎+         self.scroll = 0
```

`style="bar"`. A `▎` accent in the row's colour spends one cell before the
sign on a changed row and a blank on an unchanged one, so the text column is
one cell narrower than `unified` -- never wider than `cols`. Both marking
styles also rule the header (`── ± path ──…`) instead of the bare `± path`
label, because a row painted edge to edge wants the rule.

## A diff the host already holds

```python
diff.render_rows(
    [(" ", 7, "context"), ("~", 42, ""), ("-", 50, "gone"), ("+", 50, "here")],
    48,
    path="src/x.py",
)
```

```
  ± src/x.py
   7 │  context
       ··· 42 lines unchanged
  50 │- gone
  50 │+ here
```

`render_rows` is for a caller that never had old and new text to compare -- a
tool result that arrives as parsed rows, or a patch still being written. Each
row is an `(op, number, text)` triple: `op` is `" "`, `"+"` or `"-"` for a
content row, or `"~"` for a run of unchanged rows the host has already folded,
whose `number` is then the count of hidden lines. A content row's `number` is
its line in the old file for a removal and in the new one otherwise; a **blank
number paints a blank gutter**, which is how a streaming preview draws a row
before its line number is known:

```
  ± draft.py
    │- old line without a number
    │+ new line without a number
```

The rows are a window, not a patch: no `@@ -a,b +c,d @@` labels are painted,
because the host's slice is not the file's hunk. Every style works on it;
`soft` and `bar` take the same `rows` and mark them like any other diff.

## A patch instead of two texts

```python
diff.render_patch(patch_text, 48)
```

```
  ± src/x.py
  1 │  import os
  2 │- x = 1
  2 │+ x = 2
  ± bin.dat · binary
```

The parser reads `diff --git`, `---`/`+++`, `rename to`/`copy to`, the `@@`
rows and `Binary files … differ`. It trusts the `@@` counts to know where a
hunk ends, so a removed line that reads `-- x` (written `--- x` in the patch)
stays content instead of being mistaken for a file header. `context` narrows
a hunk the patch already folded, and the fold counts come from the range
arithmetic of the `@@` rows themselves, so nothing has to see the whole file.

## Guarantees

- **No raw control bytes.** Each file line goes through
  `ansi.sanitize_text`, so an `ESC[2J` or an OSC title in a file cannot reach
  the terminal. A tab expands to the next 8-cell stop; trailing whitespace is
  dropped. Two texts are compared after this cleanup, so a whitespace-only
  difference paints nothing.
- **Cell-accurate.** `ansi.width`/`ansi.clip`/`ansi.hard_wrap` decide every
  cut. No row passes `cols` once the gutter leaves eight cells for text;
  narrower than that the text column shrinks to one cell rather than overflow.
- **No colour, no escapes.** `NO_COLOR`/`TERM=dumb` empty every slot the
  theme exposes, and the module's own reset and tints follow the same switch.
- **Binary is a word, not a dump.** A NUL byte on either side paints
  `± path · binary`.
- **Emphasis is opt-in.** `emphasis=True` reverses the words that actually
  changed between paired `-`/`+` rows; a rewritten line is left alone. Off by
  default, because a transcript diff is usually read, not studied.

## Styling

`styles=` overrides any slot for one call: `added`, `removed`,
`added_marker`, `removed_marker`, `context`, `muted`, `border`, `added_bg`,
`removed_bg`, `reset`. Unknown keys raise `ValueError` so a typo does not
paint silently.

The defaults come from the active theme: `diff_added_style`,
`diff_removed_style`, `diff_added_marker_style`, `diff_removed_marker_style`,
`diff_ctx_style`, `dim_style` (`muted`) and `divider_style` (`border`). The
`soft`/`card` tints come from `diff_added_bg_style`/`diff_removed_bg_style`,
the `bar` accent from `diff_added_marker_style`/`diff_removed_marker_style`,
and the number column from `diff_gutter_style`.

## Parity with `ctx.code.tui.blocks.diff`

The transcript's own diff block is the oracle for the `unified` and `card`
shapes: `packages/term/tests/test_diff.py` renders the same content rows
through both and compares. Where they differ, on purpose:

| The block today | Here |
|---|---|
| Card body rows are one cell wider than the box border it draws | Every card row is exactly `cols` |
| Split columns never shrink below 20 cells, so the row overflows a 40-column terminal by 5 | Columns shrink to fit `cols` |
| Tabs are left for the terminal to interpret | Tabs expand to the next 8-cell stop |
| Content colour escapes are stripped entirely | `ansi.sanitize_text` keeps SGR/OSC-8 and drops every other sequence |
| Box border painted with `dim_style` | Painted with `divider_style` (`border`), overridable |
| No `@@` rows, no file ranges | `@@ -a,b +c,d @@` when a file has more than one hunk |
| Caller assembles `(op, number, text)` rows itself | `render`/`render_patch` compute them |

## Theme slots

`Theme` carries the three diff slots this module reads — `diff_added_bg_style`,
`diff_removed_bg_style` and `diff_gutter_style` (see
[painting.md](painting.md#theme)). All three default to `""`,
meaning "no opinion": the tints fall back to `ADDED_TINT`/`REMOVED_TINT` and
the number column to `dim_style`, so a hand-built `Theme(...)` written before
the slots existed paints the same bytes. The built-ins set explicit values
(vx-dark keeps the dark tints, vx-light gets pale ones). A theme that sets
`diff_gutter_style` equal to `dim_style` also keeps the old bytes, because the
renderer only emits the gutter escape when the two differ. `styles=` still
overrides every slot for one call.

## See also

- [text-and-layout.md](text-and-layout.md) — `ansi` widths, wrapping, clipping.
- [painting.md](painting.md) — `Painter` and the theme slots.
