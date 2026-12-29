"""Headless test helpers for ctx.term applications."""

from __future__ import annotations

import time
from contextlib import contextmanager

from . import ansi
from .app import App
from .widget import Widget

__all__ = ["Pilot", "run_test"]


class Pilot:
    """Drive an app synchronously without opening a terminal."""

    def __init__(self, app: App, *, cols: int = 80, rows: int = 24) -> None:
        self.app = app
        self.cols = max(1, int(cols))
        self.rows = max(1, int(rows))
        self.app._size = (self.rows, self.cols)
        self.app.stylesheet.cols = self.cols

    def press(self, key: str) -> None:
        self.app.handle_key(key)
        self.app.pump()

    def mouse(self, event: str) -> None:
        self.app.handle_event(event)
        self.app.pump()

    def pump(self) -> None:
        self.app.pump()

    def tick(self, now: float | None = None) -> None:
        self.app.tick(now)

    def resize(self, cols: int, rows: int) -> None:
        self.cols = max(1, int(cols))
        self.rows = max(1, int(rows))
        self.app._size = (self.rows, self.cols)
        self.app.stylesheet.cols = self.cols
        self.app._notify_resize(self.cols, self.rows)
        self.app.refresh()

    def query(self, selector: str) -> list[Widget]:
        return self.app.screen.query(selector)

    def query_one(self, selector: str) -> Widget:
        return self.app.screen.query_one(selector)

    def screen_rows(self) -> list[str]:
        self.app.pump()
        return self.app.screen.render_styled(self.cols, self.rows)

    def snapshot(self, *, colored: bool = False) -> str:
        rows = self.screen_rows()
        if not colored:
            rows = [ansi.strip_ansi(row) for row in rows]
        return "\n".join(rows)

    def wait_for_paint(self, *, timeout: float = 0.0) -> list[str]:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            self.app.pump()
            if not self.app._queue and not self.app._workers:
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        return self.screen_rows()


@contextmanager
def run_test(app: App, *, cols: int = 80, rows: int = 24):
    yield Pilot(app, cols=cols, rows=rows)
