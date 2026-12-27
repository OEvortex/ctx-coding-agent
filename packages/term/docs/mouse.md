# Mouse: decoding, routing and pointer events

Source: `mouse.py` in `packages/term/src/ctx/term/`. This is the single home for
mouse decoding and pointer state: raw SGR/urxvt/X10 reports, hit routing,
capture, drag, hover and click chains.

```python
from ctx.term import mouse

tracker = mouse.MouseTracker()
for event in tracker.handle(decoded_event, target=hit_test(x, y)):
    ...
```

## Decoding reports

| Helper | Meaning |
|---|---|
| `MouseEvent(action, x, y, modifiers, clicks, button)` | One decoded report with 1-based `x`/`y`, 0-based `.col`/`.row`, and `.name` for the legacy `"mouse:..."` string. |
| `parse_mouse(event)` | Parse a `"mouse:..."` string back into `MouseEvent`, or `None`. |
| `set_mouse_cell_size((width, height))` | Convert opt-in SGR pixel coordinates back to cells; `Terminal(mouse_pixels=True)` sets this automatically. |
| `mouse_from_sgr(seq)`, `mouse_from_urxvt(seq)`, `mouse_from_x10(raw)` | Wire decoders used by `KeyDecoder`. |

`MouseEvent.action` is a `MouseAction` string enum: `left`, `middle`, `right`,
`back`, `forward`, `release`, `move`, `hover`, `click`, and
`wheelup`/`wheeldown`/`wheelleft`/`wheelright`. `PointerEvent.kind` is a
`PointerKind` string enum.
Modifier prefixes compose in chord order (`mouse:shift+ctrl+left:10:5`), and
repeated presses within `CLICK_INTERVAL` and `CLICK_SLOP` become
`mouse:double-left` / `mouse:triple-left`. `ClickChain` holds that counter so
the decoder and `MouseTracker` share one implementation.

| Helper | Meaning |
|---|---|
| `MouseTracker(click_interval=0.5, click_slop=1, drag_threshold=1, clock=None)` | State machine keeping hover, capture and click-chain state. |
| `handle(event, target=None)` | `event` is a `mouse.MouseEvent` or a `"mouse:..."` string; `target` is the host's hit-test result for the pointer position. Returns a list of `PointerEvent`. |
| `PointerEvent(kind, target, event, chain=1, button=None)` | One routed event. `kind` is `down`, `drag`, `up`, `click`, `hover`, `enter`, `leave` or `wheel`. |
| `.hovered` / `.captured` / `.reset()` | Current hover target, captured drag target, and state reset. |

Rules:

- **Press captures its target.** Moves and the release keep going to that
  target even when the pointer is over something else; crossing the drag
  threshold emits `drag` with the captured target.
- **Wobble is not a drag.** Movement below `drag_threshold` cells emits
  nothing, so a click works.
- **Release after a click emits `up` then `click`.** Consecutive clicks on the
  same target and button inside `click_interval` and `click_slop` carry
  `chain=2`/`chain=3` for double/triple clicks.
- **Hover crossing emits `leave` then `enter`,** followed by `hover`.
- **Wheel events carry the hovered target** and never change capture.

This gives a host the same interactive semantics Textual's widget tree gives
its widgets (capture, drag, hover, click chains) without the toolkit owning a
DOM; the host decides what a target is.

## Hit routing: `mouse.MouseRouter`

A pointer event belongs to the topmost painted rectangle under it. `MouseRouter`
holds the current frame's regions in paint order and routes a report there:

```python
router = MouseRouter()

# while painting a frame
router.clear()
router.add(
    col=0, row=0, width=cols, height=body_rows, handler=scroll_transcript, name="transcript"
)
router.add(
    col=menu_x, row=menu_y, width=menu_w, height=menu.height, handler=picker_mouse, name="menu"
)

router.dispatch(event)  # event is a MouseEvent or a "mouse:..." string
```

- Regions are 0-based screen rectangles given as `col`, `row`, `width`, and
  `height`; the last region containing the pointer wins.
- A handler returning a truthy value consumes the event. A falsy return lets
  the event fall through to lower regions, so wheel scrolls the transcript
  when a sidebar or menu handler does not claim it.
- `router.hit(col, row)` exposes the winning region, and `router.clear()` resets
  the frame. This keeps overlapping menus, drawers, sidebars and panels from
  stealing input based on global ordering.
