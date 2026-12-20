"""The ``@function`` catalog: every ``@Name(...)`` the language offers.

Each entry takes the already-evaluated argument list and returns a value, or
``None`` for a bad argument (which renders as null). Row-shaping functions
(``@GroupBy``, ``@Sort``, ``@Histogram``, ...) live in
:mod:`ctx.term.genui.aggregate`; ``_NONDET_FUNCS`` names the few the
evaluator must never cache, because they are meant to answer differently
every time they are asked."""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from datetime import date, datetime, timedelta

from .aggregate import (
    _between,
    _cumulative,
    _filter,
    _fn_avg_by,
    _fn_bucket,
    _fn_count_by,
    _fn_groupby,
    _fn_histogram,
    _fn_max_by,
    _fn_min_by,
    _fn_pivot,
    _fn_stats,
    _fn_sum_by,
    _moving_avg,
    _sort,
    _top,
)
from .values import (
    _add_months,
    _as_date,
    _is_number,
    _list_of,
    _num,
    _numbers,
    _parse_date,
    _rows_of,
    _str,
    _truthy,
    _unwrap,
)


def _each_number(fn: Callable[[float], object]) -> Callable[[list], object]:
    def call(args: list) -> object:
        value = _unwrap(args[0]) if args else None
        if isinstance(value, list):
            nums = _numbers(value)
            return [fn(v) for v in nums] if nums is not None else None
        num = _num(value)
        return fn(num) if num is not None else None

    return call


def _fn_format(args: list) -> str | None:
    value = _num(args[0]) if args else None
    if value is None:
        return None
    kind = _str(args[1]) if len(args) > 1 and args[1] is not None else "number"
    decimals = None
    if len(args) > 2 and _is_number(args[2]):
        decimals = int(args[2])
    currency = _str(args[3]) if len(args) > 3 and args[3] else "USD"
    symbols = {
        "USD": "$",
        "EUR": "\u20ac",
        "GBP": "\u00a3",
        "JPY": "\u00a5",
        "CHF": "CHF ",
        "CNY": "\u00a5",
        "RMB": "\u00a5",
        "INR": "\u20b9",
        "KRW": "\u20a9",
        "AUD": "A$",
        "CAD": "C$",
        "NZD": "NZ$",
        "SGD": "S$",
        "HKD": "HK$",
        "MXN": "MX$",
        "BRL": "R$",
        "ZAR": "R ",
        "RUB": "\u20bd",
        "TRY": "\u20ba",
        "PLN": "z\u0142 ",
        "SEK": "kr ",
        "NOK": "kr ",
        "DKK": "kr ",
    }
    if kind == "percent":
        places = 0 if decimals is None else decimals
        return f"{value:,.{places}f}%"
    if kind == "compact":
        places = 1 if decimals is None else decimals
        sign = "-" if value < 0 else ""
        magnitude = abs(value)
        for factor, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
            if magnitude >= factor:
                return f"{sign}{magnitude / factor:,.{places}f}{suffix}"
        return f"{value:,.0f}"
    if kind == "bytes":
        places = 1 if decimals is None else decimals
        magnitude = abs(value)
        if magnitude < 1024:
            return f"{value:,.0f} B"
        for factor, suffix in ((1024**4, "TB"), (1024**3, "GB"), (1024**2, "MB"), (1024, "KB")):
            if magnitude >= factor:
                sign = "-" if value < 0 else ""
                return f"{sign}{magnitude / factor:,.{places}f} {suffix}"
        return f"{value:,.0f} B"
    if kind == "ordinal":
        number = round(value)
        suffix = (
            "th"
            if 10 <= abs(number) % 100 <= 20
            else {1: "st", 2: "nd", 3: "rd"}.get(abs(number) % 10, "th")
        )
        return f"{number:,}{suffix}"
    if kind == "currency":
        places = 2 if decimals is None else decimals
        symbol = symbols.get(currency, currency + " ")
        return f"{symbol}{value:,.{places}f}"
    places = 0 if decimals is None else decimals
    return f"{value:,.{places}f}"


