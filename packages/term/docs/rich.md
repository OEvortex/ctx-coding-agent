# Data and rich widgets

Source: `widgets/data.py`, `widgets/rich.py`, `widgets/bars.py`,
`widgets/feedback.py` in `packages/term/src/ctx/term/`.

These widgets wrap the existing renderers while adding focus and keyboard
interaction.

## Data widgets

- `DataTable` — rows and optional headers rendered with `ctx.term.table`
- `Tree` — foldable tree backed by `chrome.Tree`
- `DirectoryTree` — filesystem tree with configurable depth
- `RichLog` / `Log` — streamed log pane backed by `chrome.Log`

```python
from ctx.term.widgets import DataTable, RichLog, Tree

table = DataTable([["1", "alpha"], ["2", "beta"]], headers=["id", "name"])
tree = Tree([("root", [("child", [])])])
log = RichLog(rows=4)
log.append("line one\nline two\n")
```

## Rich content

- `Markdown` — rendered markdown rows
- `MarkdownViewer` — scrollable markdown viewer
- `Diff` — unified/card/split diff widget
- `Header` / `Footer` — status bars
- `Toast` / `Tooltip` — feedback widgets
- `CommandPalette` — fuzzy-filtered command launcher

`CommandPalette` accepts `(label, callback)` pairs. Typing filters the list;
Enter runs the selected callback and emits `OptionSelected`.
