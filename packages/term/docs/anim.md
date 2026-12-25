# Animation: easing, tweens, timelines, clocks

Source: `anim.py` in `packages/term/src/ctx/term/`. Pure stdlib; no Pillow.

```python
from ctx.term import anim
```

`ctx.term` paints frames; it does not own time. This module supplies the math
and the clock for a host-owned loop (like `t.py`), with nothing tied to a
specific widget or renderer.

## Easing

Every easing maps progress `t` in `[0, 1]` to a float: `linear`,
`smoothstep`, `quad_in`, `quad_out`, `quad_in_out`, `cubic_in`, `cubic_out`,
`cubic_in_out`, `sine_in`, `sine_out`, `sine_in_out`, `back_out`,
`bounce_out`, `elastic_out`. `EASINGS` maps their names to the callables, and
`resolve_easing("cubic_out")` (or a callable, passed straight through) returns
one — unknown names raise `ValueError`.

`lerp(a, b, t)` interpolates scalars; `mix(a, b, t)` does scalars or equal-length
tuples/lists.

## Tween

`Tween(start, end, duration, easing="linear", delay=0.0, loop=False, yoyo=False)`
is a pure function of absolute time: `.at(t)` gives the value, so a late frame
resumes at the right point instead of drifting. Before `delay` it returns
`start`; after `duration` it holds `end` unless `loop` (wraps) or `yoyo`
(ping-pongs, implies looping). `start`/`end` can be floats or equal-length
vectors.

```python
slide = anim.Tween(0.0, 20.0, 0.4, easing="cubic_out")
slide.at(0.2)          # ~17.5
pulse = anim.Tween(0.5, 1.0, 0.8, yoyo=True).at(t)
```

## Timeline

`Timeline()` holds named keyframed tracks.

- `add(name, keys, *, easing="linear")` — `keys` is `[(seconds, value), ...]`.
- `value(name, t)` — interpolate that track, clamped outside its first/last key.
- `sample(t)` — `{name: value}` for every track.
- `duration` — the last key time across tracks.

```python
tl = anim.Timeline()
tl.add("x", [(0.0, 0.0), (0.5, 30.0), (1.5, 10.0)], easing="smoothstep")
tl.add("alpha", [(0.0, 0.0), (0.4, 1.0)])
tl.sample(0.25)        # {'x': ~15.0, 'alpha': ~0.6}
```

## Spring and oscillator

`Spring(value=0.0, target=0.0, *, stiffness=120.0, damping=18.0, mass=1.0)`
chases a target with damped motion. Call `.step(dt)` each frame (it substeps
large `dt` for stability); `.impulse(velocity)` kicks it. Set `.target` to
retarget.

`Oscillator(period=1.0, lo=0.0, hi=1.0, phase=0.0, easing="sine_in_out")`
is a ping-pong wave: `.at(t)` returns a value between `lo` and `hi` with that
period.

```python
spring = anim.Spring(target=10.0)
for frame in clock.tick():
    spring.step(frame[1])
```

## Frame clock

`FrameClock(fps=30.0, *, min_fps=10.0, adaptive=True, max_dt=0.08,
monotonic=time.monotonic, sleep=time.sleep)` yields `(elapsed, dt)` once per
frame and sleeps out the remainder of the budget:

```python
clock = anim.FrameClock(fps=30)
for t, dt in clock.tick():
    update(t, dt)
    out = painter.paint(core.render(cols, rows), cols)
    if out:
        term.write(out)
```

With `adaptive=True` it mirrors `t.py`: four overruns in a row shrink the
target rate by 15% down to `min_fps`; 120 fast frames recover it by 10% toward
`fps`. `dt` is clamped to `max_dt` (default 80 ms) so a stall doesn't jump the
simulation. Inject `monotonic`/`sleep` to test the loop without real waits.

`drive(paint, *, clock=None, update=None, max_frames=None)` is a small
convenience: it calls `update(t, dt)` then `paint(t, dt)` per frame and stops
after `max_frames` or when the iterator closes. Hosts that also read input
should use `clock.tick()` directly.

```python
anim.drive(lambda t, dt: term.write(painter.paint(frame(t), cols)), max_frames=90)
```
