"""What the renderer hands the runtime.

``_Ctx`` is one paint pass (width, focus/hover, the origin a component sits
at, and the focusables it collects as it goes); ``_Focusable`` is one
interactive widget: its hit region, binding, and the track/segment/option
geometry a click or drag resolves against."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class _Focusable:
    kind: str
    binding: str | None = None
    action: object = None
    label: str = ""
    options: list = field(default_factory=list)  # (value, label, description)
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    input_type: str = "text"
    disabled: bool = False
    # Hit region in the rendered frame: filled from the render origin when
    # registered, sized by set_rect once the widget's rows are known.
    rect_row: int = 0
    rect_col: int = 0
    rect_height: int = 1
    rect_width: int = 0
    track: tuple[int, int] | None = None  # slider: (start_col, width)
    segments: list = field(default_factory=list)  # (col_start, col_end, value)
    segment_row: int = -1  # the frame row those segments sit on
    option_rows: list = field(default_factory=list)  # (row_start, row_end, value)
    index: int = 0  # cursor among a multiselect's options


@dataclass
class _Ctx:
    width: int
    interactive: bool = False
    focus_index: int = 0
    focusables: list = field(default_factory=list)
    errors: set = field(default_factory=set)
    hover_index: int = -1
    # Origin (row, col) in the final frame of the component now rendering.
    # Containers set it per child as they walk; widgets register against it.
    org_row: int = 0
    org_col: int = 0
    #: Editing cursor per text binding, and option cursor per choice binding.
    cursors: dict = field(default_factory=dict)
    indices: dict = field(default_factory=dict)
    buffers: dict = field(default_factory=dict)
    #: Source -> ``"pending"``/error for in-flight fetches, read by ``Query``.
    fetches: dict = field(default_factory=dict)

    def register(self, item: _Focusable) -> int:
        item.rect_row = self.org_row
        item.rect_col = self.org_col
        self.focusables.append(item)
        return len(self.focusables) - 1

    def set_rect(self, index: int, height: int, width: int) -> None:
        item = self.focusables[index]
        item.rect_height = max(1, height)
        item.rect_width = max(0, width)

    def shift_rects(self, start: int, end: int, dy: int) -> None:
        if not dy:
            return
        for item in self.focusables[start:end]:
            item.rect_row += dy
            if item.segment_row >= 0:
                item.segment_row += dy
            item.option_rows = [(r + dy, e + dy, v) for r, e, v in item.option_rows]

    def is_focused(self, index: int) -> bool:
        return self.interactive and index == self.focus_index

    def is_hovered(self, index: int) -> bool:
        return self.interactive and index == self.hover_index

    def is_highlighted(self, index: int) -> bool:
        return self.is_focused(index) or self.is_hovered(index)