#: Unit table for @Convert: name -> (dimension, factor to the SI base unit).
_UNITS: dict[str, tuple[str, float]] = {}
for _name, _dim, _factor in [
    ("mm", "len", 0.001),
    ("cm", "len", 0.01),
    ("m", "len", 1.0),
    ("km", "len", 1000.0),
    ("in", "len", 0.0254),
    ("ft", "len", 0.3048),
    ("yd", "len", 0.9144),
    ("mi", "len", 1609.344),
    ("mg", "mass", 0.001),
    ("g", "mass", 1.0),
    ("kg", "mass", 1000.0),
    ("oz", "mass", 28.3495),
    ("lb", "mass", 453.592),
    ("st", "mass", 6350.29),
    ("ml", "vol", 1.0),
    ("l", "vol", 1000.0),
    ("tsp", "vol", 4.92892),
    ("tbsp", "vol", 14.7868),
    ("floz", "vol", 29.5735),
    ("cup", "vol", 236.588),
    ("pt", "vol", 473.176),
    ("qt", "vol", 946.353),
    ("gal", "vol", 3785.41),
    ("m/s", "speed", 1.0),
    ("km/h", "speed", 1 / 3.6),
    ("mph", "speed", 0.44704),
    ("kn", "speed", 0.514444),
    ("m2", "area", 1.0),
    ("km2", "area", 1e6),
    ("ft2", "area", 0.092903),
    ("ha", "area", 1e4),
    ("acre", "area", 4046.86),
]:
    _UNITS[_name] = (_dim, _factor)


def _fn_convert(args: list) -> float | None:
    if len(args) < 3:
        return None
    value = _num(args[0])
    if value is None:
        return None
    source, target = _str(args[1]).lower(), _str(args[2]).lower()
    if source in ("c", "f", "k") and target in ("c", "f", "k"):
        celsius = (
            value if source == "c" else (value - 32) * 5 / 9 if source == "f" else value - 273.15
        )
        return (
            celsius
            if target == "c"
            else celsius * 9 / 5 + 32
            if target == "f"
            else celsius + 273.15
        )
    if source not in _UNITS or target not in _UNITS:
        return None
    dim_s, factor_s = _UNITS[source]
    dim_t, factor_t = _UNITS[target]
    return value * factor_s / factor_t if dim_s == dim_t else None


def _fn_allocate(args: list) -> list | None:
    weights = _numbers(args[1]) if len(args) > 1 else None
    total = _num(args[0]) if args else None
    if weights is None or total is None or sum(weights) <= 0:
        return None
    decimals = int(args[2]) if len(args) > 2 and _is_number(args[2]) else 2
    scale = 10**decimals
    units_total = round(total * scale)
    shares = [total * w / sum(weights) for w in weights]
    units = [math.floor(s * scale) for s in shares]
    remainders = sorted(
        range(len(weights)), key=lambda i: shares[i] * scale - units[i], reverse=True
    )
    for i in remainders[: units_total - sum(units)]:
        units[i] += 1
    return [u / scale for u in units]


def _fn_format_date(args: list) -> str | None:
    parsed = _parse_date(args[0]) if args else None
    if parsed is None:
        return None
    style = _str(args[1]) if len(args) > 1 and args[1] else "date"
    day = parsed.date() if isinstance(parsed, datetime) else parsed
    if style == "iso":
        return parsed.isoformat()
    if style == "weekday":
        return day.strftime("%a")
    if style == "month":
        return day.strftime("%b %Y")
    if style == "short":
        return f"{day.strftime('%b')} {day.day}"
    if style == "long":
        return day.strftime("%A, %B ") + f"{day.day}, {day.year}"
    if style == "date":
        return f"{day.strftime('%b')} {day.day}, {day.year}"
    if style in ("time", "datetime"):
        moment = parsed if isinstance(parsed, datetime) else datetime(day.year, day.month, day.day)
        hour = moment.strftime("%I").lstrip("0") or "12"
        clock = f"{hour}:{moment.minute:02d} {moment.strftime('%p')}"
        return clock if style == "time" else f"{day.strftime('%b')} {day.day}, {day.year} {clock}"
    return None


