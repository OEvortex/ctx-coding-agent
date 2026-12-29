"""Reusable widget CSS and box-model helpers for ctx.term."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import fields, replace
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from . import ansi, layout, theme
from .html.model import _apply, _Node, _Style
from .html.selectors import _Stylesheet
from .utility import Escape

if TYPE_CHECKING:
    from .widget import Widget

Style = _Style

__all__ = ["Style", "Stylesheet", "apply_style", "content_rect", "item_for", "theme_variables"]


@lru_cache(maxsize=4096)
def _inherited(parent: Style) -> Style:
    """The non-inherited slots cleared: one per distinct parent style value,
    which a frame asks for once per child of the same parent."""
    return replace(
        parent,
        display="",
        flex_direction="",
        flex_wrap="",
        justify_content="",
        align_items="",
        align_self="",
        order=0,
        flex_grow=0.0,
        flex_shrink=1.0,
        flex_basis=None,
        width=None,
        min_width=None,
        max_width=None,
        height=None,
        min_height=None,
        max_height=None,
        overflow="",
        overflow_x="",
        overflow_y="",
        col_gap=0,
        row_gap=0,
        grid_cols="",
        grid_rows="",
        grid_col_start=None,
        grid_col_end=None,
        grid_col_span=1,
        grid_row_start=None,
        grid_row_end=None,
        grid_row_span=1,
        before="",
        after="",
        mt=0,
        mr=0,
        mb=0,
        ml=0,
        pt=0,
        pr=0,
        pb=0,
        pl=0,
        border=0,
        bt=0,
        br=0,
        bb=0,
        bl=0,
        border_color="",
    )


@lru_cache(maxsize=2048)
def _computed(base: Style, normal: Any, important: Any) -> Style:
    """``base`` with a node's own rules applied, width clamped to min/max.

    Siblings that share a base style and the same matching rules resolve once:
    the dataclass copies behind ``_apply`` are what a frame of repeated
    children used to pay per child.
    """
    style = _apply(base, normal.merge(important))
    if style.width is not None:
        resolved = style.width
        if style.min_width is not None:
            resolved = max(resolved, style.min_width)
        if style.max_width is not None:
            resolved = min(resolved, style.max_width)
        style = style.with_(width=resolved)
    return style


def apply_style(rows: Sequence[str], style: Style, width: int | None = None) -> list[str]:
    """Paint a widget's CSS text properties over its rendered rows."""
    if width is not None:
        width = max(0, int(width))
    if style.visibility in ("hidden", "collapse"):
        return [" " * width if width is not None else "" for _ in rows]
    prefix = "".join(
        [
            ansi.fg(style.fg) if style.fg else "",
            ansi.bg(style.bg) if style.bg else "",
            Escape.BOLD if style.bold else "",
            Escape.DIM if style.dim else "",
            Escape.ITALIC if style.italic else "",
            Escape.UNDERLINE if style.underline else "",
            Escape.STRIKE if style.strike else "",
            Escape.OVERLINE if style.overline else "",
        ]
    )
    out: list[str] = []
    for row in rows:
        if width is not None:
            row = ansi.clip(row, width)
            if style.align in ("center", "right"):
                # Widgets pad their rows to the full width; align the text
                # they drew rather than the blank padding after it.
                text = ansi.strip_ansi(row).rstrip(" ")
                row = ansi.clip(row, ansi.width(text))
            pad = max(0, width - ansi.width(row))
        else:
            pad = 0
        if style.align == "center":
            left = pad // 2
            row = " " * left + row + " " * (pad - left)
        elif style.align == "right":
            row = " " * pad + row
        elif width is not None:
            row = ansi.pad(row, width)
        out.append(f"{prefix}{row}{Escape.RESET}" if prefix else row)
    return out


def theme_variables(active: Any = None) -> dict[str, str]:
    """Theme style slots exposed as CSS custom properties."""
    t = active or theme.current()
    variables = {
        f"--{field.name.replace('_', '-')}": value
        for field in fields(t)
        if isinstance(value := getattr(t, field.name), str)
    }
    variables.setdefault("--accent", t.selected_completion_style or t.green_style)
    variables.setdefault("--primary", t.selected_completion_style)
    variables.setdefault("--secondary", t.tag_style)
    return variables


#: ``(tag, types)`` per widget class: constant for the class, so the MRO walk
#: is paid once instead of once per node per rebuilt map.
@lru_cache(maxsize=256)
def _class_names(cls: type) -> tuple[str, str]:
    return (
        cls.__name__.lower(),
        " ".join(name.__name__.lower() for name in cls.__mro__ if name is not object),
    )


