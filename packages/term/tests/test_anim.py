"""Animation harness: easings, tweens, timelines, springs, and the frame clock."""

from __future__ import annotations

import pytest
from ctx.term import anim


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class TestEasing:
    def test_all_easings_pin_both_endpoints(self):
        for name, fn in anim.EASINGS.items():
            assert fn(0.0) == pytest.approx(0.0), name
            assert fn(1.0) == pytest.approx(1.0), name

    def test_resolve_by_name_and_callable(self):
        assert anim.resolve_easing("cubic_out") is anim.cubic_out

        def easing(t: float) -> float:
            return t

        assert anim.resolve_easing(easing) is easing

    def test_unknown_name_raises(self):
        with pytest.raises(ValueError):
            anim.resolve_easing("wobble")

    def test_lerp_and_mix(self):
        assert anim.lerp(2.0, 4.0, 0.25) == pytest.approx(2.5)
        assert anim.mix((0.0, 10.0), (10.0, 20.0), 0.5) == pytest.approx((5.0, 15.0))
        with pytest.raises(ValueError):
            anim.mix(0.0, (1.0, 2.0), 0.5)
        with pytest.raises(ValueError):
            anim.mix((0.0,), (1.0, 2.0), 0.5)


class TestTween:
    def test_scalar_interpolation_and_hold(self):
        tween = anim.Tween(10.0, 20.0, 2.0)
        assert tween.at(0.0) == 10.0
        assert tween.at(1.0) == 15.0
        assert tween.at(2.0) == 20.0
        assert tween.at(99.0) == 20.0

    def test_delay_holds_start(self):
        tween = anim.Tween(0.0, 10.0, 1.0, delay=0.5)
        assert tween.at(0.25) == 0.0
        assert tween.at(0.5) == 0.0
        assert tween.at(1.0) == pytest.approx(5.0)
        assert tween.at(1.5) == 10.0

    def test_loop_wraps_and_yoyo_ping_pongs(self):
        loop = anim.Tween(0.0, 10.0, 2.0, loop=True)
        assert loop.at(2.5) == pytest.approx(2.5)
        assert loop.at(4.0) == pytest.approx(0.0)

        yoyo = anim.Tween(0.0, 10.0, 2.0, yoyo=True)
        assert yoyo.at(1.0) == pytest.approx(5.0)
        assert yoyo.at(2.0) == pytest.approx(10.0)
        assert yoyo.at(3.0) == pytest.approx(5.0)
        assert yoyo.at(4.0) == pytest.approx(0.0)
        assert yoyo.at(5.0) == pytest.approx(5.0)

    def test_vector_values_with_easing(self):
        tween = anim.Tween((0.0, 10.0), (10.0, 20.0), 1.0, easing="quad_in")
        assert tween.at(0.5) == pytest.approx((2.5, 12.5))

    def test_zero_duration_returns_end(self):
        tween = anim.Tween(0.0, 5.0, 0.0)
        assert tween.at(0.0) == 5.0

    def test_bad_lengths_refused(self):
        with pytest.raises(ValueError):
            anim.Tween((0.0, 1.0), (1.0,), 1.0).at(0.5)


class TestTimeline:
    def test_interpolates_clamps_and_sorts_keys(self):
        timeline = anim.Timeline()
        timeline.add("x", [(1.0, 10.0), (0.0, 0.0), (2.0, 0.0)])
        assert timeline.duration == pytest.approx(2.0)
        assert timeline.value("x", -1.0) == 0.0
        assert timeline.value("x", 0.5) == pytest.approx(5.0)
        assert timeline.value("x", 1.0) == pytest.approx(10.0)
        assert timeline.value("x", 1.5) == pytest.approx(5.0)
        assert timeline.value("x", 99.0) == 0.0

    def test_sample_multiple_tracks(self):
        timeline = anim.Timeline()
        timeline.add("x", [(0.0, 0.0), (1.0, 10.0)])
        timeline.add("y", [(0.0, 5.0), (3.0, 15.0)], easing="linear")
        sample = timeline.sample(0.5)
        assert sample["x"] == pytest.approx(5.0)
        assert sample["y"] == pytest.approx(5.0 + 10.0 / 6.0)

    def test_vector_track_and_easing(self):
        timeline = anim.Timeline()
        timeline.add("pos", [(0.0, (0.0, 0.0)), (1.0, (10.0, 20.0))], easing="quad_in")
        assert timeline.value("pos", 0.5) == pytest.approx((2.5, 5.0))

    def test_empty_track_rejected_and_empty_timeline_is_zero(self):
        timeline = anim.Timeline()
        assert timeline.duration == 0.0
        with pytest.raises(ValueError):
            timeline.add("x", [])
        with pytest.raises(KeyError):
            timeline.value("missing", 0.0)


