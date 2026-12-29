"""Layout containers for ctx.term widgets."""

from __future__ import annotations

from typing import Any

from .. import canvas, layout
from ..style import Style, content_rect, item_for
from ..widget import Widget

__all__ = ["Container", "Grid", "Horizontal", "Vertical"]


class Container(Widget):
    """A widget that lays out child widgets using the cell layout engine."""

    direction = "column"

    def __init__(
        self,
        *children: Widget,
        gap: int = 0,
        row_gap: int | None = None,
        column_gap: int | None = None,
        wrap: bool = False,
        justify: str = "flex-start",
        align: str = "stretch",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._given = list(children)
        self.gap = gap
        self.row_gap = row_gap
        self.column_gap = column_gap
        self.wrap = wrap
        self.justify = justify
        self.align = align

    def compose(self):
        return self._given or super().compose()

    def render(self, cols: int, rows: int) -> list[str]:
        style = self.computed_style(width=cols)
        inner = content_rect(layout.Rect(0, 0, cols, rows), style)
        return self._paint_children(self.children, inner, style, cols, rows)

    def child_rects(self, cols: int, rows: int) -> list[tuple[Widget, layout.Rect]]:
        """The (child, rect) pairs this container lays out at ``cols`` x ``rows``."""
        style = self.computed_style(width=cols)
        inner = content_rect(layout.Rect(0, 0, cols, rows), style)
        candidates: list[tuple[Widget, Style]] = []
        for child in self.children:
            child_style = child.computed_style(width=inner.width)
            if child_style.display != "none":
                candidates.append((child, child_style))
        if not candidates or inner.width <= 0 or inner.height <= 0:
            return []
        rects = self._rects(candidates, inner, style)
        return [
            (child, layout.Rect(inner.x + rect.x, inner.y + rect.y, rect.width, rect.height))
            for (child, _child_style), rect in zip(candidates, rects, strict=True)
        ]

    def _paint_children(
        self, children: list[Widget], inner: layout.Rect, style: Style, cols: int, rows: int
    ) -> list[str]:
        candidates: list[tuple[Widget, Style]] = []
        for child in children:
            child_style = child.computed_style(width=inner.width)
            if child_style.display != "none":
                candidates.append((child, child_style))
        if not candidates or inner.width <= 0 or inner.height <= 0:
            return [""] * max(0, rows)
        rects = self._rects(candidates, inner, style)
        layers: list[canvas.Layer] = []
        for (child, child_style), rect in zip(candidates, rects, strict=True):
            if rect.width <= 0 or rect.height <= 0:
                continue
            if child_style.visibility in ("hidden", "collapse"):
                child_rows = [""] * max(0, rect.height)
            else:
                child_rows = child.render_styled(rect.width, rect.height)
            layers.append(
                canvas.Layer(
                    child_rows, inner.x + rect.x, inner.y + rect.y, rect.width, rect.height
                )
            )
        if not layers:
            return [""] * max(0, rows)
        return canvas.compose(layers, cols, rows)

    def _direction(self, style: Style) -> str:
        if style.flex_direction:
            return style.flex_direction
        if style.display == "grid" or self.direction == "grid":
            return "grid"
        return self.direction

    def _layout_options(self, style: Style) -> tuple[int, int, str, str, bool]:
        col_gap = style.col_gap or (self.column_gap if self.column_gap is not None else self.gap)
        row_gap = style.row_gap or (self.row_gap if self.row_gap is not None else self.gap)
        justify = style.justify_content or self.justify
        align = style.align_items or self.align
        wrap = style.flex_wrap != "nowrap" if style.flex_wrap else self.wrap
        return col_gap, row_gap, justify, align, wrap

    def _rects(
        self, candidates: list[tuple[Widget, Style]], inner: layout.Rect, style: Style
    ) -> list[layout.Rect]:
        direction = self._direction(style)
        if direction == "grid":
            return self._grid_rects(candidates, inner, style)
        row_like = direction.startswith("row")
        items = []
        count = max(1, len(candidates))
        for _, child_style in candidates:
            if row_like:
                width = (
                    child_style.width
                    if child_style.width is not None
                    else max(1, inner.width // count)
                )
                height = child_style.height if child_style.height is not None else inner.height
            else:
                width = child_style.width if child_style.width is not None else inner.width
                if child_style.height is not None:
                    height = child_style.height
                elif len(candidates) == 1:
                    height = inner.height
                else:
                    height = 1
            items.append(item_for(child_style, width=width, height=height))
        col_gap, row_gap, justify, align, wrap = self._layout_options(style)
        return layout.flex(
            items,
            inner.width,
            inner.height,
            direction=direction,
            row_gap=row_gap,
            column_gap=col_gap,
            justify=justify,
            align=align,
            wrap=wrap,
        )

    def _grid_rects(
        self, candidates: list[tuple[Widget, Style]], inner: layout.Rect, style: Style
    ) -> list[layout.Rect]:
        columns = getattr(self, "columns", None) or style.grid_cols or 1
        items = [
            item_for(
                child_style,
                width=child_style.width if child_style.width is not None else 0,
                height=child_style.height if child_style.height is not None else 1,
            )
            for _, child_style in candidates
        ]
        col_gap, row_gap, justify, align, _wrap = self._layout_options(style)
        return layout.grid(
            items,
            inner.width,
            columns=columns,
            gap=col_gap,
            row_gap=row_gap,
            column_gap=col_gap,
            align_items=align,
            justify_items=justify,
        )


class Horizontal(Container):
    direction = "row"


class Vertical(Container):
    direction = "column"


class Grid(Container):
    direction = "grid"

    def __init__(self, *children: Widget, columns: int | str | None = None, **kwargs: Any) -> None:
        super().__init__(*children, **kwargs)
        self.columns = columns