def _fn_count(args: list) -> object:
    values = _list_of(args)
    return len(values) if values is not None else None


def _fn_first(args: list) -> object:
    values = _list_of(args)
    return values[0] if values else None


def _fn_last(args: list) -> object:
    values = _list_of(args)
    return values[-1] if values else None


def _fn_sum(args: list) -> object:
    nums = _numbers(args[0]) if args else None
    return sum(nums) if nums is not None else None


def _fn_avg(args: list) -> object:
    nums = _numbers(args[0]) if args else None
    return sum(nums) / len(nums) if nums else None


def _fn_min(args: list) -> object:
    nums = _numbers(args[0]) if args else None
    return min(nums) if nums else None


def _fn_max(args: list) -> object:
    nums = _numbers(args[0]) if args else None
    return max(nums) if nums else None


def _fn_round(args: list) -> object:
    if not args:
        return None
    decimals_value = _num(args[1]) if len(args) > 1 else None
    decimals = int(decimals_value) if decimals_value is not None else 0
    nums = _numbers(args[0])
    if nums is not None:
        return [round(v, decimals) for v in nums]
    value = _num(args[0])
    return round(value, decimals) if value is not None else None


def _fn_pow(args: list) -> object:
    if len(args) < 2:
        return None
    base, exponent = _num(args[0]), _num(args[1])
    return base**exponent if base is not None and exponent is not None else None


def _fn_clamp(args: list) -> object:
    if len(args) < 3:
        return None
    value, low, high = _num(args[0]), _num(args[1]), _num(args[2])
    if value is None or low is None or high is None:
        return None
    return max(low, min(high, value))


def _fn_percent(args: list) -> object:
    if len(args) < 2:
        return None
    part, total = _num(args[0]), _num(args[1])
    return 100 * part / total if part is not None and total else None


def _fn_lerp(args: list) -> object:
    if len(args) < 3:
        return None
    a, b, t = _num(args[0]), _num(args[1]), _num(args[2])
    if a is None or b is None or t is None:
        return None
    return a + (b - a) * t


def _fn_random(args: list) -> object:
    if len(args) < 2:
        return None
    low, high = _num(args[0]), _num(args[1])
    if low is None or high is None:
        return None
    if len(args) > 2 and _truthy(args[2]):
        return random.randint(math.ceil(low), math.floor(high))
    return random.uniform(low, high)


def _fn_plural(args: list) -> object:
    if len(args) < 2 or isinstance(_unwrap(args[0]), (list, dict)):
        return None
    word = _str(args[1])
    if _num(args[0]) == 1:
        return f"{_str(args[0])} {word}"
    plural = _str(args[2]) if len(args) > 2 and args[2] else word + "s"
    return f"{_str(args[0])} {plural}"


def _fn_duration(args: list) -> object:
    if not args:
        return None
    seconds = _num(args[0])
    if seconds is None:
        return None
    if len(args) > 1 and args[1] == "clock":
        if seconds >= 3600:
            return (
                f"{int(seconds // 3600)}:{int(seconds % 3600 // 60):02d}:{int(seconds % 60):02d}"
            )
        return f"{int(seconds // 60)}:{int(seconds % 60):02d}"
    if seconds >= 3600:
        return f"{int(seconds // 3600)}h {int(seconds % 3600 // 60):02d}m"
    if seconds >= 60:
        return f"{int(seconds // 60)}m {int(seconds % 60):02d}s"
    return f"{int(seconds)}s"


