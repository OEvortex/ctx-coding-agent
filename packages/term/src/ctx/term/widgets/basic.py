"""Display and indicator widgets."""

from __future__ import annotations

from typing import Any

from .. import ansi, chrome
from ..reactive import reactive
from ..widget import Widget

__all__ = ["Digits", "Label", "LoadingIndicator", "ProgressBar", "Rule", "Sparkline", "Static"]


def _fit(rows: list[str], cols: int, height: int) -> list[str]:
    out = [ansi.pad(ansi.clip(row, cols), cols) for row in rows[:height]]
    while len(out) < height:
        out.append(" " * max(0, cols))
    return out


class Label(Widget):
    text = reactive("")

    def __init__(self, text: str = "", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.text = text

    def render(self, cols: int, rows: int) -> list[str]:
        lines = str(self.text).splitlines() or [""]
        wrapped: list[str] = []
        for line in lines:
            wrapped.extend(ansi.wrap(line, cols) or [""])
        return _fit(wrapped, cols, rows)


class Static(Label):
    """A label for static content."""


class Rule(Widget):
    def render(self, cols: int, rows: int) -> list[str]:
        return _fit([chrome.rule(cols)], cols, rows)


class Digits(Widget):
    number = reactive(0)
    style = reactive("plain")

    def __init__(self, number: object = 0, *, style: str = "plain", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.number = number
        self.style = style

    def render(self, cols: int, rows: int) -> list[str]:
        return _fit(chrome.digits(self.number, style=self.style), cols, rows)


class Sparkline(Widget):
    values = reactive(default_factory=list)
    style = reactive("blocks")

    def __init__(
        self,
        values: list[float | int | None] | None = None,
        *,
        style: str = "blocks",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.values = [] if values is None else values
        self.style = style

    def render(self, cols: int, rows: int) -> list[str]:
        return _fit([chrome.sparkline(self.values, cols, style=self.style)], cols, rows)


class ProgressBar(Widget):
    fraction = reactive(0.0)

    def __init__(self, fraction: float = 0.0, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fraction = fraction

    def render(self, cols: int, rows: int) -> list[str]:
        return _fit([chrome.progress(self.fraction, cols)], cols, rows)


class LoadingIndicator(Widget):
    frame = reactive(0)
    reduced = reactive(False)

    def __init__(self, *, reduced: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.reduced = reduced

    def advance(self) -> None:
        self.frame += 1

    def render(self, cols: int, rows: int) -> list[str]:
        return _fit([chrome.spinner(self.frame, reduced=self.reduced)], cols, rows)
