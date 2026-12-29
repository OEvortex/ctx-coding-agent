"""Messages and input events for the ctx.term application runtime."""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "Blur",
    "Focus",
    "Key",
    "Message",
    "Mount",
    "Mouse",
    "Notification",
    "Resize",
    "ScreenResume",
    "ScreenSuspend",
    "Unmount",
    "handler_name",
]


class Message:
    """Base class for messages delivered to widgets, screens and apps."""

    bubble = True

    def __init__(self, *, control: Any = None) -> None:
        self.sender: Any = None
        self.control = control
        self._stopped = False
        self._default_prevented = False

    def stop(self) -> None:
        self._stopped = True

    def prevent_default(self) -> None:
        self._default_prevented = True

    @property
    def is_stopped(self) -> bool:
        return self._stopped

    @property
    def default_prevented(self) -> bool:
        return self._default_prevented


class Key(Message):
    def __init__(self, key: str, *, control: Any = None) -> None:
        super().__init__(control=control)
        self.key = key
        self.name = key

    def __repr__(self) -> str:
        return f"Key({self.key!r})"


class Mouse(Message):
    def __init__(self, event: str, *, control: Any = None) -> None:
        super().__init__(control=control)
        self.event = event

    def __repr__(self) -> str:
        return f"Mouse({self.event!r})"


class Notification(Message):
    def __init__(
        self, message: str, *, title: str = "", severity: str = "info", control: Any = None
    ) -> None:
        super().__init__(control=control)
        self.message = message
        self.title = title
        self.severity = severity


class Resize(Message):
    def __init__(self, cols: int, rows: int, *, control: Any = None) -> None:
        super().__init__(control=control)
        self.cols = cols
        self.rows = rows


class Mount(Message):
    bubble = False


class Unmount(Message):
    bubble = False


class Focus(Message):
    pass


class Blur(Message):
    pass


class ScreenResume(Message):
    pass


class ScreenSuspend(Message):
    pass


def handler_name(message: Message) -> str:
    """The ``on_*`` method name for *message*'s class."""
    name = type(message).__name__
    return "on_" + re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
