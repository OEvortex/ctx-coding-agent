# Picker: options, groups, multi-select, badges and refresh

Source: `packages/term/src/ctx/term/menu.py`. `Picker` holds the option list,
the selection, the fuzzy query and the multi-select set; a host owns key
dispatch and painting. Menu rows are built from `Option` values, with groups,
descriptions, tags, badges and hints.

```python
from ctx.term import menu

picker = menu.Picker(
    "Models", [menu.Option("model-a", value="a"), menu.Option("model-b", value="b")]
)
picker.down()
picker.render(80)
```

`Option` fields:

```python
menu.Option(label, description="", value="", tag="", badge="", group="", disabled=False)
```

- `value` is what a callback reads; it defaults to the label when empty.
- `description` is the middle column, and `tag` is pinned to the right edge.
- `badge` is a short glyph in front of the label. In multi-select mode a tick
  replaces it while the row is chosen.
- `group` groups options into titled sections. Group headers are decoration and
  never cursor targets.
- `disabled` options are skipped by movement and selection.
- `handler` is attached behind the scenes by `@picker.option`.

Low-level row helpers are exported for custom renderers: `window`,
`header`, `column_widths`, `list_rows`, `rows`, and `hint`. Constants are
`MENU_MAX_ROWS = 6`, `MENU_LABEL_GAP = 3`, `MENU_MIN_DESCRIPTION = 24`, and
`MIN_LABEL = 14`.

## Groups

`Option.group` creates a section per distinct group name, in first-seen order:

```python
picker = menu.Picker(
    "Commands",
    [
        menu.Option("gpt-5.1", "frontier model", value="gpt", tag="OpenAI", group="Models"),
        menu.Option("claude-opus-5", "long form", value="opus", tag="Anthropic", group="Models"),
        menu.Option("python-tests", "run pytest", value="py", tag="local", group="Skills"),
        menu.Option("docs", "write the docs", value="docs", tag="local", group="Skills"),
    ],
    multi=True,
)
picker.toggle(0)
picker.selected = 2
picker.toggle()
for row in picker.render(52):
    print(row)
```

The window budget counts rows. When a window would start on a group's first
item it pulls that group's header in rather than orphaning the items under
nothing. The range on the right is the visible item range, not the row count.

## Multi-select

`multi=True` turns the picker into a checkbox list. The check takes the badge
column, so labels keep their left edge.

| Member | What it does |
|---|---|
| `toggle(index=None) -> bool` | Flip the option at `index` (default: the cursor); returns whether it is chosen now. |
| `chosen() -> list[Option]` | The chosen options, in the order they were chosen. |
| `choose(index=None) -> Option \| None` | In multi-select mode choose toggles the row; otherwise it invokes the handler and `on_select`, then closes when `close_on_select` is set. |

Ticks are kept by option identity while options remain present. An option
removed by `set_options` or `clear` drops out of `chosen()`.

## Keyboard and mouse input

`picker.key(key)` handles `up`/`down`, `enter`/`right`, space in multi-select
mode, `backspace`, single-character filtering, and `esc`/`ctrl+c`. It returns
a `PickerResult` string enum (`MOVED`, `CHOOSE`, `TOGGLE`, `CLOSE`, `FILTER`)
or `None`. `picker.mouse(event)` and `picker.handle_mouse(event, origin_row=,
origin_col=)` return the same result type.

`Picker.render(cols)` is pure: it returns the rows and records the rendered
height, but does not mutate the router. Wire mouse handling explicitly with
`mount`:

```python
rows = picker.render(cols)
picker.mount(router, row=menu_y, cols=cols)
result = picker.mouse(event)  # or router.dispatch(event)
# PickerResult.CHOOSE   a click picked a row (picker.selected is on it)
# PickerResult.TOGGLE   a click ticked/un-ticked a multi-select row
# PickerResult.MOVED    the wheel moved the cursor
# None                  the event missed the picker or the option was disabled
```

`mount` renders once if the picker has no height yet, then registers the
picker's rectangle on the host's `MouseRouter`. `picker.height` is the rendered
row count, and `picker.current()` returns the active `Option` or `None`.
`picker.selected` is the filtered cursor index.

## Callbacks and decorator pickers

For most menus, `@menu.picker` returns a `Picker` built from a function that
returns options. `@picker.option` registers one option together with its
handler:

```python
from ctx.term import menu


@menu.picker("Commands", filterable=True)
def commands():
    return [
        menu.Option("model", "choose the model", value="model", tag="Model"),
        menu.Option("login", "sign in", value="login", tag="Account"),
    ]


@commands.option("provider", "scope the provider", value="provider", tag="Model")
def _(option: menu.Option):
    open_provider_picker()


@commands.on_select
def _(option: menu.Option): ...
```

Callbacks use decorators: `on_select`, `on_move`, `on_close`, `on_filter`,
`on_open`, and `on_refresh`. `on_filter` receives the query plus the filtered
options; `on_move` receives the current option or `None`.

`close_on_select` defaults to `True`; set it to `False` when the host should
keep the picker open after a selection. `close()` marks the picker closed and
calls `on_close`; `clear()` drops every option.

### Dynamic decorator pickers

Pass `dynamic=True` when options change every time the menu opens:

```python
@menu.picker("Models", dynamic=True, refresh_on_open=True)
def models():
    return current_model_options()


@models.on_open
def _(): ...


@models.on_refresh
def _(options: list[menu.Option]): ...


rows = models.open().render(cols)
models.mount(router, row=menu_y, cols=cols)
```

`open()` resets the closed state, refreshes the provider when
`refresh_on_open=True`, runs `on_open`, and returns the picker. `refresh()`
re-runs the provider and preserves the current selection by value/label; if
that item disappeared, the cursor clamps to a valid option. Registered
`@models.option(...)` entries stay present alongside provider results.

## Filtering and refresh

`set_query` narrows through `ctx.term.fuzzy` over each option's label and
description, ranked inside each group so group order holds. The cursor stays on
the same item while it survives the filter, else clamps. Clearing the query puts
it back.

`filterable=False` ignores the query; the title still shows it, so a host can
use the query for its own search and print it in the header.

`set_options` replaces the option list and keeps the cursor on the same
value/label when possible. `filtered()` returns the visible options in order.

## Layout guarantees

Row helpers return every content row exactly `cols` cells wide: labels,
descriptions, headers and hints clip with an ellipsis, wide glyphs are never
split, and the tag column only appears when it fits with
`MENU_MIN_DESCRIPTION` kept for the description. The separator row under the
count header stays empty (`""`).