def _fn_payment(args: list) -> object:
    if len(args) < 3:
        return None
    principal, rate, periods = _num(args[0]), _num(args[1]), _num(args[2])
    if principal is None or rate is None or not periods:
        return None
    if rate == 0:
        return principal / periods
    monthly = rate / 100
    return principal * monthly / (1 - (1 + monthly) ** (-periods))


def _fn_add_days(args: list) -> object:
    if len(args) < 2:
        return None
    day, amount = _parse_date(args[0]), _num(args[1])
    if day is None or amount is None:
        return None
    return (day + timedelta(days=int(amount))).isoformat()


def _fn_add_months(args: list) -> object:
    if len(args) < 2:
        return None
    day, amount = _parse_date(args[0]), _num(args[1])
    if day is None or amount is None:
        return None
    return _add_months(day, int(amount)).isoformat()


def _fn_days_between(args: list) -> object:
    if len(args) < 2:
        return None
    start, end = _as_date(args[0]), _as_date(args[1])
    return (end - start).days if start is not None and end is not None else None


def _fn_months_between(args: list) -> object:
    if len(args) < 2:
        return None
    start, end = _as_date(args[0]), _as_date(args[1])
    if start is None or end is None:
        return None
    return (end.year - start.year) * 12 + end.month - start.month


def _fn_append(args: list) -> object:
    values = _list_of(args)
    return [*values, args[1]] if values is not None and len(args) > 1 else None


def _fn_prepend(args: list) -> object:
    values = _list_of(args)
    return [args[1], *values] if values is not None and len(args) > 1 else None


def _fn_concat(args: list) -> str:
    """The arguments' text, joined in order with no separator.

    ``@Concat(["Saving ", @Format(500, "currency", 0)])`` builds one line out
    of strings and numbers; a number is written the way the renderer paints a
    bare value. Lists contribute their items at any depth, so ``@Concat(a, b)``,
    ``@Concat([a, b])`` and ``@Concat([@Split($csv, ",")])`` all mean the same
    thing.
    """
    parts: list[str] = []

    def add(value: object) -> None:
        value = _unwrap(value)
        if isinstance(value, list):
            for item in value:
                add(item)
        else:
            parts.append(_str(value))

    for value in args:
        add(value)
    return "".join(parts)


def _each_text(fn: Callable[[list], object]) -> Callable[[list], object]:
    """Apply a one-text-argument ``fn`` to each item when the text is a list.

    ``@Abs`` and ``@Round`` already map over a list; the text transforms do
    the same, so ``@Join(@Upper(@Split($tags, ",")), ", ")`` works and a list
    argument never reaches the screen as Python's list repr.
    """

    def call(args: list) -> object:
        value = _unwrap(args[0]) if args else None
        if isinstance(value, list):
            return [fn([item, *args[1:]]) for item in value]
        return fn(args)

    return call


def _fn_toggle(args: list) -> object:
    values = _list_of(args)
    if values is None or len(args) < 2:
        return None
    return [v for v in values if v != args[1]] if args[1] in values else [*values, args[1]]


def _fn_includes(args: list) -> object:
    if len(args) < 2:
        return None
    haystack = _unwrap(args[0])
    if isinstance(haystack, str):
        return _str(args[1]) in haystack
    values = _list_of(args)
    return args[1] in values if values is not None else None


def _fn_index_of(args: list) -> object:
    values = _list_of(args)
    if values is None or len(args) < 2:
        return None
    return values.index(args[1]) if args[1] in values else -1


def _fn_take(args: list) -> object:
    values = _list_of(args)
    count = _num(args[1]) if len(args) > 1 else None
    if values is None or count is None:
        return None
    index = int(count)
    return values[:index] if index >= 0 else values[index:]


def _fn_unique(args: list) -> object:
    values = _list_of(args)
    return list(dict.fromkeys(values)) if values is not None else None


def _fn_reverse(args: list) -> object:
    values = _list_of(args)
    return list(reversed(values)) if values is not None else None


