"""Regression tests for the TUI input/render hot paths.

Covers the typing-echo draw request, the @path scan guard on long prompts,
and the target-prompt cache used by frame contributors.
"""

from __future__ import annotations

import asyncio
from typing import Any, cast

import ctx.code.app as app_module
from ctx.code.app import VxApp
from ctx.code.tui import blocks
from ctx.term import ansi


class RecordingTerminal:
    _fd = -1

    def __init__(self) -> None:
        self.cols, self.rows = 100, 26
        self.writes: list[str] = []
        self.pending = b""
        self.eof = False

    def size(self) -> tuple[int, int]:
        return self.rows, self.cols

    def write(self, data: str) -> None:
        self.writes.append(data)

    def enter(self) -> None:
        pass

    def exit(self) -> None:
        pass

    def read_available(self) -> bytes:
        data = self.pending
        self.pending = b""
        return data


def make_app() -> tuple[VxApp, RecordingTerminal]:
    term = RecordingTerminal()
    app = VxApp(cwd="/tmp", terminal=cast(Any, term))
    app._ready = asyncio.Event()
    app._ready.set()
    return app, term


def frame_text(app: VxApp) -> str:
    return "\n".join(ansi.strip_ansi(row) for row in app._frame)


def test_typing_paints_without_waiting_for_a_tick():
    app, term = make_app()
    app._draw(force=True)
    term.writes.clear()
    term.pending = b"a"
    app._on_stdin()
    assert term.writes, "typing did not paint a frame immediately"
    assert "❯ a" in frame_text(app)


def test_batch_of_typed_keys_paints_once():
    app, term = make_app()
    app._draw(force=True)
    term.writes.clear()
    term.pending = b"hello"
    app._on_stdin()
    assert len(term.writes) == 1
    assert "❯ hello" in frame_text(app)


def test_atpath_menu_does_not_scan_without_an_at_sign(monkeypatch):
    app, _term = make_app()
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(
        app_module, "parse_at", lambda text, cursor: calls.append((text, cursor)) or None
    )
    app._input = "word " * 500
    app._cursor = len(app._input)
    app._refresh_atpath_menu()
    assert calls == []


def test_atpath_menu_still_parses_when_an_at_sign_is_present(monkeypatch):
    app, _term = make_app()
    parsed: list[tuple[str, int]] = []
    monkeypatch.setattr(
        app_module, "parse_at", lambda text, cursor: parsed.append((text, cursor)) or None
    )
    app._input = "look at @readme"
    app._cursor = len(app._input)
    app._refresh_atpath_menu()
    assert parsed == [("look at @readme", len("look at @readme"))]


def test_last_user_prompt_cache_refreshes_when_the_transcript_changes():
    app, _term = make_app()
    app.viewport.add(blocks.Notice(body="first"))
    assert app._last_user_prompt() is None
    app.viewport.add(blocks.UserTurn(text="one"))
    assert app._last_user_prompt() == "one"
    app.viewport.add(blocks.Notice(body="between"))
    assert app._last_user_prompt() == "one"
    app.viewport.add(blocks.UserTurn(text="two"))
    assert app._last_user_prompt() == "two"
