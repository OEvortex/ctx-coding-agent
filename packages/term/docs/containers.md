# Containers and scrolling

Source: `widgets/` in `packages/term/src/ctx/term/`.

The container layer builds on `layout.py` and `canvas.compose` to lay out child
widgets in terminal cells and paint them into one frame.

```python
from ctx.term.widgets import Collapsible, ScrollView, Vertical
```

## Layout containers

- `Container` — default vertical stack; accepts child widgets plus `gap`,
  `justify`, and `align`.
- `Vertical` — column layout. Child heights come from `height` or default to
  one row.
- `Horizontal` — row layout. Child widths come from `width` or share the row.
- `Grid` — auto-placed grid with `columns` count or track template.

Containers respect widget CSS: `padding`, `margin`, `border`, `display: none`,
`width`, `height`, and flex/grid properties.

## Scrolling

- `ScrollView(content, content_height=...)` clips one child and supports
  keyboard/wheel scrolling; focusing a descendant scrolls it into view.
- `Scrollbar` and `render_scrollbar(total, visible, offset)` provide the
  reusable vertical scrollbar.

## Navigation and overlays

- `TabbedContent([(label, widget), ...])` renders a tab strip and one active
  child, with `select(index)`.
- `Collapsible(title, *children)` folds its body; `toggle()` and Enter/Space
  switch state.
- `Accordion(*collapsibles, expanded=...)` keeps one section open.
- `Overlay(overlay, base=...)` and `ModalContainer` place a centered overlay
  above an optional base widget. `ModalContainer` traps focus inside itself
  and closes on Esc, restoring focus and the widgets behind it.