def _fn_shuffle(args: list) -> object:
    values = _list_of(args)
    return random.sample(values, len(values)) if values is not None else None


def _fn_pick(args: list) -> object:
    values = _list_of(args)
    return random.choice(values) if values else None


def _fn_flatten(args: list) -> object:
    values = _list_of(args)
    if values is None:
        return None
    return [v for lst in values if isinstance(lst, list) for v in lst]


def _fn_chunk(args: list) -> object:
    values = _list_of(args)
    size = _num(args[1]) if len(args) > 1 else None
    if values is None or size is None or int(size) <= 0:
        return None
    step = int(size)
    return [values[i : i + step] for i in range(0, len(values), step)]


def _fn_change(args: list) -> object:
    if len(args) < 2:
        return None
    current, previous = _num(args[0]), _num(args[1])
    return 100 * (current - previous) / previous if current is not None and previous else None


def _fn_truncate(args: list) -> str | None:
    if len(args) < 2 or not args or not _is_number(args[1]):
        return None
    text = _str(args[0])
    limit = int(args[1])
    if limit <= 0:
        return ""
    suffix = _str(args[2]) if len(args) > 2 and args[2] is not None else "\u2026"
    if len(text) <= limit:
        return text
    if limit <= len(suffix):
        return suffix[:limit]
    return text[: limit - len(suffix)] + suffix


def _fn_starts_with(args: list) -> bool | None:
    if len(args) < 2:
        return None
    return _str(args[0]).startswith(_str(args[1]))


def _fn_ends_with(args: list) -> bool | None:
    if len(args) < 2:
        return None
    return _str(args[0]).endswith(_str(args[1]))


def _fn_median(args: list) -> object:
    if not args:
        return None
    value = _unwrap(args[0])
    nums = _numbers(value)
    if nums is None:
        num = _num(value)
        return num
    if not nums:
        return None
    ordered = sorted(nums)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _fn_log(args: list) -> object:
    if not args:
        return None
    base = _num(args[1]) if len(args) > 1 and args[1] is not None else None
    if base is not None and (base <= 0 or base == 1):
        return None

    def one(value: object) -> object:
        num = _num(value)
        if num is None or num <= 0:
            return None
        return math.log(num, base) if base is not None else math.log(num)

    value = _unwrap(args[0])
    if isinstance(value, list):
        return [one(v) for v in value]
    return one(value)


def _fn_exp(args: list) -> object:
    if not args:
        return None
    value = _unwrap(args[0])
    if isinstance(value, list):
        return [math.exp(v) if _is_number(v) else None for v in value]
    num = _num(value)
    return math.exp(num) if num is not None else None


def _fn_relative_date(args: list) -> str | None:
    if not args:
        return None
    day = _as_date(args[0])
    if day is None:
        return None
    base = _as_date(args[1]) if len(args) > 1 and args[1] is not None else date.today()
    if base is None:
        return None
    days = (day - base).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    if abs(days) <= 30:
        return f"in {days} days" if days > 0 else f"{-days} days ago"
    if abs(days) < 365:
        months = round(abs(days) / 30)
        word = "month" if months == 1 else "months"
        return f"in {months} {word}" if days > 0 else f"{months} {word} ago"
    years = max(1, round(abs(days) / 365))
    word = "year" if years == 1 else "years"
    return f"in {years} {word}" if days > 0 else f"{years} {word} ago"


def _fn_weekday(args: list) -> object:
    if not args:
        return None
    day = _as_date(args[0])
    if day is None:
        return None
    style = _str(args[1]) if len(args) > 1 and args[1] is not None else "long"
    if style == "short":
        return day.strftime("%a")
    if style == "number":
        return day.isoweekday()
    return day.strftime("%A")


