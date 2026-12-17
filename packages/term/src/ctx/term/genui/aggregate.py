"""The @functions that reshape a list of rows.

Grouping, pivoting, bucketing (by day/week/month), histograms and the
aggregates, plus the row filters and series helpers (``@Sort``, ``@Filter``,
``@Top``, ``@Between``, ``@Top``, ``@Cumulative``, ``@MovingAvg``). They all
take the already-evaluated argument list, like the rest of the catalog in
:mod:`ctx.term.genui.functions`, which re-exports them through ``_FUNCTIONS``."""

from __future__ import annotations

import statistics
from datetime import date, timedelta

from .values import (
    _add_months,
    _as_date,
    _compare,
    _is_number,
    _list_of,
    _numbers,
    _rows_of,
    _str,
    _truthy,
    _unwrap,
)


def _agg(values: list, agg: str) -> object:
    nums = [v for v in values if _is_number(v)]
    if agg == "count":
        return len(values)
    if not nums:
        return None
    if agg == "sum":
        return sum(nums)
    if agg == "avg":
        return sum(nums) / len(nums)
    if agg == "min":
        return min(nums)
    if agg == "max":
        return max(nums)
    return None


def _fn_groupby(args: list) -> list | None:
    rows = _rows_of(args)
    if rows is None or len(args) < 2:
        return None
    key, field_name = _str(args[1]), _str(args[2]) if len(args) > 2 else None
    agg = _str(args[3]) if len(args) > 3 and args[3] else "sum"
    order: list = []
    groups: dict = {}
    for row in rows:
        bucket = row.get(key)
        if bucket not in groups:
            groups[bucket] = []
            order.append(bucket)
        groups[bucket].append(row.get(field_name) if field_name else row)
    return [{"key": k, "value": _agg(groups[k], agg)} for k in order]


def _fn_pivot(args: list) -> list | None:
    rows = _rows_of(args)
    if rows is None or len(args) < 4:
        return None
    row_key, col_key, field_name = _str(args[1]), _str(args[2]), _str(args[3])
    agg = _str(args[4]) if len(args) > 4 and args[4] else "sum"
    row_order: list = []
    col_order: list = []
    cells: dict = {}
    for row in rows:
        r, c = row.get(row_key), row.get(col_key)
        if r not in row_order:
            row_order.append(r)
        if c not in col_order:
            col_order.append(c)
        cells.setdefault((r, c), []).append(row.get(field_name))
    out = []
    for r in row_order:
        entry = {row_key: r}
        for c in col_order:
            entry[_str(c)] = _agg(cells.get((r, c), []), agg)
        out.append(entry)
    return out


def _fn_bucket(args: list) -> list | None:
    rows = _rows_of(args)
    if rows is None or len(args) < 3:
        return None
    date_field, unit = _str(args[1]), _str(args[2])
    field_name = _str(args[3]) if len(args) > 3 and args[3] is not None else None
    agg = _str(args[4]) if len(args) > 4 and args[4] else "sum"
    buckets: dict[date, list] = {}
    for row in rows:
        day = _as_date(row.get(date_field))
        if day is None:
            continue
        if unit == "week":
            day -= timedelta(days=day.weekday())
        elif unit == "month":
            day = day.replace(day=1)
        buckets.setdefault(day, []).append(row.get(field_name) if field_name else row)
    if not buckets:
        return []
    start, end = min(buckets), max(buckets)
    out: list[dict] = []
    current = start
    while current <= end:
        value = _agg(buckets.get(current, []), agg)
        out.append({"key": current.isoformat(), "value": 0 if value is None else value})
        if unit == "week":
            current += timedelta(days=7)
        elif unit == "month":
            current = _add_months(current, 1)
        else:
            current += timedelta(days=1)
    return out


def _fn_histogram(args: list) -> list | None:
    nums = _numbers(args[0]) if args else None
    if nums is None or len(args) < 2 or not _is_number(args[1]):
        return None
    bins = max(1, int(args[1]))
    lo = float(args[2]) if len(args) > 2 and _is_number(args[2]) else (min(nums) if nums else 0.0)
    hi = float(args[3]) if len(args) > 3 and _is_number(args[3]) else (max(nums) if nums else lo)
    if hi <= lo:
        hi = lo + 1
    fmt = _str(args[4]) if len(args) > 4 and args[4] is not None else ""
    width = (hi - lo) / bins
    counts = [0] * bins
    for value in nums:
        index = min(bins - 1, max(0, int((value - lo) / width)))
        counts[index] += 1
    total = sum(counts)
    out = []
    for i in range(bins):
        start, end = lo + i * width, lo + (i + 1) * width
        value: object = counts[i]
        if fmt == "percent" and total:
            value = 100 * counts[i] / total
        out.append({"key": round(start, 4), "value": value, "label": f"{start:g}\u2013{end:g}"})
    return out


def _values_of_field(args: list) -> list | None:
    rows = _rows_of(args)
    if rows is None or len(args) < 2:
        return None
    field_name = _str(args[1])
    return [row.get(field_name) if field_name else row for row in rows]


