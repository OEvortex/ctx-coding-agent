# Pointer routing: `mouse.MouseTracker`

Source: `mouse.py` in `packages/term/src/ctx/term/`. Raw reports and
hit-testing belong to the host; this module owns the state rules a
hover/drag/double-click UI needs on top of them.

```python
from ctx.term import keys, mouse

tracker = mouse.MouseTracker()
for event in tracker.handle(decoded_event, target=hit_test(x, y)):
    ...
```

| Helper | Meaning |
|---|---|
| `MouseTracker(click_interval=0.5, click_slop=1, drag_threshold=1, clock=None)` | State machine keeping hover, capture and click-chain state. |
| `handle(event, target=None)` | `event` is a `keys.MouseEvent` or a `"mouse:..."` string; `target` is the host's hit-test result for the pointer position. Returns a list of `PointerEvent`. |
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
