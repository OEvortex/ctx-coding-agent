# Chrome widgets: tabs, tree, log, sparkline, digits

Source: `packages/term/src/ctx/term/chrome.py`. Every widget paints rows you
can drop straight into a `canvas.Painter` frame: `tabs`, `Tree.rows` and
`Log.rows` return a `list[str]`, `sparkline` returns one row, `digits` returns
one or three. Each row is measured in cells by `ansi`, clipped with
`ansi.clip_ellipsis` (so a wide glyph is never cut in half) and padded, so it
is exactly `cols` cells -- nothing a caller paints here can wrap.

Every sample below is real output at the width named in the caption; the rows
are shown right-trimmed because trailing pad cells are invisible.

| I want to paint | Use |
|---|---|
| a pane switcher / tab bar | `chrome.tabs` |
| a file tree, a JSON tree, a call graph | `chrome.Tree` |
| streamed tool output, a log tail, build output | `chrome.Log` |
| one number over time (tokens/s, latency, queue depth) | `chrome.sparkline` |
| a big counter, a clock, a session total | `chrome.digits` |
| a static panel, a meter, a spinner | `chrome.box`/`card`/`progress`/`spinner` ([widgets.md](widgets.md)) |

```python
from ctx.term import chrome

row = chrome.tabs(["plan", "write", "tests"], 1, cols)
pane = chrome.Log(rows=body_height, max_lines=2000)
tree = chrome.Tree([("src", [("main.py", [])]), ("README.md", [])])
```

## Tabs -- `tabs(labels, active, cols, *, style="line", theme=None)`

Labels render as ` label ` and join with two spaces. The active tab paints in
`selected_completion_style` (bold), the rest dim, and the overflow notes in
`statusline_style`.

**When the labels do not fit** the strip becomes a window around the active
tab: tabs *after* it are added first (a tab bar follows the selection), then
tabs before it, until the row is full. Each side that lost tabs carries a `+N`
note, so `+3 review ship archive` says three tabs sit to the left. The active
tab is never scrolled out of view; a label wider than the whole strip is
clipped, and the `+N` notes are dropped before the active label loses cells.

`style` picks the decoration:

| style | rows | look |
|---|---|---|
| `line` (default) | 2 | label row, then a divider with a heavy bar under the active tab |
| `plain` | 1 | the label row alone |
| `box` | 3 | the strip inside a rounded frame |

Sixty cells, six tabs, first active -- `line`:

```text
 plan    write    tests    review    ship    archive
━━━━━━──────────────────────────────────────────────────────
```

Thirty-two cells with `active=3`; the strip scrolled so `review` is leftmost
and three tabs are counted off its left edge:

```text
+3   review    ship    archive
────━━━━━━━━────────────────────
```

Twenty cells with `active=4` -- hidden tabs on both sides:

```text
+4   ship   +1
────━━━━━━──────────
```

A strip too narrow for anything but the active tab, at one and two cells
(one row each, then the underline row):

```text
…
━
```

```text
 …
━━
```

CJK labels measure as cells, not characters (24 cells, `active=1`):

```text
+1   日志    构建   +1
────━━━━━━──────────────
```

A label wider than the strip is clipped; the underline then spans the row:

```text
 a label wider than…
━━━━━━━━━━━━━━━━━━━━
```

The other two styles over the same first four labels:

```text
 plan    write    tests    review
```

```text
╭────────────────────────────────╮
│+1   write    tests    review   │
╰────────────────────────────────╯
```

Below three columns `box` falls back to the plain row, and `tabs([], 0, n)`
is one blank row, so a caller can always paint `rows[0]`.

## Tree -- `Tree(nodes)` and `rows(cols, *, expand=None, cursor=None, guides="unicode")`

Build from `(label, children)` tuples -- `children` may be omitted, a third
item sets the initial fold state -- or from any object with `label`, optional
`children` and optional `expanded`.

