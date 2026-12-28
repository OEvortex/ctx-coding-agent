"""The widget demo runs headless: ``--help`` and ``--capture`` need no terminal."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from ctx.term import ansi

DEMO = Path(__file__).resolve().parents[1] / "examples" / "widget_demo.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(DEMO), *args], capture_output=True, text=True, timeout=20
    )


def test_help_exits_cleanly_without_a_tty():
    result = _run("--help")
    assert result.returncode == 0, result.stderr
    assert "--capture" in result.stdout
    assert "Traceback" not in result.stderr


def test_capture_paints_the_requested_frame_without_a_tty():
    result = _run("--capture", "--cols", "60", "--rows", "12")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 12
    assert "\x1b" not in result.stdout
    assert {ansi.width(line) for line in lines} == {60}
    assert any("Ada" in line for line in lines)


def test_piped_stdout_paints_a_plain_frame_instead_of_crashing():
    result = _run()
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    assert any("Notifications" in line for line in result.stdout.splitlines())
