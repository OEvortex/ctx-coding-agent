"""Tracker: capture, drag threshold, hover transitions and click chains."""

from __future__ import annotations

from ctx.term.mouse import MouseAction, PointerKind, Tracker, parse


def _kinds(events):
    return [event.kind for event in events]


def test_hover_emits_enter_leave_and_hover():
    tracker = Tracker()
    first = tracker.handle("mouse:hover:5:3", "a")
    assert _kinds(first) == ["enter", "hover"]
    assert isinstance(first[0].kind, PointerKind)
    decoded = parse("mouse:hover:5:3")
    assert decoded is not None and isinstance(decoded.action, MouseAction)
    assert first[0].target == "a"
    again = tracker.handle("mouse:hover:5:3", "a")
    assert _kinds(again) == ["hover"]
    moved = tracker.handle("mouse:hover:6:3", "b")
    assert _kinds(moved) == ["leave", "enter", "hover"]
    assert moved[0].target == "a" and moved[1].target == "b"
    assert tracker.hovered == "b"


def test_press_captures_and_drag_retargets_to_the_captured_widget():
    tracker = Tracker()
    tracker.handle("mouse:left:5:3", "a")
    assert tracker.captured == "a"
    dragged = tracker.handle("mouse:move:8:3", "b")
    assert _kinds(dragged) == ["drag"]
    assert dragged[0].target == "a"
    # Once a drag starts, every move keeps going to the captured target.
    again = tracker.handle("mouse:move:5:3", "b")
    assert _kinds(again) == ["drag"] and again[0].target == "a"
    released = tracker.handle("mouse:release:8:3", "b")
    assert _kinds(released) == ["up"]
    assert released[0].target == "a"
    assert tracker.captured is None


def test_move_below_the_drag_threshold_is_not_a_drag():
    tracker = Tracker(drag_threshold=2)
    tracker.handle("mouse:left:5:3", "a")
    assert tracker.handle("mouse:move:6:3", "b") == []
    dragged = tracker.handle("mouse:move:7:3", "b")
    assert _kinds(dragged) == ["drag"]


def test_release_without_drag_emits_click_chain():
    now = [1000.0]
    tracker = Tracker(clock=lambda: now[0])
    tracker.handle("mouse:left:5:3", "a")
    click = tracker.handle("mouse:release:5:3", "a")
    assert _kinds(click) == ["up", "click"]
    assert click[-1].chain == 1
    now[0] += 0.1
    tracker.handle("mouse:left:5:3", "a")
    second = tracker.handle("mouse:release:5:3", "a")
    assert second[-1].kind == "click" and second[-1].chain == 2
    now[0] += 0.1
    tracker.handle("mouse:left:5:3", "a")
    third = tracker.handle("mouse:release:5:3", "a")
    assert third[-1].chain == 3


def test_click_chain_is_per_target_and_button():
    now = [1000.0]
    tracker = Tracker(clock=lambda: now[0])
    tracker.handle("mouse:left:5:3", "a")
    tracker.handle("mouse:release:5:3", "a")
    now[0] += 0.1
    tracker.handle("mouse:left:5:3", "b")
    click = tracker.handle("mouse:release:5:3", "b")
    assert click[-1].chain == 1


def test_wheel_is_reported_with_the_hovered_target():
    tracker = Tracker()
    (wheel,) = tracker.handle("mouse:wheelup:5:3", "panel")
    assert wheel.kind == "wheel"
    assert wheel.target == "panel"
    assert wheel.event.action == "wheelup"
    assert tracker.handle("garbage") == []


def test_wheel_without_a_hit_test_carries_the_hovered_target():
    tracker = Tracker()
    tracker.handle("mouse:hover:5:3", "panel")
    (wheel,) = tracker.handle("mouse:wheeldown:5:3")
    assert wheel.target == "panel"


def test_router_routes_to_topmost_region():
    from ctx.term.mouse import Router

    router = Router()
    hits: list[tuple[str, str]] = []
    router.add(0, 0, 10, 5, lambda e: hits.append(("base", e.name)) or True, name="base")
    router.add(2, 1, 3, 2, lambda e: hits.append(("top", e.name)) or True, name="top")
    assert router.dispatch("mouse:left:4:2") is True
    assert hits == [("top", "mouse:left:4:2")]
    assert router.dispatch("mouse:left:1:1") is True
    assert hits[-1] == ("base", "mouse:left:1:1")
    base_hit = router.hit(9, 4)
    top_hit = router.hit(2, 1)
    assert base_hit is not None and base_hit.name == "base"
    assert top_hit is not None and top_hit.name == "top"
    assert router.hit(20, 20) is None


def test_router_falls_through_falsy_handlers():
    from ctx.term.mouse import Router

    router = Router()
    hits: list[str] = []
    router.add(0, 0, 10, 5, lambda e: hits.append("base") or True, name="base")
    router.add(0, 0, 10, 5, lambda e: hits.append("top") or False, name="top")
    assert router.dispatch("mouse:wheeldown:3:2") is True
    assert hits == ["top", "base"]


def test_router_clears_between_frames():
    from ctx.term.mouse import Router

    router = Router()
    router.add(0, 0, 4, 4, lambda e: True)
    router.clear()
    assert router.regions == ()
    assert router.dispatch("mouse:left:1:1") is None


def test_router_ignores_non_mouse_events():
    from ctx.term.mouse import Router

    router = Router()
    router.add(0, 0, 4, 4, lambda e: True)
    assert router.dispatch("enter") is None
