"""The data components: ``Table`` and ``Chart`` as terminal cells.

Bar/column, line/area spark, scatter and pie/donut charts, plus the table
layout. Pure functions of the evaluated arguments and the width -- they need
nothing from the render frame, so they live apart from ``_Renderer``."""

from __future__ import annotations

from ctx.term import ansi
from ctx.term import theme as _theme

from .layout import _plain
from .style import _color_style
from .values import _arg, _is_number, _kids_of, _num, _str, _truthy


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
    stacked = _truthy(_arg(args, 5))
    height_arg = _arg(args, 6)
    height = int(height_arg) if _is_number(height_arg) else None
    if chart_type in ("bar", "column"):
        has_negative = any((_num(row.get(name)) or 0) < 0 for row in rows_data for name in series)
        if stacked and len(series) > 1 and not has_negative:
            return _stacked_bar_chart(rows_data, x_key, series, width, fmt, height)
        return _bar_chart(rows_data, x_key, series, width, fmt, height)
    if chart_type in ("line", "area"):
        return _spark_chart(rows_data, series, width, height)
    if chart_type == "scatter":
        return _scatter_chart(rows_data, x_key, series, width, height)
    if chart_type in ("pie", "donut"):
        return _proportion_chart(rows_data, x_key, series, width)
    return _bar_chart(rows_data, x_key, series, width, fmt, height)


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


def _series_style(idx: int, name: str, series: list[str], theme) -> str:
    return _color_style(f"chart{series.index(name) + 1}", theme) if name in series else ""


def _legend(series: list[str], theme) -> list[str]:
    if len(series) < 2:
        return []
    glyphs = "\u2588\u2593\u2592\u2591"
    parts = []
    for idx, name in enumerate(series):
        style = _color_style(f"chart{idx + 1}", theme)
        parts.append(f"{style}{glyphs[idx % len(glyphs)]} {name}{ansi.RESET}")
    return ["  ".join(parts)]


