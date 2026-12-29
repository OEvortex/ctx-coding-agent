"""Input and control widgets."""

from __future__ import annotations

from typing import Any

from .. import chrome
from ..composer import Composer
from ..events import Message
from ..reactive import reactive
from ..widget import Widget
from .basic import _fit
from .messages import Changed, Pressed, Submitted

__all__ = ["Button", "Checkbox", "Input", "Slider", "Switch", "TextArea"]


class Input(Widget):
    can_focus = True
    placeholder = reactive("")

    def __init__(self, value: str = "", *, placeholder: str = "", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.composer = Composer(text=value, cursor=len(value))
        self.placeholder = placeholder

    @property
    def value(self) -> str:
        return self.composer.text

    @value.setter
    def value(self, text: str) -> None:
        old = self.composer.text
        self.composer.set(str(text))
        if self.composer.text != old and self.mounted:
            self.post_message(Changed(control=self))
        self.refresh()

    def render(self, cols: int, rows: int) -> list[str]:
        marker = "› " if self.has_focus else "  "
        if not self.composer.text and self.placeholder:
            line = f"{marker}{self.placeholder}"
            return _fit([line], cols, rows)
        rendered, _, _ = self.composer.rows(cols, 1, prompt="", continuation="")
        return _fit([f"{marker}{rendered[0]}" if rendered else marker], cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key == "space":
            key = " "
        before = self.value
        if key.startswith("paste:"):
            chunk = key[len("paste:") :].replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
            if chunk:
                self.composer.insert(chunk)
        elif len(key) == 1 and key.isprintable():
            self.composer.insert(key)
        elif key == "backspace":
            self.composer.backspace()
        elif key == "delete":
            self.composer.delete()
        elif key == "left":
            self.composer.left()
        elif key == "right":
            self.composer.right()
        elif key in ("home", "ctrl+a"):
            self.composer.line_start() if key == "home" else self.composer.move(-len(self.value))
        elif key == "end":
            self.composer.line_end()
        elif key == "enter":
            self.post_message(Submitted(control=self))
            message.stop()
            return
        else:
            return
        if self.value != before and self.mounted:
            self.post_message(Changed(control=self))
        self.refresh()
        message.stop()


class TextArea(Widget):
    can_focus = True

    def __init__(self, value: str = "", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.composer = Composer(text=value, cursor=len(value))
        self._cols = 80

    @property
    def value(self) -> str:
        return self.composer.text

    @value.setter
    def value(self, text: str) -> None:
        old = self.composer.text
        self.composer.set(str(text))
        if self.composer.text != old and self.mounted:
            self.post_message(Changed(control=self))
        self.refresh()

    def render(self, cols: int, rows: int) -> list[str]:
        self._cols = max(1, cols)
        rendered, _, _ = self.composer.rows(cols, rows, prompt="", continuation="")
        return _fit(rendered, cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key == "space":
            key = " "
        before = self.value
        if key.startswith("paste:"):
            chunk = key[len("paste:") :].replace("\r\n", "\n").replace("\r", "\n")
            if chunk:
                self.composer.insert(chunk)
        elif len(key) == 1 and key.isprintable():
            self.composer.insert(key)
        elif key == "enter":
            self.composer.insert("\n")
        elif key == "backspace":
            self.composer.backspace()
        elif key == "delete":
            self.composer.delete()
        elif key == "left":
            self.composer.left()
        elif key == "right":
            self.composer.right()
        elif key == "up":
            self.composer.move_row(-1, self._cols)
        elif key == "down":
            self.composer.move_row(1, self._cols)
        elif key == "home":
            self.composer.line_start()
        elif key == "end":
            self.composer.line_end()
        else:
            return
        if self.value != before and self.mounted:
            self.post_message(Changed(control=self))
        self.refresh()
        message.stop()


class Button(Widget):
    can_focus = True
    label = reactive("")
    disabled = reactive(False)

    def __init__(self, label: str = "", *, disabled: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.label = label
        self.disabled = disabled

    def press(self) -> None:
        if not self.disabled:
            self.post_message(Pressed(control=self))

    def render(self, cols: int, rows: int) -> list[str]:
        marker = "›" if self.has_focus else " "
        return _fit([f"{marker} [{self.label}]"], cols, rows)

    def on_key(self, message: Message) -> None:
        if getattr(message, "key", "") in ("enter", "space", " "):
            self.press()
            message.stop()


class Checkbox(Widget):
    can_focus = True
    label = reactive("")
    value = reactive(False)

    def __init__(self, label: str = "", *, value: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.label = label
        self.value = value

    def toggle(self) -> None:
        self.value = not self.value
        self.post_message(Changed(control=self))

    def render(self, cols: int, rows: int) -> list[str]:
        marker = "› " if self.has_focus else "  "
        mark = "x" if self.value else " "
        return _fit([f"{marker}[{mark}] {self.label}"], cols, rows)

    def on_key(self, message: Message) -> None:
        if getattr(message, "key", "") in ("enter", "space", " "):
            self.toggle()
            message.stop()


class Switch(Checkbox):
    """A boolean toggle control."""

    def render(self, cols: int, rows: int) -> list[str]:
        marker = "› " if self.has_focus else "  "
        mark = "●" if self.value else " "
        return _fit([f"{marker}[{mark}] {self.label}"], cols, rows)


class Slider(Widget):
    can_focus = True
    value = reactive(0.0)
    minimum = reactive(0.0)
    maximum = reactive(100.0)
    step = reactive(1.0)
    label = reactive("")

    def __init__(
        self,
        value: float = 0.0,
        *,
        minimum: float = 0.0,
        maximum: float = 100.0,
        step: float = 1.0,
        label: str = "",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.minimum = minimum
        self.maximum = maximum
        self.step = step
        self.label = label
        self.value = self._clamp(value)

    def _clamp(self, value: float) -> float:
        return max(self.minimum, min(self.maximum, float(value)))

    def set_value(self, value: float) -> None:
        new = self._clamp(value)
        if new != self.value:
            self.value = new
            self.post_message(Changed(control=self))

    def render(self, cols: int, rows: int) -> list[str]:
        span = self.maximum - self.minimum
        fraction = 0.0 if span == 0 else (self.value - self.minimum) / span
        marker = "› " if self.has_focus else "  "
        label = f"{marker}{self.label} " if self.label else marker
        suffix = f" {self.value:g}"
        track_width = max(1, cols - len(label) - len(suffix))
        bar = chrome.progress(fraction, track_width)
        return _fit([f"{label}{bar}{suffix}"], cols, rows)

    def on_key(self, message: Message) -> None:
        key = getattr(message, "key", "")
        if key in ("right", "up", "l", "+"):
            self.set_value(self.value + self.step)
        elif key in ("left", "down", "h", "-"):
            self.set_value(self.value - self.step)
        elif key == "home":
            self.set_value(self.minimum)
        elif key == "end":
            self.set_value(self.maximum)
        else:
            return
        message.stop()
