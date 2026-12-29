"""CSS declarations: lengths, box model, flex/grid values and property mapping."""

from __future__ import annotations

import re
from dataclasses import replace

from ctx.term.utility import Escape

from .model import _NAMED_COLORS, _Overrides

_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_VAR_RE = re.compile(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^)]*))?\)")
_LEN_RE = re.compile(r"^(-?[\d.]+)(px|em|rem|%|ch)?$")
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")


def _strip_at_rules(css: str) -> str:
    """Drop at-rule blocks (``@media``/``@keyframes``/``@import``) entirely."""
    out: list[str] = []
    i, n = 0, len(css)
    quote = ""
    while i < n:
        ch = css[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(css[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "@":
            j = i
            while j < n and css[j] not in ";{":
                j += 1
            if j >= n:
                break
            if css[j] == ";":
                i = j + 1
                continue
            depth = 1
            j += 1
            inner_quote = ""
            while j < n and depth:
                c = css[j]
                if inner_quote:
                    if c == "\\":
                        j += 1
                    elif c == inner_quote:
                        inner_quote = ""
                elif c in ("'", '"'):
                    inner_quote = c
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                j += 1
            i = j
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_BOX_PROPS = {
    "margin",
    "margin-top",
    "margin-right",
    "margin-bottom",
    "margin-left",
    "margin-block",
    "margin-block-start",
    "margin-block-end",
    "margin-inline",
    "margin-inline-start",
    "margin-inline-end",
    "padding",
    "padding-top",
    "padding-right",
    "padding-bottom",
    "padding-left",
    "padding-block",
    "padding-block-start",
    "padding-block-end",
    "padding-inline",
    "padding-inline-start",
    "padding-inline-end",
}
_BOX_SHORT = {
    "": ("top", "right", "bottom", "left"),
    "-top": ("top",),
    "-right": ("right",),
    "-bottom": ("bottom",),
    "-left": ("left",),
    "-block": ("top", "bottom"),
    "-block-start": ("top",),
    "-block-end": ("bottom",),
    "-inline": ("left", "right"),
    "-inline-start": ("left",),
    "-inline-end": ("right",),
}
_BOX_SIDE_FIELD = {"top": "t", "right": "r", "bottom": "b", "left": "l"}


def _resolve(value: str, variables: dict[str, str], depth: int = 0) -> str:
    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        return variables.get(name, match.group(2) or "")

    resolved = _VAR_RE.sub(substitute, value)
    if depth < 5 and "var(" in resolved:
        return _resolve(resolved, variables, depth + 1)
    return resolved


def _length_px(value: str, cols: int, *, vertical: bool = False) -> int | None:
    """Parse a CSS length into terminal cells; ``None`` means 'not a length'."""
    match = _LEN_RE.match(value.strip().lower())
    if not match:
        return None
    try:
        amount = float(match.group(1))
    except ValueError:
        return None
    unit = match.group(2) or "px"
    if unit == "em" or unit == "rem":
        cells = amount * (1 if vertical else 2)
    elif unit == "%":
        cells = amount * cols / 100
    elif unit == "ch":
        cells = amount
    else:
        cells = amount
    return max(0, round(cells))


def _box_sides(prop: str) -> tuple[str, ...] | None:
    """Map a margin/padding property to its physical sides, or ``None``."""
    base = "margin" if prop.startswith("margin") else "padding"
    if not prop.startswith(base):
        return None
    suffix = prop[len(base) :]
    if suffix not in _BOX_SHORT:
        return None
    return _BOX_SHORT[suffix]


def _expand_box(prop: str, value: str, variables: dict[str, str]) -> list[tuple[str, str]]:
    """Expand a margin/padding shorthand into (side, value) pairs."""
    sides = _box_sides(prop)
    if sides is None:
        return []
    resolved = _resolve(value, variables)
    parts = resolved.split()
    count = len(sides)
    if count == 4:
        if len(parts) == 1:
            parts = parts * 4
        elif len(parts) == 2:
            parts = [parts[0], parts[1], parts[0], parts[1]]
        elif len(parts) == 3:
            parts = [parts[0], parts[1], parts[2], parts[1]]
    elif count == 2 and len(parts) == 1:
        parts = parts * 2
    if len(parts) != count:
        return []
    return list(zip(sides, parts, strict=True))


def _set_box_property(
    overrides: _Overrides, prop: str, value: str, variables: dict[str, str], cols: int
) -> _Overrides:
    """Apply one margin/padding longhand or shorthand to ``overrides``."""
    is_margin = prop.startswith("margin")
    base = "margin" if is_margin else "padding"
    suffix = prop[len(base) :]
    if suffix in ("", "-block", "-inline") or suffix.startswith(("-block-", "-inline-")):
        for side, part in _expand_box(prop, value, variables):
            overrides = _set_box_property(overrides, f"{base}-{side}", part, variables, cols)
        return overrides
    side = suffix[1:] if suffix.startswith("-") else ""
    field = _BOX_SIDE_FIELD.get(side)
    if field is None:
        return overrides
    cells = _length_px(value, cols, vertical=side in ("top", "bottom"))
    if cells is None:
        return overrides
    attr = ("m" if is_margin else "p") + field
    return replace(overrides, **{attr: cells})


def _content_string(value: str) -> str:
    """A CSS ``content`` value as literal text: quoted string, ``none``/``""``."""
    text = value.strip()
    if text.lower() in ("none", "normal", ""):
        return ""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        body = text[1:-1]
        return body.replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")
    return ""  # attr()/counter() and friends have no static terminal form


def _grid_line_part(part: str) -> tuple[str, int] | None:
    part = part.strip().lower()
    if part.startswith("span"):
        rest = part[4:].strip()
        try:
            return "span", max(1, int(float(rest)))
        except ValueError:
            return None
    try:
        line = int(float(part))
    except ValueError:
        return None
    return ("line", line) if line > 0 else None


def _grid_line_value(value: str) -> tuple[int | None, int | None, int]:
    """``grid-column`` shorthand → (start line, end line, span), 1-based."""
    raw_pieces = value.split("/")
    parsed = [_grid_line_part(p) for p in raw_pieces[:2]]
    if len(parsed) == 1:
        kind, number = parsed[0] if parsed[0] else ("span", 1)
        return (number, None, 1) if kind == "line" else (None, None, number)
    first, second = parsed
    start: int | None = None
    end: int | None = None
    span = 1
    if first and first[0] == "line":
        start = first[1]
    elif first and first[0] == "span":
        span = first[1]
    if second and second[0] == "line":
        end = second[1]
        if start is not None:
            span = max(1, end - start)
    elif second and second[0] == "span":
        span = second[1]
    return start, end, span


def _float_or_none(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


_JUSTIFY_CANON = {
    "flex-start": "flex-start",
    "start": "flex-start",
    "left": "flex-start",
    "flex-end": "flex-end",
    "end": "flex-end",
    "right": "flex-end",
    "center": "center",
    "space-between": "space-between",
    "space-around": "space-around",
    "space-evenly": "space-evenly",
}
_ALIGN_CANON = {
    "stretch": "stretch",
    "flex-start": "flex-start",
    "start": "flex-start",
    "baseline": "flex-start",
    "flex-end": "flex-end",
    "end": "flex-end",
    "center": "center",
}


def _color_token(value: str) -> str:
    parts = value.split()
    if len(parts) == 1:
        return value
    for part in parts:
        if (
            part.startswith(Escape.ESC)
            or part.lower() in _NAMED_COLORS
            or (part.startswith("#") and len(part) == 7)
        ):
            return part
    return ""


def _set_property(
    overrides: _Overrides, prop: str, value: str, variables: dict[str, str], cols: int = 80
) -> _Overrides:
    if prop in ("color", "foreground"):
        return replace(overrides, fg=value)
    if prop == "background-color":
        return replace(overrides, bg=value)
    if prop == "background":
        return replace(overrides, bg=_color_token(value))
    if prop == "font-weight":
        if value in ("normal", "lighter", "100", "200", "300", "400", "500"):
            return replace(overrides, bold=False)
        return replace(overrides, bold=value in ("bold", "bolder", "600", "700", "800", "900"))
    if prop == "font-style":
        return replace(overrides, italic=value == "italic")
    if prop == "text-decoration":
        if value == "none":
            return replace(overrides, underline=False, strike=False, overline=False)
        return replace(
            overrides,
            underline=True if "underline" in value else overrides.underline,
            strike=True if "line-through" in value else overrides.strike,
            overline=True if "overline" in value else overrides.overline,
        )
    if prop == "font-size":
        return replace(overrides, dim=value in ("small", "smaller", "75%", "80%"))
    if prop == "text-align" and value in ("left", "right", "center", "justify"):
        return replace(overrides, align=value)
    if prop == "text-transform" and value in ("uppercase", "lowercase", "capitalize", "none"):
        return replace(overrides, transform=value)
    if prop == "display":
        display_map = {
            "none": "none",
            "block": "block",
            "inline": "inline",
            "inline-block": "block",
            "flex": "flex",
            "inline-flex": "flex",
            "grid": "grid",
            "inline-grid": "grid",
        }
        return replace(overrides, display=display_map.get(value, ""))
    if prop == "content":
        return replace(overrides, before=_content_string(value))
    if prop == "flex-direction" and value in ("row", "row-reverse", "column", "column-reverse"):
        return replace(overrides, flex_direction=value)
    if prop == "flex-wrap" and value in ("nowrap", "wrap", "wrap-reverse"):
        return replace(overrides, flex_wrap="nowrap" if value == "nowrap" else "wrap")
    if prop == "justify-content" and value in _JUSTIFY_CANON:
        return replace(overrides, justify_content=_JUSTIFY_CANON[value])
    if prop == "align-items" and value in _ALIGN_CANON:
        return replace(overrides, align_items=_ALIGN_CANON[value])
    if prop == "align-self" and value in _ALIGN_CANON:
        return replace(overrides, align_self=_ALIGN_CANON[value])
    if prop == "order":
        number = _float_or_none(value)
        return replace(overrides, order=int(number)) if number is not None else overrides
    if prop == "flex-grow":
        number = _float_or_none(value)
        return replace(overrides, flex_grow=number) if number is not None else overrides
    if prop == "flex-shrink":
        number = _float_or_none(value)
        return replace(overrides, flex_shrink=number) if number is not None else overrides
    if prop == "flex-basis":
        basis = None if value in ("auto", "content") else _length_px(value, cols)
        return replace(overrides, flex_basis=basis)
    if prop == "flex":
        if value == "none":
            return replace(overrides, flex_grow=0.0, flex_shrink=0.0, flex_basis=None)
        if value == "auto":
            return replace(overrides, flex_grow=1.0, flex_shrink=1.0, flex_basis=None)
        if value == "initial":
            return replace(overrides, flex_grow=0.0, flex_shrink=1.0, flex_basis=None)
        grow: float | None = None
        shrink: float | None = None
        basis_v: int | None = None
        for token in value.split():
            if _NUMBER_RE.match(token) and (grow is None or shrink is None):
                number = float(token)
                if grow is None:
                    grow = number
                else:
                    shrink = number
                continue
            length = _length_px(token, cols)
            if length is not None:
                basis_v = length
            elif token in ("auto", "content"):
                basis_v = None
        return replace(
            overrides,
            flex_grow=0.0 if grow is None else grow,
            flex_shrink=1.0 if shrink is None else shrink,
            flex_basis=basis_v,
        )
    if prop in ("width", "min-width", "max-width"):
        size = None if value in ("auto", "none", "content") else _length_px(value, cols)
        field = {"width": "width", "min-width": "min_width", "max-width": "max_width"}[prop]
        return replace(overrides, **{field: size})
    if prop in ("height", "min-height", "max-height"):
        size = (
            None
            if value in ("auto", "none", "content")
            else _length_px(value, cols, vertical=True)
        )
        field = {"height": "height", "min-height": "min_height", "max-height": "max_height"}[prop]
        return replace(overrides, **{field: size})
    if prop in ("overflow", "overflow-x", "overflow-y"):
        if value not in ("visible", "hidden", "clip", "scroll", "auto"):
            return overrides
        field = {"overflow": "overflow", "overflow-x": "overflow_x", "overflow-y": "overflow_y"}[
            prop
        ]
        return replace(overrides, **{field: value})
    if prop == "gap":
        parts = [_length_px(part, cols) for part in value.split()]
        parts = [part for part in parts if part is not None]
        if not parts:
            return overrides
        if len(parts) == 1:
            return replace(overrides, row_gap=parts[0], col_gap=parts[0])
        return replace(overrides, row_gap=parts[0], col_gap=parts[1])
    if prop == "row-gap":
        cells = _length_px(value, cols)
        return replace(overrides, row_gap=cells) if cells is not None else overrides
    if prop == "column-gap":
        cells = _length_px(value, cols)
        return replace(overrides, col_gap=cells) if cells is not None else overrides
    if prop == "grid-template-columns":
        return replace(overrides, grid_cols=value)
    if prop == "grid-template-rows":
        return replace(overrides, grid_rows=value)
    if prop in ("grid-column", "grid-row"):
        start, end, span = _grid_line_value(value)
        prefix = "grid_col" if prop == "grid-column" else "grid_row"
        return replace(
            overrides, **{f"{prefix}_start": start, f"{prefix}_end": end, f"{prefix}_span": span}
        )
    if prop in ("grid-column-start", "grid-column-end", "grid-row-start", "grid-row-end"):
        axis = "col" if "column" in prop else "row"
        is_start = prop.endswith("start")
        part = _grid_line_part(value)
        if part is None:
            return overrides
        kind, number = part
        field = f"grid_{axis}_{'start' if is_start else 'end' if kind == 'line' else 'span'}"
        return replace(overrides, **{field: number})
    if prop == "visibility":
        return replace(
            overrides, visibility=value if value in ("hidden", "collapse", "visible") else ""
        )
    if prop == "hidden":
        return replace(overrides, display="none")
    if prop in (
        "border-color",
        "border-top-color",
        "border-right-color",
        "border-bottom-color",
        "border-left-color",
    ):
        return replace(overrides, border_color=value)
    if prop.startswith("border"):
        if prop == "border":
            parts = value.split()
            if "none" in parts:
                return replace(overrides, border=0)
            width = next(
                (cells for p in parts if (cells := _length_px(p, cols)) is not None), None
            )
            color = next(
                (
                    p
                    for p in parts
                    if _length_px(p, cols) is None
                    and p not in ("solid", "dashed", "dotted", "double", "none")
                ),
                "",
            )
            return replace(
                overrides,
                border=width if width is not None else 1,
                border_color=color or overrides.border_color,
            )
        for suffix, attr in (("-top", "bt"), ("-right", "br"), ("-bottom", "bb"), ("-left", "bl")):
            if prop == f"border{suffix}":
                width = _length_px(value, cols)
                return replace(overrides, **{attr: width if width is not None else 1})
        return overrides
    if prop in _BOX_PROPS:
        return _set_box_property(overrides, prop, value, variables, cols)
    return overrides


def _declarations(text: str) -> dict[str, tuple[str, bool]]:
    result: dict[str, tuple[str, bool]] = {}
    for decl in text.split(";"):
        if ":" not in decl:
            continue
        raw_prop, raw_value = decl.split(":", 1)
        prop = raw_prop.strip().lower()
        raw_value = raw_value.strip()
        # Content strings are literal text: keep their case, unlike keywords.
        value = raw_value if prop == "content" else raw_value.lower()
        important = value.lower().endswith("!important")
        if important:
            value = value[: -len("!important")].strip()
        result[prop] = (value, important)
    return result


def _overrides_from(
    declarations: dict[str, tuple[str, bool]], variables: dict[str, str], cols: int = 80
) -> tuple[_Overrides, _Overrides]:
    normal = _Overrides()
    important = _Overrides()
    for prop, (value, is_important) in declarations.items():
        if prop.startswith("--"):
            continue
        target = important if is_important else normal
        updated = _set_property(target, prop, _resolve(value, variables), variables, cols)
        if is_important:
            important = updated
        else:
            normal = updated
    return normal, important
