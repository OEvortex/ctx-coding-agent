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
| `render(rows, cols, *, headers=False, align="l", style="light", theme=None, wrap=True)` | Rows for the table, at most `cols` cells wide. `[]` for no rows. |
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
CONTA│IMAGE       │STATUS│   PORTS
INER │            │      │        
─────┼────────────┼──────┼────────
vtx-w│ghcr.io/vort│Up 3  │127.0.0.
eb   │ex/web:1.4  │hours │  1:8000
vtx-d│postgres:16 │Up 3  │    5432
b    │            │hours │        
vtx-c│redis:7     │Exited│       -
ache │            │(0)   │        
```

Columns give up cells in proportion to their natural width, so the wide image
column keeps more cells than the narrow status one. A shrunk cell **wraps**
its text at word boundaries over as many lines as it needs, a word wider than
its column is hard-split between glyphs (as prose is), and the cells beside a
taller one are padded at the top, so the row grows taller instead of losing
text. The header rule still sits directly under the header row, and a shrunk
table is exactly `cols` cells wide on every row.

A two-cell glyph cannot fit a one-cell column, so that is the one place
wrapping cannot help: the cell is cut with a trailing `…` on a glyph boundary
(`ansi.clip`), never left half-painted.

A newline inside a cell is a hard line break:

```python
table.render([["first\nsecond", "42"]], 30)
# 'first │42'
# 'second│  '
```

### Turn wrapping off

```python
table.render(rows, 34, headers=True, align="lllr", wrap=False)
```

```
CONT…│IMAGE       │STATUS│   PORTS
─────┼────────────┼──────┼────────
vtx-…│ghcr.io/vor…│Up 3 …│127.0.0…
vtx-…│postgres:16 │Up 3 …│    5432
vtx-…│redis:7     │Exite…│       -
```

`wrap=False` keeps one line per cell and cuts anything that no longer fits
with `…`: right for dense numeric listings and machine output, where a taller
row costs more than the tail of a cell.

When even one cell per column plus its separator does not fit in `cols`, the
trailing columns are dropped rather than the row overflowing. `cols=1` paints
the first column at one cell, one wrapped line per row, and does not raise.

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
CONTA IMAGE        STATUS    PORTS
INER                              
vtx-w ghcr.io/vort Up 3   127.0.0.
eb    ex/web:1.4   hours    1:8000
vtx-d postgres:16  Up 3       5432
b                  hours
vtx-c redis:7      Exited        -
ache               (0)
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
`ansi.sanitize_text` before it is measured:

- an SGR colour or an OSC 8 hyperlink survives -- it only styles or links;
- any other escape (`ESC [ 2J`, a window title) is dropped;
- a newline is a hard line break; a `\r` becomes nothing;
- a tab is expanded to the spaces it would advance, because a tab measured
  from the cell's start would widen the row by a different amount once the
  cell sits mid-row;
- a cell with its own colour ends in `ansi.RESET`, so an unbalanced SGR can
  never colour the next column.

Non-string cells are rendered with `str()` (a `None` cell as empty), so a
row parsed from JSON or a list of numbers needs no conversion first.

## Table vs. genui's `Table`

`genui`'s `Table(columns, rows)` component reads cell text as markup; it
exists to paint a page a model wrote. `table.render` is the honest text
renderer: no cell is interpreted as markup, and a shrunk cell wraps as plain
text (a token it cannot break is hard-split, a glyph too wide for a one-cell
column is cut with `…`) rather than being styled. Reach for `table` when the data is yours and
the pane is narrow.
