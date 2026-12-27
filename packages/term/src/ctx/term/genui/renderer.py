"""Turns an evaluated component tree into styled rows.

:class:`_Renderer` walks the tree, lays components out in cells, delegates
``Table``/``Chart`` to :mod:`ctx.term.genui.charts`, and registers every
interactive widget with ``_Ctx`` so the runtime can hit-test it on the next
key or mouse event."""

from __future__ import annotations

import contextlib

from ctx.term import ansi, diff, markdown
from ctx.term import theme as _theme
from ctx.term.utility import Escape

from .charts import _value_text, render_chart, render_heatmap, render_table
from .evaluator import _ActionStep
from .layout import _col_rows, _options_of, _plain, _row_rows, _wrap_styled, _zip_row
from .renderer_widgets import _Widgets
from .style import _color_style, _icon
from .values import (
    _arg,
    _binding_name,
    _is_comp,
    _is_number,
    _kids_of,
    _num,
    _str,
    _truthy,
    _unwrap,
)
from .widgets import _Ctx, _Focusable

#: Rows a ``Diff`` component paints before it says how much it left out.
_DIFF_ROWS = 200


class _Renderer(_Widgets):
    def __init__(self, ctx: _Ctx) -> None:
        self.ctx = ctx

    def render(self, value: object, width: int) -> list[str]:
        width = max(1, width)
        value = _unwrap(value)
        if value is None:
            return []
        if isinstance(value, list):
            rows: list[str] = []
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            for item in value:
                self.ctx.org_row = base_row + len(rows)
                self.ctx.org_col = base_col
                rows.extend(self.render(item, width))
            self.ctx.org_row, self.ctx.org_col = base_row, base_col
            return rows
        if _is_comp(value):
            return self.component(value[1], value[2], width)
        if isinstance(value, dict):
            return []
        if isinstance(value, bool):
            return _wrap_styled(_str(value), width)
        if _is_number(value):
            return _wrap_styled(_str(value), width)
        if isinstance(value, str):
            return _wrap_styled(value, width)
        return _wrap_styled(_str(value), width)

    # -- layout --------------------------------------------------------------

    def component(self, name: str, args: list, width: int) -> list[str]:
        theme = _theme.current()
        if name == "Col":
            align = _arg(args, 2)
            rows = _col_rows(_kids_of(_arg(args, 0)), width, self.ctx, _arg(args, 1), self.render)
            if align == "center":
                return [
                    ansi.pad(" " * max(0, (width - ansi.width(r)) // 2) + r, width).rstrip()
                    if r
                    else r
                    for r in rows
                ]
            return rows
        if name == "Row":
            return _row_rows(_kids_of(_arg(args, 0)), width, self.ctx, args, self.render)
        if name == "Box":
            direction = _str(_arg(args, 1)) if _arg(args, 1) else "col"
            border = _arg(args, 6)
            width_arg = _arg(args, 7)
            height_arg = _arg(args, 8)
            target = width
            if _is_number(width_arg):
                target = max(1, min(width, int(width_arg)))
            elif isinstance(width_arg, str) and width_arg.endswith("%"):
                with contextlib.suppress(ValueError):
                    target = max(1, int(width * float(width_arg[:-1]) / 100))
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            if _truthy(border) and target > 2:
                self.ctx.org_row += 1
                self.ctx.org_col += 1
            if direction == "row":
                # Reuse the Row path with a Box-shaped arg list.
                row_args: list = [
                    args[0] if args else [],
                    _arg(args, 2),
                    _arg(args, 10),
                    _arg(args, 11),
                    _arg(args, 12),
                ]
                body = _row_rows(_kids_of(_arg(args, 0)), target, self.ctx, row_args, self.render)
            else:
                body = _col_rows(
                    _kids_of(_arg(args, 0)), target, self.ctx, _arg(args, 2), self.render
                )
            self.ctx.org_row, self.ctx.org_col = base_row, base_col
            if not body and _arg(args, 4):
                # An empty coloured Box is the web's progress-bar idiom
                # (width "37%", height 6px): one row of blocks in terminal.
                style = _color_style(_arg(args, 4), theme)
                return [ansi.clip(f"{style}{'█' * target}{ansi.RESET}", width)]
            if _truthy(border) and target > 2:
                body = self._frame(body, target)
            elif _is_number(height_arg):
                # Height is pixels on the web; a terminal row is ~16px, and
                # padding past a screenful of rows helps nobody.
                wanted = min(12, int(height_arg) // 16)
                if wanted > len(body):
                    body = [*body, *[""] * (wanted - len(body))]
            return body
        if name == "Grid":
            columns_arg = _arg(args, 1)
            columns = int(columns_arg) if _is_number(columns_arg) and int(columns_arg) > 0 else 2
            min_width = _arg(args, 2)
            if not _is_number(columns_arg) and _is_number(min_width):
                # minChildWidth is pixels on the web; ~8px per terminal cell.
                columns = max(1, min(12, width // max(4, int(min_width) // 8)))
            gap_arg = _arg(args, 3)
            gap_cells = int(gap_arg) if _is_number(gap_arg) else 2
            gap_cells = max(0, min(gap_cells, 8))
            kids = _kids_of(_arg(args, 0))
            if not kids:
                return []
            cell_w = max(1, (width - gap_cells * (columns - 1)) // columns)
            rows: list[str] = []
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            for start in range(0, len(kids), columns):
                chunk = kids[start : start + columns]
                if rows:
                    rows.append("")
                cells = []
                for col_idx, kid in enumerate(chunk):
                    self.ctx.org_row = base_row + len(rows)
                    self.ctx.org_col = base_col + col_idx * (cell_w + gap_cells)
                    cells.append(self.render(kid, cell_w))
                rows.extend(_zip_row(cells, [cell_w] * len(chunk), gap_cells, "start"))
            self.ctx.org_row, self.ctx.org_col = base_row, base_col
            return rows
        if name == "Card":
            variant = _str(_arg(args, 1))
            bordered = variant != "soft"
            return self._card(args, width, bordered=bordered, padding=_arg(args, 3))
        if name == "Carousel":
            return _col_rows(_kids_of(_arg(args, 0)), width, self.ctx, 1, self.render)
        if name == "Popover":
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            rows = self.render(_arg(args, 0), width)
            self.ctx.org_row = base_row + len(rows)
            self.ctx.org_col = base_col + 2
            rows.extend(
                "  " + r if r else r for r in self.render(_arg(args, 1), max(1, width - 2))
            )
            self.ctx.org_row, self.ctx.org_col = base_row, base_col
            return rows
        if name == "Divider":
            return [f"{theme.divider_style}{'─' * width}{ansi.RESET}"]
        if name == "Spacer":
            return []
        if name == "Title":
            size = _str(_arg(args, 1))
            style = (ansi.BOLD if size not in ("sm",) else "") + _color_style(_arg(args, 2), theme)
            return _wrap_styled(_plain(_arg(args, 0)), width, style)
        if name == "Text":
            text_value = _arg(args, 0)
            plain = _plain(text_value) if isinstance(text_value, list) else _str(text_value)
            style = _color_style(_arg(args, 2), theme)
            weight = _str(_arg(args, 3))
            if weight in ("semibold", "bold", "medium"):
                style += ansi.BOLD
            if _truthy(_arg(args, 4)):
                style += ansi.ITALIC
            if _truthy(_arg(args, 5)):
                style += Escape.STRIKE
            max_lines = _arg(args, 7)
            limit = int(max_lines) if _is_number(max_lines) else None
            return _wrap_styled(plain, width, style, max_lines=limit)
        if name == "Caption":
            return _wrap_styled(
                _plain(_arg(args, 0)), width, _color_style(_arg(args, 1), theme) or theme.dim_style
            )
        if name == "Label":
            return _wrap_styled(_plain(_arg(args, 0)), width, theme.hint_style)
        if name == "Badge":
            color = _str(_arg(args, 1))
            style = _color_style(color, theme) or theme.dim_style
            icon = _arg(args, 2)
            prefix = f"{_icon(icon)} " if icon else ""
            return [ansi.clip(f"{style}[{prefix}{_plain(_arg(args, 0))}]{ansi.RESET}", width)]
        if name == "Link":
            text = _plain(_arg(args, 0))
            url = ansi.sanitize_line(_str(_arg(args, 1)))
            body = f"{theme.link_style}{text}{ansi.RESET}"
            return [
                ansi.clip(
                    ansi.osc8(url, body) if url.startswith(("http://", "https://")) else body,
                    width,
                )
            ]
        if name == "List":
            marker_kind = _str(_arg(args, 1)) or "bullet"
            timeline = _truthy(_arg(args, 2))
            rows = []
            list_base_row = self.ctx.org_row
            for idx, item in enumerate(_kids_of(_arg(args, 0))):
                self.ctx.org_row = list_base_row + len(rows)
                if _is_comp(item, "ListItem"):
                    rows.extend(self.component("ListItem", item[2], width))
                    continue
                marker = (
                    "• "
                    if marker_kind == "bullet"
                    else f"{idx + 1}. "
                    if marker_kind == "number"
                    else ""
                )
                wrapped = _wrap_styled(_plain(item), max(1, width - ansi.width(marker)))
                for line_idx, line in enumerate(wrapped):
                    lead = marker if line_idx == 0 else " " * ansi.width(marker)
                    if timeline:
                        lead = "│ " if line_idx else "● "
                    rows.append(lead + line)
            return rows
        if name == "ListItem":
            marker = _str(_arg(args, 2))
            lead = f"{marker} " if marker else "• "
            rows = []
            for line_idx, line in enumerate(
                _wrap_styled(_plain(_arg(args, 0)), max(1, width - ansi.width(lead)))
            ):
                rows.append((lead if line_idx == 0 else " " * ansi.width(lead)) + line)
            if _arg(args, 1):
                rows.extend(
                    "  " + r if r else r
                    for r in _wrap_styled(
                        _plain(_arg(args, 1)), max(1, width - 2), theme.dim_style
                    )
                )
            self.ctx.org_row += len(rows)
            rows.extend(self.render(_arg(args, 3), width))
            return rows
        if name == "Markdown":
            return markdown.render(ansi.sanitize_text(_str(_arg(args, 0))), width)
        if name == "Quote":
            rows = [
                f"{theme.dim_style}│{ansi.RESET} {row}" if row else row
                for row in _wrap_styled(_plain(_arg(args, 0)), max(1, width - 2))
            ]
            if _arg(args, 1):
                rows.extend(_wrap_styled(_plain(_arg(args, 1)), width, theme.dim_style))
            return rows
        if name == "Code":
            language = _str(_arg(args, 1))
            return markdown.code_panel(_str(_arg(args, 0)).splitlines(), language, width)
        if name == "Math":
            from ctx.term import latex

            return latex.render(_str(_arg(args, 0)), width)
        if name == "Button":
            return self._button(args, width)
        if name == "IconButton":
            return self._button(args, width, icon_only=True)
        if name == "Pressable":
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            rows = _col_rows(_kids_of(_arg(args, 0)), width, self.ctx, 0, self.render)
            self.ctx.org_row, self.ctx.org_col = base_row, base_col
            selected = _truthy(_arg(args, 2))
            index = self.ctx.register(
                _Focusable(
                    kind="pressable", action=_arg(args, 1), label=_plain(_arg(args, 0))[:40]
                )
            )
            self.ctx.set_rect(index, max(1, len(rows)), width)
            if selected or self.ctx.is_highlighted(index):
                rows = [
                    f"{theme.selected_completion_style}{row}{ansi.RESET}" if row else row
                    for row in rows
                ]
            if self.ctx.is_focused(index) and rows:
                rows[0] = ansi.clip("▸ " + rows[0], width)
            return rows
        if name == "Input":
            return self._input_like(args, width, kind="input")
        if name == "TextArea":
            return self._input_like(args, width, kind="textarea")
        if name == "DatePicker":
            # A text field in ISO form; the host validates on submit.
            picker_args = [
                args[0] if args else None,
                _arg(args, 1),
                "text",
                _str(_arg(args, 1)) or "YYYY-MM-DD",
            ]
            return self._input_like(picker_args, width, kind="input")
        if name == "Select":
            return self._choice_line(args, width, kind="select")
        if name == "SegmentedControl":
            return self._choice_line(args, width, kind="segmented")
        if name == "RadioGroup":
            return self._choice_line(args, width, kind="radiogroup")
        if name == "Slider":
            return self._slider(args, width)
        if name == "Checkbox":
            binding = _binding_name(args[0]) if args else None
            checked = _truthy(_arg(args, 0))
            label = _plain(_arg(args, 1))
            index = self.ctx.register(_Focusable(kind="checkbox", binding=binding, label=label))
            glyph = "[x]" if checked else "[ ]"
            style = (
                theme.selected_completion_style
                if self.ctx.is_highlighted(index)
                else theme.hint_style
            )
            if checked and _truthy(_arg(args, 2)):
                style += Escape.STRIKE
            self.ctx.set_rect(index, 1, width)
            return [
                ansi.clip(f"{self._focus_marker(index)}{style}{glyph} {label}{ansi.RESET}", width)
            ]
        if name == "Timer":
            seconds = _num(_arg(args, 0)) or 0
            label = _plain(_arg(args, 1))
            text = f"{label}: " if label else ""
            text += f"{int(seconds // 60)}:{int(seconds % 60):02d}"
            return _wrap_styled(text, width, theme.dim_style)
        if name == "Form":
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            rows = _col_rows(_kids_of(_arg(args, 0)), width, self.ctx, 1, self.render)
            action = _arg(args, 1)
            if action is not None:
                if rows:
                    rows.append("")
                self.ctx.org_row = base_row + len(rows)
                self.ctx.org_col = base_col
                submit = _plain(_arg(args, 2)) or "Submit"
                rows.extend(self._button([submit, action, "solid"], width))
            self.ctx.org_row, self.ctx.org_col = base_row, base_col
            return rows
        if name in ("Image", "SearchImage"):
            query = _plain(_arg(args, 1)) if name == "Image" else _plain(_arg(args, 0))
            subject = query or _plain(_arg(args, 0))
            return [ansi.clip(f"{theme.dim_style}[image: {subject}]{ansi.RESET}", width)]
        if name == "Icon":
            return [
                ansi.clip(
                    f"{_color_style(_arg(args, 2), theme)}{_icon(_arg(args, 0))}{ansi.RESET}",
                    width,
                )
            ]
        if name == "Table":
            return render_table(args, width)
        if name == "Chart":
            return render_chart(args, width)
        if name == "YouTube":
            return [
                ansi.clip(
                    f"{theme.dim_style}[video: "
                    f"{_plain(_arg(args, 1)) or _plain(_arg(args, 0))}]{ansi.RESET}",
                    width,
                )
            ]
        if name == "Map":
            markers = [m for m in _kids_of(_arg(args, 0)) if _is_comp(m)]
            rows = []
            for idx, marker in enumerate(markers, 1):
                m_args = marker[2]
                rows.append(
                    ansi.clip(
                        f"{theme.dim_style}{idx}.{ansi.RESET} {_plain(_arg(m_args, 0))} "
                        f"({_str(_arg(m_args, 1))}, {_str(_arg(m_args, 2))})",
                        width,
                    )
                )
            if _truthy(_arg(args, 1)) and markers:
                route = " → ".join(_plain(_arg(m[2], 0)) for m in markers)
                rows.extend(_wrap_styled(route, width, theme.dim_style))
            return rows
        if name == "MapMarker":
            return _wrap_styled(
                f"{_plain(_arg(args, 0))} ({_str(_arg(args, 1))}, {_str(_arg(args, 2))})", width
            )
        if name == "Flashcard":
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            rows = self.render(_arg(args, 0), width)
            self.ctx.org_row = base_row + len(rows)
            self.ctx.org_col = base_col + 2
            back = self.render(_arg(args, 1), max(1, width - 2))
            self.ctx.org_row, self.ctx.org_col = base_row, base_col
            rows.extend(f"{theme.dim_style}  {row}{ansi.RESET}" if row else row for row in back)
            return rows
        if name == "Celebration":
            if _truthy(_arg(args, 0)):
                return [f"{theme.green_style}✦ ✦ ✦{ansi.RESET}"]
            return []
        if name == "Svg":
            label = _plain(_arg(args, 2)) or "drawing"
            return [ansi.clip(f"{theme.dim_style}[drawing: {label}]{ansi.RESET}", width)]
        if name in (
            "G",
            "Circle",
            "Ellipse",
            "Rect",
            "Line",
            "Path",
            "Polyline",
            "Polygon",
            "SvgText",
        ):
            return []
        if name == "HtmlView":
            title = _plain(_arg(args, 2)) or "html"
            return [
                ansi.clip(
                    f"{theme.dim_style}[{title}: "
                    f"interactive content not available in the terminal]{ansi.RESET}",
                    width,
                )
            ]
        if name == "Query":
            return self._query(args, width)
        if name == "Steps":
            return self._steps(args, width)
        if name == "Action":
            return []
        if name == "ProgressBar":
            value = _num(_arg(args, 0)) or 0.0
            maximum = _num(_arg(args, 1)) if _is_number(_arg(args, 1)) else 100.0
            maximum = maximum or 100.0
            label = _plain(_arg(args, 2))
            show_percent = (
                _truthy(_arg(args, 3)) if len(args) > 3 and args[3] is not None else True
            )
            color = _arg(args, 4)
            ratio = max(0.0, min(1.0, value / maximum))
            rows = []
            if label:
                rows.extend(_wrap_styled(label, width, theme.dim_style))
            suffix = f" {ratio * 100:.0f}%" if show_percent else ""
            bar_w = max(4, width - ansi.width(suffix))
            filled = round(ratio * bar_w)
            style = _color_style(color, theme) or theme.green_style
            filled_part = f"{style}{'\u2588' * filled}{ansi.RESET}"
            empty_part = f"{theme.dim_style}{'\u2591' * (bar_w - filled)}{ansi.RESET}"
            bar = filled_part + empty_part
            rows.append(ansi.clip(bar + suffix, width))
            return rows
        if name == "Stat":
            label = _plain(_arg(args, 0))
            value = _arg(args, 1)
            delta = _num(_arg(args, 2)) if len(args) > 2 and _is_number(_arg(args, 2)) else None
            hint = _plain(_arg(args, 3))
            rows = []
            if label:
                rows.extend(_wrap_styled(label, width, theme.dim_style))
            head = f"{ansi.BOLD}{_str(value)}{ansi.RESET}"
            if delta is not None:
                sign = "\u25b2" if delta >= 0 else "\u25bc"
                style = theme.green_style if delta >= 0 else theme.red_style
                head += f"  {style}{sign} {abs(delta):g}%{ansi.RESET}"
            rows.append(ansi.clip(head, width))
            if hint:
                rows.extend(_wrap_styled(hint, width, theme.dim_style))
            return rows
        if name == "MultiSelect":
            binding = _binding_name(args[0]) if args else None
            current = _arg(args, 0)
            selected = current if isinstance(current, list) else []
            options = _options_of(_arg(args, 1))
            label = _plain(_arg(args, 2))
            index = self.ctx.register(
                _Focusable(kind="multiselect", binding=binding, label=label, options=options)
            )
            cursor_idx = self.ctx.indices.get(binding, 0) if binding is not None else 0
            cursor_idx = max(0, min(len(options) - 1, cursor_idx)) if options else 0
            self.ctx.focusables[index].index = cursor_idx
            rows = []
            if label:
                rows.extend(_wrap_styled(label, width, theme.dim_style))
            option_rows = []
            focused = self.ctx.is_focused(index)
            for oi, (value, text, desc) in enumerate(options):
                checked = value in selected
                glyph = "[x]" if checked else "[ ]"
                lead = "\u25b8 " if focused and oi == cursor_idx else "  "
                style = (
                    theme.selected_completion_style
                    if checked or (focused and oi == cursor_idx)
                    else theme.hint_style
                )
                start_row = self.ctx.org_row + len(rows)
                rows.append(ansi.clip(f"{lead}{style}{glyph} {text}{ansi.RESET}", width))
                if desc:
                    rows.extend(
                        "    " + r if r else r
                        for r in _wrap_styled(desc, max(1, width - 4), theme.dim_style)
                    )
                option_rows.append((start_row, self.ctx.org_row + len(rows), value))
            self.ctx.set_rect(index, len(rows), width)
            self.ctx.focusables[index].option_rows = option_rows
            return rows
        if name == "Toggle":
            binding = _binding_name(args[0]) if args else None
            checked = _truthy(_arg(args, 0))
            label = _plain(_arg(args, 1))
            index = self.ctx.register(_Focusable(kind="checkbox", binding=binding, label=label))
            glyph = "\u25cf" if checked else "\u25cb"
            style = (
                theme.selected_completion_style
                if self.ctx.is_highlighted(index)
                else theme.hint_style
            )
            self.ctx.set_rect(index, 1, width)
            return [
                ansi.clip(
                    f"{self._focus_marker(index)}{style}({glyph}) {label}{ansi.RESET}", width
                )
            ]
        if name == "NumberStepper":
            binding = _binding_name(args[0]) if args else None
            value = _num(_arg(args, 0)) or 0.0
            minimum = _num(_arg(args, 1)) if _is_number(_arg(args, 1)) else None
            maximum = _num(_arg(args, 2)) if _is_number(_arg(args, 2)) else None
            step = _num(_arg(args, 3)) if len(args) > 3 and _is_number(_arg(args, 3)) else 1.0
            label = _plain(_arg(args, 4))
            unit = _plain(_arg(args, 5))
            index = self.ctx.register(
                _Focusable(
                    kind="stepper",
                    binding=binding,
                    label=label,
                    minimum=minimum,
                    maximum=maximum,
                    step=step,
                )
            )
            amount = f"{int(value) if float(value).is_integer() else value:g}"
            shown = (
                f"{unit}{amount}"
                if unit in ("$", "\u20ac", "\u00a3", "\u00a5")
                else f"{amount}{unit}"
            )
            marker = self._focus_marker(index)
            head = f"{label}: " if label else ""
            style = (
                theme.selected_completion_style
                if self.ctx.is_highlighted(index)
                else theme.hint_style
            )
            lead = f"{marker}{head}"
            minus, plus = "[-]", "[+]"
            base_col = self.ctx.org_col + ansi.width(lead)
            minus_start = base_col
            shown_col = minus_start + len(minus) + 1
            plus_col = shown_col + ansi.width(shown) + 1
            text = f"{lead}{minus} {shown} {plus}"
            self.ctx.focusables[index].segments = [
                (minus_start, minus_start + len(minus), -1),
                (plus_col, plus_col + len(plus), 1),
            ]
            self.ctx.focusables[index].segment_row = self.ctx.org_row
            self.ctx.set_rect(index, 1, width)
            return [ansi.clip(f"{style}{text}{ansi.RESET}", width)]
        if name == "Rating":
            binding = _binding_name(args[0]) if args else None
            value = int(_num(_arg(args, 0)) or 0)
            maximum = int(_num(_arg(args, 1)) or 5) if len(args) > 1 and args[1] is not None else 5
            maximum = max(1, min(10, maximum))
            value = max(0, min(maximum, value))
            label = _plain(_arg(args, 2))
            index = self.ctx.register(
                _Focusable(
                    kind="rating",
                    binding=binding,
                    label=label,
                    minimum=0,
                    maximum=float(maximum),
                    step=1.0,
                )
            )
            marker = self._focus_marker(index)
            head = f"{label} " if label else ""
            stars = "\u2605" * value + "\u2606" * (maximum - value)
            style = (
                theme.selected_completion_style
                if self.ctx.is_highlighted(index)
                else theme.warning_style
            )
            base_col = self.ctx.org_col + ansi.width(marker + head)
            self.ctx.focusables[index].segments = [
                (base_col + i, base_col + i + 1, i + 1) for i in range(maximum)
            ]
            self.ctx.focusables[index].segment_row = self.ctx.org_row
            self.ctx.set_rect(index, 1, width)
            return [
                ansi.clip(f"{marker}{head}{style}{stars}{ansi.RESET} {value}/{maximum}", width)
            ]
        if name == "Tabs":
            binding = _binding_name(args[0]) if args else None
            current = _arg(args, 0)
            tabs_raw = _kids_of(_arg(args, 1))
            label = _plain(_arg(args, 2))
            tabs: list[tuple] = []
            for idx, item in enumerate(tabs_raw):
                if isinstance(item, dict):
                    text = _plain(item.get("label", item.get("value", idx)))
                    value = item.get("value", text)
                    content = item.get("content")
                else:
                    text = _plain(item)
                    value = text
                    content = None
                tabs.append((value, text, content))
            if not tabs:
                return []
            options = [(value, text, "") for value, text, _content in tabs]
            chosen = next((tab for tab in tabs if tab[0] == current), tabs[0])
            index = self.ctx.register(
                _Focusable(kind="segmented", binding=binding, label=label, options=options)
            )
            rows: list[str] = []
            if label:
                rows.extend(_wrap_styled(label, width, theme.dim_style))
            marker = self._focus_marker(index)
            parts: list[str] = []
            segments: list = []
            seg_col = self.ctx.org_col + ansi.width(marker)
            for value, text, _content in tabs:
                selected = value == chosen[0]
                style = theme.selected_completion_style if selected else theme.dim_style
                shown = f"[{text}]" if selected else text
                parts.append(f"{style}{shown}{ansi.RESET}")
                segments.append((seg_col, seg_col + ansi.width(shown), value))
                seg_col += ansi.width(shown) + 3
            header_rows = [ansi.clip(marker + " \u2502 ".join(parts), width)]
            self.ctx.focusables[index].segment_row = self.ctx.org_row + len(rows)
            self.ctx.focusables[index].segments = segments
            rows.extend(header_rows)
            self.ctx.set_rect(index, len(rows), width)
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            if chosen[2] is not None:
                self.ctx.org_row = base_row + len(rows)
                self.ctx.org_col = base_col
                content_rows = self.render(chosen[2], width)
                self.ctx.org_row, self.ctx.org_col = base_row, base_col
                if content_rows:
                    rows.append("")
                    rows.extend(content_rows)
            return rows
        if name == "Accordion":
            binding = _binding_name(args[0]) if args else None
            is_open = _truthy(_arg(args, 0))
            title = _plain(_arg(args, 1))
            kids = _kids_of(_arg(args, 2))
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            rows: list[str] = []
            style = ""
            marker = ""
            if binding is not None:
                index = self.ctx.register(
                    _Focusable(kind="checkbox", binding=binding, label=title)
                )
                marker = self._focus_marker(index)
                if self.ctx.is_highlighted(index):
                    style = theme.selected_completion_style
                self.ctx.set_rect(index, 1, width)
            glyph = "\u25be" if is_open else "\u25b8"
            rows.append(ansi.clip(f"{marker}{style}{glyph} {title}{ansi.RESET}", width))
            if is_open and kids:
                self.ctx.org_row = base_row + len(rows)
                self.ctx.org_col = base_col + 2
                body = _col_rows(kids, max(1, width - 2), self.ctx, 1, self.render)
                self.ctx.org_row, self.ctx.org_col = base_row, base_col
                rows.extend("  " + r if r else r for r in body)
            return rows
        if name == "Callout":
            kind = _str(_arg(args, 0)) or "info"
            title = _plain(_arg(args, 1))
            body_value = _arg(args, 2)
            palette = {
                "info": (theme.link_style, "i"),
                "success": (theme.green_style, "\u2713"),
                "warning": (theme.warning_style, "!"),
                "warn": (theme.warning_style, "!"),
                "danger": (theme.red_style, "\u2717"),
                "error": (theme.red_style, "\u2717"),
            }
            style, glyph = palette.get(kind, (theme.link_style, "i"))
            inner = max(1, width - 2)
            bar = f"{style}\u2502{ansi.RESET} "
            base_row, base_col = self.ctx.org_row, self.ctx.org_col
            rows: list[str] = []
            if title:
                title_rows = _wrap_styled(title, inner, ansi.BOLD)
                rows.append(
                    f"{bar}{style}{glyph}{ansi.RESET} "
                    f"{ansi.clip(title_rows[0], max(1, inner - 2))}"
                )
                rows.extend(f"{bar}{r}" for r in title_rows[1:])
            if body_value is not None:
                self.ctx.org_row = base_row + len(rows)
                self.ctx.org_col = base_col + 2
                body = self.render(body_value, inner)
                self.ctx.org_row, self.ctx.org_col = base_row, base_col
                rows.extend(f"{bar}{r}" if r else bar.rstrip() for r in body)
            return rows
        if name == "Diff":
            old_text = _str(_arg(args, 0))
            new_text = _str(_arg(args, 1))
            old_label = _plain(_arg(args, 2))
            new_label = _plain(_arg(args, 3))
            if old_text == new_text:
                return [f"{theme.dim_style}(no changes){ansi.RESET}"]
            # A program's diff is the same shape the transcript paints, so it
            # comes from the one renderer: two rows of context, the theme's
            # diff slots, wrapped inside the column.
            label = f"{old_label} → {new_label}" if old_label or new_label else None
            rows = diff.render(old_text, new_text, width, path=label, context=2)
            if len(rows) > _DIFF_ROWS:
                left_out = len(rows) - _DIFF_ROWS
                rows = [
                    *rows[:_DIFF_ROWS],
                    f"{theme.dim_style}\u2026 {left_out} more diff lines{ansi.RESET}",
                ]
            return rows
        if name == "Log":
            lines_raw = _kids_of(_arg(args, 0))
            max_arg = _arg(args, 1)
            limit = max(1, int(max_arg)) if _is_number(max_arg) else 200
            rows = []
            for item in lines_raw[:limit]:
                if isinstance(item, dict):
                    text = _plain(item.get("text", item.get("message", "")))
                    level = _str(item.get("level", "info")).lower()
                else:
                    text = _plain(item)
                    level = "info"
                if level in ("error", "err", "fatal", "danger"):
                    style, glyph = theme.red_style, "\u2717"
                elif level in ("warn", "warning"):
                    style, glyph = theme.warning_style, "!"
                elif level in ("success", "ok", "done"):
                    style, glyph = theme.green_style, "\u2713"
                elif level in ("debug", "trace"):
                    style, glyph = theme.dim_style, "\u00b7"
                else:
                    style, glyph = theme.dim_style, "\u2022"
                rows.append(ansi.clip(f"{style}{glyph}{ansi.RESET} {text}", width))
            if len(lines_raw) > limit:
                rows.append(
                    f"{theme.dim_style}\u2026 {len(lines_raw) - limit} more lines{ansi.RESET}"
                )
            return rows
        if name in ("Tree", "TreeItem"):
            if name == "TreeItem":
                return _wrap_styled(_plain(_arg(args, 0)), width)
            kids = _kids_of(_arg(args, 0))
            expanded = _truthy(_arg(args, 1)) if len(args) > 1 and args[1] is not None else True
            rows = []

            def walk(nodes: list, prefix: str, depth: int) -> None:
                if depth > 8:
                    return
                for idx, node in enumerate(nodes):
                    last = idx == len(nodes) - 1
                    connector = "\u2514\u2500 " if last else "\u251c\u2500 "
                    if _is_comp(node, "TreeItem"):
                        text = _plain(_arg(node[2], 0))
                        sub = _kids_of(_arg(node[2], 1))
                    elif isinstance(node, dict):
                        text = _plain(node.get("label", ""))
                        sub = _kids_of(node.get("children"))
                    else:
                        text = _plain(node)
                        sub = []
                    rows.append(
                        ansi.clip(f"{theme.dim_style}{prefix}{connector}{ansi.RESET}{text}", width)
                    )
                    if sub and expanded:
                        walk(sub, prefix + ("   " if last else "\u2502  "), depth + 1)

            walk(kids, "", 0)
            return rows
        if name == "Gauge":
            value = _num(_arg(args, 0)) or 0.0
            maximum = _num(_arg(args, 1)) if _is_number(_arg(args, 1)) else 100.0
            maximum = maximum or 100.0
            label = _plain(_arg(args, 2))
            unit = _plain(_arg(args, 3))
            ratio = max(0.0, min(1.0, value / maximum))
            amount = f"{int(value) if float(value).is_integer() else value:g}"
            shown = (
                f"{unit}{amount}"
                if unit in ("$", "\u20ac", "\u00a3", "\u00a5")
                else f"{amount}{unit}"
            )
            head = f"{label}  {shown}" if label else shown
            rows = [ansi.clip(f"{ansi.BOLD}{head}{ansi.RESET}", width)]
            dial_w = max(10, min(32, width - 2))
            pos = round(ratio * (dial_w - 1))
            dial = "\u251c" + "\u2500" * pos + "\u25b2" + "\u2500" * (dial_w - 1 - pos) + "\u2524"
            rows.append(ansi.clip(f"{theme.hint_style}{dial}{ansi.RESET}", width))
            lo_text = f"0{unit}"
            hi_text = f"{_value_text(maximum, 'number')}{unit}"
            gap = max(1, dial_w + 2 - ansi.width(lo_text) - ansi.width(hi_text))
            rows.append(
                ansi.clip(f"{theme.dim_style}{lo_text}{' ' * gap}{hi_text}{ansi.RESET}", width)
            )
            return rows
        if name == "Heatmap":
            return render_heatmap(args, width)
        if name == "CopyButton":
            text = _str(_arg(args, 0))
            label = _plain(_arg(args, 1)) or "Copy"
            variant = _str(_arg(args, 2)) or "outline"
            step = _ActionStep("CopyToClipboard", (("lit", text),), ())
            return self._button([label, step, variant, None, "sm", "copy"], width)
        # Unknown component: degrade to its first content argument.
        self.ctx.errors.add(f"unknown component: {name}")
        for candidate in args:
            if isinstance(candidate, list) and candidate:
                return self.render(candidate, width)
            if isinstance(candidate, str) and candidate:
                return _wrap_styled(candidate, width)
        return []

    def _query(self, args: list, width: int) -> list[str]:
        """A data-bound block: loading, the value once it lands, else the fallback.

        ``Query(query, loading?, fallback?)`` reads its state from the runtime
        fetch table. A source still in flight paints the loading node (a spinner
        row when none was given), a failed one paints the fallback with the
        error as a caption, and anything else renders the fallback (the
        program's own view of the data it fetched).
        """
        theme = _theme.current()
        source = _plain(_arg(args, 0))
        loading = _arg(args, 1)
        fallback = _arg(args, 2)
        status = self.ctx.fetches.get(source, "") if self.ctx.fetches is not None else ""
        if status == "pending":
            if loading is not None:
                return self.render(loading, width)
            return [f"{theme.dim_style}\u21bb {source}…{ansi.RESET}"]
        rows = (
            self.render(fallback, width)
            if fallback is not None
            else [f"{theme.dim_style}[query: {source}]{ansi.RESET}"]
        )
        if status:
            rows.append(f"{theme.red_style}\u26a0 {_plain(status)}{ansi.RESET}")
        return rows

    def _steps(self, args: list, width: int) -> list[str]:
        """The wizard header plus the current step, a row per step with its state.

        ``Steps($current, [Step(...), ...])``: the tracked value is 1-based (
        ``0`` and ``null`` both mean the first step). A step is shown as
        ``\u25cf`` (done), ``\u25b8`` (current) or ``\u25cb`` (upcoming), its
        title, and its description as a dim line under it, so a long form reads
        as a checklist instead of a mystery panel.
        """
        theme = _theme.current()
        current = _num(_arg(args, 0))
        index = max(1, int(current)) if current is not None else 1
        raw = _kids_of(_arg(args, 1))
        items = [item for item in raw if _is_comp(item, "Step") or isinstance(item, dict)]
        if not items:
            return []
        index = min(index, len(items))
        rows: list[str] = [
            ansi.clip(f"{theme.dim_style}Step {index} of {len(items)}{ansi.RESET}", width)
        ]
        base_row, base_col = self.ctx.org_row, self.ctx.org_col
        for position, item in enumerate(items, start=1):
            if _is_comp(item, "Step"):
                step_args = item[2]
                title = _plain(_arg(step_args, 0))
                description = _plain(_arg(step_args, 2))
            elif isinstance(item, dict):
                # A step written as a record instead of ``Step(...)``; the
                # filter above already excluded everything else.
                title = _plain(item.get("title", ""))
                step_args = item.get("children")
                description = _plain(item.get("description", ""))
            else:
                continue
            if position < index:
                glyph, style = "\u25cf", theme.green_style
            elif position == index:
                glyph, style = "\u25b8", theme.selected_completion_style
            else:
                glyph, style = "\u25cb", theme.dim_style
            rows.append(ansi.clip(f"{style}{glyph} {position}. {title}{ansi.RESET}", width))
            if description:
                rows.append(ansi.clip(f"{theme.dim_style}   {description}{ansi.RESET}", width))
            if position == index and _is_comp(item, "Step") and step_args is not None:
                kids = _kids_of(_arg(step_args, 1))
                if kids:
                    self.ctx.org_row = base_row + len(rows)
                    self.ctx.org_col = base_col + 3
                    inner = self.render(kids, max(1, width - 3))
                    rows.extend("   " + r if r else r for r in inner)
                    self.ctx.org_row, self.ctx.org_col = base_row, base_col
        return rows

    def _frame(self, body: list[str], width: int) -> list[str]:
        theme = _theme.current()
        top = f"{theme.dim_style}╭{'─' * max(0, width - 2)}╮{ansi.RESET}"
        bottom = f"{theme.dim_style}╰{'─' * max(0, width - 2)}╯{ansi.RESET}"
        rail = f"{theme.dim_style}│{ansi.RESET}"
        middle = [
            f"{rail}{ansi.pad(row, width - 2)}{rail}"
            if row
            else f"{theme.dim_style}│{' ' * (width - 2)}│{ansi.RESET}"
            for row in body
        ]
        return [top, *middle, bottom]
