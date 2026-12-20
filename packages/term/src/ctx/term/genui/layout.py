"""Measuring, wrapping and placing rows.

The text projections the renderer asks for on every frame (``_plain``,
``_wrap_styled``, ``_natural_width``) are memoized because a frame repaints
the same labels many times; the layout helpers place children of a ``Col`` or
``Row`` and report their offsets back into ``_Ctx``."""

from __future__ import annotations

import re

from ctx.term import ansi

from .style import _icon
from .values import _arg, _Binding, _is_comp, _is_number, _kids_of, _str, _truthy, _unwrap
from .widgets import _Ctx

#: Memo tables for the pure projections the renderer asks for again and again
#: on every frame (wrap one text, measure one node, flatten one value to
#: plain text). They key on the value itself while holding it alive, so an
#: ``id`` cannot be recycled underneath an entry, and they are dropped whole
#: once they pass the bound.
_PROJ_CACHE_MAX = 1024
#: Containers past this size are measured but not kept: holding a streaming
#: table's every intermediate row list alive would cost more than it saves.
_HOLD_MAX_ITEMS = 256
_WRAP_CACHE: dict[tuple, list[str]] = {}
_NATURAL_CACHE: dict[int, tuple[object, int]] = {}
_PLAIN_CACHE: dict[int, tuple[object, str]] = {}


def _hold_small(value: object) -> bool:
    return not isinstance(value, (list, dict)) or len(value) <= _HOLD_MAX_ITEMS


def _plain(value: object) -> str:
    """One-line plain text for measuring and inline slots.

    Model output is untrusted, so every text projection is sanitized here (and
    in :func:`_wrap_styled`) before the renderer wraps it in its own styling.
    """
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return ansi.sanitize_text(_str(value))
    key = id(value)
    hit = _PLAIN_CACHE.get(key)
    if hit is not None and hit[0] is value:
        return hit[1]
    text = ansi.sanitize_text(_plain_uncached(value))
    if _hold_small(value):
        if len(_PLAIN_CACHE) >= _PROJ_CACHE_MAX:
            _PLAIN_CACHE.clear()
        _PLAIN_CACHE[key] = (value, text)
    return text


def _plain_uncached(value: object) -> str:
    if isinstance(value, _Binding):
        return _plain(value.value)
    if isinstance(value, list):
        return " ".join(p for p in (_plain(v) for v in value) if p)
    if _is_comp(value):
        name, args = value[1], value[2]
        if name == "Icon":
            return _icon(_arg(args, 0))
        if name == "Badge":
            return f"[{_plain(_arg(args, 0))}]"
        if name in ("Text", "Title", "Caption", "Label", "Button", "Quote"):
            return _plain(_arg(args, 0))
        if name == "IconButton":
            return _icon(_arg(args, 0))
        return " ".join(p for p in (_plain(_arg(args, 0)),) if p)
    return _str(value)


def _options_of(value: object) -> list[tuple]:
    out: list[tuple] = []
    for item in _kids_of(value):
        if isinstance(item, dict):
            out.append(
                (
                    item.get("value", item.get("label")),
                    _str(item.get("label", item.get("value"))),
                    _str(item.get("description")),
                )
            )
        elif not _is_comp(item):
            out.append((item, _plain(item), ""))
    return out


_MD_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*|__([^_]+)__")
_MD_ITALIC_RE = re.compile(r"(?<!\w)\*([^*\n]+)\*(?!\w)|(?<!\w)_([^_\n]+)_(?!\w)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)\s]+\)")


def _inline_markup(text: str) -> str:
    """Markdown inline (``**bold**``, ``code``, links) -> ctx markup tags.

    Links degrade to their text: an OSC 8 target cannot survive wrapping
    inside a paragraph the way the standalone Link component can.
    """
    text = _MD_CODE_RE.sub(r"[term-code]\1[/term-code]", text)
    text = _MD_BOLD_RE.sub(lambda m: f"[bold]{m.group(1) or m.group(2)}[/bold]", text)
    text = _MD_ITALIC_RE.sub(lambda m: f"[italic]{m.group(1) or m.group(2)}[/italic]", text)
    return _MD_LINK_RE.sub(r"\1", text)


