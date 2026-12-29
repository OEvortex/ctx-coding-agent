# Controls and inputs

Source: `widgets/basic.py`, `widgets/controls.py`, `widgets/selection.py` in
`packages/term/src/ctx/term/`.

The core widget set is keyboard-first and builds on the retained widget
runtime, reactive properties, and the CSS layout engine.

## Display widgets

- `Label` / `Static` — wrapped text rows
- `Rule` — horizontal divider
- `Digits` — plain or seven-segment numbers
- `Sparkline` — compact value trend
- `ProgressBar` — filled/empty meter
- `LoadingIndicator` — spinner frame with `advance()`

## Input widgets

- `Input` — single-line editor with placeholder, bracketed paste, and submit event
- `TextArea` — multi-line editor with cursor movement
- `Button` — focusable button emitting `Pressed`
- `Checkbox` / `Switch` — boolean toggles emitting `Changed`
- `Slider` — keyboard-adjustable value with min/max/step

```python
from ctx.term.widgets import Input

field = Input("hello", placeholder="Type here")
field.value = "updated"
```

## Selection widgets

- `OptionList` / `ListView` — selectable vertical list
- `RadioSet` — single-choice radio group
- `Select` — expandable dropdown

Long option lists window their rows to keep the selected or active item visible.

`OptionList`, `RadioSet`, and `Select` support arrow keys, Home/End, and
Enter/Space selection. Messages are exported from `ctx.term.widgets`:
`Changed`, `Pressed`, `Submitted`, and `OptionSelected`.
