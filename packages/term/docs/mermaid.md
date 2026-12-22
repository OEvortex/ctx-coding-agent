# Mermaid diagrams

Source: `mermaid/` in `packages/term/src/ctx/term/`. Public surface:
`render(source, cols=80)`.

A native text renderer for Mermaid diagrams — no browser, no network, no
third-party dependency. It emits plain Unicode box-drawing rows sized to
`cols`; `None` means the source is not a diagram it understands, and the caller
should fall back to showing the source as a code block.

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

If the source is not understood — or `cols` is too narrow to lay it out — the
fence falls back to the plain code panel showing the original source bytes.
Other languages with no fence renderer keep that behaviour too.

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
- Returns `None` when the source is empty, has no header, has no nodes, or
  cannot be fitted into `cols`.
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
| `A -->|label| B`, `A -- label --> B` | Edge label; rides the horizontal run when it fits, otherwise takes a dedicated row. |
| `A --> B --> C` | Chains. |
| `A & B --> C & D` | Node groups (all-pairs edges). |
| `A --> A` | Self-loop drawn beside the box. |
| Cycles, same-rank and skipping edges | Routed through a lane to the right (TD) or below (LR) the diagram. |
| `subgraph`, `end`, `classDef`, `class`, `style`, `linkStyle`, `click`, `direction` | Ignored (nodes inside subgraphs still render, ungrouped). |
| `%%` comment lines | Ignored. |

Layout is a layered pass: cycles are broken with a DFS, ranks come from
longest-path layering, and nodes within a rank are ordered by a barycenter
sweep. Node labels wrap to fit `cols`; the renderer shrinks the wrap width
before giving up and returning `None`. Overlapping connectors merge into
junctions (`┼`, `┬`, `├`, …) because routes are drawn as direction masks on a
character grid.

## Sequence diagram

| Syntax | Rendering |
|---|---|
| `participant A as Alice`, `actor A as Alice` | Participant box (`│Alice│`), repeated at the top and bottom of the lifeline. |
| `A->>B: text`, `A->B: text` | Solid arrow, label centered above. |
| `A-->>B: text`, `A-->B: text` | Dashed arrow (`┄`). |
| `A-xB: text`, `A--xB: text` | Cross head (`✕`). |
| `A-)B: text`, `A--)B: text` | Circle head (`○`). |
| `A->>A: text` | Self message loop beside the lifeline. |
| `Note over A: text`, `Note over A,B: text`, `Note left of A: text`, `Note right of A: text` | Bordered note box placed over or beside the participants; text wraps. |
| `autonumber` | Message labels are prefixed `1. `, `2. `, … |
| `alt`/`else`/`opt`/`loop`/`par`/`and`/`end`, `activate`/`deactivate`, `box`, `rect`, `title` | Ignored. |

Invisible participants mentioned only in a message are added automatically, in
order of first mention. Column gaps widen so message labels fit, then shrink
toward three cells when the diagram has to fit a narrow `cols`.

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
