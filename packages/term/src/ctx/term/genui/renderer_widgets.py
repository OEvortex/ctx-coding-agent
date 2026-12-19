"""The widget painters: cards, buttons, inputs, choices and sliders."""

from __future__ import annotations

from ctx.term import ansi
from ctx.term import theme as _theme

from .evaluator import _ActionStep
from .layout import _col_rows, _options_of, _plain, _wrap_styled
from .style import _icon
from .values import _arg, _binding_name, _is_number, _kids_of, _num, _str, _truthy
from .widgets import _Ctx, _Focusable


class _Widgets:
    """Widget painters, mixed into :class:`_Renderer`."""

    # The host class (_Renderer, in renderer.py) provides these.
    ctx: _Ctx

    def render(self, value: object, width: int) -> list[str]:
        raise NotImplementedError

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
        if binding is not None and binding in self.ctx.buffers:
            shown = self.ctx.buffers[binding]
        else:
            shown = _str(value) if value is not None else ""
        focused = self.ctx.is_focused(index)
        cursor = self.ctx.cursors.get(binding) if binding is not None else None
        style = (
            theme.selected_completion_style
            if self.ctx.is_highlighted(index)
            else theme.hint_style
            if shown
            else theme.dim_style
        )
        marker = self._focus_marker(index)
        if kind == "textarea":
            rows_arg = _arg(args, 3)
            limit = int(rows_arg) if _is_number(rows_arg) else 3
            limit = max(1, min(12, limit))
            pos = len(shown) if cursor is None else max(0, min(len(shown), cursor))
            lines = shown.split("\n")
            line_idx = shown[:pos].count("\n")
            line_start = shown.rfind("\n", 0, pos) + 1
            col = pos - line_start
            if len(lines) > limit:
                start = max(0, min(line_idx - limit // 2, len(lines) - limit))
                visible = lines[start : start + limit]
                line_idx -= start
            else:
                visible = lines
            if not shown:
                visible = [(placeholder or "\u2026") + ("\u258c" if focused else "")]
            elif focused and 0 <= line_idx < len(visible):
                line = visible[line_idx]
                visible = list(visible)
                visible[line_idx] = line[:col] + "\u258c" + line[col:]
            for li, text_line in enumerate(visible):
                lead = marker if li == 0 else "  "
                clipped = ansi.clip_ellipsis(text_line, max(1, width - ansi.width(lead)))
                rows.append(f"{lead}{style}{clipped}{ansi.RESET}")
            self.ctx.set_rect(index, len(rows), width)
            return rows
        if shown:
            body = shown
            if focused:
                pos = len(shown) if cursor is None else max(0, min(len(shown), cursor))
                body = shown[:pos] + "\u258c" + shown[pos:]
        else:
            body = ("\u258c" + (placeholder or "\u2026")) if focused else (placeholder or "\u2026")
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
