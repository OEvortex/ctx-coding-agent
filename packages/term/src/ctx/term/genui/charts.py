"""The data components: ``Table`` and ``Chart`` as terminal cells.

Bar/column, line/area spark, scatter and pie/donut charts, plus the table
layout. Pure functions of the evaluated arguments and the width -- they need
nothing from the render frame, so they live apart from ``_Renderer``."""

from __future__ import annotations

from ctx.term import ansi
from ctx.term import theme as _theme

from .layout import _plain
from .style import _color_style
from .values import _arg, _is_number, _kids_of, _num, _str


def render_table(args: list, width: int) -> list[str]:
    theme = _theme.current()
    columns = [_plain(c) for c in _kids_of(_arg(args, 0))]
    raw_rows = _kids_of(_arg(args, 1))
    if not columns:
        return []
    cells: list[list[str]] = []
    for row in raw_rows:
        values = _kids_of(row)
        cells.append([_plain(values[i]) if i < len(values) else "" for i in range(len(columns))])
    naturals = []
    for idx, col in enumerate(columns):
        naturals.append(max([ansi.width(col)] + [ansi.width(r[idx]) for r in cells]))
    available = max(3, width - 2 * (len(columns) - 1))
    fitted = ansi.fit_widths(naturals, available) or naturals

    def emit(values: list[str], style: str) -> list[str]:
        per_cell = [
            ansi.wrap(ansi.markup_to_ansi(v), w) or [""]
            for v, w in zip(values, fitted, strict=True)
        ]
        height = max((len(c) for c in per_cell), default=1)
        out = []
        for line_idx in range(height):
            parts = [
                ansi.pad(
                    f"{style}{cell[line_idx]}{ansi.RESET}"
                    if line_idx < len(cell) and cell[line_idx]
                    else "",
                    w,
                )
                for cell, w in zip(per_cell, fitted, strict=True)
            ]
            out.append("  ".join(parts).rstrip())
        return out

    rows = emit(columns, ansi.BOLD)
    rows.append(theme.dim_style + "  ".join("─" * w for w in fitted) + ansi.RESET)
    for cell_row in cells:
        rows.extend(emit(cell_row, ""))
    return rows


def render_chart(args: list, width: int) -> list[str]:
    theme = _theme.current()
    chart_type = _str(_arg(args, 0)) or "bar"
    data = _kids_of(_arg(args, 1))
    rows_data = [r for r in data if isinstance(r, dict)]
    if not rows_data:
        return [f"{theme.dim_style}(no data){ansi.RESET}"]
    x_key = _arg(args, 2)
    series_arg = _kids_of(_arg(args, 3))
    if not series_arg:
        numeric = [k for k, v in rows_data[0].items() if _is_number(v) and k != x_key]
        series_arg = numeric[:3]
    series = [_str(s) for s in series_arg]
    if not series:
        return []
    fmt = _str(_arg(args, 4))
    if chart_type in ("bar", "column"):
        return _bar_chart(rows_data, x_key, series, width, fmt)
    if chart_type in ("line", "area"):
        return _spark_chart(rows_data, series, width)
    if chart_type == "scatter":
        return _scatter_chart(rows_data, x_key, series, width)
    if chart_type in ("pie", "donut"):
        return _proportion_chart(rows_data, x_key, series, width)
    return _bar_chart(rows_data, x_key, series, width, fmt)


def _cat_label(row: dict, x_key: object) -> str:
    if isinstance(x_key, str) and x_key in row:
        return _str(row[x_key])
    for value in row.values():
        if not _is_number(value):
            return _str(value)
    return "·"


def _value_text(value: float, fmt: str) -> str:
    if fmt == "percent":
        return f"{value:.0f}%"
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    if isinstance(value, float) and not float(value).is_integer():
        return f"{value:g}"
    return _str(value)


