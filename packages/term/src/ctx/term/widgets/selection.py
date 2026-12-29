"""Selection widgets: option lists, radio sets, and selects."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..events import Message
from ..reactive import reactive
from ..widget import Widget
from .basic import _fit
from .messages import Changed, OptionSelected

__all__ = ["ListView", "OptionList", "RadioSet", "Select"]


def _normalize(options: Sequence[str | tuple[str, Any]]) -> list[tuple[str, Any]]:
    result: list[tuple[str, Any]] = []
    for option in options:
        if isinstance(option, tuple):
            label = str(option[0])
            value = option[1] if len(option) > 1 else label
        else:
            label = value = str(option)
        result.append((label, value))
    return result


def _window_start(count: int, selected: int, rows: int) -> int:
    if count <= rows:
        return 0
    return max(0, min(selected - rows + 1, count - rows))


class OptionList(Widget):
    can_focus = True
    selected = reactive(0)

    def __init__(
        self, options: Sequence[str | tuple[str, Any]] = (), *, selected: int = 0, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.options = _normalize(options)
        self.selected = 0
        if self.options:
            self.selected = max(0, min(int(selected), len(self.options) - 1))

    def select(self, index: int) -> None:
        if not self.options:
            return
        self.selected = max(0, min(int(index), len(self.options) - 1))
        self.refresh()

    @property
    def selected_value(self) -> Any:
        if not self.options:
            return None
        return self.options[self.selected][1]

    def render(self, cols: int, rows: int) -> list[str]:
        visible = max(0, rows)
        start = _window_start(len(self.options), self.selected, visible)
        out = []
        for index, (label, _value) in enumerate(
            self.options[start : start + visible], start=start
        ):
            marker = "›" if index == self.selected else " "
            out.append(f"{marker} {label}")
        return _fit(out, cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key in ("up", "k"):
            self.select(self.selected - 1)
        elif key in ("down", "j"):
            self.select(self.selected + 1)
        elif key == "home":
            self.select(0)
        elif key == "end":
            self.select(len(self.options) - 1)
        elif key in ("enter", "space", " "):
            self.post_message(OptionSelected(control=self))
        else:
            return
        message.stop()


class ListView(OptionList):
    """A selectable vertical list."""


class RadioSet(Widget):
    can_focus = True
    selected = reactive(0)

    def __init__(
        self, options: Sequence[str | tuple[str, Any]] = (), *, selected: int = 0, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.options = _normalize(options)
        self.selected = 0
        if self.options:
            self.selected = max(0, min(int(selected), len(self.options) - 1))

    def select(self, index: int) -> None:
        if not self.options:
            return
        new = max(0, min(int(index), len(self.options) - 1))
        if new != self.selected:
            self.selected = new
            self.post_message(Changed(control=self))
        self.refresh()

    @property
    def value(self) -> Any:
        if not self.options:
            return None
        return self.options[self.selected][1]

    def render(self, cols: int, rows: int) -> list[str]:
        visible = max(0, rows)
        start = _window_start(len(self.options), self.selected, visible)
        out = []
        for index, (label, _value) in enumerate(
            self.options[start : start + visible], start=start
        ):
            mark = "●" if index == self.selected else "○"
            out.append(f"({mark}) {label}")
        return _fit(out, cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key in ("up", "k"):
            self.select(self.selected - 1)
        elif key in ("down", "j"):
            self.select(self.selected + 1)
        elif key == "home":
            self.select(0)
        elif key == "end":
            self.select(len(self.options) - 1)
        else:
            return
        message.stop()


class Select(Widget):
    can_focus = True
    active = reactive(0)
    expanded = reactive(False)

    def __init__(
        self, options: Sequence[str | tuple[str, Any]] = (), *, active: int = 0, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.options = _normalize(options)
        self._value_index = 0
        if self.options:
            self._value_index = max(0, min(int(active), len(self.options) - 1))
        self.active = self._value_index

    @property
    def value(self) -> Any:
        if not self.options:
            return None
        return self.options[self._value_index][1]

    def render(self, cols: int, rows: int) -> list[str]:
        if not self.options:
            return _fit([""], cols, rows)
        focus = "› " if self.has_focus else "  "
        if not self.expanded:
            label = self.options[self._value_index][0]
            return _fit([f"{focus}{label} ▾"], cols, rows)
        visible = max(0, rows)
        start = _window_start(len(self.options), self.active, visible)
        out = []
        for index, (label, _value) in enumerate(
            self.options[start : start + visible], start=start
        ):
            marker = "›" if index == self.active else " "
            out.append(f"{focus}{marker} {label}")
        return _fit(out, cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key == "esc":
            if self.expanded:
                self.expanded = False
                self.active = self._value_index
                self.refresh()
                message.stop()
            return
        if key in ("enter", "space", " "):
            if self.expanded:
                changed = self.active != self._value_index
                self._value_index = self.active
                self.expanded = False
                if changed:
                    self.post_message(Changed(control=self))
                self.post_message(OptionSelected(control=self))
            else:
                self.active = self._value_index
                self.expanded = True
            self.refresh()
            message.stop()
            return
        if not self.expanded:
            return
        if key in ("up", "k"):
            if self.active > 0:
                self.active -= 1
            message.stop()
        elif key in ("down", "j"):
            if self.active < len(self.options) - 1:
                self.active += 1
            message.stop()
        elif key == "home":
            self.active = 0
            self.refresh()
            message.stop()
        elif key == "end":
            self.active = max(0, len(self.options) - 1)
            self.refresh()
            message.stop()
