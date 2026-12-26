"""The ``repl`` TUI plugin: live namespace rows contributed without touching app.py."""

from __future__ import annotations

from types import SimpleNamespace

from ctx.code.tools import repl
from ctx.code.tools.repl import plugin


class FakeTui:
    def __init__(self) -> None:
        self.rows = []
        self.segments = []
        self.disposers = []

    def frame_rows(self, fn):
        self.rows.append(fn)
        return lambda: self.rows.remove(fn)

    def status_segment(self, fn):
        self.segments.append(fn)
        return lambda: self.segments.remove(fn)


class FakeCtx:
    def __init__(self) -> None:
        self.tui = FakeTui()
        self.effects = []

    def effect(self, fn):
        self.effects.append(fn)
        return fn


def test_nothing_drawn_before_a_run():
    repl.clear()
    ctx = FakeCtx()
    plugin.PLUGIN.apply(ctx, plugin.Config())
    frame = SimpleNamespace(cols=80, height=24)
    assert ctx.tui.rows[0](frame) == []
    assert ctx.tui.segments[0](frame) == ""


def test_plugin_draws_live_names_and_a_status_segment():
    from ctx.code.tools.repl.sandbox import Sandbox, Session

    repl.clear()
    session = Session(Sandbox())
    import asyncio

    asyncio.run(session.run("rows = [1, 2, 3]\ncount = 3", cell_name="load"))
    repl.publish(session)

    ctx = FakeCtx()
    plugin.PLUGIN.apply(ctx, plugin.Config(rows=2))
    frame = SimpleNamespace(cols=90, height=24)
    lines = ctx.tui.rows[0](frame)
    assert len(lines) == 3  # header + 2 rows
    assert "REPL" in lines[0] and "cell:load" in lines[0]
    assert any("rows" in line and "3 items" in line for line in lines)
    assert ctx.tui.segments[0](frame) == "REPL 2"
    for disposer in ctx.effects:
        disposer()
    assert ctx.tui.rows == [] and ctx.tui.segments == []


def test_rows_fold_down_on_short_terminals_and_respect_config():
    from ctx.code.tools.repl.sandbox import Sandbox, Session

    repl.clear()
    session = Session(Sandbox())
    import asyncio

    asyncio.run(session.run("a = 1\nb = 2\nc = 3\nd = 4"))
    repl.publish(session)

    ctx = FakeCtx()
    plugin.PLUGIN.apply(ctx, plugin.Config(rows=4))
    short = SimpleNamespace(cols=30, height=8)
    assert len(ctx.tui.rows[0](short)) <= 2  # header + 1 row
    from ctx.term import ansi

    narrow = SimpleNamespace(cols=24, height=30)
    assert all(ansi.width(line) <= 24 for line in ctx.tui.rows[0](narrow))

    ctx2 = FakeCtx()
    plugin.PLUGIN.apply(ctx2, plugin.Config(enabled=False))
    assert ctx2.tui.rows[0](short) == []
    assert ctx2.tui.segments[0](short) == ""
    repl.clear()


def test_contributed_rows_are_added_once():
    from ctx.plugins.builtins import BUNDLES

    plugin.contribute_rows()
    plugin.contribute_rows()
    rows = BUNDLES.setdefault("tui", [])
    assert [row.id for row in rows].count("repl") == 1