def _wrap_styled(
    text: str, cols: int, style: str = "", *, max_lines: int | None = None
) -> list[str]:
    cols = max(1, cols)
    text = ansi.sanitize_text(text)
    if not text:
        return []
    key = (text, cols, style, max_lines)
    cached = _WRAP_CACHE.get(key)
    if cached is None:
        rendered = ansi.wrap(ansi.markup_to_ansi(_inline_markup(text)), cols) or [""]
        if style:
            rendered = [f"{style}{row}{ansi.RESET}" if row else row for row in rendered]
        if max_lines is not None:
            rendered = rendered[:max_lines]
        if len(_WRAP_CACHE) >= _PROJ_CACHE_MAX:
            _WRAP_CACHE.clear()
        _WRAP_CACHE[key] = cached = rendered
    # A copy: callers append to the rows they get back (a slider adds its
    # track, a card its frame), and the cache must not see those edits.
    return list(cached)


def _col_rows(children: list, width: int, ctx: _Ctx, gap: object, render) -> list[str]:
    if not children:
        return []
    gap_n = int(gap) if _is_number(gap) else None
    blanks = 1 if gap_n is None else 0 if gap_n <= 0 else 1 if gap_n <= 2 else 2
    rows: list[str] = []
    base_row, base_col = ctx.org_row, ctx.org_col
    for child in children:
        ctx.org_row = base_row + len(rows) + (blanks if rows else 0)
        ctx.org_col = base_col
        child_rows = render(child, width)
        if not child_rows:
            continue
        if rows and blanks:
            rows.extend([""] * blanks)
        rows.extend(child_rows)
    ctx.org_row, ctx.org_col = base_row, base_col
    return rows


def _natural_width(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, (str, int, float, bool)):
        return ansi.width(_str(value))
    key = id(value)
    hit = _NATURAL_CACHE.get(key)
    if hit is not None and hit[0] is value:
        return hit[1]
    width = _natural_width_uncached(value)
    if _hold_small(value):
        if len(_NATURAL_CACHE) >= _PROJ_CACHE_MAX:
            _NATURAL_CACHE.clear()
        _NATURAL_CACHE[key] = (value, width)
    return width


