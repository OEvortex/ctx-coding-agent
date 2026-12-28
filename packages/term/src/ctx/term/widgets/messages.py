"""Messages emitted by input and selection widgets."""

from __future__ import annotations

from ..events import Message

__all__ = ["Changed", "OptionSelected", "Pressed", "Submitted"]


class Changed(Message):
    """A control's value changed."""


class Pressed(Message):
    """A button was activated."""


class Submitted(Message):
    """A text input was submitted."""


class OptionSelected(Message):
    """An option in a list or select was chosen."""
