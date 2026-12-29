"""Toast, tooltip, and command palette widgets."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from .. import chrome
from ..events import Message
from ..reactive import reactive
from ..widget import Widget
from .basic import _fit
from .messages import OptionSelected

__all__ = ["CommandPalette", "Toast", "Tooltip"]


class Toast(Widget):
    message = reactive("")
    title = reactive("")

    def __init__(self, message: str = "", *, title: str = "", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.message = message
        self.title = title

    def render(self, cols: int, rows: int) -> list[str]:
        out = chrome.box([str(self.message)], cols, title=str(self.title) or None, style="round")
        return _fit(out, cols, rows)


class Tooltip(Widget):
    text = reactive("")

    def __init__(self, text: str = "", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.text = text

    def render(self, cols: int, rows: int) -> list[str]:
        return _fit([f"ⓘ {self.text}"], cols, rows)


class CommandPalette(Widget):
    can_focus = True
    query = reactive("")
    selected = reactive(0)

    def __init__(
        self, commands: Sequence[tuple[str, Callable[[], None]]] = (), **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.commands = list(commands)
        self.query = ""
        self._top = 0

    def filtered(self) -> list[tuple[str, Callable[[], None]]]:
        needle = str(self.query).strip().lower()
        if not needle:
            return list(self.commands)
        return [(label, action) for label, action in self.commands if needle in label.lower()]

    def render(self, cols: int, rows: int) -> list[str]:
        options = self.filtered()
        if options:
            self.selected = max(0, min(self.selected, len(options) - 1))
        out = [f"> {self.query}"]
        limit = max(0, rows - 1)
        if limit == 0:
            self._top = 0
        else:
            if self.selected < self._top:
                self._top = self.selected
            elif self.selected >= self._top + limit:
                self._top = self.selected - limit + 1
            self._top = max(0, min(self._top, max(0, len(options) - limit)))
        for offset, (label, _action) in enumerate(options[self._top : self._top + limit]):
            index = self._top + offset
            marker = "›" if index == self.selected else " "
            out.append(f"{marker} {label}")
        return _fit(out, cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key == "space":
            key = " "
        if len(key) == 1 and key.isprintable():
            self.query = f"{self.query}{key}"
            self.selected = 0
            self._top = 0
            self.refresh()
            message.stop()
            return
        if key == "backspace":
            self.query = str(self.query)[:-1]
            self.selected = 0
            self._top = 0
            self.refresh()
            message.stop()
            return
        options = self.filtered()
        if not options:
            return
        if key in ("up", "k"):
            self.selected = max(0, self.selected - 1)
        elif key in ("down", "j"):
            self.selected = min(len(options) - 1, self.selected + 1)
        elif key in ("enter", "space", " "):
            label, action = options[self.selected]
            _ = label
            action()
            self.post_message(OptionSelected(control=self))
        else:
            return
        self.refresh()
        message.stop()