def _natural_width_uncached(value: object) -> int:
    if isinstance(value, _Binding):
        return _natural_width(value.value)
    if isinstance(value, list):
        return max((_natural_width(v) for v in value), default=0)
    if _is_comp(value):
        name, args = value[1], value[2]
        if name == "Spacer":
            return 0
        if name == "Divider":
            return 10
        if name in ("Title", "Text", "Caption", "Label", "Quote"):
            return ansi.width(ansi.strip_ansi(ansi.markup_to_ansi(_plain(_arg(args, 0)))))
        if name == "Badge":
            return ansi.width(_plain(value)) + 1
        if name == "Button":
            # label + padding + focus-marker/icon reserve the renderer spends
            return ansi.width(_plain(_arg(args, 0))) + 6
        if name == "IconButton":
            return 1 + ansi.width(_plain(_arg(args, 2))) + 5
        if name == "Icon":
            return 1
        if name in ("Row",):
            kids = _kids_of(_arg(args, 0))
            gap_value = _arg(args, 1)
            gap = int(gap_value) if _is_number(gap_value) else 2
            return sum(_natural_width(k) for k in kids) + gap * max(0, len(kids) - 1)
        if name in ("Col", "Card", "Box", "Form", "Grid", "Carousel", "Pressable"):
            kids = _kids_of(_arg(args, 0))
            inner = max((_natural_width(k) for k in kids), default=0)
            return inner + (4 if name in ("Card", "Box") else 0)
        if name == "Checkbox":
            return ansi.width(_plain(_arg(args, 1))) + 6
        if name == "Timer":
            return ansi.width(_plain(_arg(args, 1))) + 8
        #: Widgets whose label is the only text they promise to draw: the
        #: column a ``Row`` gives them is the label width plus control slack.
        #: Each signature puts the label in a different slot, and measuring a
        #: list of option dicts as if it were a label made a ``Select`` claim
        #: a whole card's width and squeezed its siblings to nothing.
        if name in ("Slider", "Select", "RadioGroup", "Input", "TextArea", "DatePicker"):
            label_at = {
                "Slider": 4,
                "Select": 2,
                "RadioGroup": 2,
                "Input": 1,
                "TextArea": 1,
                "DatePicker": 1,
            }[name]
            width = ansi.width(_plain(_arg(args, label_at))) + 10
            if name == "Select":
                width = max(width, ansi.width(_plain(_arg(args, 0))) + 8)
            return max(18, width)
        if name == "SegmentedControl":
            # Every option is drawn on one line, the chosen one bracketed.
            options = _options_of(_arg(args, 1))
            total = sum(ansi.width(text) for _v, text, _desc in options)
            return max(18, total + 3 + 3 * max(0, len(options) - 1))
        if name in ("Chart", "Table", "Map"):
            return 36
        if name in ("ProgressBar", "Gauge", "Heatmap"):
            return 24
        if name == "Stat":
            return max(ansi.width(_plain(_arg(args, 0))), ansi.width(_plain(_arg(args, 1))) + 8)
        if name == "NumberStepper":
            return ansi.width(_plain(_arg(args, 4))) + 18
        if name == "Rating":
            return ansi.width(_plain(_arg(args, 2))) + 14
        if name == "Toggle":
            return ansi.width(_plain(_arg(args, 1))) + 6
        if name == "CopyButton":
            return ansi.width(_plain(_arg(args, 1)) or "Copy") + 6
        if name == "Tabs":
            total = sum(
                ansi.width(_plain(t.get("label", "")))
                if isinstance(t, dict)
                else ansi.width(_plain(t))
                for t in _kids_of(_arg(args, 1))
            )
            return max(20, total + 12)
        if name == "MultiSelect":
            widest = max(
                (
                    ansi.width(_str(o.get("label", o.get("value"))))
                    if isinstance(o, dict)
                    else ansi.width(_plain(o))
                    for o in _kids_of(_arg(args, 1))
                ),
                default=8,
            )
            return widest + 14
        if name == "Accordion":
            return (
                _natural_width(_arg(args, 2)) + 2
                if _arg(args, 2) is not None
                else ansi.width(_plain(_arg(args, 1))) + 4
            )
        if name == "Callout":
            return 30
        if name in ("Diff", "Log", "Tree"):
            return 36
        if name in ("SearchImage", "Image"):
            return 20
        if name == "List":
            return max((_natural_width(i) for i in _kids_of(_arg(args, 0))), default=10) + 3
        return _natural_width(_arg(args, 0))
    return ansi.width(_plain(value))


def _zip_row(
    cells: list[list[str]], widths: list[int], gap_cells: int, align: object
) -> list[str]:
    height = max((len(c) for c in cells), default=0)
    if height == 0:
        return []
    mode = _str(align) if isinstance(_unwrap(align), str) else "start"
    gap_text = " " * gap_cells
    rows: list[str] = []
    for row_idx in range(height):
        parts: list[str] = []
        for cell, cell_width in zip(cells, widths, strict=True):
            if mode == "center":
                at = (height - len(cell)) // 2 + row_idx
            elif mode == "end":
                at = height - len(cell) + row_idx
            else:
                at = row_idx
            text = cell[at] if 0 <= at < len(cell) else ""
            parts.append(ansi.pad(text, cell_width) if text else " " * cell_width)
        rows.append(gap_text.join(parts).rstrip())
    return rows