def _stacked_bar_chart(
    rows_data: list[dict],
    x_key: object,
    series: list[str],
    width: int,
    fmt: str,
    height: int | None,
) -> list[str]:
    theme = _theme.current()
    glyphs = "\u2588\u2593\u2592\u2591"
    categories: list[tuple[str, list[float]]] = []
    for row in rows_data:
        values = [max(0.0, _num(row.get(name)) or 0.0) for name in series]
        if not any(values):
            continue
        categories.append((_cat_label(row, x_key), values))
    if not categories:
        return []
    limit = min(24, max(1, height)) if height else 24
    shown = categories[:limit]
    totals = [sum(values) for _label, values in shown]
    max_total = max(totals, default=1) or 1
    label_w = min(max(ansi.width(label) for label, _v in shown), max(8, width // 2))
    value_texts = [_value_text(total, fmt) for total in totals]
    value_w = max(ansi.width(t) for t in value_texts)
    bar_w = max(6, width - label_w - value_w - 3)
    rows: list[str] = []
    for idx, ((label, values), _total) in enumerate(zip(shown, totals, strict=True)):
        pieces: list[str] = []
        cumulative = 0.0
        drawn = 0
        for s_idx, value in enumerate(values):
            cumulative += value
            end = round(cumulative / max_total * bar_w)
            count = max(0, end - drawn)
            drawn = end
            if count:
                style = _color_style(f"chart{s_idx + 1}", theme)
                pieces.append(f"{style}{glyphs[s_idx % len(glyphs)] * count}{ansi.RESET}")
        bar = "".join(pieces)
        rows.append(
            f"{ansi.pad(ansi.clip_ellipsis(label, label_w), label_w)} {bar} {value_texts[idx]}"
        )
    if len(categories) > len(shown):
        rows.append(f"{theme.dim_style}\u2026 {len(categories) - len(shown)} more{ansi.RESET}")
    rows.extend(_legend(series, theme))
    return rows


def _bar_chart(
    rows_data: list[dict],
    x_key: object,
    series: list[str],
    width: int,
    fmt: str,
    height: int | None = None,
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
    label_w = min(label_w, max(4, width // 3))
    value_w = min(value_w, max(2, width // 4))
    bar_w = max(1, width - label_w - value_w - 3)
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


def _spark_chart(
    rows_data: list[dict], series: list[str], width: int, height: int | None = None
) -> list[str]:
    if height and height > 1:
        return _line_chart(rows_data, series, width, height)
    theme = _theme.current()
    blocks = "\u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588"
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
                f"\u2013{_value_text(hi, 'number')}{ansi.RESET}",
                width,
            )
        )
    return rows


def _line_chart(rows_data: list[dict], series: list[str], width: int, height: int) -> list[str]:
    theme = _theme.current()
    plot_h = max(2, min(12, height))
    axis = 9
    plot_w = max(10, min(64, width - axis - 1))
    series_points: list[tuple[int, str, list[tuple[int, float]]]] = []
    all_values: list[float] = []
    count = len(rows_data)
    for idx, name in enumerate(series):
        points = [
            (i, value)
            for i, row in enumerate(rows_data)
            if (value := _num(row.get(name))) is not None
        ]
        if points:
            series_points.append((idx, name, points))
            all_values.extend(v for _i, v in points)
    if not all_values:
        return []
    lo, hi = min(all_values), max(all_values)
    span = (hi - lo) or 1
    grid = [[" "] * plot_w for _ in range(plot_h)]
    markers = "\u25cf\u25c6\u25a0\u25b2\u2726"
    for s_idx, _name, points in series_points:
        mark = markers[s_idx % len(markers)] if len(series_points) > 1 else "\u2588"
        style = _color_style(f"chart{s_idx + 1}", theme)
        del style

        def col(i: int) -> int:
            return 0 if count <= 1 else round(i / (count - 1) * (plot_w - 1))

        def row_of(value: float) -> int:
            return plot_h - 1 - min(plot_h - 1, int((value - lo) / span * plot_h))

        cells: list[tuple[int, int]] = []
        for k, (xi, yi) in enumerate(points):
            c0, r0 = col(xi), row_of(yi)
            cells.append((r0, c0))
            if k + 1 < len(points):
                x2, y2 = points[k + 1]
                c1, r1 = col(x2), row_of(y2)
                left, right = min(c0, c1), max(c0, c1)
                for c in range(left, right + 1):
                    if c1 == c0:
                        rr = r0
                    else:
                        t = (c - c0) / (c1 - c0)
                        rr = round(r0 + (r1 - r0) * t)
                    cells.append((max(0, min(plot_h - 1, rr)), c))
        for rr, c in cells:
            grid[rr][c] = mark
    rows: list[str] = []
    for r, line in enumerate(grid):
        if r == 0:
            label = _value_text(hi, "number")
        elif r == plot_h - 1:
            label = _value_text(lo, "number")
        else:
            label = ""
        prefix = f"{theme.dim_style}{label:>{axis - 1}}{ansi.RESET} " if label else " " * axis
        rows.append(ansi.clip(prefix + "".join(line).rstrip(), width))
    if len(series_points) > 1:
        legend = []
        for _pos, (s_idx, name, _points) in enumerate(series_points):
            style = _color_style(f"chart{s_idx + 1}", theme)
            legend.append(f"{style}{markers[s_idx % len(markers)]} {name}{ansi.RESET}")
        rows.append(ansi.clip("  ".join(legend), width))
    return rows


def _scatter_chart(
    rows_data: list[dict], x_key: object, series: list[str], width: int, height: int | None = None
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
    plot_h = max(3, min(16, height or 8))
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
        if value is not None and value >= 0:
            entries.append((_cat_label(row, x_key), value))
    total = sum(v for _l, v in entries)
    if total <= 0 or not entries:
        return []
    glyphs = "█▓▒░▚▞"
    bar_w = max(1, min(48, width - 2))
    bar = ""
    for idx, (_label, value) in enumerate(entries):
        bar += glyphs[idx % len(glyphs)] * round(value / total * bar_w)
    rows = [ansi.clip(bar[:bar_w], width)]
    for idx, (label, value) in enumerate(entries):
        pct = 100 * value / total
        row = (
            f"{theme.dim_style}{glyphs[idx % len(glyphs)]} {label} · "
            f"{_value_text(value, 'number')} ({pct:.0f}%){ansi.RESET}"
        )
        rows.append(ansi.clip(row, width))
    return rows


def render_heatmap(args: list, width: int) -> list[str]:
    theme = _theme.current()
    row_labels = [_plain(r) for r in _kids_of(_arg(args, 0))]
    col_labels = [_plain(c) for c in _kids_of(_arg(args, 1))]
    raw_rows = _kids_of(_arg(args, 2))
    color = _arg(args, 3)
    if not col_labels or not raw_rows:
        return []
    grid: list[list[float | None]] = []
    for raw in raw_rows:
        cells = _kids_of(raw)
        grid.append([_num(cells[i]) if i < len(cells) else None for i in range(len(col_labels))])
    numbers = [v for row in grid for v in row if v is not None]
    if not numbers:
        return [f"{theme.dim_style}(no data){ansi.RESET}"]
    lo, hi = min(numbers), max(numbers)
    span = (hi - lo) or 1
    palette = " \u2591\u2592\u2593\u2588"
    row_w = min(max((ansi.width(r) for r in row_labels), default=0), max(4, width // 3))
    available = max(1, width - row_w - 1)
    cell_w = max(1, min(4, available // max(1, len(col_labels))))
    style = _color_style(color, theme) if color else ""
    header = (
        " " * row_w
        + " "
        + "".join(ansi.pad(ansi.clip_ellipsis(c, cell_w), cell_w) for c in col_labels)
    )
    rows = [ansi.clip(f"{theme.dim_style}{header.strip()}{ansi.RESET}", width)]
    for idx, values in enumerate(grid):
        label = row_labels[idx] if idx < len(row_labels) else ""
        cells = []
        for value in values:
            if value is None:
                cells.append(" " * cell_w)
                continue
            level = min(4, max(0, round((value - lo) / span * 4)))
            glyph = palette[level] or " "
            cells.append(f"{style}{glyph * cell_w}{ansi.RESET}" if style else glyph * cell_w)
        rows.append(
            ansi.clip(
                f"{theme.dim_style}{ansi.pad(ansi.clip_ellipsis(label, row_w), row_w)}"
                f"{ansi.RESET} " + "".join(cells),
                width,
            )
        )
    scale = (
        f"{theme.dim_style}scale {_value_text(lo, 'number')} \u2591\u2592\u2593\u2588 "
        f"{_value_text(hi, 'number')}{ansi.RESET}"
    )
    rows.append(ansi.clip(scale, width))
    return rows