```python
tree = chrome.Tree([("src", [("ctx", [("term", [])]), "main.py"]), "README.md"])
tree.toggle(1)              # close "ctx"
tree.rows(cols, cursor=2)   # style the row for node 2
tree.flatten()              # [("src", 0, False), ("src/main.py", 1, True), ...]
tree.index_at(row)          # hit testing: visible row -> node index
```

**Node indices are pre-order over every node, hidden ones included.** That is
what keeps the cursor and `index_at` stable: closing a branch above the
cursor does not renumber it, so a host stores one integer and a fold never
moves the selection. `flatten()` returns `(label, depth, is_last)` for the
visible nodes only; `index_at(row)` maps a painted row back to its node, and
`None` off the end.

One node reads on its own too, hidden or not, so a host can preview the selected
node's children without expanding it:

```python
tree = chrome.Tree([("src", [("ctx", [("term", [])]), "main.py"]), "README.md"])
tree.node(1)
# TreeItem(index=1, label='ctx', depth=1, expanded=True,
#          is_last=False, parent=0, children=(2,))
tree.children(1)      # [2]
tree.has_children(1)  # True
tree.has_children(2)  # False
```

`node(index)` returns a `TreeItem` **snapshot** -- `index`, `label`, `depth`,
`expanded`, `is_last`, `parent`, `children`. Hold one across a `toggle` and it
keeps the fold state it was read with, while `tree.is_expanded(index)` answers
the live one. `children` and `has_children` see through a closed branch: after
`tree.toggle(1)` closes `ctx`, `children(1)` still answers `[2]` and only the
visible rows change:

```text
tree.flatten()   # [('src', 0, False), ('ctx', 1, False), ('main.py', 1, True), ('README.md', 0, True)]
```

`rows` paints the visible tree with box-drawing guides. A leaf has a two-cell
blank where a fold marker would sit, so labels in a column line up:

```text
├─ ▾ packages
│  ├─ ▾ term
│  │  ├─ ▾ src
│  │  │  └─ ▾ ctx
│  │  │     └─ ▾ term
│  │  │        ├─   chrome.py
│  │  │        └─   ansi.py
│  │  └─   tests
│  └─   code
└─   pyproject.toml
```

The same tree at twenty cells -- labels are clipped with an ellipsis and the
guide columns keep their alignment:

```text
├─ ▾ packages
│  ├─ ▾ term
│  │  ├─ ▾ src
│  │  │  └─ ▾ ctx
│  │  │     └─ ▾ te…
│  │  │        ├─
│  │  │        └─
│  │  └─   tests
│  └─   code
└─   pyproject.toml
```

