# Widget CSS and layout

Source: `style.py` in `packages/term/src/ctx/term/`.

`ctx.term.style` turns a Textual-style CSS subset into layout and paint
properties for retained widgets. It reuses the selector and declaration parser
from the HTML renderer.

```python
from ctx.term.app import App
from ctx.term.widget import Widget


class Panel(Widget):
    pass


class MyApp(App):
    CSS = """
    #main {
        width: 50%;
        min-width: 20;
        padding: 1 2;
        border: 1 solid #ff0000;
        display: flex;
    }
    Panel.active { color: var(--accent); }
    #main.active { margin: 1 1; }
    """
```

`App.stylesheet` resolves rules against the widget tree. `Widget.computed_style(width=...)`
and `Widget.styles` return a `Style` object.

Supported properties include selectors (`type`, `.class`, `#id`, descendant and
child combinators), CSS variables and theme variables, box-model properties,
width/height/min/max, display/visibility, overflow, flex/grid properties,
alignment, text colors, and emphasis.

## Helpers

- `theme_variables()` — theme style slots as CSS custom properties.
- `content_rect(rect, style)` — inner rectangle after margin, border and padding.
- `item_for(style, width, height)` — convert a style into a `layout.Item`.
- `apply_style(rows, style, width=None)` — paint CSS text properties over
  rows. Colour runs through `ansi.fg`/`ansi.bg`: downgraded to the basic 16
  when the terminal advertises only that, and dropped under `NO_COLOR` /
  `TERM=dumb` while bold, italic, underline, strike and overline stay.
