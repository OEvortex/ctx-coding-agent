"""Values that flow through a program.

``_Binding`` marks a component argument that is a live ``$variable``
reference rather than a copied value; the coercion helpers (``_str``,
``_is_number``, ``_num``, dates, ...) and node accessors (``_arg``,
``_kids_of``, ``_is_comp``) are what the evaluator, the function catalog and
the renderer all read an evaluated tree with."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime
from typing import TypeGuard


@dataclass(frozen=True)
class _Binding:
    """A component argument that is a live ``$variable`` reference."""

    name: str
    value: object


def _is_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _str(value: object) -> str:
    """One value as text, the way the renderer paints a bare value.

    Every text position goes through here -- a widget's label, a ``+``
    operand, an item ``@Join`` joins -- so a container is written as its
    parts rather than as Python's ``str()``: a list joins its items with
    spaces and a record its ``key: value`` fields. Anything else put a list
    repr on the screen (``['a', 'b']``), which is syntax, not an answer.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, _Binding):
        return _str(value.value)
    if isinstance(value, list):
        return " ".join(part for part in (_str(item) for item in value) if part)
    if isinstance(value, dict):
        return ", ".join(f"{key}: {_str(item)}" for key, item in value.items())
    return str(value)


def _truthy(value: object) -> bool:
    if isinstance(value, _Binding):
        value = value.value
    return bool(value)


def _unwrap(value: object) -> object:
    return value.value if isinstance(value, _Binding) else value


def _list_of(args: list, index: int = 0) -> list | None:
    value = _unwrap(args[index]) if len(args) > index else None
    return value if isinstance(value, list) else None


def _numbers(value: object) -> list | None:
    value = _unwrap(value)
    if not isinstance(value, list) or not all(_is_number(v) for v in value):
        return None
    return value


def _num(value: object) -> float | None:
    value = _unwrap(value)
    return float(value) if _is_number(value) else None


def _rows_of(args: list) -> list | None:
    rows = _list_of(args)
    return rows if rows is not None and all(isinstance(r, dict) for r in rows) else None


def _field_values(rows: list[dict], field_name: str) -> list:
    if field_name == "":
        return list(rows)
    return [row.get(field_name) for row in rows]


def _apply_cmp(left: object, right: object, op: str) -> bool | None:
    if _is_number(left) and _is_number(right):
        a, b = float(left), float(right)
        return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b, "==": a == b, "!=": a != b}[op]
    if isinstance(left, str) and isinstance(right, str):
        return {
            ">": left > right,
            "<": left < right,
            ">=": left >= right,
            "<=": left <= right,
            "==": left == right,
            "!=": left != right,
        }[op]
    return None


def _compare(left: object, op: str, right: object) -> bool | None:
    if op == "contains" and isinstance(left, str) and isinstance(right, str):
        return right in left
    return _apply_cmp(left, right, op)


def _is_comp(value: object, name: str | None = None) -> TypeGuard[tuple[str, str, list]]:
    return (
        isinstance(value, tuple)
        and len(value) == 3
        and value[0] == "__comp__"
        and (name is None or value[1] == name)
    )


def _arg(args: list, index: int, default: object = None) -> object:
    if index >= len(args):
        return default
    return _unwrap(args[index])


def _kids_of(value: object) -> list:
    value = _unwrap(value)
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _binding_name(value: object) -> str | None:
    return value.name if isinstance(value, _Binding) else None


def _parse_date(value: object) -> date | datetime | None:
    """A datetime when the text carries a clock, a date when it does not.

    The clock is the wall clock written in the text: a trailing offset or ``Z``
    is read and dropped, never used to shift the hours."""
    value = _unwrap(value)
    if _is_number(value):
        return datetime.fromtimestamp(value)
    if not isinstance(value, str):
        return None
    text = value.strip().replace("Z", "+00:00")
    if "T" in text or " " in text:
        for candidate in (text, text[:19]):
            try:
                return datetime.fromisoformat(candidate).replace(tzinfo=None)
            except ValueError:
                pass
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _as_date(value: object) -> date | None:
    parsed = _parse_date(value)
    if isinstance(parsed, datetime):
        return parsed.date()
    return parsed


def _add_months(day: date | datetime, months: int) -> date | datetime:
    clock = day if isinstance(day, datetime) else None
    base = clock.date() if clock is not None else day
    month = base.month - 1 + months
    year, month = base.year + month // 12, month % 12 + 1
    # The last day of the target month, so 31 Jan + 1 month is 28/29 Feb.
    last = calendar.monthrange(year, month)[1]
    shifted = date(year, month, min(base.day, last))
    if clock is None:
        return shifted
    return clock.replace(year=shifted.year, month=shifted.month, day=shifted.day)