_FUNCTIONS: dict[str, Callable[[list], object]] = {
    "Count": _fn_count,
    "First": _fn_first,
    "Last": _fn_last,
    "Sum": _fn_sum,
    "Avg": _fn_avg,
    "Min": _fn_min,
    "Max": _fn_max,
    "Abs": _each_number(abs),
    "Floor": _each_number(math.floor),
    "Ceil": _each_number(math.ceil),
    "Round": _fn_round,
    "Pow": _fn_pow,
    "Sqrt": _each_number(lambda v: math.sqrt(v) if v >= 0 else None),
    "Clamp": _fn_clamp,
    "Percent": _fn_percent,
    "Lerp": _fn_lerp,
    "Random": _fn_random,
    "Format": _fn_format,
    "Plural": _fn_plural,
    "Pad": _each_text(
        lambda a: (
            _str(a[0]).rjust(int(a[1]), _str(a[2])[:1] or "0")
            if len(a) > 1 and _is_number(a[1])
            else None
        )
    ),
    "Upper": _each_text(lambda a: _str(a[0]).upper() if a else None),
    "Lower": _each_text(lambda a: _str(a[0]).lower() if a else None),
    "Trim": _each_text(lambda a: _str(a[0]).strip() if a else None),
    "Capitalize": _each_text(lambda a: _str(a[0]).title() if a else None),
    "Join": lambda a: (
        (_str(a[1]) if len(a) > 1 and a[1] is not None else ", ").join(
            _str(r.get(_str(a[2])) if len(a) > 2 and a[2] and isinstance(r, dict) else r)
            for r in _list_of(a) or []
            if r is not None
        )
        if _list_of(a) is not None
        else None
    ),
    "Split": _each_text(
        lambda a: (
            [
                p.strip()
                for p in _str(a[0]).split(_str(a[1]) if len(a) > 1 and a[1] else ",")
                if p.strip()
            ]
            if a
            else None
        )
    ),
    "Replace": _each_text(
        lambda a: _str(a[0]).replace(_str(a[1]), _str(a[2])) if len(a) > 2 else None
    ),
    "Duration": _fn_duration,
    "Default": lambda a: (
        a[1]
        if len(a) > 1
        and (a[0] is None or a[0] == "" or (isinstance(a[0], float) and math.isnan(a[0])))
        else (a[0] if a else None)
    ),
    "MixColor": lambda a: _mix_color(a),
    "Allocate": _fn_allocate,
    "Payment": _fn_payment,
    "Convert": _fn_convert,
    "Now": lambda a: datetime.now().isoformat(timespec="seconds"),
    "Today": lambda a: date.today().isoformat(),
    "FormatDate": _fn_format_date,
    "AddDays": _fn_add_days,
    "AddMonths": _fn_add_months,
    "DaysBetween": _fn_days_between,
    "MonthsBetween": _fn_months_between,
    "StartOf": lambda a: _start_of(a),
    "Range": lambda a: _range_list(a),
    "Append": _fn_append,
    "Prepend": _fn_prepend,
    "Concat": _fn_concat,
    "Remove": lambda a: _remove(a),
    "RemoveAt": lambda a: _remove_at(a),
    "Update": lambda a: _update(a),
    "Toggle": _fn_toggle,
    "Includes": _fn_includes,
    "Find": lambda a: _find(a),
    "IndexOf": _fn_index_of,
    "Take": _fn_take,
    "Slice": lambda a: _slice(a),
    "Unique": _fn_unique,
    "Reverse": _fn_reverse,
    "Shuffle": _fn_shuffle,
    "Pick": _fn_pick,
    "Flatten": _fn_flatten,
    "Chunk": _fn_chunk,
    "Sort": lambda a: _sort(a),
    "Filter": lambda a: _filter(a),
    "GroupBy": _fn_groupby,
    "Pivot": _fn_pivot,
    "Top": lambda a: _top(a),
    "Between": lambda a: _between(a),
    "Bucket": _fn_bucket,
    "Cumulative": lambda a: _cumulative(a),
    "MovingAvg": lambda a: _moving_avg(a),
    "Change": _fn_change,
    "Histogram": _fn_histogram,
    "Stats": _fn_stats,
    "SumBy": _fn_sum_by,
    "AvgBy": _fn_avg_by,
    "CountBy": _fn_count_by,
    "MinBy": _fn_min_by,
    "MaxBy": _fn_max_by,
    "SortBy": lambda a: _sort(a),
    "Truncate": _each_text(_fn_truncate),
    "StartsWith": _each_text(_fn_starts_with),
    "EndsWith": _each_text(_fn_ends_with),
    "Median": _fn_median,
    "Log": _fn_log,
    "Exp": _fn_exp,
    "RelativeDate": _fn_relative_date,
    "Weekday": _fn_weekday,
}


