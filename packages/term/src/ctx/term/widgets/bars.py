"""Header and footer bars."""

from __future__ import annotations

from typing import Any

from .. import chrome
from ..reactive import reactive
from ..widget import Widget
from .basic import _fit

__all__ = ["Footer", "Header"]


class Header(Widget):
    title = reactive("")
    subtitle = reactive("")

    def __init__(self, title: str = "", *, subtitle: str = "", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.title = title
        self.subtitle = subtitle

    def render(self, cols: int, rows: int) -> list[str]:
        out = [chrome.status(cols=cols, left=str(self.title), right=str(self.subtitle))]
        if rows > 1:
            out.append(chrome.rule(cols))
        return _fit(out, cols, rows)


class Footer(Widget):
    hints = reactive(default_factory=list)

    def __init__(self, hints: list[str] | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.hints = [] if hints is None else hints

    def render(self, cols: int, rows: int) -> list[str]:
        hints = self.hints
        if not hints and self.app is not None:
            hints = [
                f"{binding.key} {binding.description or binding.action}"
                for binding in self.app.commands()
            ]
        left = "  ".join(str(hint) for hint in hints)
        return _fit([chrome.status(cols=cols, left=left)], cols, rows)