def _bar_chart(
    rows_data: list[dict], x_key: object, series: list[str], width: int, fmt: str
) -> list[str]:
    theme = _theme.current()
    entries: list[tuple[str, str, float]] = []
    for row in rows_data:
        category = _cat_label(row, x_key)
        for name in series:
            value = _num(row.get(name))
            if value is None:
                continue
            label = category if len(series) == 1 else f"{category} · {name}"
            entries.append((label, name, value))
    if not entries:
        return []
    max_abs = max((abs(v) for _l, _n, v in entries), default=1) or 1
    label_w = max(ansi.width(label) for label, _n, _v in entries)
    value_texts = [_value_text(v, fmt) for _l, _n, v in entries]
    value_w = max(ansi.width(t) for t in value_texts)
    label_w = min(label_w, max(8, width // 2))
    bar_w = max(4, width - label_w - value_w - 3)
    glyphs = "█▓▒░"
    rows: list[str] = []
    for (label, name, value), value_text in list(zip(entries, value_texts, strict=True))[:24]:
        filled = round(abs(value) / max_abs * bar_w)
        glyph = glyphs[series.index(name) % len(glyphs)] if name in series else "█"
        style = _color_style(f"chart{series.index(name) + 1}", theme) if name in series else ""
        sign = "-" if value < 0 else ""
        bar = glyph * filled
        rows.append(
            f"{ansi.pad(ansi.clip_ellipsis(label, label_w), label_w)} "
            f"{sign}{style}{bar}{ansi.RESET} {value_text}"
        )
    if len(entries) > 24:
        rows.append(f"{theme.dim_style}… {len(entries) - 24} more{ansi.RESET}")
    return rows


def _spark_chart(rows_data: list[dict], series: list[str], width: int) -> list[str]:
    theme = _theme.current()
    blocks = "▁▂▃▄▅▆▇█"
    rows: list[str] = []
    for idx, name in enumerate(series):
        values = [v for v in (_num(r.get(name)) for r in rows_data) if v is not None]
        if not values:
            continue
        lo, hi = min(values), max(values)
        span = (hi - lo) or 1
        spark = "".join(blocks[min(7, int((v - lo) / span * 8))] for v in values)
        style = _color_style(f"chart{idx + 1}", theme)
        label = name if len(series) > 1 else ""
        rows.append(
            ansi.clip(
                f"{style}{label + ': ' if label else ''}{spark}{ansi.RESET}  "
                f"{theme.dim_style}{_value_text(lo, 'number')}"
                f"–{_value_text(hi, 'number')}{ansi.RESET}",
                width,
            )
        )
    return rows


def _scatter_chart(
    rows_data: list[dict], x_key: object, series: list[str], width: int
) -> list[str]:
    theme = _theme.current()
    y_key = series[0]
    points = []
    for row in rows_data:
        x = _num(row.get(x_key)) if isinstance(x_key, str) else None
        y = _num(row.get(y_key))
        if x is not None and y is not None:
            points.append((x, y))
    if not points:
        return []
    plot_w = max(12, min(48, width - 4))
    plot_h = 8
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x_span = (max(xs) - min(xs)) or 1
    y_span = (max(ys) - min(ys)) or 1
    grid = [[" "] * plot_w for _ in range(plot_h)]
    for x, y in points:
        col = min(plot_w - 1, int((x - min(xs)) / x_span * plot_w))
        row_idx = plot_h - 1 - min(plot_h - 1, int((y - min(ys)) / y_span * plot_h))
        grid[row_idx][col] = "*"
    return [f"{theme.dim_style}{''.join(line).rstrip()}{ansi.RESET}" for line in grid]


def _proportion_chart(
    rows_data: list[dict], x_key: object, series: list[str], width: int
) -> list[str]:
    theme = _theme.current()
    entries: list[tuple[str, float]] = []
    for row in rows_data:
        value = _num(row.get(series[0]))
        if value is not None:
            entries.append((_cat_label(row, x_key), value))
    total = sum(v for _l, v in entries)
    if total <= 0 or not entries:
        return []
    glyphs = "█▓▒░▚▞"
    bar_w = max(10, min(48, width - 2))
    bar = ""
    for idx, (_label, value) in enumerate(entries):
        bar += glyphs[idx % len(glyphs)] * round(value / total * bar_w)
    rows = [ansi.clip(bar[:bar_w], width)]
    for idx, (label, value) in enumerate(entries):
        pct = 100 * value / total
        rows.append(
            f"{theme.dim_style}{glyphs[idx % len(glyphs)]} {label} · "
            f"{_value_text(value, 'number')} ({pct:.0f}%){ansi.RESET}"
        )
    return rows
