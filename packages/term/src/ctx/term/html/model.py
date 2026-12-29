"""Shared data model for the HTML/CSS renderer: styles, overrides, nodes."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from ctx.term import ansi
from ctx.term.utility import Escape

_VOID_TAGS = {"br", "hr", "img", "input", "meta", "link"}
_SKIP_TAGS = {"head", "style", "script", "template", "noscript"}
_INLINE_TAGS = {
    "span",
    "a",
    "b",
    "strong",
    "i",
    "em",
    "cite",
    "u",
    "s",
    "del",
    "strike",
    "code",
    "kbd",
    "samp",
    "mark",
    "small",
    "sub",
    "sup",
    "abbr",
    "q",
}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

_NAMED_COLORS = {
    "red": "#ff6b6b",
    "green": "#51cf66",
    "blue": "#5c9cff",
    "yellow": "#fcc419",
    "orange": "#ff922b",
    "purple": "#b197fc",
    "cyan": "#66d9e8",
    "magenta": "#e879f9",
    "grey": "#909aa4",
    "gray": "#909aa4",
    "white": "#f5f5f5",
    "black": "#1a1a1a",
}


def _paint(value: str, *, bg: bool = False) -> str:
    """Turn a color spec (named, #rrggbb or an existing SGR) into an escape."""
    if not value:
        return ""
    if value.startswith(Escape.ESC):
        return value
    color = _NAMED_COLORS.get(value.strip().lower(), value)
    return ansi.bg(color) if bg else ansi.fg(color)


def _align_cell(text: str, width: int, align: str) -> str:
    pad = max(0, width - ansi.width(text))
    if align == "right":
        return " " * pad + text
    if align == "center":
        left = pad // 2
        return " " * left + text + " " * (pad - left)
    return text + " " * pad


def _cell_align(node: _Node, default: str = "left") -> str:
    """The legacy ``align`` attribute or an inline ``text-align`` declaration."""
    align = node.attrs.get("align", "").lower()
    for decl in node.attrs.get("style", "").split(";"):
        if ":" in decl:
            prop, value = (part.strip().lower() for part in decl.split(":", 1))
            if prop == "text-align":
                align = value
    return align if align in ("left", "right", "center") else default


@dataclass(frozen=True)
class _Style:
    fg: str = ""
    bg: str = ""
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    overline: bool = False
    dim: bool = False
    align: str = "left"
    transform: str = ""
    # Box model approximation, in terminal cells.
    mt: int = 0
    mr: int = 0
    mb: int = 0
    ml: int = 0
    pt: int = 0
    pr: int = 0
    pb: int = 0
    pl: int = 0
    border: int = 0  # uniform border width in cells; 0 = no border
    bt: int = 0
    br: int = 0
    bb: int = 0
    bl: int = 0
    border_color: str = ""
    # display/visibility: "" (inherit), "none"/"hidden" prune, "block"/"inline".
    display: str = ""
    visibility: str = ""
    # Flex/grid layout (terminal-cell approximation; see HTMLView._layout_rows).
    flex_direction: str = ""
    flex_wrap: str = ""
    justify_content: str = ""
    align_items: str = ""
    align_self: str = ""
    order: int = 0
    flex_grow: float = 0.0
    flex_shrink: float = 1.0
    flex_basis: int | None = None
    width: int | None = None
    min_width: int | None = None
    max_width: int | None = None
    height: int | None = None
    min_height: int | None = None
    max_height: int | None = None
    overflow: str = ""
    overflow_x: str = ""
    overflow_y: str = ""
    col_gap: int = 0
    row_gap: int = 0
    grid_cols: str = ""
    grid_rows: str = ""
    grid_col_start: int | None = None
    grid_col_end: int | None = None
    grid_col_span: int = 1
    grid_row_start: int | None = None
    grid_row_end: int | None = None
    grid_row_span: int = 1
    # ::before/::after content (only set from pseudo-element rules).
    before: str = ""
    after: str = ""

    @property
    def hidden(self) -> bool:
        return self.display == "none" or self.visibility in ("hidden", "collapse")

    def with_(self, **changes: object) -> _Style:
        return replace(self, **changes)

    def open(self) -> str:
        codes = []
        if self.bold:
            codes.append("1")
        if self.dim:
            codes.append("2")
        if self.italic:
            codes.append("3")
        if self.underline:
            codes.append("4")
        if self.strike:
            codes.append("9")
        if self.overline:
            codes.append("53")
        attrs = Escape.SGR.format(";".join(codes)) if codes else ""
        return _paint(self.fg) + _paint(self.bg, bg=True) + attrs

    def wrap(self, text: str) -> str:
        prefix = self.open()
        return f"{prefix}{text}{ansi.RESET}" if prefix else text


@dataclass(frozen=True)
class _Overrides:
    """A CSS delta: ``None`` means 'leave the inherited value alone'."""

    fg: str | None = None
    bg: str | None = None
    bold: bool | None = None
    italic: bool | None = None
    underline: bool | None = None
    strike: bool | None = None
    overline: bool | None = None
    dim: bool | None = None
    align: str | None = None
    transform: str | None = None
    mt: int | None = None
    mr: int | None = None
    mb: int | None = None
    ml: int | None = None
    pt: int | None = None
    pr: int | None = None
    pb: int | None = None
    pl: int | None = None
    border: int | None = None
    bt: int | None = None
    br: int | None = None
    bb: int | None = None
    bl: int | None = None
    border_color: str | None = None
    display: str | None = None
    visibility: str | None = None
    flex_direction: str | None = None
    flex_wrap: str | None = None
    justify_content: str | None = None
    align_items: str | None = None
    align_self: str | None = None
    order: int | None = None
    flex_grow: float | None = None
    flex_shrink: float | None = None
    flex_basis: int | None = None
    width: int | None = None
    min_width: int | None = None
    max_width: int | None = None
    height: int | None = None
    min_height: int | None = None
    max_height: int | None = None
    overflow: str | None = None
    overflow_x: str | None = None
    overflow_y: str | None = None
    col_gap: int | None = None
    row_gap: int | None = None
    grid_cols: str | None = None
    grid_rows: str | None = None
    grid_col_start: int | None = None
    grid_col_end: int | None = None
    grid_col_span: int | None = None
    grid_row_start: int | None = None
    grid_row_end: int | None = None
    grid_row_span: int | None = None
    before: str | None = None
    after: str | None = None

    def merge(self, other: _Overrides) -> _Overrides:
        changes = {key: value for key, value in vars(other).items() if value is not None}
        return replace(self, **changes)

    def any(self) -> bool:
        return any(value is not None for value in vars(self).values())


def _apply(style: _Style, overrides: _Overrides | None) -> _Style:
    if overrides is None:
        return style
    changes = {key: value for key, value in vars(overrides).items() if value is not None}
    return replace(style, **changes)


@dataclass
class _Node:
    tag: str | None = None
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[_Node] = field(default_factory=list)
    text: str = ""
    parent: _Node | None = field(default=None, repr=False)

    def content(self) -> str:
        return self.text if self.tag is None else "".join(c.content() for c in self.children)


@dataclass
class _LayoutItem:
    """One flex/grid item: an element (or bare text) child of the container."""

    node: _Node
    parent_style: _Style  # the container's style, as render parent
    style: _Style  # this item's own computed style
    index: int
