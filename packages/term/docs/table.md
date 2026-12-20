# table: rows of cells that fit the pane

Source: `table.py` in `packages/term/src/ctx/term/`. A list of rows in, styled
terminal rows out -- for tool output that is already tabular (`docker ps`, a
pytest summary, any listing). Every cell is measured with `ctx.term.ansi`, so
a CJK glyph or an emoji takes the two cells the terminal gives it and a tab
takes the cells it really advances.

```python
from ctx.term import table
```

| Symbol | What it is |
|---|---|
| `render(rows, cols, *, headers=False, align="l", style="light", theme=None)` | Rows for the table, at most `cols` cells wide. `[]` for no rows. |
| `STYLES` | `("light", "heavy", "ascii", "none")`. |

## A table at its natural width

```python
rows = [
    ["CONTAINER", "IMAGE", "STATUS", "PORTS"],
    ["vtx-web", "ghcr.io/vortex/web:1.4", "Up 3 hours", "127.0.0.1:8000"],
    ["vtx-db", "postgres:16", "Up 3 hours", "5432"],
    ["vtx-cache", "redis:7", "Exited (0)", "-"],
]
table.render(rows, 60, headers=True, align="lllr")
```

```
CONTAINER│IMAGE                 │STATUS    │         PORTS
─────────┼──────────────────────┼──────────┼──────────────
vtx-web  │ghcr.io/vortex/web:1.4│Up 3 hours│127.0.0.1:8000
vtx-db   │postgres:16           │Up 3 hours│          5432
vtx-cache│redis:7               │Exited (0)│             -
```

No column grows past its natural width, so a narrow table stays narrow: the
same call at `cols=200` renders the same 60 cells. `headers` paints the first
row bold and draws a rule under it; without it there is no rule and no bold.

## The same table narrowed

```python
table.render(rows, 34, headers=True, align="lllr")
```

```
CONT…│IMAGE       │STATUS│   PORTS
─────┼────────────┼──────┼────────
vtx-…│ghcr.io/vor…│Up 3 …│127.0.0…
vtx-…│postgres:16 │Up 3 …│    5432
vtx-…│redis:7     │Exite…│       -
```

Columns give up cells in proportion to their natural width, so the wide image
column keeps more cells than the narrow status one. Every column keeps at
least one cell plus one separator; a cell that no longer fits is cut and ends
in `…`. The cut is made with `ansi.clip`, on a glyph boundary: a two-cell
glyph is never left half-painted, and a cut row measures what it claims.

When even one cell per column plus its separator does not fit in `cols`, the
trailing columns are dropped rather than the row overflowing. `cols=1` paints
the first column at one cell (a one-cell column of an over-long cell is just
`…`) and does not raise.

## Alignment

`align` is one of `l`, `r`, `c` per column (`left`, `right`, `center` are
accepted too), as a string of letters or as a sequence. A spec shorter than
the table cycles:

```python
table.render(rows, 34, headers=True, align="lrl")   # left, right, left, right
```

Numbers belong on the right: a wide count column right-aligned keeps the
digits in one place. An unknown letter raises `ValueError` rather than
silently left-aligning.

## Styles

| `style` | vertical | rule | junction |
|---|---|---|---|
| `light` (default) | `│` | `─` | `┼` |
| `heavy` | `┃` | `━` | `╋` |
| `ascii` | `\|` | `-` | `+` |
| `none` | ` ` | none | none |

```
CON…|IMAGE      |STAT…|  PORTS
----+-----------+-----+-------
vtx…|ghcr.io/vo…|Up 3…|127.0.…
```

`none` draws a plain aligned grid with a single space between columns and no
header rule, and drops trailing padding so no row carries invisible cells:

```
name       ms
pytest -q 812
ruff       41
```

Separators and the header rule paint in the theme's `divider_style`, header
cells in `tag_style`, body cells unstyled. Pass `theme=` to paint against a
different palette than the active one.

Box-drawing glyphs are East-Asian-Ambiguous: one cell in most terminals, two
in one set to draw them wide. The separator's width is measured with
`ansi.width`, and the rule is built with `ansi.repeat`, so the row still fits
its `cols` on both kinds of terminal.

## Untrusted cells

Cells may come straight from tool stdout, so each one goes through
`ansi.sanitize_line` before it is measured:

- an SGR colour or an OSC 8 hyperlink survives -- it only styles or links;
- any other escape (`ESC [ 2J`, a window title) is dropped;
- a newline becomes nothing, so a cell cannot split its row;
- a tab is expanded to the spaces it would advance, because a tab measured
  from the cell's start would widen the row by a different amount once the
  cell sits mid-row;
- a cell with its own colour ends in `ansi.RESET`, so an unbalanced SGR can
  never colour the next column.

Non-string cells are rendered with `str()` (a `None` cell as empty), so a
row parsed from JSON or a list of numbers needs no conversion first.

## Table vs. genui's `Table`

`genui`'s `Table(columns, rows)` component wraps a long cell onto extra rows
inside the widget and reads cell text as markup; it exists to paint a page a
model wrote. `table.render` is the honest text renderer: one cell is one
row, an over-long cell is cut with `…` instead of growing the table, and no
cell is interpreted as markup. Reach for `table` when the data is yours and
the pane is narrow.
