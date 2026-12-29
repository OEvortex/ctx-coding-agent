"""The gallery demo: every pane in exact cells, the same bytes twice, no stray escape.

The demo is what a person runs to see the whole toolkit, and what
``docs/gallery.md`` embeds, so these tests pin the promises the page makes:
``--capture`` paints one frame per pane, every row of a captured frame is
exactly ``--cols`` cells, two runs print the same bytes, and untrusted text
painted through the renderers can never smuggle a screen-clearing escape into
the output.  The hostile sample lives in the demo's markdown and table panes;
if a renderer regresses, ``--styled`` output grows an ``ESC`` that is not SGR
or an OSC 8 link and the scan below fails.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from ctx.term import ansi

GALLERY = Path(__file__).resolve().parents[1] / "examples" / "gallery.py"
DOCS = Path(__file__).resolve().parents[1] / "docs" / "gallery.md"
HEADER = re.compile(
    r"^--- frame (?P<index>\d+)/(?P<total>\d+): (?P<name>[a-z]+) (?P<cols>\d+)x(?P<rows>\d+) ---$"
)
#: The only escapes rows may carry: SGR styling and OSC 8 hyperlinks.
ALLOWED_ESCAPE = re.compile(r"\x1b\[[0-9;:]*m|\x1b\]8;[^\x07\x1b]*(?:\x07|\x1b\\)")

#: Every pane, in tab order: ``--capture`` prints one frame each.
PANES = (
    "markdown",
    "mermaid",
    "diff",
    "table",
    "chrome",
    "numbers",
    "menu",
    "genui",
    "graphics",
    "files",
    "stream",
)

COLS, ROWS = 90, 26


#: Variables that flip the gallery's output: ``--capture`` promises the same
#: bytes on every run, but the graphics pane still asks whether the terminal is
#: truecolor, and the theme follows ``NO_COLOR``/``VX_THEME``. Scrub them so the
#: subprocess sees a fixed environment: the in-process ``hermetic_env`` fixture
#: is function-scoped and runs *after* the module-scoped ``capture`` fixture
#: built its frame, so it cannot pin the subprocess on its own.
_SCRUB_NV = (
    "COLORTERM",
    "NO_COLOR",
    "FORCE_COLOR",
    "CLICOLOR_FORCE",
    "COLORFGBG",
    "VX_THEME",
    "VX_AMBIGUOUS_WIDTH",
    "VX_REDUCED_MOTION",
)


def _capture_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in _SCRUB_NV:
        env.pop(name, None)
    env["TERM"] = "xterm-256color"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GALLERY), *args],
        capture_output=True,
        text=True,
        timeout=20,
        env=_capture_env(),
    )


def _frames(text: str) -> dict[str, tuple[int, int, list[str]]]:
    """``{name: (cols, rows, row_texts)}`` from a ``--capture`` run."""
    frames: dict[str, tuple[int, int, list[str]]] = {}
    current: tuple[int, int, list[str]] | None = None
    for line in text.splitlines():
        header = HEADER.match(line)
        if header:
            current = (int(header["cols"]), int(header["rows"]), [])
            frames[header["name"]] = current
            continue
        if current is not None:
            current[2].append(line)
    return frames


@pytest.fixture(scope="module")
def capture() -> str:
    result = _run("--capture", "--cols", str(COLS), "--rows", str(ROWS))
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_capture_is_a_frame_per_pane_of_exact_cells(capture: str) -> None:
    assert "\x1b" not in capture, "plain capture must strip every escape"
    frames = _frames(capture)
    assert list(frames) == list(PANES), "every pane, in tab order"
    for index, name in enumerate(PANES, start=1):
        assert f"--- frame {index}/{len(PANES)}: {name} {COLS}x{ROWS} ---" in capture, name
        cols, rows, lines = frames[name]
        assert (cols, rows) == (COLS, ROWS), name
        assert len(lines) == ROWS, f"{name} frame has {len(lines)} rows"
        widths = {ansi.width(line) for line in lines}
        assert widths == {COLS}, f"{name} frame rows measure {sorted(widths)}"


def test_capture_is_the_same_bytes_twice(capture: str) -> None:
    again = _run("--capture", "--cols", str(COLS), "--rows", str(ROWS))
    assert again.returncode == 0, again.stderr
    assert again.stdout == capture, "a capture frame read a clock or the environment"


def test_capture_never_smuggles_an_escape() -> None:
    result = _run("--capture", "--styled", "--cols", str(COLS), "--rows", str(ROWS))
    assert result.returncode == 0, result.stderr
    text = result.stdout
    assert "\x1b[" in text, "styled capture should still carry SGR styling"
    assert "\x1b]8;" in text, "the markdown link should still be an OSC 8 hyperlink"
    assert "PWNED" not in text, "an OSC that retitles the terminal reached the rows"
    assert "this red survives" in text, "SGR inside untrusted text must be kept"
    leftover = ALLOWED_ESCAPE.sub("", text)
    assert "\x1b" not in leftover, f"raw escape survived: {leftover!r}"[:200]


def test_without_a_tty_it_paints_one_plain_frame() -> None:
    result = _run("--cols", "72", "--rows", "20")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 20
    assert "\x1b" not in result.stdout
    assert {ansi.width(line) for line in lines} == {72}


@pytest.mark.parametrize(("requested", "expected"), [(10, 24), (24, 24), (31, 31)])
def test_capture_rows_match_the_floored_requested_width(requested: int, expected: int) -> None:
    result = _run("--capture", "--cols", str(requested))
    assert result.returncode == 0, result.stderr
    rows = [line for line in result.stdout.splitlines() if not line.startswith("--- frame")]
    assert {ansi.width(row) for row in rows} == {expected}


def test_the_docs_still_embed_the_documented_panes() -> None:
    # The page embeds the first three frames; the rest are its table's job.
    # Re-embedding after a frame change is the docs owner's commit.
    page = DOCS.read_text(encoding="utf-8")
    for name in PANES[:3]:
        assert f": {name} 100x40 ---" in page, f"docs/gallery.md lost its {name} frame"


def test_live_gallery_tracks_the_terminal_unless_given_a_size(monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("gallery_under_test", GALLERY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    class _TTY:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(module, "sys", SimpleNamespace(stdin=_TTY(), stdout=_TTY()))
    monkeypatch.setenv("TERM", "xterm-256color")
    seen: list = []
    monkeypatch.setattr(module, "run_live", lambda gallery, term=None: seen.append(gallery) or 0)

    module.main([])
    assert seen[-1].fixed is False
    module.main(["--cols", "120"])
    assert seen[-1].fixed is True
    assert (seen[-1].cols, seen[-1].rows) == (120, 30)