#: @functions whose answer is meant to differ each time they are called.
_NONDET_FUNCS = frozenset({"Random", "Shuffle", "Pick", "Now", "Today", "RelativeDate"})


def _mix_color(args: list) -> str | None:
    if len(args) < 3:
        return None
    try:
        start = [_int_hex(_str(args[0])[i : i + 2]) for i in (1, 3, 5)]
        end = [_int_hex(_str(args[1])[i : i + 2]) for i in (1, 3, 5)]
        t = max(0.0, min(1.0, _num(args[2]) or 0))
    except (ValueError, TypeError):
        return None
    return "#" + "".join(f"{round(s + (e - s) * t):02x}" for s, e in zip(start, end, strict=True))


def _int_hex(text: str) -> int:
    return int(text, 16)


def _start_of(args: list) -> str | None:
    if len(args) < 2:
        return None
    day = _as_date(args[0])
    if day is None:
        return None
    unit = _str(args[1])
    if unit == "week":
        day -= timedelta(days=day.weekday())
    elif unit == "month":
        day = day.replace(day=1)
    elif unit == "year":
        day = day.replace(month=1, day=1)
    else:
        return None
    return day.isoformat()


def _range_list(args: list) -> list | None:
    if len(args) < 2 or not all(_is_number(args[i]) for i in range(min(3, len(args)))):
        return None
    start, end = args[0], args[1]
    step = args[2] if len(args) > 2 else 1
    if step == 0:
        return None
    out: list = []
    value = start
    guard = 0
    while (value < end if step > 0 else value > end) and guard < 100000:
        out.append(value)
        value += step
        guard += 1
    return out


def _remove(args: list) -> list | None:
    rows = _list_of(args)
    if rows is None or len(args) < 3:
        return None
    field_name, value = _str(args[1]), args[2]
    if field_name == "":
        return [row for row in rows if row != value]
    return [row for row in rows if not (isinstance(row, dict) and row.get(field_name) == value)]


def _remove_at(args: list) -> list | None:
    rows = _list_of(args)
    if rows is None or len(args) < 2 or not _is_number(args[1]):
        return None
    rows = list(rows)
    index = int(args[1])
    if -len(rows) <= index < len(rows):
        del rows[index]
    return rows


def _update(args: list) -> list | None:
    rows = _rows_of(args)
    if rows is None or len(args) < 5:
        return None
    field_name, value, set_field, set_value = _str(args[1]), args[2], _str(args[3]), args[4]
    return [
        {**row, set_field: set_value} if row.get(field_name) == value else dict(row)
        for row in rows
    ]


def _find(args: list) -> object:
    rows = _list_of(args)
    if rows is None or len(args) < 3:
        return None
    field_name, value = _str(args[1]), args[2]
    if field_name == "":
        return next((row for row in rows if row == value), None)
    return next(
        (row for row in rows if isinstance(row, dict) and row.get(field_name) == value), None
    )


def _slice(args: list) -> object:
    if not args or len(args) < 2:
        return None
    value = _unwrap(args[0])
    if not isinstance(value, (list, str)) or not _is_number(args[1]):
        return None
    start = int(args[1])
    end = int(args[2]) if len(args) > 2 and _is_number(args[2]) else None
    return value[start:end]
