# Menu: groups, multi-select, badges and refresh

Source: `packages/term/src/ctx/term/menu.py`. Plain state plus row math: the
host owns key dispatch and painting, the picker owns the list, the cursor, the
filter and what is ticked. See [widgets.md](widgets.md) for the shared picker
functions (`window`, `header`, `rows`, `hint`, `column_widths`).

```python
from ctx.term import menu

picker = menu.Menu(items=[menu.MenuItem("model-a"), menu.MenuItem("model-b")])
picker.down()
picker.render(80)
```

## A grouped picker

`groups` is a list of `(title, items)`, drawn in that order with a titled
section row before each group's first item:

```python
picker = menu.Menu(
    groups=[
        (
            "Models",
            [
                menu.MenuItem("gpt-5.1", "frontier model", "OpenAI", "gpt", badge="◆"),
                menu.MenuItem("claude-opus-5", "long form", "Anthropic", "opus", badge="◆"),
            ],
        ),
        (
            "Skills",
            [
                menu.MenuItem("python-tests", "run pytest", "local", "py"),
                menu.MenuItem("docs", "write the docs", "local", "docs"),
            ],
        ),
    ],
    multi=True,
    noun="Picker",
)
picker.toggle(0)  # tick the first row
picker.selected = 2
picker.toggle()  # tick the cursor row
for row in picker.render(52):
    print(row)
```

```
Picker 4

  Models
  ✓ gpt-5.1         frontier model
  ◆ claude-opus-5   long form
  Skills
  ✓ python-tests    run pytest
    docs            write the docs
```

A header is never a cursor target: `down()` from `claude-opus-5` lands on
`python-tests` and `up()` comes straight back, because `selected` indexes the
filtered *items* and the headers are decoration around them. The window
budget counts rows, so with `max_rows=3` and the cursor on `python-tests`:

```
Picker 4                                        2–3

  ◆ claude-opus-5   long form
  Skills
    python-tests    run pytest
```

The range on the right is the item range on screen (2–3), not the row count.
When the window would start on a group's first item, it pulls that group's
header in with it rather than orphaning the items under nothing.

`Menu(groups=[...])` flattens into `items` at construction, so the older
single-list API keeps working: `items=` builds one untitled section and no
header is drawn.

## Multi-select

`multi=True` turns the picker into a checkbox list. The check takes the badge
column, so labels keep their left edge.

| Member | What it does |
|---|---|
| `toggle(index=None) -> bool` | Flip the row at `index` (default: the cursor); returns whether it is chosen now. |
| `chosen() -> tuple[str, ...]` | The chosen values, in the order they were ticked. An item with no `value` contributes its label. |
| `chosen_items() -> list[MenuItem]` | The same, as items. |
| `is_chosen(item) -> bool` | For your own renderer. |
| `clear_chosen()` | Empty the set. |

Ticks are kept by item key (`id`, else `value`, else `label`), so a refresh
that swaps the `MenuItem` objects keeps them; an item that disappears from the
list drops out of `chosen()` on its own.

## Badges and hints

`MenuItem` grew three fields past the original four:

```python
MenuItem(label, detail="", metadata="", value="", id="", badge="", hint="")
```

- `badge` is a short glyph in front of the label (an eye for vision, a dot for
  state), padded to two cells so the labels line up. A tick replaces it while
  the row is chosen.
- `hint` is pinned to the right edge. While set it takes the right column over
  `metadata`, which is what you want for a live value ("2 queued") beside a
  static one ("local").
- `id` is the stable handle `update` and `set_items` match on.

## Refreshing without losing the cursor

A picker that streams (`models arrive as they load`, a task list whose rows
change) must not jump back to the top on every refresh.

```python
picker.update("gpt", "gpt-5.1", badge="◆")  # change one row in place
picker.set_items(new_items)  # replace the list
picker.set_items(models, groups=[("Models", models), ("Skills", skills)])
```

Both remember the item the cursor was on and put it back afterwards. `update`
matches `id`/`value`/`label` and returns `False` for a key that is not there
(so a refresh loop can ignore rows that vanished). `set_items` without
`groups` keeps each item in the section it was in, matched by key; items that
were not there before land in the last section.

## Filtering

`set_query` narrows through `ctx.term.fuzzy` (over `label` + `detail`, ranked
inside each group so group order holds) and -- unlike the first version --
keeps the cursor on the same item instead of resetting to the top. Filtering
out and back in therefore round-trips:

```python
picker.selected = 7
picker.set_query("item-7")  # one row, cursor on it
picker.set_query("")  # cursor is back on item 7
```

```
Picker · doc 1

  Skills
    docs   write the docs                     local
```

`filterable=False` ignores the query; the noun still shows it, so a host can
use the query for its own search and print it in the header.

## Layout guarantees

`list_rows` (what `Menu.render` and `rows` both use now) returns every content
row exactly `cols` cells wide: labels, details, headers and hints clip with an
ellipsis, wide glyphs are never split, and the metadata column only appears
when it fits with `MENU_MIN_DESCRIPTION` kept for the detail. The separator row
under the count header stays empty (`""`), so a host can join rows without
adding a block of trailing blanks.

## Mouse

`Menu` hit-tests its own last render, so hosts do not need to duplicate the
column, window or group-header math:

```python
rows = picker.render(cols)  # remembers which row belongs to which item
result = picker.handle_mouse(event, origin_row=frame_y, origin_col=frame_x)
# "choose"  a click picked a row (picker.selected is on it)
# "toggle"  a click ticked/un-ticked a multi-select row
# "moved"   the wheel moved the cursor
# None      the event missed the menu
```

`handle_mouse` accepts a decoded `ctx.term.mouse.MouseEvent` or its
`"mouse:..."` string form. Wheel up/down move the cursor through the filtered
list; a left click selects the row under the pointer and chooses or toggles it.
Group headers, the header/blank rows and clicks past `cols` are ignored.
`hit_row(row)` exposes the same mapping for hosts that draw their own frame.

## Decorator picker

For most menus, `menu.picker` and `Option` remove the boilerplate. The
decorated function returns options, and `@picker.option` registers one option
together with its handler:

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
def _(option: menu.Option):
    ...
```

`Option` fields:

```python
menu.Option(
    label,
    description="",
    value="",
    tag="",
    badge="",
    group="",
    disabled=False,
)
```

`Picker` is also directly constructible (`Picker(title, options, selected=0,
filterable=True, multi=False, max_rows=6, close_on_select=True)`). Callbacks use
decorators: `on_select`, `on_move`, `on_close`, `on_filter`.

Painting and mouse wiring are one call:

```python
rows = commands.render(cols, router=router, row=menu_y)
```

Without a router, `picker.mouse(event)` and `picker.key(key)` are available for
manual routing. `picker.current()` returns the active `Option`,
`picker.selected` is the filtered cursor index, `picker.height` is the rendered
row count, and `picker.close()` / `picker.clear()` reset the menu.

### Dynamic decorator pickers

Pass `dynamic=True` when the options change every time the menu opens:

```python
@menu.picker("Models", dynamic=True, refresh_on_open=True)
def models():
    return current_model_options()

@models.on_open
def _():
    ...

@models.on_refresh
def _(options: list[menu.Option]):
    ...

rows = models.open().render(cols, router=router, row=menu_y)
```

`open()` resets the closed state, refreshes the provider when
`refresh_on_open=True`, runs `on_open`, and returns the picker. `refresh()`
re-runs the provider and preserves the current selection by value/label;
if that item disappeared, the cursor clamps to a valid option. Registered
`@models.option(...)` entries stay present alongside provider results.