def _fn_sum_by(args: list) -> object:
    values = _values_of_field(args)
    nums = [v for v in values if _is_number(v)] if values is not None else None
    return sum(nums) if nums is not None else None


def _fn_avg_by(args: list) -> object:
    values = _values_of_field(args)
    nums = [v for v in values if _is_number(v)] if values is not None else None
    return sum(nums) / len(nums) if nums else None


def _fn_count_by(args: list) -> object:
    values = _values_of_field(args)
    return sum(1 for v in values if v is not None) if values is not None else None


def _fn_min_by(args: list) -> object:
    values = _values_of_field(args)
    nums = [v for v in values if _is_number(v)] if values is not None else None
    return min(nums) if nums else None


def _fn_max_by(args: list) -> object:
    values = _values_of_field(args)
    nums = [v for v in values if _is_number(v)] if values is not None else None
    return max(nums) if nums else None


def _fn_stats(args: list) -> dict | None:
    nums = _numbers(args[0]) if args else None
    if not nums:
        return {"count": 0, "min": 0, "max": 0, "mean": 0, "median": 0, "stdev": 0}
    if nums is None:
        return None
    return {
        "count": len(nums),
        "min": min(nums),
        "max": max(nums),
        "mean": sum(nums) / len(nums),
        "median": statistics.median(nums),
        "stdev": statistics.pstdev(nums) if len(nums) > 1 else 0,
    }


def _sort(args: list) -> list | None:
    rows = _list_of(args)
    if rows is None or len(args) < 2:
        return None
    field_name = _str(args[1])
    descending = len(args) > 2 and _str(args[2]) == "desc"

    def key(row: object) -> tuple:
        value = row.get(field_name) if isinstance(row, dict) else row
        return (value is None, value if isinstance(value, (int, float, str)) else _str(value))

    return sorted(rows, key=key, reverse=descending)


def _filter(args: list) -> list | None:
    rows = _list_of(args)
    if rows is None or len(args) < 4:
        return None
    field_name, op, value = _str(args[1]), _str(args[2]), args[3]
    out = []
    for row in rows:
        cell = row if field_name == "" else row.get(field_name) if isinstance(row, dict) else None
        if _truthy(_compare(cell, op, value)):
            out.append(row)
    return out


def _top(args: list) -> list | None:
    rows = _list_of(args)
    if rows is None or len(args) < 3 or not _is_number(args[2]):
        return None
    field_name = _str(args[1])
    descending = not (len(args) > 3 and _str(args[3]) == "asc")

    def key(row: object) -> float:
        value = row.get(field_name) if isinstance(row, dict) else row
        return float(value) if _is_number(value) else float("-inf")

    return sorted(rows, key=key, reverse=descending)[: int(args[2])]


def _between(args: list) -> list | None:
    rows = _list_of(args)
    if rows is None or len(args) < 2:
        return None
    field_name = _str(args[1])
    low = args[2] if len(args) > 2 else None
    high = args[3] if len(args) > 3 else None

    def inside(cell: object) -> bool:
        if low is not None and cell is not None:
            # Dates compare by day; other values compare directly.
            lo, hi = (
                _compare(cell, ">=", low),
                _compare(cell, "<=", high if high is not None else cell),
            )
            if lo is None:
                lo = (_as_date(cell) or date.min) >= (_as_date(low) or date.min)
            if not lo:
                return False
        if high is not None and cell is not None:
            hi = _compare(cell, "<=", high)
            if hi is None:
                hi = (_as_date(cell) or date.max) <= (_as_date(high) or date.max)
            if not hi:
                return False
        return True

    return [row for row in rows if inside(row.get(field_name) if isinstance(row, dict) else row)]


def _cumulative(args: list) -> list | None:
    rows = _list_of(args)
    if rows is None or len(args) < 2:
        return None
    field_name = _str(args[1])
    out: list = []
    total: float = 0
    for row in rows:
        if field_name == "":
            if not _is_number(row):
                return None
            total += row
            out.append(total)
        elif isinstance(row, dict):
            value = row.get(field_name)
            if not _is_number(value):
                return None
            total += value
            out.append({**row, field_name: total})
        else:
            return None
    return out


def _moving_avg(args: list) -> list | None:
    rows = _list_of(args)
    if rows is None:
        return None
    if len(args) > 2 and isinstance(_unwrap(args[1]), str) and _is_number(args[2]):
        if not all(isinstance(r, dict) for r in rows):
            return None
        field_name, window = _str(args[1]), max(1, int(args[2]))
        out = []
        for index, row in enumerate(rows):
            window_values = [
                r.get(field_name) for r in rows[max(0, index - window + 1) : index + 1]
            ]
            nums = [v for v in window_values if _is_number(v)]
            out.append({**row, field_name: sum(nums) / len(nums) if nums else None})
        return out
    if len(args) > 1 and _is_number(args[1]):
        window = max(1, int(args[1]))
        nums = _numbers(rows)
        if nums is None:
            return None
        return [
            sum(nums[max(0, i - window + 1) : i + 1]) / len(nums[max(0, i - window + 1) : i + 1])
            for i in range(len(nums))
        ]
    return None
