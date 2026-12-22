"""The terminal drawer controller: one job's output, open over the transcript.

The drawer itself is :class:`ctx.code.tui.panels.TerminalPanel`. This module owns
only the state around it -- which job is open, where the box sat in the last
frame, and the keys that scroll, stop and close it -- so the app routes to it
instead of carrying the drawer in its own body.
"""

from __future__ import annotations

import asyncio

from ctx.code.tui import panels
from ctx.code.tui.page import PageHost
from ctx.term import ansi

#: A wheel notch over the drawer moves this many lines.
WHEEL_STEP = 3

#: Keys that close the drawer rather than falling through to the composer.
CLOSE_KEYS = frozenset({"esc", "q", "enter", "left", "ctrl+w"})
KILL_KEYS = frozenset({"k", "ctrl+k", "ctrl+x"})


class TerminalDrawer:
    """The one job whose output is open, if any.

    ``panel`` is :data:`None` while the drawer is closed, which is the whole of
    its state besides the rect of the last frame. The app routes a key here first
    and only sees it if :meth:`key` returns ``False``.
    """

    def __init__(self, host: PageHost) -> None:
        self._host = host
        self.panel: panels.TerminalPanel | None = None
        #: The drawer's ``(x, y, width, height)`` in the last frame, if any.
        self.rect: tuple[int, int, int, int] | None = None

    @property
    def open(self) -> bool:
        return self.panel is not None

    # -- the app's entry points --------------------------------------------

    def toggle(self, job_id: str) -> None:
        """Open ``job_id``, or close the drawer if it is already showing."""
        from ctx.code.jobs import REGISTRY

        job = REGISTRY.get(job_id)
        if job is None:
            return
        if self.panel is not None and self.panel.job is job:
            self.panel = None
        else:
            self.panel = panels.TerminalPanel(job=job)
        self.rect = None
        self._host._draw()

    def close(self) -> None:
        self.panel = None
        self.rect = None
        self._host._draw()

    def key(self, key: str) -> bool:
        """The drawer's keys. Anything else falls through to the composer."""
        panel = self.panel
        if panel is None:
            return False
        if key in CLOSE_KEYS:
            self.close()
            return True
        body_h = max(1, panel.height(self._host._body_rows) - 2)
        if key == "end":
            panel.scroll = panel.max_scroll()
            panel.follow = True
        elif key in ("up", "down", "pgup", "pgdn", "home"):
            # Reading back through the output stops the tail moving under the
            # eye; `end` is how you rejoin it.
            back = {"up": 1, "pgup": body_h, "home": panel.max_scroll()}.get(key, 0)
            step = {"down": 1, "pgdn": body_h}.get(key, 0)
            panel.follow = False
            panel.scroll = max(0, min(panel.max_scroll(), panel.first_line(body_h) - back + step))
        elif key in KILL_KEYS:
            self.kill()
            return True
        else:
            return False
        self._host._draw()
        return True

    def kill(self) -> None:
        """SIGTERM the group off the event loop, so the drawer keeps drawing."""
        from ctx.code.jobs import REGISTRY

        panel = self.panel
        if panel is None:
            return
        asyncio.get_event_loop().create_task(REGISTRY.kill(panel.job))
        self._host._draw()

    # -- the frame ---------------------------------------------------------

    def over(self, y: int) -> bool:
        """True when the 1-based row ``y`` is inside the drawer."""
        rect = self.rect
        return rect is not None and rect[1] <= y - 1 < rect[1] + rect[3]

    def wheel(self, action: str) -> bool:
        """Scroll the drawer when the wheel is over it; ``False`` otherwise."""
        panel = self.panel
        if panel is None:
            return False
        step = WHEEL_STEP if action == "wheelup" else -WHEEL_STEP
        panel.scroll = max(0, min(panel.max_scroll(), panel.scroll - step))
        self._host._draw()
        return True

    def overlay(self, rows: list[str], main: int) -> list[str]:
        """Put the drawer over the transcript's columns, above the composer.

        The band under the box is blanked to the transcript's width only: the
        panel keeps its list, so another terminal is still one click away.
        """
        panel = self.panel
        if panel is None:
            return rows
        main = max(1, main)
        width = min(panels.TerminalPanel.width(main), main)
        height = panels.TerminalPanel.height(len(rows))
        box = panel.rows(width, height)
        left = max(0, (main - width) // 2)
        top = max(0, len(rows) - height - 1)
        self.rect = (left, top, width, height)
        out = list(rows)
        for index, line in enumerate(box):
            y = top + index
            if not 0 <= y < len(out):
                continue
            out[y] = " " * left + line + " " * max(0, main - left - ansi.width(line))
        return out


__all__ = ["CLOSE_KEYS", "KILL_KEYS", "WHEEL_STEP", "TerminalDrawer"]
