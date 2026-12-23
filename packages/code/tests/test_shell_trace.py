"""The composed run trace: the box it fits, the bands it draws, what it cuts."""

from __future__ import annotations

import pytest
from ctx.code.tui.shell import JobView, ShellBoard, ShellView
from ctx.code.tui.shell import trace as trace_view
from ctx.term import ansi

SAMPLE: tuple[tuple[str, str], ...] = (
    ("meta", "▸ c2 · count defs per file · 12 lines"),
    ("code", "rows = []"),
    ("code", "for name in FILES:"),
    ("code", "    text = await read(path=name)"),
    ("out", "parser.py: 8 defs"),
    ("out", "eval.py: 6 defs"),
    ("call", "→ read(path=builtins.py)"),
    ("ret", "← read · 104 chars · 250 ms"),
    ("result", "{'files': 5, 'defs': 30}"),
    ("result", "state: rows=5 items · 6 names"),
    ("status", "✓ c2 done · 307 chars · 1664 ms · 6 names"),
)


def plain(rows: list[str]) -> list[str]:
    return [ansi.strip_ansi(row) for row in rows]


@pytest.mark.parametrize(("width", "height"), [(96, 26), (80, 24), (60, 12), (120, 40)])
def test_the_frame_is_exactly_the_box(width, height):
    rows = trace_view.render(
        SAMPLE, width=width, height=height, elapsed=1.6, names=6, status="done"
    )
    assert len(rows) == height
    for row in rows:
        assert ansi.width(row) <= width


def test_the_result_is_pinned_below_the_events():
    rows = plain(
        trace_view.render(SAMPLE, width=96, height=26, elapsed=1.6, names=6, status="done")
    )
    text = "\n".join(rows)
    assert "the result the model reads" in text
    result_at = next(
        index for index, row in enumerate(rows) if "the result the model reads" in row
    )
    event_at = next(index for index, row in enumerate(rows) if "read(path=builtins.py)" in row)
    assert result_at > event_at
    assert any("'files': 5" in row for row in rows[result_at:])


def test_a_live_run_follows_its_tail_and_a_finished_one_keeps_its_start():
    long = tuple(
        [("meta", "▸ c1 · work · 3 lines")] + [("out", f"line {index}") for index in range(60)]
    )
    live = plain(
        trace_view.render(long, width=90, height=14, elapsed=1.0, names=1, status="running")
    )
    done = plain(trace_view.render(long, width=90, height=14, elapsed=1.0, names=1, status="done"))
    assert any("earlier lines" in row for row in live)
    assert "line 0" not in "\n".join(live)
    assert any("later lines" in row for row in done)
    assert "line 0" in "\n".join(done)


def test_the_program_band_says_how_much_it_cut():
    long_program = (
        ("meta", "▸ c3 · a longer program · 40 lines"),
        *[("code", f"value_{index} = {index}") for index in range(40)],
        ("out", "done"),
        ("status", "✓ c3 done"),
    )
    rows = plain(
        trace_view.render(long_program, width=90, height=20, elapsed=1.6, names=2, status="done")
    )
    text = "\n".join(rows)
    assert "value_0 = 0" in text
    assert "more lines" in text
    assert "value_39 = 39" not in text


def test_a_stop_reason_shows_at_the_foot():
    stopped = (*SAMPLE[:-1], ("status", "✋ stop requested"))
    rows = plain(
        trace_view.render(stopped, width=90, height=22, elapsed=0.9, names=4, status="stopped")
    )
    assert "stop requested" in "\n".join(rows)


def test_the_head_carries_the_cell_the_label_and_the_state():
    rows = plain(
        trace_view.render(SAMPLE, width=96, height=20, elapsed=1.7, names=6, status="done")
    )
    assert rows[0].startswith("c2 · count defs per file")
    assert "6 names" in rows[0] and "done" in rows[0]


def test_an_empty_trace_is_still_the_box():
    rows = trace_view.render((), width=70, height=8)
    assert len(rows) == 8
    assert all(row.strip() == "" for row in plain(rows)[1:])


def test_names_are_read_from_the_run_status():
    assert trace_view.names_in(SAMPLE) == 6
    assert trace_view.names_in([("status", "✓ c1 done · 1 name, 28 B")]) == 1
    assert trace_view.names_in([]) == 0


def test_the_page_uses_the_composer_for_a_traced_job():
    job = JobView(
        id="j1",
        command="python · count defs",
        status="done",
        started=100.0,
        ended=101.7,
        lines_total=45,
        lines=("raw tail line",),
        trace=SAMPLE,
    )
    board = ShellBoard(view=ShellView(jobs=[job]))
    frame = [ansi.strip_ansi(row) for row in board.render(100, 24)]
    text = "\n".join(frame)
    assert "the result the model reads" in text
    assert "raw tail line" not in text
    assert len(frame) == 24
