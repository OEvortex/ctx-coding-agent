"""The sidebar's tok/s meter: live, windowed, and complete.

Regression: the figure used to be ``chars / 4 / seconds since first token`` —
a cumulative average that ignored streamed tool-call arguments, so it sagged
while the model was emitting JSON and then jumped when the turn ended.
"""

from __future__ import annotations

from types import SimpleNamespace

from ctx.code.app import VxApp
from ctx.code.tui.tps import TpsMeter


def _feed(meter: TpsMeter, chunks: list[tuple[float, int]]) -> None:
    for at, chars in chunks:
        meter.note(chars, at)


class TestTpsMeter:
    def test_nothing_before_the_first_output(self):
        assert TpsMeter().rate(0.0) is None

    def test_the_rate_is_the_recent_window_not_a_turn_average(self):
        meter = TpsMeter(window=2.0)
        # 0-2s: slow (4 chars per 0.1s = 40 chars/s = 10 tok/s)
        _feed(meter, [(i * 0.1, 4) for i in range(21)])
        slow = meter.rate(2.0)
        assert slow is not None and abs(slow - 10.0) < 1.0

        # 2-4s: ten times faster; the window must forget the slow start.
        _feed(meter, [(2.0 + i * 0.1, 40) for i in range(1, 21)])
        fast = meter.rate(4.0)
        assert fast is not None and fast > 80.0

    def test_a_paused_model_reads_zero_rather_than_the_last_burst(self):
        meter = TpsMeter(window=2.0)
        _feed(meter, [(i * 0.1, 20) for i in range(11)])
        assert meter.rate(1.0) is not None
        assert meter.rate(1.0 + 2.0) == 0.0

    def test_every_output_kind_counts(self):
        meter = TpsMeter()
        meter.note(10, 0.0)  # text
        meter.note(10, 0.1)  # thinking
        meter.note(10, 0.2)  # tool-call arguments
        assert meter.total_chars == 30
        assert meter.tokens == 7

    def test_reset_starts_a_new_call(self):
        meter = TpsMeter()
        _feed(meter, [(0.0, 10), (0.1, 10)])
        meter.reset()
        assert meter.total_chars == 0
        assert meter.rate(0.1) is None

    def test_zero_width_input_is_ignored(self):
        meter = TpsMeter()
        meter.note(0, 0.0)
        meter.note(-5, 0.1)
        assert meter.total_chars == 0
        assert meter.rate(0.1) is None


class TestTheAppCountsToolArguments:
    def test_a_tool_argument_delta_reaches_the_meter(self):
        app = SimpleNamespace(_tel_first_token=None, _tps_meter=TpsMeter())
        VxApp._tel_note_output(app, '{"path": "src/main.py"}')
        assert app._tps_meter.total_chars == len('{"path": "src/main.py"}')
        assert app._tel_first_token is not None