def _node_map(root: Widget) -> tuple[_Node, dict[int, _Node]]:
    nodes: dict[int, _Node] = {}

    def build(widget: Widget, parent: _Node | None) -> _Node:
        tag, types = _class_names(type(widget))
        classes = widget.classes
        node = _Node(
            tag=tag,
            attrs={
                "id": widget.id or "",
                "class": (
                    ""
                    if not classes
                    else next(iter(classes))
                    if len(classes) == 1
                    else " ".join(sorted(classes))
                ),
                "focus": "1" if widget.has_focus else "",
                "disabled": "1" if getattr(widget, "disabled", False) else "",
                "types": types,
            },
            parent=parent,
        )
        nodes[id(widget)] = node
        node.children = [build(child, node) for child in widget.children]
        return node

    return build(root, None), nodes


class Stylesheet:
    """CSS rules matched against retained widgets."""

    def __init__(
        self, css: str = "", *, variables: Mapping[str, str] | None = None, cols: int = 80
    ) -> None:
        self.css = css
        self.cols = max(1, int(cols))
        self._extra = dict(variables or {})
        self._theme = theme.current()
        self.variables = {**theme_variables(self._theme), **self._extra}
        self._engines: dict[int, _Stylesheet] = {}
        #: The tree the node map below was built for, keyed by ``(root id,
        #: app style revision)``. A frame asks for the style of every widget
        #: it paints; building the whole map per widget made one frame
        #: quadratic in the widget count.
        self._map_key: tuple[int, int] | None = None
        self._nodes: dict[int, _Node] = {}
        self._styles: dict[tuple[int, int], Style] = {}

    def _engine(self, cols: int) -> _Stylesheet:
        if theme.current() is not self._theme:
            self._theme = theme.current()
            self.variables = {**theme_variables(self._theme), **self._extra}
            self._engines.clear()
            self._styles.clear()
        if cols not in self._engines:
            self._engines[cols] = _Stylesheet(self.css, cols=cols, variables=self.variables)
        return self._engines[cols]

    def style_for(self, widget: Widget, *, width: int | None = None) -> Style:
        cols = self.cols if width is None else max(1, int(width))
        root = widget
        while root.parent is not None:
            root = root.parent
        app = widget.app
        revision = getattr(app, "_style_revision", None) if app is not None else None
        if revision is None:
            # An unmounted widget tree has no revision to trust, so its map is
            # built for this call only.
            return self._resolve(widget, _node_map(root)[1], cols, {}, cache=False)
        key = (id(root), revision)
        if key != self._map_key:
            self._map_key = key
            self._nodes = _node_map(root)[1]
            self._styles.clear()
        return self._resolve(widget, self._nodes, cols, self._styles, cache=True)

    def _resolve(
        self,
        widget: Widget,
        nodes: dict[int, _Node],
        cols: int,
        memo: dict[tuple[int, int], Style],
        *,
        cache: bool,
    ) -> Style:
        """The widget's style, resolving its ancestors in one pass down the chain."""
        chain: list[Widget] = []
        node_widget: Widget | None = widget
        while node_widget is not None:
            chain.append(node_widget)
            node_widget = node_widget.parent
        engine = self._engine(cols)
        base = Style()
        style = Style()
        for item in reversed(chain):
            cache_key = (id(item), cols)
            found = memo.get(cache_key) if cache else None
            if found is None:
                node = nodes.get(id(item))
                if node is None:
                    found = Style()
                else:
                    normal, important = engine.overrides_for(node)
                    found = _computed(base, normal, important)
                if cache:
                    memo[cache_key] = found
            style = found
            base = _inherited(found)
        return style


def content_rect(rect: layout.Rect, style: Style) -> layout.Rect:
    """The inner content rectangle after margins, borders and padding."""
    bt = style.bt or style.border
    br = style.br or style.border
    bb = style.bb or style.border
    bl = style.bl or style.border
    left = style.ml + bl + style.pl
    right = style.mr + br + style.pr
    top = style.mt + bt + style.pt
    bottom = style.mb + bb + style.pb
    return layout.Rect(
        rect.x + left,
        rect.y + top,
        max(0, rect.width - left - right),
        max(0, rect.height - top - bottom),
    )


def item_for(style: Style, width: int = 0, height: int = 0) -> layout.Item:
    """Convert a computed style into a flex/grid ``layout.Item``."""
    return layout.Item(
        width=style.width if style.width is not None else width,
        height=style.height if style.height is not None else height,
        grow=style.flex_grow,
        shrink=style.flex_shrink,
        basis=style.flex_basis,
        min_width=style.min_width or 0,
        max_width=style.max_width,
        order=style.order,
        col_start=style.grid_col_start,
        col_end=style.grid_col_end,
        col_span=style.grid_col_span,
        row_start=style.grid_row_start,
        row_end=style.grid_row_end,
        row_span=style.grid_row_span,
    )
