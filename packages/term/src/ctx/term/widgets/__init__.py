"""Widget adapters for the existing ctx.term row primitives."""

from __future__ import annotations

from collections.abc import Callable

from ..composer import Composer
from ..menu import Picker
from ..viewport import Viewport
from ..widget import Widget
from .bars import Footer, Header
from .basic import Digits, Label, LoadingIndicator, ProgressBar, Rule, Sparkline, Static
from .collapsible import Accordion, Collapsible
from .containers import Container, Grid, Horizontal, Vertical
from .controls import Button, Checkbox, Input, Slider, Switch, TextArea
from .data import DataTable, DirectoryTree, Log, RichLog, Tree
from .feedback import CommandPalette, Toast, Tooltip
from .messages import Changed, OptionSelected, Pressed, Submitted
from .overlay import ModalContainer, Overlay
from .rich import Diff, Markdown, MarkdownViewer
from .scroll import Scrollbar, ScrollView, render_scrollbar
from .selection import ListView, OptionList, RadioSet, Select
from .tabs import TabbedContent

__all__ = [
    "Accordion",
    "Button",
    "Changed",
    "Checkbox",
    "Collapsible",
    "CommandPalette",
    "ComposerWidget",
    "Container",
    "DataTable",
    "Diff",
    "Digits",
    "DirectoryTree",
    "Footer",
    "Grid",
    "Header",
    "Horizontal",
    "Input",
    "Label",
    "ListView",
    "LoadingIndicator",
    "Log",
    "Markdown",
    "MarkdownViewer",
    "ModalContainer",
    "OptionList",
    "OptionSelected",
    "Overlay",
    "PickerWidget",
    "Pressed",
    "ProgressBar",
    "RadioSet",
    "RichLog",
    "RowsWidget",
    "Rule",
    "ScrollView",
    "Scrollbar",
    "Select",
    "Slider",
    "Sparkline",
    "Static",
    "Submitted",
    "Switch",
    "TabbedContent",
    "TextArea",
    "Toast",
    "Tooltip",
    "Tree",
    "Vertical",
    "ViewportWidget",
    "render_scrollbar",
]


class ComposerWidget(Widget):
    """A focused widget wrapper around :class:`ctx.term.composer.Composer`."""

    def __init__(self, composer: Composer | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.composer = composer or Composer()

    def render(self, cols: int, rows: int) -> list[str]:
        return self.composer.rows(cols, rows)[0]


class PickerWidget(Widget):
    """A widget wrapper around :class:`ctx.term.menu.Picker`."""

    def __init__(self, picker: Picker, **kwargs) -> None:
        super().__init__(**kwargs)
        self.picker = picker

    def render(self, cols: int, rows: int) -> list[str]:
        return self.picker.render(cols)


class ViewportWidget(Widget):
    """A widget wrapper around :class:`ctx.term.viewport.Viewport`."""

    def __init__(self, viewport: Viewport | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.viewport = viewport or Viewport()

    def render(self, cols: int, rows: int) -> list[str]:
        return self.viewport.visible(cols, rows)


class RowsWidget(Widget):
    """A widget whose rows come from a host-supplied render function."""

    def __init__(self, rows: Callable[[int, int], list[str]], **kwargs) -> None:
        super().__init__(**kwargs)
        self._rows = rows

    def render(self, cols: int, rows: int) -> list[str]:
        return self._rows(cols, rows)
