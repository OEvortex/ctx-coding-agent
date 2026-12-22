# Mermaid diagrams

Source: `mermaid/` in `packages/term/src/ctx/term/`. Public surface:
`render(source, cols=80)`.

A native text renderer for Mermaid diagrams — no browser, no network, no
third-party dependency. It emits plain Unicode box-drawing rows sized to
`cols`. A diagram it understands always renders, compacting itself to fit;
`None` means the source is not a diagram it understands (or `cols < 5`), and
the caller should fall back to showing the source as a code block.

```python
from ctx.term import mermaid

print("\n".join(mermaid.render("flowchart TD\n  A[Start] --> B{Ok?}\n  B -->|yes| C[Done]", 40)))
```

```
┌───────┐
│ Start │
└───────┘
    │
    ▼
 ╱─────╲
 │ Ok? │
 ╲─────╱
    │
    │ yes
    │
    ▼
┌──────┐
│ Done │
└──────┘
```

## Markdown fences

````markdown
```mermaid
flowchart LR
  A[read] --> B[write]
```
````

`ctx.term.markdown` registers `mermaid` as a fence renderer, so the block is
laid out as a diagram inside the usual `─ mermaid ─` panel and bottom rule:

```
─ mermaid ───────────
  ┌──────┐  ┌───────┐
  │ read │─▶│ write │
  └──────┘  └───────┘
─────────────────────
```

If the source is not understood, the fence falls back to the plain code panel
showing the original source bytes; a diagram that is understood always renders
instead, compacted to fit `cols`. Other languages with no fence renderer keep
the fallback behaviour too.

This is automatic everywhere markdown is rendered: in the `ctx` TUI, assistant
replies, recap cards and compaction summaries all go through
`ctx.term.markdown.render`, so a ```` ```mermaid ```` fence becomes a diagram
with no extra wiring in `ctx.code` — including while the reply is still
streaming and when a reply also contains a ```` ```genui ```` fence.

## `render(source, cols=80)`

- Dispatches on the first non-comment line: `sequenceDiagram` goes to the
  sequence renderer; `flowchart`/`graph` goes to the layered flowchart
  renderer.
- Every row is clipped to at most `cols` cells (measured with
  [`ansi.width`](text-and-layout.md)). `cols <= 0` returns `[]`.
- Returns `None` only when the source is empty, has no header, has no nodes,
  or `cols < 5`. A parseable diagram is always fitted to `cols` (see the width
  ladder below) rather than declined.
- Results are memoized by `(source, cols)` in a 256-entry LRU, so re-rendering
  an unchanged diagram (a repaint, a streaming transcript, a resize) costs one
  cache lookup; each call returns a fresh list, so callers may mutate it.

## Flowchart / graph

Supported header directions: `TD`, `TB` (top-down) and `LR`, `RL`
(left-right; `RL` lays out left-to-right). Statements may be separated by
newlines or `;`.

| Syntax | Rendering |
|---|---|
| `A[text]` | Rectangular box (`┌─┐ │ └─┘`). |
| `A(text)` | Rounded box (`╭─╮ │ ╰─╯`). |
| `A([text])`, `A((text))` | Stadium / circle with `(` `)` rails. |
| `A{text}` | Decision with `╱` `╲` corners. |
| `A[[text]]` | Subroutine with `║` rails. |
| `A{{text}}`, `A[(text)]`, `A>text]` | Hexagon, cylinder, asymmetric (rectangular body). |
| `A --> B`, `---`, `--o`, `--x`, `-.->`, `==>`, `~~~`, `<-->` | Edges; arrowheads are `▼`/`▶`, circle `○`, cross `✕`; no-head edges end flush at the box. |
| `A -->|label| B`, `A -- label --> B` | Edge label; rides the horizontal run when it fits, otherwise takes a dedicated row that avoids every vertical. |
| `A --> B --> C` | Chains. |
| `A & B --> C & D` | Node groups (all-pairs edges). |
| `A --> A` | Self-loop drawn beside the box. |
| Cycles, same-rank and skipping edges | Rank-skipping edges get a waypoint column in every rank they cross; back edges rise in a channel to the right (TD) or below (LR) the diagram and re-enter from above (below for LR). |
| `subgraph`, `end`, `classDef`, `class`, `style`, `linkStyle`, `click`, `direction` | Ignored (nodes inside subgraphs still render, ungrouped). |
| `%%` comment lines | Ignored. |

Layout is a layered pass: cycles are broken with a DFS, ranks come from
longest-path layering, nodes within a rank are ordered by barycenter sweeps
with a crossing-lowering transpose, and cross positions come from a median
fit. Ranks sit in bands of uniform height and every edge leaves its box on the
centre line, so routes are orthogonal with bends packed onto one track row per
rank gap.

Width follows a ladder of attempts: a 2-cell cross gap, then 1 cell, then
compact padding with no inner pad, each wrapping labels tighter than the last.
The rungs are coarse (the label's own width, four less, then 12, 8, 6, 4, 2,
1), so once a rung fits, the widths between it and the rung above that
overflowed are tried back up one cell at a time (at most three) and the widest
that fits wins — a word stays whole whenever any fitting wrap keeps it whole.
If none fit, the tightest attempt is drawn and clipped. So a parseable graph
renders compact instead of falling back to a code block. Overlapping
connectors merge into junctions (`┼`, `┬`, `├`, …) because routes are drawn as
direction masks on a character grid.

## Sequence diagram

| Syntax | Rendering |
|---|---|
| `participant A as Alice`, `actor A as Alice` | Participant box (`│Alice│`), repeated at the top and bottom of the lifeline. |
| `A->>B: text`, `A->B: text` | Solid arrow, label centered above. |
| `A-->>B: text`, `A-->B: text` | Dashed arrow (`┄`). |
| `A-xB: text`, `A--xB: text` | Cross head (`✕`). |
| `A-)B: text`, `A--)B: text` | Circle head (`○`). |
| `A->>A: text`, `A->> : text` | Self message loop beside the lifeline (a message with no destination is drawn as a self message instead of failing the diagram). |
| `Note over A: text`, `Note over A,B: text`, `Note left of A: text`, `Note right of A: text` | Bordered note box placed over or beside the participants; text wraps. |
| `autonumber` | Message labels are prefixed `1. `, `2. `, … |
| `alt`/`else`/`opt`/`loop`/`par`/`and`/`end`, `activate`/`deactivate`, `box`, `rect`, `title` | Ignored. |

Invisible participants mentioned only in a message are added automatically, in
order of first mention. Column gaps widen so message labels fit, then narrow
in tiers (6, 3, 2 cells) when the diagram has to fit a narrow `cols`; after
that participant labels are clipped with `…` (floor 7 cells), and participants
that still do not fit fold into a single `+N` column, so every row stays inside
`cols`. The frame is centred.

## Fence hooks in `markdown`

`mermaid` is registered through the same hook a host can use for its own
renderers (see [markdown.md](markdown.md#fence-renderers)):

```python
from ctx.term import markdown

markdown.fence_renderers()            # ('mermaid',)
markdown.register_fence("myfence", lambda body, cols: ["rendered"])
markdown.unregister_fence("myfence")
```

A fence renderer is `(body_lines, cols) -> rows | None`. Returning `None`
declines the block and it renders as an ordinary code panel.
