"""The holiday snow band: season window, geometry, simulation, and row wiring."""

from __future__ import annotations

import datetime as dt

import pytest
from ctx.code.tui import ext, holidays


@pytest.fixture(autouse=True)
def _clean():
    ext.reset()
    yield
    ext.reset()


class TestSeason:
    def test_december_is_active_and_greets(self):
        got = holidays.season(dt.date(2026, 12, 25))
        assert got.active is True
        assert got.greeting == holidays.GREETING

    def test_other_months_are_inert(self):
        for month in (1, 6, 11):
            assert holidays.season(dt.date(2026, month, 15)).active is False

    def test_the_window_is_bounded(self):
        assert holidays.season(dt.date(2026, 12, holidays.SEASON_START)).active
        assert holidays.season(dt.date(2026, 12, holidays.SEASON_END)).active


class TestGeometry:
    def test_short_frames_get_no_band(self):
        assert holidays.band_height(holidays.MIN_FRAME_HEIGHT - 1) == 0

    def test_a_tall_frame_gets_the_full_band(self):
        assert holidays.band_height(200) == holidays.BAND_ROWS

    def test_a_mid_frame_folds_down(self):
        got = holidays.band_height(holidays.MIN_FRAME_HEIGHT)
        assert holidays.MIN_BAND_ROWS <= got <= holidays.BAND_ROWS

    def test_greeting_is_padded_to_the_exact_width(self):
        row = holidays.greeting_row(40, "Hi")
        assert row.endswith(" ")
        from ctx.term import ansi

        assert ansi.width(row) == 40

    def test_a_narrow_greeting_is_clipped(self):
        from ctx.term import ansi

        row = holidays.greeting_row(5, holidays.GREETING)
        assert ansi.width(row) <= 5


class TestSnowfall:
    def test_populate_fills_the_band(self):
        snow = holidays.Snowfall(80, 4, density=0.1)
        assert snow.flakes
        assert all(0 <= f.x < 80 and 0 <= f.y < 4 for f in snow.flakes)

    def test_advance_keeps_flakes_in_bounds(self):
        snow = holidays.Snowfall(30, 4, density=0.2)
        for i in range(200):
            snow.advance(0.05, now=i * 0.05)
            assert all(0 <= f.x < 30 and 0 <= f.y < 4 for f in snow.flakes)

    def test_a_long_pause_does_not_teleport(self):
        snow = holidays.Snowfall(30, 4, density=0.2)
        before = [f.y for f in snow.flakes]
        snow.advance(10.0, now=0.0)
        assert all(0 <= f.y < 4 for f in snow.flakes)
        # A capped step moves less than a full band, not by ten seconds' worth.
        assert any(f.y != b for f, b in zip(snow.flakes, before, strict=False))

    def test_resize_keeps_the_field(self):
        snow = holidays.Snowfall(80, 4, density=0.1)
        snow.resize(20, 2)
        assert snow.width == 20 and snow.height == 2
        assert snow.flakes
        assert all(0 <= f.x < 20 and 0 <= f.y < 2 for f in snow.flakes)

    def test_paint_has_exactly_the_band_height(self):
        snow = holidays.Snowfall(40, 3, density=0.2)
        rows = snow.paint()
        assert len(rows) == 3
        from ctx.term import ansi

        assert all(ansi.width(row) == 40 for row in rows)

    def test_paint_is_deterministic_for_a_fixed_field(self):
        snow = holidays.Snowfall(10, 2, density=1.0)
        first = snow.paint()
        assert snow.paint() == first


class _FakeTui:
    def __init__(self) -> None:
        self.rows: list = []
        self.ticks: list = []

    def frame_rows(self, fn):
        self.rows.append(fn)
        return lambda: self.rows.remove(fn)

    def tick(self, fn):
        self.ticks.append(fn)
        return lambda: self.ticks.remove(fn)


class TestPlugin:
    def test_contribute_registers_rows_and_tick(self):
        tui = _FakeTui()
        plugin = holidays.SnowfallPlugin()
        plugin.contribute(tui)
        assert len(tui.rows) == 1 and len(tui.ticks) == 1
        plugin.dispose()
        assert tui.rows == [] and tui.ticks == []

    def test_rows_are_empty_on_a_short_frame(self):
        plugin = holidays.SnowfallPlugin()
        frame = ext.Frame(cols=80, height=holidays.MIN_FRAME_HEIGHT - 1)
        assert plugin._rows(frame) == []

    def test_rows_are_empty_for_a_narrow_frame(self):
        plugin = holidays.SnowfallPlugin()
        assert plugin._rows(ext.Frame(cols=0, height=40)) == []

    def test_a_tall_frame_draws_the_band_and_greeting(self):
        plugin = holidays.SnowfallPlugin()
        frame = ext.Frame(cols=60, height=60)
        rows = plugin._rows(frame)
        assert 1 <= len(rows) <= holidays.BAND_ROWS
        assert holidays.GREETING in rows[0]

    def test_tick_moves_flakes_once_primed(self, monkeypatch):
        plugin = holidays.SnowfallPlugin()
        frame = ext.Frame(cols=40, height=40)
        plugin._rows(frame)
        snow = plugin.snow
        assert snow is not None
        times = iter([0.0, 0.5])
        monkeypatch.setattr("ctx.code.tui.holidays.time.monotonic", lambda: next(times))
        before = [f.y for f in snow.flakes]
        plugin._tick(frame)  # primes the clock, nothing moves yet
        assert [f.y for f in snow.flakes] == before
        plugin._tick(frame)
        assert [f.y for f in snow.flakes] != before

    def test_row_is_contributed_once(self):
        from ctx.plugins.builtins import BUNDLES

        holidays.contribute_rows()
        holidays.contribute_rows()
        ids = [row.id for row in BUNDLES["tui"]]
        assert ids.count("holidays") == 1

    def test_apply_is_inert_off_season(self, monkeypatch):
        monkeypatch.setattr(holidays, "season", lambda: holidays.Season(False))
        tui = _FakeTui()

        class Ctx:
            def get(self, key, default=None):
                return tui

            def effect(self, fn):
                fn()

        holidays.apply(Ctx(), {})
        assert tui.rows == [] and tui.ticks == []

    def test_apply_mounts_in_season(self, monkeypatch):
        monkeypatch.setattr(holidays, "season", lambda: holidays.Season(True, holidays.GREETING))
        tui = _FakeTui()

        class Ctx:
            def get(self, key, default=None):
                return tui

            def effect(self, fn):
                self.teardown = fn

        ctx = Ctx()
        holidays.apply(ctx, {})
        assert len(tui.rows) == 1 and len(tui.ticks) == 1
        ctx.teardown()
        assert tui.rows == [] and tui.ticks == []