class TestSpring:
    def test_converges_to_target(self):
        spring = anim.Spring(0.0, 1.0)
        for _ in range(240):
            spring.step(1.0 / 60.0)
        assert spring.value == pytest.approx(1.0, abs=1e-3)
        assert abs(spring.velocity) < 1e-2

    def test_impulse_starts_motion_and_decays(self):
        spring = anim.Spring(0.0, 0.0)
        spring.impulse(10.0)
        assert spring.step(1.0 / 60.0) > 0.0
        for _ in range(240):
            spring.step(1.0 / 60.0)
        assert spring.value == pytest.approx(0.0, abs=1e-2)

    def test_large_dt_stays_stable_and_zero_dt_noops(self):
        spring = anim.Spring(0.0, 1.0)
        assert spring.step(0.0) == 0.0
        spring.step(1.0)
        assert -0.5 < spring.value < 2.0

    def test_invalid_parameters(self):
        with pytest.raises(ValueError):
            anim.Spring(mass=0.0)
        with pytest.raises(ValueError):
            anim.Spring(stiffness=-1.0)


class TestOscillator:
    def test_ping_pongs_between_bounds(self):
        osc = anim.Oscillator(period=2.0, lo=0.0, hi=10.0)
        assert osc.at(0.0) == pytest.approx(0.0)
        assert osc.at(0.5) == pytest.approx(5.0)
        assert osc.at(1.0) == pytest.approx(10.0)
        assert osc.at(1.5) == pytest.approx(5.0)
        assert osc.at(2.0) == pytest.approx(0.0)
        samples = [osc.at(i / 40.0) for i in range(80)]
        assert min(samples) >= 0.0
        assert max(samples) <= 10.0

    def test_phase_shifts_start(self):
        osc = anim.Oscillator(period=2.0, phase=0.25)
        assert osc.at(0.0) == pytest.approx(0.5)


class TestFrameClock:
    def test_first_frame_and_sleep(self):
        fake = FakeTime()
        clock = anim.FrameClock(fps=30, monotonic=fake.monotonic, sleep=fake.sleep)
        ticks = clock.tick()
        elapsed, dt = next(ticks)
        assert elapsed == pytest.approx(1.0 / 30.0)
        assert dt == pytest.approx(1.0 / 30.0)

        elapsed, dt = next(ticks)
        assert fake.sleeps == [pytest.approx(1.0 / 30.0)]
        assert elapsed == pytest.approx(2.0 / 30.0)
        assert dt == pytest.approx(1.0 / 30.0)

    def test_backs_off_after_four_slow_frames_and_recovers(self):
        fake = FakeTime()
        clock = anim.FrameClock(fps=30, min_fps=10, monotonic=fake.monotonic, sleep=fake.sleep)
        ticks = clock.tick()
        for _ in range(4):
            next(ticks)
            fake.now += 0.04
        next(ticks)
        assert clock.fps == pytest.approx(30.0 / 1.15)

        for _ in range(120):
            next(ticks)
        assert clock.fps == pytest.approx(30.0 / 1.15 * 1.1)

        for _ in range(120):
            next(ticks)
        assert clock.fps == pytest.approx(30.0)

    def test_non_adaptive_keeps_target(self):
        fake = FakeTime()
        clock = anim.FrameClock(fps=30, adaptive=False, monotonic=fake.monotonic, sleep=fake.sleep)
        ticks = clock.tick()
        for _ in range(8):
            next(ticks)
            fake.now += 0.05
        assert clock.fps == pytest.approx(30.0)

    def test_dt_is_clamped_to_max(self):
        fake = FakeTime()
        clock = anim.FrameClock(fps=30, max_dt=0.05, monotonic=fake.monotonic, sleep=fake.sleep)
        ticks = clock.tick()
        next(ticks)
        fake.now += 1.0
        _, dt = next(ticks)
        assert dt == pytest.approx(0.05)

    def test_reset_restarts_clock(self):
        fake = FakeTime()
        clock = anim.FrameClock(fps=30, monotonic=fake.monotonic, sleep=fake.sleep)
        ticks = clock.tick()
        next(ticks)
        fake.now += 0.04
        next(ticks)
        clock.reset()
        ticks = clock.tick()
        elapsed, dt = next(ticks)
        assert elapsed == pytest.approx(1.0 / 30.0)
        assert dt == pytest.approx(1.0 / 30.0)

    def test_invalid_rates(self):
        with pytest.raises(ValueError):
            anim.FrameClock(fps=0)
        with pytest.raises(ValueError):
            anim.FrameClock(fps=10, min_fps=30)


def test_drive_runs_update_then_paint_without_trailing_sleep():
    fake = FakeTime()
    clock = anim.FrameClock(fps=30, monotonic=fake.monotonic, sleep=fake.sleep)
    calls: list[str] = []
    anim.drive(
        lambda t, dt: calls.append("paint"),
        clock=clock,
        update=lambda t, dt: calls.append("update"),
        max_frames=2,
    )
    assert calls == ["update", "paint", "update", "paint"]
    assert len(fake.sleeps) == 1
