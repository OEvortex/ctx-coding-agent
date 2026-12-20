"""The genui demo's painter: a row is cleared before it is painted.

A trailing ``ESC[K`` erases the cell the cursor sits on, which is the row's
last cell after a row that fills the width -- a 100-column card border lost
its right corner in tmux. These tests pin the ordering, and that the demo's
finished frame really does contain rows that fill the pane.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

from ctx.term import ansi

DEMO = Path(__file__).resolve().parents[1] / "examples" / "genui_demo.py"
ROW_MOVE = re.compile(r"\x1b\[(\d+);1H(.*?)(?=\x1b\[\d+;1H|\x1b\[J)", re.S)


def _demo_module():
    spec = importlib.util.spec_from_file_location("genui_demo_under_test", DEMO)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # ``dataclass`` resolves string annotations through ``sys.modules``.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _Sink:
    def __init__(self) -> None:
        self.out = ""

    def write(self, text: str) -> None:
        self.out += text


def test_each_row_is_cleared_before_it_is_painted():
    demo = _demo_module()
    sink = _Sink()
    demo.paint(sink, ["ab", "c"], height=2, cols=2, scroll=0)
    moves = ROW_MOVE.findall(sink.out)
    assert [index for index, _body in moves] == ["1", "2"]
    for _index, body in moves:
        assert body.startswith("\x1b[K"), body  # cleared first
        assert "\x1b[K" not in body[4:], body  # and never after the text


def test_a_full_width_row_keeps_its_cells():
    demo = _demo_module()
    sink = _Sink()
    demo.paint(sink, ["x" * 20], height=1, cols=20, scroll=0)
    body = ROW_MOVE.findall(sink.out)[0][1]
    assert body == "\x1b[K" + "x" * 20


def test_the_finished_frame_has_full_width_rows():
    result = subprocess.run(
        [sys.executable, str(DEMO), "--static", "100"], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    widths = [ansi.width(row) for row in result.stdout.splitlines()]
    assert 100 in widths
    assert max(widths) == 100