def _row_rows(children: list, width: int, ctx: _Ctx, args: list, render) -> list[str]:
    if not children:
        return []
    gap_arg = _arg(args, 1)
    gap_cells = int(gap_arg) if _is_number(gap_arg) else 2
    gap_cells = max(0, min(gap_cells, 8))
    justify = _arg(args, 3)
    wrap = _truthy(_arg(args, 4))
    align = _arg(args, 2)
    naturals = [_natural_width(k) for k in children]
    total = sum(naturals) + gap_cells * (len(children) - 1)
    if wrap and total > width:
        lines: list[list] = []
        current: list = []
        current_width = 0
        for child, natural in zip(children, naturals, strict=True):
            needed = natural if not current else current_width + gap_cells + natural
            if current and needed > width:
                lines.append(current)
                current, current_width = [child], natural
            else:
                current.append(child)
                current_width = needed
        if current:
            lines.append(current)
        rows: list[str] = []
        base_row, base_col = ctx.org_row, ctx.org_col
        for line in lines:
            if rows:
                rows.append("")
            ctx.org_row = base_row + len(rows)
            ctx.org_col = base_col
            if len(line) == 1:
                # A lone too-wide child renders at full width; recursing with
                # wrap=True here would loop on the same single-child line.
                rows.extend(render(line[0], width))
            else:
                rows.extend(_row_rows(line, width, ctx, args, render))
        ctx.org_row, ctx.org_col = base_row, base_col
        return rows
    available = max(1, width - gap_cells * (len(children) - 1))
    widths = list(naturals)
    spacers = [i for i, k in enumerate(children) if _is_comp(k, "Spacer")]
    if sum(widths) > available:
        scale = available / max(1, sum(widths))
        widths = [max(1, int(w * scale)) for w in widths]
        short = available - sum(widths)
        idx = 0
        while short > 0 and widths:
            widths[idx % len(widths)] += 1
            short -= 1
            idx += 1
    else:
        leftover = available - sum(widths)
        if spacers and leftover > 0:
            share, extra = divmod(leftover, len(spacers))
            for pos, idx in enumerate(spacers):
                widths[idx] += share + (1 if pos < extra else 0)
        elif justify == "end" and leftover > 0:
            widths = [leftover, *widths]
            children = [("__comp__", "Spacer", []), *children]  # type: ignore[assignment]
        elif justify == "center" and leftover > 0:
            widths = [leftover // 2, *widths, leftover - leftover // 2]
            children = [("__comp__", "Spacer", []), *children, ("__comp__", "Spacer", [])]  # type: ignore[assignment]
        elif justify == "between" and leftover > 0 and len(children) > 1:
            bonus = leftover // (len(children) - 1)
            widths = [w + bonus for w in widths]
            widths[-1] += leftover - bonus * (len(children) - 1)
    base_row, base_col = ctx.org_row, ctx.org_col
    cells: list[list[str]] = []
    spans: list[tuple[int, int, int]] = []
    x = base_col
    for child, w in zip(children, widths, strict=True):
        before = len(ctx.focusables)
        ctx.org_row, ctx.org_col = base_row, x
        cell = render(child, w)
        spans.append((before, len(ctx.focusables), len(cell)))
        cells.append(cell)
        x += w + gap_cells
    ctx.org_row, ctx.org_col = base_row, base_col
    zipped = _zip_row(cells, widths, gap_cells, align)
    height = max((len(c) for c in cells), default=0)
    mode = _str(align) if isinstance(_unwrap(align), str) else "start"
    for start, end, cell_height in spans:
        if mode == "center":
            dy = (height - cell_height) // 2
        elif mode == "end":
            dy = height - cell_height
        else:
            dy = 0
        ctx.shift_rects(start, end, dy)
    return zipped