`guides="ascii"` swaps every glyph for a portable set (`|  `, `|- `, `` `- ``):

```text
|- v packages
|  |- v term
|  |  |- v src
|  |  |  `- v ctx
|  |  |     `- v te…
|  |  |        |-
|  |  |        `-
|  |  `-   tests
|  `-   code
`-   pyproject.toml
```

`guides="none"` keeps the fold markers and indents two cells per level:

```text
▾ packages
  ▾ term
    ▾ src
      ▾ ctx
        ▾ term
            chrome.…
            ansi.py
      tests
    code
  pyproject.toml
```

`expand` overrides the fold state for one render without touching it:
`expand=False` closes everything, `expand=True` opens everything, and an
integer opens nodes shallower than that depth.

```python
tree.expand_all(); tree.collapse_all()
tree.rows(cols)              # each node's own state
tree.rows(cols, expand=False)  # collapsed view: only the roots
tree.rows(cols, expand=2)      # everything down to depth 2
```

```text
├─ ▾ packages
│  ├─ ▾ term
│  │  ├─ ▸ src
│  │  └─   tests
│  └─   code
└─   pyproject.toml
```

At one cell a row keeps the connector and drops the label; nothing overflows
(`chrome.Tree([("a", [("b", [])]), ("c", [])]).rows(1)`):

```text
├
│
└
```

## Log -- `Log(*, rows=10, max_lines=1000)`, `append`, `rows`

The pane streamed tool output actually needs. `append(text)` takes raw chunks,
splits them on newlines, keeps a partial line visible as it arrives (a token
stream shows the half-written line), and holds finished lines in a ring buffer
of `max_lines`; the oldest lines are evicted and counted in `dropped`.

```python
log = chrome.Log(rows=body_height, max_lines=2000)
log.append(chunk)                  # from a stream, any shape
for row in log.rows(cols):         # the tail, at most body_height rows
    ...
log.at_bottom                      # False once scrolled up
log.scroll_up(3); log.scroll_down(); log.to_bottom()
```

Lines are **hard-wrapped**, not reflowed at word breaks: log output is literal
text, so a path, a diff or a traceback keeps its columns. Scroll state is
counted in rows from the bottom, so a frozen view slides with new output
instead of holding one line still. `scroll_up` freezes the pane, `scroll_down`
onto the last row and `to_bottom` resume follow mode.

When lines are hidden above the window -- scrolled up, or evicted by the ring
-- the first row becomes a dim `… N earlier lines` marker. It spends one of
the pane's rows, and only appears when the pane is at least three rows high.

Five lines in a four-row pane, at the bottom:

```text
… 2 earlier lines
chunk# 1/3  rust
$ uv run ruff check .
All checks passed!
```

The same pane after `scroll_up(2)`. The marker is gone: nothing is hidden
above the window, only below it:

```text
$ pytest packages/term/tests -q
143 passed in 0.38s
chunk# 1/3  rust
```

A half-written line from a stream, then the rest of it:

```text
… 3 earlier lines
$ uv run ruff check .
All checks passed!
partial lin
```

```text
… 3 earlier lines
$ uv run ruff check .
All checks passed!
partial line continues
```

`rows(cols, follow=False)` paints the tail even while the pane is scrolled up,
for a snapshot or a preview.

## Sparkline -- `sparkline(values, width, *, style="blocks")`

One row, exactly `width` cells, normalised over the window it draws. The
newest `width` values are used and the row is left-padded with spaces, so a
streamed series grows in from the right edge. `None` and non-finite values
read as a gap, a flat series sits on the lowest step (so "nothing changed"
looks flat, not mid-height), and empty input returns `""`.

```python
chrome.sparkline(samples, cols)                    # ▁▂▃▄▅▆▇█
chrome.sparkline(samples, cols, style="ascii")      # .:-=+*#@
```

Twenty-four values, twenty-four cells:

```text
            ▁▃▂▅▅▆▄▃▆▇▆█
```

The same series at ten cells keeps the newest ten values:

```text
▁▅▅▅▄▃▅▇▆█
```

A flat series, a gap for `None`, and the narrowest widths:

```text
    ▁▁▁▁
```

```text
    .@ =
```

```text
▁
```

```text
▁█
```

## Digits -- `digits(number, *, style="plain"|"seven")`

`plain` formats with thousands separators and returns one row. `seven` draws
every digit, sign and separator as a three-row seven-segment glyph from a
fourteen-entry table (ten digits, `-`, `.`, `,`, `:`, blank) -- no font files,
no per-glyph bloat. Characters with no glyph read as blanks.

```python
chrome.digits(1284000)                       # ['1,284,000']
chrome.digits(1042, style="seven")           # three rows
```

```text
       _     _
  |   | ||_| _|
  | , |_|  ||_
```

```text
    _     _  _
  | _|   |_   |
  | _| .  _|  |
```

```text
       _
 _ |_| _|
     ||_
```

## Assembling a pane

The widgets are rows, so they compose with the frame furniture the same way
every other renderer does:

```python
rows = [chrome.tabs(TABS, active, cols)]
rows += chrome.Tree(FILES).rows(cols, cursor=cursor)
rows += chrome.Log(rows=20).rows(cols)
body = chrome.box(rows, cols, title="Files", right=f"{len(TABS)} panes")
screen = chrome.frame(["", *body], [chrome.rule(cols), "❯ "], rows=height)
```
