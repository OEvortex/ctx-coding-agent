"""Turns an evaluated component tree into styled rows.

:class:`_Renderer` walks the tree, lays components out in cells, delegates
``Table``/``Chart`` to :mod:`ctx.term.genui.charts`, and registers every
interactive widget with ``_Ctx`` so the runtime can hit-test it on the next
key or mouse event."""

from __future__ import annotations

import contextlib

from ctx.term import ansi, markdown
from ctx.term import theme as _theme

from .charts import render_chart, render_table
from .evaluator import _ActionStep
from .layout import _col_rows, _options_of, _plain, _row_rows, _wrap_styled, _zip_row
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


class _Renderer:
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

    def _card(
        self, args: list, width: int, *, bordered: bool, padding: object = None
    ) -> list[str]:
        theme = _theme.current()
        pad = int(padding) if _is_number(padding) else 1
        side = max(0, min(pad, 4))
        inner = max(1, width - (2 * side + (2 if bordered else 0)))
        base_row, base_col = self.ctx.org_row, self.ctx.org_col
        self.ctx.org_row = base_row + (1 if bordered else 0)
        self.ctx.org_col = base_col + (1 if bordered else 0) + side
        body = _col_rows(
            _kids_of(_arg(args, 0)),
            inner,
            self.ctx,
            _arg(args, 1) if len(args) > 1 else None,
            self.render,
        )
        self.ctx.org_row, self.ctx.org_col = base_row, base_col
        if side:
            body = [(" " * side + row) if row else row for row in body]
        if not bordered:
            return body
        frame_w = max(2, width)
        top = f"{theme.dim_style}╭{'─' * max(0, frame_w - 2)}╮{ansi.RESET}"
        bottom = f"{theme.dim_style}╰{'─' * max(0, frame_w - 2)}╯{ansi.RESET}"
        rail = f"{theme.dim_style}│{ansi.RESET}"
        middle = [
            f"{rail}{ansi.pad(row, frame_w - 2)}{rail}"
            if row
            else f"{theme.dim_style}│{' ' * (frame_w - 2)}│{ansi.RESET}"
            for row in body
        ]
        return [top, *middle, bottom] if body else [top, bottom]

    # -- inputs --------------------------------------------------------------

    def _focus_marker(self, index: int) -> str:
        return "▸ " if self.ctx.is_focused(index) else ""

    def _button(self, args: list, width: int, *, icon_only: bool = False) -> list[str]:
        theme = _theme.current()
        if icon_only:
            label = _icon(_arg(args, 0))
            action = _arg(args, 1)
            disabled = False
        else:
            label = _plain(_arg(args, 0)) or "Button"
            action = _arg(args, 1)
            disabled = _truthy(_arg(args, 6))
            if action is None and not disabled:
                action = _ActionStep("ToAssistant", (("lit", label),), ())
        focusable = _Focusable(
            kind="button", action=None if disabled else action, label=label, disabled=disabled
        )
        index = self.ctx.register(focusable)
        variant = _str(_arg(args, 2)) if not icon_only else _str(_arg(args, 3))
        color = _str(_arg(args, 3)) if not icon_only else ""
        if disabled:
            style = theme.dim_style
        elif color == "danger":
            style = theme.red_style
        elif color == "success":
            style = theme.green_style
        elif variant == "solid":
            style = theme.approval_button_active_style
        elif variant == "ghost":
            style = theme.dim_style
        else:
            style = theme.approval_button_inactive_style
        if self.ctx.is_highlighted(index):
            style = theme.selected_completion_style
        icon_name = _arg(args, 5) if not icon_only else None
        prefix = f"{_icon(icon_name)} " if icon_name else ""
        text = (
            f" {self._focus_marker(index)}{prefix}{ansi.clip_ellipsis(label, max(1, width - 6))} "
        )
        rows = [ansi.clip(f"{style}{text}{ansi.RESET}", width)]
        if icon_only and _arg(args, 2):
            rows = [
                ansi.clip(
                    f"{style} {self._focus_marker(index)}{label} "
                    f"{_plain(_arg(args, 2))} {ansi.RESET}",
                    width,
                )
            ]
        self.ctx.set_rect(index, len(rows), width)
        return rows

    def _input_like(self, args: list, width: int, *, kind: str) -> list[str]:
        theme = _theme.current()
        binding = _binding_name(args[0]) if args else None
        value = _arg(args, 0)
        label = _plain(_arg(args, 1))
        input_type = _str(_arg(args, 2)) if kind == "input" else "text"
        placeholder = _plain(_arg(args, 3)) if kind == "input" else _plain(_arg(args, 2))
        index = self.ctx.register(
            _Focusable(kind=kind, binding=binding, label=label, input_type=input_type)
        )
        rows: list[str] = []
        if label:
            rows.extend(_wrap_styled(label, width, theme.dim_style))
        shown = _str(value) if value is not None else ""
        caret = "▌" if self.ctx.is_focused(index) else ""
        if shown:
            body = shown + caret
            style = (
                theme.selected_completion_style
                if self.ctx.is_highlighted(index)
                else theme.hint_style
            )
        else:
            body = (placeholder or "…") + caret
            style = theme.dim_style
        marker = self._focus_marker(index)
        clipped = ansi.clip_ellipsis(body, max(1, width - ansi.width(marker)))
        line = f"{marker}{style}{clipped}{ansi.RESET}"
        rows.extend(ansi.wrap(line, width) or [line])
        self.ctx.set_rect(index, len(rows), width)
        return rows

    def _choice_line(self, args: list, width: int, *, kind: str) -> list[str]:
        theme = _theme.current()
        binding = _binding_name(args[0]) if args else None
        current = _arg(args, 0)
        options = _options_of(_arg(args, 1))
        label = _plain(_arg(args, 2)) if kind == "select" else ""
        if kind == "radiogroup":
            label = _plain(_arg(args, 2))
        index = self.ctx.register(
            _Focusable(kind=kind, binding=binding, label=label, options=options)
        )
        rows: list[str] = []
        if label:
            rows.extend(_wrap_styled(label, width, theme.dim_style))
        marker = self._focus_marker(index)
        if kind == "segmented" or (kind == "radiogroup" and _str(_arg(args, 3)) == "pills"):
            parts: list[str] = []
            segments: list = []
            seg_col = self.ctx.org_col + ansi.width(marker)
            for value, text, _desc in options:
                selected = value == current
                style = theme.selected_completion_style if selected else theme.dim_style
                shown = f"[{text}]" if selected else text
                parts.append(f"{style}{shown}{ansi.RESET}")
                segments.append((seg_col, seg_col + ansi.width(shown), value))
                seg_col += ansi.width(shown) + 3
            self.ctx.focusables[index].segment_row = self.ctx.org_row + len(rows)
            rows.append(ansi.clip(marker + " │ ".join(parts), width))
            self.ctx.set_rect(index, len(rows), width)
            self.ctx.focusables[index].segments = segments
            return rows
        if kind == "radiogroup":
            option_rows: list = []
            for value, text, desc in options:
                glyph = "◉" if value == current else "○"
                style = theme.selected_completion_style if value == current else theme.hint_style
                lead = marker if not rows or len(rows) == (1 if label else 0) else "  "
                row = f"{lead}{style}{glyph} {text}{ansi.RESET}"
                start_row = self.ctx.org_row + len(rows)
                rows.append(ansi.clip(row, width))
                if desc:
                    rows.extend(
                        "    " + r if r else r
                        for r in _wrap_styled(desc, max(1, width - 4), theme.dim_style)
                    )
                option_rows.append((start_row, self.ctx.org_row + len(rows), value))
            self.ctx.set_rect(index, len(rows), width)
            self.ctx.focusables[index].option_rows = option_rows
            return rows
        # select
        current_label = next(
            (text for value, text, _d in options if value == current), _plain(current) or "…"
        )
        hint = "  (←→ choose)" if self.ctx.is_focused(index) else "  ▾"
        rows.append(
            ansi.clip(
                f"{marker}{theme.hint_style}{current_label}{ansi.RESET}{theme.dim_style}{hint}{ansi.RESET}",
                width,
            )
        )
        segments = []
        if self.ctx.is_focused(index) and options:
            parts = []
            seg_col = self.ctx.org_col + 2
            for value, text, _d in options:
                style = theme.selected_completion_style if value == current else theme.dim_style
                shown = f"[{text}]" if value == current else text
                parts.append(f"{style}{shown}{ansi.RESET}")
                segments.append((seg_col, seg_col + ansi.width(shown), value))
                seg_col += ansi.width(shown) + 3
            self.ctx.focusables[index].segment_row = self.ctx.org_row + len(rows)
            rows.append(ansi.clip("  " + " · ".join(parts), width))
        self.ctx.set_rect(index, len(rows), width)
        self.ctx.focusables[index].segments = segments
        return rows

    def _slider(self, args: list, width: int) -> list[str]:
        theme = _theme.current()
        binding = _binding_name(args[0]) if args else None
        value = _num(_arg(args, 0)) or 0.0
        minimum = _num(_arg(args, 1))
        maximum = _num(_arg(args, 2))
        step_arg = _arg(args, 3)
        step = float(step_arg) if _is_number(step_arg) else None
        label = _plain(_arg(args, 3)) if len(args) > 3 and isinstance(_arg(args, 3), str) else ""
        # Slider(label) is positional arg 3 in the spec; step is arg 3 too in
        # some call sites -- detect: a string in arg3 means no step.
        if isinstance(_arg(args, 3), str):
            label = _plain(_arg(args, 3))
            step = None
            unit = _plain(_arg(args, 4))
        else:
            label = _plain(_arg(args, 4))
            unit = _plain(_arg(args, 5))
        index = self.ctx.register(
            _Focusable(
                kind="slider",
                binding=binding,
                label=label,
                minimum=minimum,
                maximum=maximum,
                step=step,
            )
        )
        lo = minimum if minimum is not None else 0.0
        hi = maximum if maximum is not None else max(lo + 1, value)
        span = hi - lo or 1.0
        ratio = max(0.0, min(1.0, (value - lo) / span))
        amount = f"{int(value) if float(value).is_integer() else value:g}"
        shown_value = f"{unit}{amount}" if unit in ("$", "€", "£", "¥") else f"{amount}{unit}"
        head = f"{label}: {shown_value}" if label else shown_value
        rows = _wrap_styled(
            head,
            width,
            theme.selected_completion_style
            if self.ctx.is_highlighted(index)
            else theme.hint_style,
        )
        track_width = max(8, min(40, width - ansi.width(self._focus_marker(index))))
        filled = round(ratio * (track_width - 1))
        track = "━" * filled + "●" + "─" * max(0, track_width - 1 - filled)
        style = (
            theme.selected_completion_style if self.ctx.is_highlighted(index) else theme.dim_style
        )
        rows.append(f"{self._focus_marker(index)}{style}{track}{ansi.RESET}")
        self.ctx.set_rect(index, len(rows), width)
        self.ctx.focusables[index].track = (
            self.ctx.org_col + ansi.width(self._focus_marker(index)),
            track_width,
        )
        return rows

    # -- component dispatch ----------------------------------------------------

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
                style += "\x1b[9m"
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
            url = _str(_arg(args, 1))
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
            return markdown.render(_str(_arg(args, 0)), width)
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
                style += "\x1b[9m"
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
            return _col_rows(_kids_of(_arg(args, 0)), width, self.ctx, 1, self.render)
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
            fallback = _arg(args, 2)
            return (
                self.render(fallback, width)
                if fallback is not None
                else [f"{theme.dim_style}[query: {_plain(_arg(args, 0))}]{ansi.RESET}"]
            )
        if name == "Action":
            return []
        # Unknown component: degrade to its first content argument.
        self.ctx.errors.add(f"unknown component: {name}")
        for candidate in args:
            if isinstance(candidate, list) and candidate:
                return self.render(candidate, width)
            if isinstance(candidate, str) and candidate:
                return _wrap_styled(candidate, width)
        return []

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
