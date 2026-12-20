"""The gallery demo: three exact frames, and not one stray escape.

The demo is what a person runs to see the whole toolkit, and what
``docs/gallery.md`` embeds verbatim, so these tests pin the two promises the
page makes: every row of a captured frame is exactly ``--cols`` cells, and
untrusted text painted through the renderers can never smuggle a
screen-clearing escape into the output.  The hostile sample lives in the
demo's markdown and table panes; if a renderer regresses, ``--styled`` output
grows an ``ESC`` that is not SGR or an OSC 8 link and the scan below fails.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
from ctx.term import ansi

GALLERY = Path(__file__).resolve().parents[1] / "examples" / "gallery.py"
DOCS = Path(__file__).resolve().parents[1] / "docs" / "gallery.md"
HEADER = re.compile(
    r"^--- frame (?P<index>\d)/(?P<total>\d): (?P<name>[a-z]+) (?P<cols>\d+)x(?P<rows>\d+) ---$"
)
#: The only escapes rows may carry: SGR styling and OSC 8 hyperlinks.
ALLOWED_ESCAPE = re.compile(r"\x1b\[[0-9;:]*m|\x1b\]8;[^\x07\x1b]*(?:\x07|\x1b\\)")

COLS, ROWS = 90, 26


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GALLERY), *args], capture_output=True, text=True, timeout=20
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


def test_capture_is_three_frames_of_exact_cells(capture: str) -> None:
    assert "\x1b" not in capture, "plain capture must strip every escape"
    frames = _frames(capture)
    assert list(frames) == ["markdown", "diff", "table"]
    for name, (cols, rows, lines) in frames.items():
        assert (cols, rows) == (COLS, ROWS), name
        assert len(lines) == ROWS, f"{name} frame has {len(lines)} rows"
        widths = {ansi.width(line) for line in lines}
        assert widths == {COLS}, f"{name} frame rows measure {sorted(widths)}"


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


def test_the_docs_embed_the_real_capture() -> None:
    page = DOCS.read_text(encoding="utf-8")
    for index, name in enumerate(("markdown", "diff", "table"), start=1):
        assert f"--- frame {index}/3: {name} " in page, f"docs/gallery.md lacks frame {index}"
