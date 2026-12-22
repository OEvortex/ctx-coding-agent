"""Time and introspection modules: ``datetime``, ``time``, ``stat``, ``token``, ``types``,
``errno`` and ``ast``.

``datetime`` is sandbox-native: ``date``/``datetime``/``time``/``timedelta``/``timezone`` are
values this module owns, so a snippet never holds a host ``datetime`` object
(``docs/limitations/datetime.md``). Only fixed offsets can be constructed, while the session zone
the clock reads through is UTC by default and an IANA name otherwise; that name is resolved
against the host's tz database, as Monty resolves it in its worker, with ``zoneinfo`` as the
lookup kernel (see ``_Zone``). The clock itself is the host wall clock, Monty's default
``'system'`` clock. ``time`` is built on the same engine: its wall clocks read that clock in the
session zone, its process clocks are zero, ``struct_time`` carries eleven items, and its zone
constants describe the session zone (``docs/limitations/time.md``). ``errno`` is a fixed Linux
table, and ``ast`` is ``literal_eval`` only.
"""

from __future__ import annotations

import ast
import threading
import time as _host_time
from typing import Any

from pymonty.rt.classes import SandboxClass, SandboxInstance
from pymonty.rt.stdlib._facade import SandboxModule, fn, klass, module

# --- civil calendar arithmetic -------------------------------------------------------------

_MINYEAR = 1
_MAXYEAR = 9999
_MAXORDINAL = 3652059
_EPOCH_ORDINAL = 719163
_US_PER_SECOND = 1_000_000
_US_PER_DAY = 86_400 * _US_PER_SECOND
_SECONDS_PER_DAY = 86_400
_C_INT_MAX = 2**31 - 1
_INT64_MAX = 2**63 - 1
_INT64_MIN = -(2**63)
_DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_DAYS_IN_MONTH = (0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _days_in_month(year: int, month: int) -> int:
    if month == 2 and _is_leap(year):
        return 29
    return _DAYS_IN_MONTH[month]


def _days_from_civil(year: int, month: int, day: int) -> int:
    """Days since 1970-01-01 for a proleptic Gregorian date (Hinnant's algorithm)."""
    shifted = year - (1 if month <= 2 else 0)
    era = (shifted if shifted >= 0 else shifted - 399) // 400
    year_of_era = shifted - era * 400
    day_of_year = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    day_of_era = year_of_era * 365 + year_of_era // 4 - year_of_era // 100 + day_of_year
    return era * 146097 + day_of_era - 719468


def _civil_from_days(days: int) -> tuple[int, int, int]:
    """The proleptic Gregorian date ``days`` after 1970-01-01."""
    shifted = days + 719468
    era = (shifted if shifted >= 0 else shifted - 146096) // 146097
    day_of_era = shifted - era * 146097
    year_of_era = (
        day_of_era - day_of_era // 1460 + day_of_era // 36524 - day_of_era // 146096
    ) // 365
    year = year_of_era + era * 400
    day_of_year = day_of_era - (365 * year_of_era + year_of_era // 4 - year_of_era // 100)
    shifted_month = (5 * day_of_year + 2) // 153
    day = day_of_year - (153 * shifted_month + 2) // 5 + 1
    month = shifted_month + (3 if shifted_month < 10 else -9)
    return year + (1 if month <= 2 else 0), month, day


def _ordinal_from_ymd(year: int, month: int, day: int) -> int:
    return _days_from_civil(year, month, day) + _EPOCH_ORDINAL


def _ymd_from_ordinal(ordinal: int) -> tuple[int, int, int]:
    return _civil_from_days(ordinal - _EPOCH_ORDINAL)


def _iso_week(year: int, month: int, day: int) -> tuple[int, int, int]:
    ordinal = _ordinal_from_ymd(year, month, day)
    weekday = (ordinal - 1) % 7
    thursday = ordinal - weekday + 3
    iso_year, _, _ = _ymd_from_ordinal(thursday)
    week = (thursday - _ordinal_from_ymd(iso_year, 1, 1)) // 7 + 1
    return iso_year, week, weekday + 1


def _day_of_year(year: int, month: int, day: int) -> int:
    return _ordinal_from_ymd(year, month, day) - _ordinal_from_ymd(year, 1, 1) + 1


# --- argument binding ----------------------------------------------------------------------

_MISSING = object()


def _bind(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    params: tuple[str, ...],
    optional: dict[str, Any] | None = None,
    kwonly: dict[str, Any] | None = None,
    total_first: bool = False,
) -> dict[str, Any]:
    """Bind arguments the way CPython's C clinic does, with CPython's messages.

    The order is the total count, then positions, then unexpected keywords, then missing
    arguments, then duplicates: ``date(2024, year=2024)`` reports the missing ``month`` while
    ``datetime(..., tzinfo=tz)`` reports the duplicate. The total count includes keyword-only
    and unrecognised keywords, as CPython's parser counts them, so ``datetime(*range(10))``
    reports nine arguments while ``datetime(*range(9))`` reports eight positional ones.
    """
    del total_first
    optional = optional or {}
    kwonly = kwonly or {}
    given = len(args) + len(kwargs)
    positional_count = len(params)
    total_count = positional_count + len(kwonly)

    def arity(count: int, counted: int) -> TypeError:
        plural = "" if count == 1 else "s"
        kind = "positional argument" if count == positional_count and kwonly else "argument"
        return TypeError(f"{name}() takes at most {count} {kind}{plural} ({counted} given)")

    if given > total_count:
        raise arity(total_count, given)
    if len(args) > positional_count:
        raise arity(positional_count, len(args))
    bound = dict(zip(params, args, strict=False))
    conflicts: list[str] = []
    unknown: list[str] = []
    for key, value in kwargs.items():
        if key in bound:
            conflicts.append(key)
        elif key in params or key in kwonly:
            bound[key] = value
        else:
            unknown.append(key)
    if unknown:
        raise TypeError(f"{name}() got an unexpected keyword argument '{unknown[0]}'")
    for position, param in enumerate(params, start=1):
        if param not in bound:
            if param in optional:
                bound[param] = optional[param]
            else:
                raise TypeError(f"{name}() missing required argument '{param}' (pos {position})")
    for key in conflicts:
        position = params.index(key) + 1
        raise TypeError(f"argument for {name}() given by name ('{key}') and position ({position})")
    for param, default in kwonly.items():
        bound.setdefault(param, default)
    return bound


def _arg_name(value: Any) -> str:
    """A value's type in CPython's "must be X, not Y" form, where ``None`` reads ``None``.

    ``docs/limitations/datetime.md``: "Passing ``None`` where an integer component is expected
    reports ``'None'`` rather than CPython's ``'NoneType'``" — and only the "not Y" half does;
    ``'must be real number, not NoneType'`` keeps the type name.
    """
    return "None" if value is None else _type_label(value)


def _type_label(value: Any) -> str:
    if value is None:
        return "NoneType"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    return type(value).__name__


def _as_component(word: str, value: Any) -> int:
    """A constructor component: an ``int`` (or ``bool``).

    datetime.md: a ``None`` component reports ``'None'``, where CPython says ``'NoneType'``.
    """
    if isinstance(value, bool):
        return int(value)
    indexed = _sandbox_index(value)
    if indexed is not None:
        return _as_component(word, indexed)
    if value is None:
        raise TypeError("'None' object cannot be interpreted as an integer")
    if not isinstance(value, int):
        raise TypeError(f"'{_type_label(value)}' object cannot be interpreted as an integer")
    if value > _C_INT_MAX or value < -_C_INT_MAX - 1:
        raise OverflowError("Python int too large to convert to C int")
    return int(value)


def _sandbox_index(value: Any) -> Any:
    """``operator.index`` for a sandbox instance: its own ``__index__``, run by its interpreter."""
    from pymonty.rt.classes import SandboxInstance

    if not isinstance(value, SandboxInstance):
        return None
    found, method = value.cls.lookup("__index__")
    if not found:
        return None
    return value.cls.interp.call(method, (value,), {}, None)


def _check_year(year: int) -> None:
    if year < _MINYEAR or year > _MAXYEAR:
        raise ValueError(f"year must be in 1..9999, not {year}")


def _check_month(month: int) -> None:
    if month < 1 or month > 12:
        raise ValueError(f"month must be in 1..12, not {month}")


def _check_day(year: int, month: int, day: int) -> None:
    limit = _days_in_month(year, month)
    if day < 1 or day > limit:
        raise ValueError(f"day {day} must be in range 1..{limit} for month {month} in year {year}")


def _check_time_fields(hour: int, minute: int, second: int, microsecond: int) -> None:
    if hour < 0 or hour > 23:
        raise ValueError(f"hour must be in 0..23, not {hour}")
    if minute < 0 or minute > 59:
        raise ValueError(f"minute must be in 0..59, not {minute}")
    if second < 0 or second > 59:
        raise ValueError(f"second must be in 0..59, not {second}")
    if microsecond < 0 or microsecond > 999999:
        raise ValueError(f"microsecond must be in 0..999999, not {microsecond}")


def _check_fold(fold: Any) -> int:
    if isinstance(fold, bool) or not isinstance(fold, int):
        raise TypeError("fold must be an integer")
    if fold not in (0, 1):
        raise ValueError(f"fold must be either 0 or 1, not {fold}")
    return fold


def _check_tzinfo(method: str, value: Any) -> None:
    if value is not None and not isinstance(value, _TimeZone):
        raise TypeError(
            "tzinfo argument must be None or of a tzinfo subclass, "
            f"not type '{_short_label(value)}'"
        )
    del method


def _short_label(value: Any) -> str:
    return _type_label(value).rsplit(".", 1)[-1]


class _Constant:
    """A class constant that allocates a fresh value on every access, as Monty's do."""

    __slots__ = ("factory",)

    def __init__(self, factory: Any) -> None:
        self.factory = factory

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        del instance, owner
        return self.factory()


# --- timedelta -----------------------------------------------------------------------------


class _Delta:
    """``timedelta``: whole days plus a non-negative seconds/microseconds remainder."""

    __slots__ = ("_days", "_microseconds", "_seconds")
    min: Any = _Constant(lambda: None)
    max: Any = _Constant(lambda: None)
    resolution: Any = _Constant(lambda: None)

    def __new__(cls, *args: Any, **kwargs: Any) -> _Delta:
        bound = _bind(
            "timedelta",
            args,
            kwargs,
            ("days", "seconds", "microseconds", "milliseconds", "minutes", "hours", "weeks"),
            dict.fromkeys(
                ("days", "seconds", "microseconds", "milliseconds", "minutes", "hours", "weeks"), 0
            ),
        )
        return cls._from_us(_component_us(bound))

    @staticmethod
    def _check_days(days: int) -> int:
        if days > _C_INT_MAX or days < -_C_INT_MAX - 1:
            raise OverflowError("Python int too large to convert to C int")
        if days > 999999999 or days < -999999999:
            raise OverflowError(f"days={days}; must have magnitude <= 999999999")
        return days

    @classmethod
    def _from_us(cls, total: int) -> _Delta:
        days, rest = divmod(total, _US_PER_DAY)
        value = object.__new__(cls)
        value._days = cls._check_days(days)
        value._seconds, value._microseconds = divmod(rest, _US_PER_SECOND)
        return value

    def _total_us(self) -> int:
        return self._days * _US_PER_DAY + self._seconds * _US_PER_SECOND + self._microseconds

    @property
    def days(self) -> int:
        return self._days

    @property
    def seconds(self) -> int:
        return self._seconds

    @property
    def microseconds(self) -> int:
        return self._microseconds

    def total_seconds(self, *args: Any, **kwargs: Any) -> float:
        _no_args("timedelta.total_seconds", args, kwargs)
        return self._total_us() / _US_PER_SECOND

    def __repr__(self) -> str:
        days, seconds, microseconds = self._days, self._seconds, self._microseconds
        if not days and not seconds and not microseconds:
            return "datetime.timedelta(0)"
        parts = []
        if days:
            parts.append(f"days={days}")
        if seconds:
            parts.append(f"seconds={seconds}")
        if microseconds:
            parts.append(f"microseconds={microseconds}")
        return f"datetime.timedelta({', '.join(parts)})"

    def __str__(self) -> str:
        if not (self._days or self._seconds or self._microseconds):
            return "0:00:00"
        sign = "-" if self._days < 0 else ""
        days = abs(self._days)
        hours, rest = divmod(self._seconds, 3600)
        minutes, seconds = divmod(rest, 60)
        text = f"{sign}{days} day{'s' if days != 1 else ''}, " if days else sign
        text += f"{hours}:{minutes:02d}:{seconds:02d}"
        if self._microseconds:
            text += f".{self._microseconds:06d}"
        return text

    def __format__(self, spec: str) -> str:
        if not spec:
            return str(self)
        raise TypeError("unsupported format string passed to timedelta.__format__")

    def __bool__(self) -> bool:
        return bool(self._days or self._seconds or self._microseconds)

    def __hash__(self) -> int:
        return hash((self._days, self._seconds, self._microseconds))

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, _Delta):
            return NotImplemented
        return self._total_us() == other._total_us()

    def __ne__(self, other: Any) -> bool:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __lt__(self, other: Any) -> bool:
        if not isinstance(other, _Delta):
            return NotImplemented
        return self._total_us() < other._total_us()

    def __le__(self, other: Any) -> bool:
        if not isinstance(other, _Delta):
            return NotImplemented
        return self._total_us() <= other._total_us()

    def __gt__(self, other: Any) -> bool:
        if not isinstance(other, _Delta):
            return NotImplemented
        return self._total_us() > other._total_us()

    def __ge__(self, other: Any) -> bool:
        if not isinstance(other, _Delta):
            return NotImplemented
        return self._total_us() >= other._total_us()

    def __add__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            return _Delta._from_us(self._total_us() + other._total_us())
        if isinstance(other, _DateTime):
            return _DateTime._from_absolute(other, self._total_us())
        if isinstance(other, _Date):
            return _Date._from_ordinal(_shift_ordinal(other._ordinal, self._days))
        return NotImplemented

    def __radd__(self, other: Any) -> Any:
        return self.__add__(other)

    def __sub__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            return _Delta._from_us(self._total_us() - other._total_us())
        return NotImplemented

    def __rsub__(self, other: Any) -> Any:
        if isinstance(other, _DateTime):
            return _DateTime._from_absolute(other, -self._total_us())
        if isinstance(other, _Date):
            return _Date._from_ordinal(_shift_ordinal(other._ordinal, -self._days))
        return NotImplemented

    def __neg__(self) -> _Delta:
        return _Delta._from_us(-self._total_us())

    def __abs__(self) -> _Delta:
        return self if self._total_us() >= 0 else -self

    def __pos__(self) -> _Delta:
        return _Delta._from_us(self._total_us())

    def __mul__(self, other: Any) -> Any:
        if isinstance(other, bool):
            return NotImplemented
        if isinstance(other, int):
            return _Delta._from_us(self._total_us() * other)
        if isinstance(other, float):
            if other != other:
                raise ValueError("cannot convert NaN to integer ratio")
            if other in (float("inf"), float("-inf")):
                raise OverflowError("cannot convert Infinity to integer ratio")
            if other == int(other):
                return _Delta._from_us(self._total_us() * int(other))
            return _Delta._from_us(_float_us(float(self._total_us()) * other, infinity_error=True))
        return NotImplemented

    def __rmul__(self, other: Any) -> Any:
        return self.__mul__(other)

    def __truediv__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            return self._total_us() / other._total_us()
        if isinstance(other, bool):
            return NotImplemented
        if isinstance(other, int):
            return _Delta._from_us(_divide_rounded(self._total_us(), other))
        if isinstance(other, float):
            if other != other:
                raise ValueError("cannot convert NaN to integer ratio")
            if other == 0.0:
                raise ZeroDivisionError("division by zero")
            # CPython divides by multiplying with the reciprocal, which is why `td / 0.5`
            # reaches the same exact integers `td * 2` does.
            reciprocal = 1.0 / other
            if reciprocal in (float("inf"), float("-inf")):
                raise OverflowError("Python int too large to convert to C int")
            if reciprocal == int(reciprocal):
                return _Delta._from_us(self._total_us() * int(reciprocal))
            return _Delta._from_us(
                _float_us(float(self._total_us()) * reciprocal, infinity_error=False)
            )
        return NotImplemented

    def __floordiv__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            return self._total_us() // other._total_us()
        if isinstance(other, bool):
            return NotImplemented
        if isinstance(other, int):
            return _Delta._from_us(self._total_us() // other)
        return NotImplemented

    def __mod__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            return _Delta._from_us(self._total_us() % other._total_us())
        return NotImplemented

    def __divmod__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            quotient, remainder = divmod(self._total_us(), other._total_us())
            return quotient, _Delta._from_us(remainder)
        return NotImplemented


def _float_us(value: float, *, infinity_error: bool) -> int:
    """A float product as microseconds, with CPython's ratio and range errors."""
    if value != value:
        raise ValueError("cannot convert NaN to integer ratio")
    if value in (float("inf"), float("-inf")):
        if infinity_error:
            raise OverflowError("cannot convert Infinity to integer ratio")
        raise OverflowError("Python int too large to convert to C int")
    return round(value)


def _divide_rounded(total: int, divisor: int) -> int:
    """``total / divisor`` rounded to the nearest integer, halves to even."""
    quotient, remainder = divmod(total, divisor)
    twice = remainder * 2
    if twice > divisor or (twice == divisor and quotient % 2):
        quotient += 1
    return quotient


def _component_us(bound: dict[str, Any]) -> int:
    total = 0
    for name in ("days", "seconds", "microseconds", "milliseconds", "minutes", "hours", "weeks"):
        value = bound[name]
        if isinstance(value, bool):
            value = int(value)
        elif not isinstance(value, int):
            raise TypeError(f"'{_type_label(value)}' object cannot be interpreted as an integer")
        total += value * _UNIT_US[name]
    return total


_UNIT_US = {
    "days": _US_PER_DAY,
    "seconds": _US_PER_SECOND,
    "microseconds": 1,
    "milliseconds": 1000,
    "minutes": 60 * _US_PER_SECOND,
    "hours": 3600 * _US_PER_SECOND,
    "weeks": 7 * _US_PER_DAY,
}


def _shift_ordinal(ordinal: int, days: int) -> int:
    result = ordinal + days
    if result < 1 or result > _MAXORDINAL:
        raise OverflowError("date value out of range")
    return result


# --- timezone ------------------------------------------------------------------------------


class _TimeZone:
    """``timezone``: a fixed UTC offset, optionally named."""

    __slots__ = ("_name", "_offset")
    utc: Any = None
    min: Any = _Constant(lambda: None)
    max: Any = _Constant(lambda: None)

    def __new__(cls, *args: Any, **kwargs: Any) -> _TimeZone:
        bound = _bind(
            "timezone", args, kwargs, ("offset", "name"), {"name": _MISSING}, total_first=True
        )
        offset = bound["offset"]
        name = bound["name"]
        if not isinstance(offset, _Delta):
            raise TypeError(
                f"timezone() argument 'offset' must be datetime.timedelta, not {_arg_name(offset)}"
            )
        if name is None:
            raise TypeError("timezone() argument 'name' must be str, not None")
        if name is not _MISSING and not isinstance(name, str):
            raise TypeError(f"timezone() argument 'name' must be str, not {_arg_name(name)}")
        if offset._microseconds:
            raise ValueError("offset must be a timedelta representing a whole number of seconds")
        total = offset._days * _SECONDS_PER_DAY + offset._seconds
        if total <= -_SECONDS_PER_DAY or total >= _SECONDS_PER_DAY:
            raise ValueError(
                "offset must be a timedelta strictly between -timedelta(hours=24) "
                f"and timedelta(hours=24), not {offset!r}"
            )
        if total == 0 and name is _MISSING:
            return cls.utc
        value = object.__new__(cls)
        value._offset = _Delta._from_us(total * _US_PER_SECOND)
        value._name = None if name is _MISSING else name
        return value

    def _offset_seconds(self) -> int:
        return self._offset._days * _SECONDS_PER_DAY + self._offset._seconds

    def utcoffset(self, *args: Any) -> _Delta:
        _one_dt_argument("timezone.utcoffset", "utcoffset", args)
        return self._offset

    def tzname(self, *args: Any) -> str:
        _one_dt_argument("timezone.tzname", "tzname", args)
        return _tzname_string(self._offset_seconds(), self._name)

    def dst(self, *args: Any) -> None:
        _one_dt_argument("timezone.dst", "dst", args)
        return None

    def __repr__(self) -> str:
        if self is _TimeZone.utc:
            return "datetime.timezone.utc"
        inner = _delta_repr_fields(self._offset)
        if self._name is None:
            return f"datetime.timezone(datetime.timedelta({inner}))"
        return f"datetime.timezone(datetime.timedelta({inner}), {self._name!r})"

    def __str__(self) -> str:
        return _tzname_string(self._offset_seconds(), self._name)

    def __format__(self, spec: str) -> str:
        if not spec:
            return str(self)
        raise TypeError("unsupported format string passed to timezone.__format__")

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, _TimeZone):
            return NotImplemented
        return self._offset_seconds() == other._offset_seconds()

    def __ne__(self, other: Any) -> bool:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __hash__(self) -> int:
        return hash(self._offset_seconds())


def _delta_repr_fields(delta: _Delta) -> str:
    return _Delta.__repr__(delta)[len("datetime.timedelta(") : -1]


def _tzname_string(offset: int, name: str | None) -> str:
    if name is not None:
        return name
    if offset == 0:
        return "UTC"
    sign = "+" if offset >= 0 else "-"
    hours, rest = divmod(abs(offset), 3600)
    minutes, seconds = divmod(rest, 60)
    text = f"UTC{sign}{hours:02d}:{minutes:02d}"
    if seconds:
        text += f":{seconds:02d}"
    return text


def _format_offset_compact(offset: int) -> str:
    sign = "+" if offset >= 0 else "-"
    hours, rest = divmod(abs(offset), 3600)
    minutes, seconds = divmod(rest, 60)
    text = f"{sign}{hours:02d}{minutes:02d}"
    if seconds:
        text += f"{seconds:02d}"
    return text


def _format_offset_colon(offset: int) -> str:
    sign = "+" if offset >= 0 else "-"
    hours, rest = divmod(abs(offset), 3600)
    minutes, seconds = divmod(rest, 60)
    text = f"{sign}{hours:02d}:{minutes:02d}"
    if seconds:
        text += f":{seconds:02d}"
    return text


def _bind_c_method(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[Any, ...]:
    """Bind a one-argument C method, with CPython's ``takes at most`` wordings."""
    if len(kwargs) > 1:
        raise TypeError(f"{name}() takes at most 1 keyword argument ({len(kwargs)} given)")
    if len(args) > 1:
        raise TypeError(f"{name}() takes at most 1 argument ({len(args)} given)")
    if args and kwargs:
        key = next(iter(kwargs))
        if key == "tz":
            raise TypeError(f"argument for {name}() given by name ('tz') and position (1)")
        raise TypeError(f"{name}() got an unexpected keyword argument '{key}'")
    if args:
        return (args[0],)
    if "tz" in kwargs:
        return (kwargs["tz"],)
    if kwargs:
        key = next(iter(kwargs))
        raise TypeError(f"{name}() got an unexpected keyword argument '{key}'")
    return (None,)


def _one_dt_argument(qualified: str, method: str, args: tuple[Any, ...]) -> None:
    """``timezone``'s methods take exactly one ``dt``, which they validate and then ignore."""
    if len(args) != 1:
        raise TypeError(f"{qualified}() takes exactly one argument ({len(args)} given)")
    _check_dt(method, args[0])


def _check_dt(method: str, value: Any) -> None:
    if value is not None and not isinstance(value, _DateTime):
        raise TypeError(
            f"{method}(dt) argument must be a datetime instance or None, not {_arg_name(value)}"
        )


# --- date ----------------------------------------------------------------------------------


class _Date:
    """``date``: a proleptic Gregorian date, stored as its ordinal."""

    __slots__ = ("_ordinal",)
    min: Any = _Constant(lambda: _Date(1, 1, 1))
    max: Any = _Constant(lambda: _Date(9999, 12, 31))
    resolution: Any = _Constant(lambda: _Delta._from_us(_US_PER_DAY))

    def __new__(cls, *args: Any, **kwargs: Any) -> Any:
        if cls is not _Date:
            raise TypeError(f"type '{cls.__name__}' cannot be instantiated")
        bound = _bind("date", args, kwargs, ("year", "month", "day"))
        year = _as_component("int", bound["year"])
        month = _as_component("int", bound["month"])
        day = _as_component("int", bound["day"])
        return cls._from_ymd(year, month, day)

    @classmethod
    def _from_ymd(cls, year: int, month: int, day: int) -> _Date:
        _check_year(year)
        _check_month(month)
        _check_day(year, month, day)
        return cls._from_ordinal(_ordinal_from_ymd(year, month, day))

    @classmethod
    def _from_ordinal(cls, ordinal: int) -> _Date:
        if ordinal < 1 or ordinal > _MAXORDINAL:
            year, _, _ = _ymd_from_ordinal(ordinal)
            _check_year(year)
        value = object.__new__(cls)
        value._ordinal = ordinal
        return value

    def _ymd(self) -> tuple[int, int, int]:
        return _ymd_from_ordinal(self._ordinal)

    @property
    def year(self) -> int:
        return self._ymd()[0]

    @property
    def month(self) -> int:
        return self._ymd()[1]

    @property
    def day(self) -> int:
        return self._ymd()[2]

    def isoformat(self, *args: Any, **kwargs: Any) -> str:
        _no_args("date.isoformat", args, kwargs)
        year, month, day = self._ymd()
        return f"{year:04d}-{month:02d}-{day:02d}"

    def __str__(self) -> str:
        return self.isoformat()

    def __repr__(self) -> str:
        year, month, day = self._ymd()
        return f"datetime.date({year}, {month}, {day})"

    def __format__(self, spec: str) -> str:
        if not spec:
            return str(self)
        return _format_wall(self._date_fields(), spec)

    def _date_fields(self) -> dict[str, Any]:
        """The date portion only, so ``date.strftime(dt)`` reads a datetime's start of day."""
        year, month, day = self._ymd()
        return {
            "year": year,
            "month": month,
            "day": day,
            "hour": 0,
            "minute": 0,
            "second": 0,
            "microsecond": 0,
            "weekday": (self._ordinal - 1) % 7,
            "yday": _day_of_year(year, month, day),
            "isdst": -1,
            "offset": None,
            "zone": None,
        }

    def strftime(self, *args: Any, **kwargs: Any) -> str:
        # CPython's `date.strftime` descriptor hands a datetime receiver to its own
        # `strftime`, so `date.strftime(dt, '%z')` reads the datetime's zone.
        return _format_wall(_strftime_fields(self), _strftime_argument(args, kwargs))

    def ctime(self, *args: Any, **kwargs: Any) -> str:
        _no_args("date.ctime", args, kwargs)
        year, month, day = self._ymd()
        return _format_ctime(year, month, day, 0, 0, 0)

    def replace(self, *args: Any, **kwargs: Any) -> _Date:
        bound = _bind(
            "replace",
            args,
            kwargs,
            ("year", "month", "day"),
            {"year": self.year, "month": self.month, "day": self.day},
        )
        year = _as_component("int", bound["year"])
        month = _as_component("int", bound["month"])
        day = _as_component("int", bound["day"])
        if isinstance(self, _DateTime):
            # CPython's `date.replace` descriptor rebuilds a datetime receiver from the date
            # parts alone, so `date.replace(dt, year=2025)` is a naive midnight datetime.
            return _DateTime._build(_ordinal_from_ymd(year, month, day), 0, 0, 0, 0, None)
        return _Date._from_ymd(year, month, day)

    def weekday(self, *args: Any, **kwargs: Any) -> int:
        _no_args("date.weekday", args, kwargs)
        return (self._ordinal - 1) % 7

    def isoweekday(self, *args: Any, **kwargs: Any) -> int:
        _no_args("date.isoweekday", args, kwargs)
        return (self._ordinal - 1) % 7 + 1

    def isocalendar(self, *args: Any, **kwargs: Any) -> _IsoCalendarDate:
        _no_args("date.isocalendar", args, kwargs)
        year, month, day = self._ymd()
        iso_year, week, weekday = _iso_week(year, month, day)
        return _IsoCalendarDate((iso_year, week, weekday))

    def toordinal(self, *args: Any, **kwargs: Any) -> int:
        _no_args("date.toordinal", args, kwargs)
        return self._ordinal

    def timetuple(self, *args: Any, **kwargs: Any) -> _StructTime:
        _no_args("date.timetuple", args, kwargs)
        return _struct_time_from_wall(self._date_fields())

    def __hash__(self) -> int:
        return hash(("date", self._ordinal))

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, _DateTime):
            return False
        if not isinstance(other, _Date):
            return NotImplemented
        return self._ordinal == other._ordinal

    def __ne__(self, other: Any) -> bool:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __lt__(self, other: Any) -> bool:
        return self._ordinal < _compare_ordinal(self, other)

    def __le__(self, other: Any) -> bool:
        return self._ordinal <= _compare_ordinal(self, other)

    def __gt__(self, other: Any) -> bool:
        return self._ordinal > _compare_ordinal(self, other)

    def __ge__(self, other: Any) -> bool:
        return self._ordinal >= _compare_ordinal(self, other)

    def __add__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            return _Date._from_ordinal(_shift_ordinal(self._ordinal, other._days))
        return NotImplemented

    def __radd__(self, other: Any) -> Any:
        return self.__add__(other)

    def __sub__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            return _Date._from_ordinal(_shift_ordinal(self._ordinal, -other._days))
        if isinstance(other, _DateTime):
            return NotImplemented
        if isinstance(other, _Date):
            return _Delta._from_us((self._ordinal - other._ordinal) * _US_PER_DAY)
        return NotImplemented

    # -- class methods

    @classmethod
    def today(cls, *args: Any, **kwargs: Any) -> _Date:
        _no_args("date.today", args, kwargs)
        return _Date._from_ordinal(_today_ordinal())

    @classmethod
    def fromisoformat(cls, *args: Any, **kwargs: Any) -> _Date:
        return _parse_iso_date(_one_argument("date.fromisoformat", args, kwargs))

    @classmethod
    def fromisocalendar(cls, *args: Any, **kwargs: Any) -> _Date:
        bound = _bind("fromisocalendar", args, kwargs, ("year", "week", "day"))
        return _from_iso_calendar(
            _as_component("int", bound["year"]),
            _as_component("int", bound["week"]),
            _as_component("int", bound["day"]),
        )

    @classmethod
    def fromtimestamp(cls, *args: Any, **kwargs: Any) -> _Date:
        _no_kwargs("date.fromtimestamp", kwargs)
        if len(args) != 1:
            raise TypeError(f"date.fromtimestamp() takes exactly one argument ({len(args)} given)")
        value = _real_number(_clock_value(args[0]))
        seconds = _epoch_of_number(value)
        offset = _instant_offset(_clamp_to_civil(seconds))
        return _Date._from_ordinal((seconds + offset) // _SECONDS_PER_DAY + _EPOCH_ORDINAL)

    @classmethod
    def fromordinal(cls, *args: Any, **kwargs: Any) -> _Date:
        _one_int_argument("date.fromordinal", args, kwargs)
        ordinal = _as_component("int", args[0])
        if ordinal < 1:
            raise ValueError("ordinal must be >= 1")
        return _Date._from_ordinal(ordinal)


class _IsoCalendarDate(tuple):
    """``date.isocalendar()``: a three-field record with no class object of its own."""

    __slots__ = ()

    @property
    def year(self) -> int:
        return self[0]

    @property
    def week(self) -> int:
        return self[1]

    @property
    def weekday(self) -> int:
        return self[2]

    def __repr__(self) -> str:
        return f"datetime.IsoCalendarDate(year={self[0]}, week={self[1]}, weekday={self[2]})"


def _compare_ordinal(value: Any, other: Any) -> int:
    if isinstance(other, _DateTime):
        raise TypeError(f"can't compare {_class_name(value)} to {_class_name(other)}")
    if not isinstance(other, _Date):
        raise TypeError(
            f"'{type(other).__name__}' not supported in comparison with '{_class_name(value)}'"
        )
    return other._ordinal


def _class_name(value: Any) -> str:
    if isinstance(value, _DateTime):
        return "datetime.datetime"
    if isinstance(value, _Date):
        return "datetime.date"
    if isinstance(value, _Time):
        return "datetime.time"
    return type(value).__name__


def _one_int_argument(qualified: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
    """Monty's C-arg parser for a class method taking one positional ``int``."""
    if kwargs:
        raise TypeError(f"{qualified}() takes no keyword arguments")
    if len(args) != 1:
        raise TypeError(f"{qualified}() takes exactly one argument ({len(args)} given)")


def _int_field(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    indexed = _sandbox_index(value)
    if indexed is not None:
        return _int_field(indexed)
    if not isinstance(value, int):
        raise TypeError("an integer is required")
    return int(value)


def _from_iso_calendar(year: int, week: int, day: int) -> _Date:
    _check_year(year)
    # December 28 always belongs to its year's last ISO week, so it counts the weeks.
    if week < 1 or week > _iso_week(year, 12, 28)[1]:
        raise ValueError(f"Invalid week: {week}")
    if day < 1 or day > 7:
        raise ValueError(f"Invalid weekday: {day} (range is [1, 7])")
    jan4 = _ordinal_from_ymd(year, 1, 4)
    ordinal = jan4 - (jan4 - 1) % 7 + (week - 1) * 7 + day - 1
    if ordinal < 1 or ordinal > _MAXORDINAL:
        _check_year(_ymd_from_ordinal(ordinal)[0])
    return _Date._from_ordinal(ordinal)


# --- time ----------------------------------------------------------------------------------


class _Time:
    """``time``: a wall clock time of day, with an optional fixed offset and fold flag."""

    __slots__ = ("_fold", "_hour", "_microsecond", "_minute", "_second", "_tzinfo")
    min: Any = _Constant(lambda: _Time(0, 0, 0, 0))
    max: Any = _Constant(lambda: _Time(23, 59, 59, 999999))
    resolution: Any = _Constant(lambda: _Delta._from_us(1))

    def __new__(cls, *args: Any, **kwargs: Any) -> _Time:
        if len(args) > 6:
            raise TypeError(f"time() takes at most 6 arguments ({len(args)} given)")
        if len(args) > 5:
            raise TypeError(f"time() takes at most 5 positional arguments ({len(args)} given)")
        bound = _bind(
            "time",
            args,
            kwargs,
            ("hour", "minute", "second", "microsecond", "tzinfo"),
            {"hour": 0, "minute": 0, "second": 0, "microsecond": 0, "tzinfo": None},
            {"fold": 0},
        )
        return _make_time(
            _as_component("int", bound["hour"]),
            _as_component("int", bound["minute"]),
            _as_component("int", bound["second"]),
            _as_component("int", bound["microsecond"]),
            bound["tzinfo"],
            bound["fold"],
        )

    @property
    def hour(self) -> int:
        return self._hour

    @property
    def minute(self) -> int:
        return self._minute

    @property
    def second(self) -> int:
        return self._second

    @property
    def microsecond(self) -> int:
        return self._microsecond

    @property
    def tzinfo(self) -> Any:
        return self._tzinfo

    @property
    def fold(self) -> int:
        return self._fold

    def _offset_seconds(self) -> int | None:
        if self._tzinfo is None:
            return None
        return self._tzinfo._offset_seconds()

    def utcoffset(self, *args: Any, **kwargs: Any) -> Any:
        _no_args("time.utcoffset", args, kwargs)
        if self._tzinfo is None:
            return None
        return self._tzinfo.utcoffset(None)

    def tzname(self, *args: Any, **kwargs: Any) -> Any:
        _no_args("time.tzname", args, kwargs)
        if self._tzinfo is None:
            return None
        return self._tzinfo.tzname(None)

    def dst(self, *args: Any, **kwargs: Any) -> Any:
        _no_args("time.dst", args, kwargs)
        return None

    def isoformat(self, *args: Any, **kwargs: Any) -> str:
        bound = _bind(
            "isoformat", args, kwargs, ("timespec",), {"timespec": "auto"}, total_first=True
        )
        timespec = bound["timespec"]
        if not isinstance(timespec, str):
            label = "None" if timespec is None else _type_label(timespec)
            raise TypeError(f"isoformat() argument 'timespec' must be str, not {label}")
        text = _iso_time(self._hour, self._minute, self._second, self._microsecond, timespec)
        offset = self._offset_seconds()
        return text if offset is None else text + _format_offset_colon(offset)

    def __str__(self) -> str:
        text = _iso_time(self._hour, self._minute, self._second, self._microsecond, "auto")
        offset = self._offset_seconds()
        return text if offset is None else text + _format_offset_colon(offset)

    def __repr__(self) -> str:
        parts = [str(self._hour), str(self._minute)]
        if self._second or self._microsecond:
            parts.append(str(self._second))
        if self._microsecond:
            parts.append(str(self._microsecond))
        if self._tzinfo is not None:
            parts.append(f"tzinfo={self._tzinfo!r}")
        if self._fold:
            parts.append(f"fold={self._fold}")
        return f"datetime.time({', '.join(parts)})"

    def __format__(self, spec: str) -> str:
        if not spec:
            return str(self)
        return _format_wall(self._wall_fields(), spec)

    def _wall_fields(self) -> dict[str, Any]:
        offset = self._offset_seconds()
        return {
            "year": 1900,
            "month": 1,
            "day": 1,
            "hour": self._hour,
            "minute": self._minute,
            "second": self._second,
            "microsecond": self._microsecond,
            "weekday": 0,
            "yday": 1,
            "isdst": -1 if offset is None else 0,
            "offset": offset,
            "zone": None if self._tzinfo is None else self._tzinfo.tzname(None),
        }

    def strftime(self, *args: Any, **kwargs: Any) -> str:
        return _format_wall(_strftime_fields(self), _strftime_argument(args, kwargs))

    def replace(self, *args: Any, **kwargs: Any) -> _Time:
        bound = _bind(
            "replace",
            args,
            kwargs,
            ("hour", "minute", "second", "microsecond", "tzinfo"),
            {
                "hour": self._hour,
                "minute": self._minute,
                "second": self._second,
                "microsecond": self._microsecond,
                "tzinfo": self._tzinfo,
            },
            kwonly={"fold": self._fold},
        )
        return _make_time(
            _as_component("int", bound["hour"]),
            _as_component("int", bound["minute"]),
            _as_component("int", bound["second"]),
            _as_component("int", bound["microsecond"]),
            bound["tzinfo"],
            _as_component("int", bound["fold"]),
        )

    def __hash__(self) -> int:
        if self._tzinfo is None:
            return hash((self._hour, self._minute, self._second, self._microsecond))
        return hash(self._comparison_key())

    def _key(self) -> tuple[int, int, int, int, int | None]:
        offset = self._offset_seconds()
        return (self._hour, self._minute, self._second, self._microsecond, offset)

    def _comparison_key(self) -> tuple[int, int]:
        seconds = self._hour * 3600 + self._minute * 60 + self._second
        return (seconds - (self._offset_seconds() or 0), self._microsecond)

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, _Time):
            return NotImplemented
        if (self._tzinfo is None) != (other._tzinfo is None):
            return False
        return self._comparison_key() == other._comparison_key()

    def __ne__(self, other: Any) -> bool:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __lt__(self, other: Any) -> bool:
        return self._comparison_key() < _time_key(self, other)

    def __le__(self, other: Any) -> bool:
        return self._comparison_key() <= _time_key(self, other)

    def __gt__(self, other: Any) -> bool:
        return self._comparison_key() > _time_key(self, other)

    def __ge__(self, other: Any) -> bool:
        return self._comparison_key() >= _time_key(self, other)

    @classmethod
    def fromisoformat(cls, *args: Any, **kwargs: Any) -> _Time:
        return _parse_iso_time(_one_argument("time.fromisoformat", args, kwargs))


def _time_key(value: _Time, other: Any) -> tuple[int, int]:
    if not isinstance(other, _Time):
        raise TypeError(f"can't compare {_class_name(value)} to {_type_label(other)}")
    if (value._tzinfo is None) != (other._tzinfo is None):
        raise TypeError("can't compare offset-naive and offset-aware times")
    return other._comparison_key()


def _make_time(
    hour: int, minute: int, second: int, microsecond: int, tzinfo: Any, fold: Any
) -> _Time:
    _check_time_fields(hour, minute, second, microsecond)
    _check_tzinfo("time", tzinfo)
    value = object.__new__(_Time)
    value._hour = hour
    value._minute = minute
    value._second = second
    value._microsecond = microsecond
    value._tzinfo = tzinfo
    value._fold = _check_fold(fold)
    return value


def _check_sep(sep: Any) -> None:
    if not isinstance(sep, str):
        label = "None" if sep is None else _type_label(sep)
        raise TypeError(f"isoformat() argument 'sep' must be a unicode character, not {label}")
    if len(sep) != 1:
        raise TypeError(
            "isoformat(): argument 'sep' must be a unicode character, "
            f"not a string of length {len(sep)}"
        )


def _strftime_fields(value: Any) -> dict[str, Any]:
    """A datetime's or time's own fields, or a date's start-of-day ones."""
    if isinstance(value, _DateTime):
        return value._wall_fields()
    if isinstance(value, _Date):
        return value._date_fields()
    return value._wall_fields()


def _strftime_argument(args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
    bound = _bind("strftime", args, kwargs, ("format",), total_first=True)
    fmt = bound["format"]
    if not isinstance(fmt, str):
        label = "None" if fmt is None else _type_label(fmt)
        raise TypeError(f"strftime() argument 'format' must be str, not {label}")
    return fmt


def _iso_time(hour: int, minute: int, second: int, microsecond: int, timespec: str) -> str:
    if timespec == "auto":
        timespec = "microseconds" if microsecond else "seconds"
    elif timespec == "milliseconds":
        return f"{hour:02d}:{minute:02d}:{second:02d}.{microsecond // 1000:03d}"
    if timespec not in ("hours", "minutes", "seconds", "microseconds"):
        raise ValueError("Unknown timespec value")
    text = f"{hour:02d}"
    if timespec == "hours":
        return text
    text += f":{minute:02d}"
    if timespec == "minutes":
        return text
    text += f":{second:02d}"
    if timespec == "seconds":
        return text
    return f"{text}.{microsecond:06d}"


# --- datetime ------------------------------------------------------------------------------


class _DateTime(_Date):
    """``datetime``: a date, a wall clock time and an optional fixed offset."""

    __slots__ = ("_hour", "_microsecond", "_minute", "_second", "_tzinfo")
    min: Any = _Constant(lambda: _DateTime(1, 1, 1))
    max: Any = _Constant(lambda: _DateTime(9999, 12, 31, 23, 59, 59, 999999))
    resolution: Any = _Constant(lambda: _Delta._from_us(1))

    def __new__(cls, *args: Any, **kwargs: Any) -> _DateTime:
        bound = _bind(
            "datetime",
            args,
            kwargs,
            ("year", "month", "day", "hour", "minute", "second", "microsecond", "tzinfo"),
            {"hour": 0, "minute": 0, "second": 0, "microsecond": 0, "tzinfo": None},
            {"fold": 0},
        )
        year = _as_component("int", bound["year"])
        month = _as_component("int", bound["month"])
        day = _as_component("int", bound["day"])
        _check_year(year)
        _check_month(month)
        _check_day(year, month, day)
        hour = _as_component("int", bound["hour"])
        minute = _as_component("int", bound["minute"])
        second = _as_component("int", bound["second"])
        microsecond = _as_component("int", bound["microsecond"])
        _check_time_fields(hour, minute, second, microsecond)
        _check_fold(bound["fold"])
        _check_tzinfo("datetime", bound["tzinfo"])
        return cls._build(
            _ordinal_from_ymd(year, month, day), hour, minute, second, microsecond, bound["tzinfo"]
        )

    @classmethod
    def _build(
        cls, ordinal: int, hour: int, minute: int, second: int, microsecond: int, tzinfo: Any
    ) -> _DateTime:
        if ordinal < 1 or ordinal > _MAXORDINAL:
            raise OverflowError("date value out of range")
        value = object.__new__(_DateTime)
        value._ordinal = ordinal
        value._hour = hour
        value._minute = minute
        value._second = second
        value._microsecond = microsecond
        value._tzinfo = tzinfo
        return value

    @classmethod
    def _from_absolute(cls, when: _DateTime, delta_us: int) -> _DateTime:
        seconds = (
            (when._ordinal - _EPOCH_ORDINAL) * _SECONDS_PER_DAY
            + when._hour * 3600
            + when._minute * 60
            + when._second
        )
        total = seconds * _US_PER_SECOND + when._microsecond + delta_us
        days, rest = divmod(total, _US_PER_DAY)
        ordinal = days + _EPOCH_ORDINAL
        if ordinal < 1 or ordinal > _MAXORDINAL:
            raise OverflowError("date value out of range")
        hour, rest = divmod(rest, 3600 * _US_PER_SECOND)
        minute, rest = divmod(rest, 60 * _US_PER_SECOND)
        second, microsecond = divmod(rest, _US_PER_SECOND)
        return cls._build(ordinal, hour, minute, second, microsecond, when._tzinfo)

    def _absolute_us(self) -> int:
        key = self._key()
        return key

    def _key(self) -> int:
        offset = self._offset_seconds()
        seconds = (
            (self._ordinal - _EPOCH_ORDINAL) * _SECONDS_PER_DAY
            + self._hour * 3600
            + self._minute * 60
            + self._second
            - (offset or 0)
        )
        return seconds * _US_PER_SECOND + self._microsecond

    def _offset_seconds(self) -> int | None:
        if self._tzinfo is None:
            return None
        return self._tzinfo._offset_seconds()

    @property
    def hour(self) -> int:
        return self._hour

    @property
    def minute(self) -> int:
        return self._minute

    @property
    def second(self) -> int:
        return self._second

    @property
    def microsecond(self) -> int:
        return self._microsecond

    @property
    def tzinfo(self) -> Any:
        return self._tzinfo

    def isoformat(self, *args: Any, **kwargs: Any) -> str:
        bound = _bind(
            "isoformat",
            args,
            kwargs,
            ("sep", "timespec"),
            {"sep": "T", "timespec": "auto"},
            total_first=True,
        )
        sep = bound["sep"]
        timespec = bound["timespec"]
        _check_sep(sep)
        if not isinstance(timespec, str):
            raise TypeError(
                f"isoformat() argument 'timespec' must be str, not {_arg_name(timespec)}"
            )
        text = (
            self.date().isoformat()
            + sep
            + _iso_time(self._hour, self._minute, self._second, self._microsecond, timespec)
        )
        offset = self._offset_seconds()
        if offset is not None:
            text += _format_offset_colon(offset)
        return text

    def __str__(self) -> str:
        return self.isoformat(" ")

    def __repr__(self) -> str:
        year, month, day = self._ymd()
        parts = [str(year), str(month), str(day), str(self._hour), str(self._minute)]
        if self._second or self._microsecond:
            parts.append(str(self._second))
        if self._microsecond:
            parts.append(str(self._microsecond))
        if self._tzinfo is not None:
            parts.append(f"tzinfo={self._tzinfo!r}")
        return f"datetime.datetime({', '.join(parts)})"

    def __format__(self, spec: str) -> str:
        if not spec:
            return str(self)
        return _format_wall(self._wall_fields(), spec)

    def timetuple_fields(self) -> dict[str, Any]:
        fields = dict(self._wall_fields())
        fields["zone"] = None
        fields["isdst"] = -1
        return fields

    def _wall_fields(self) -> dict[str, Any]:
        year, month, day = self._ymd()
        offset = self._offset_seconds()
        return {
            "year": year,
            "month": month,
            "day": day,
            "hour": self._hour,
            "minute": self._minute,
            "second": self._second,
            "microsecond": self._microsecond,
            "weekday": (self._ordinal - 1) % 7,
            "yday": _day_of_year(year, month, day),
            "isdst": -1 if self._tzinfo is None else (0 if self.dst() is None else 1),
            "offset": offset,
            "zone": None if self._tzinfo is None else self._tzinfo.tzname(None),
        }

    def strftime(self, *args: Any, **kwargs: Any) -> str:
        return _format_wall(_strftime_fields(self), _strftime_argument(args, kwargs))

    def ctime(self, *args: Any, **kwargs: Any) -> str:
        _no_args("datetime.ctime", args, kwargs)
        year, month, day = self._ymd()
        return _format_ctime(year, month, day, self._hour, self._minute, self._second)

    def date(self, *args: Any, **kwargs: Any) -> _Date:
        _no_args("datetime.date", args, kwargs)
        return _Date._from_ordinal(self._ordinal)

    def time(self, *args: Any, **kwargs: Any) -> _Time:
        _no_args("datetime.time", args, kwargs)
        return _make_time(self._hour, self._minute, self._second, self._microsecond, None, 0)

    def timetz(self, *args: Any, **kwargs: Any) -> _Time:
        _no_args("datetime.timetz", args, kwargs)
        return _make_time(
            self._hour, self._minute, self._second, self._microsecond, self._tzinfo, 0
        )

    def utcoffset(self, *args: Any, **kwargs: Any) -> Any:
        _no_args("datetime.utcoffset", args, kwargs)
        if self._tzinfo is None:
            return None
        return self._tzinfo.utcoffset(None)

    def tzname(self, *args: Any, **kwargs: Any) -> Any:
        _no_args("datetime.tzname", args, kwargs)
        if self._tzinfo is None:
            return None
        return self._tzinfo.tzname(None)

    def dst(self, *args: Any, **kwargs: Any) -> Any:
        _no_args("datetime.dst", args, kwargs)
        return None

    def timestamp(self, *args: Any, **kwargs: Any) -> float:
        _no_args("datetime.timestamp", args, kwargs)
        if self._tzinfo is None:
            _probe_timestamp_range(self)
            return _local_epoch_us(self) / _US_PER_SECOND
        return self._key() / _US_PER_SECOND

    def astimezone(self, *args: Any, **kwargs: Any) -> _DateTime:
        target = _bind_c_method("astimezone", args, kwargs)[0]
        _check_tzinfo("astimezone", target)
        if self._tzinfo is None:
            _probe_astimezone_range(self._ordinal)
            absolute = _local_epoch_us(self)
        else:
            absolute = self._key()
            days = absolute // _US_PER_DAY + _EPOCH_ORDINAL
            if days < 1 or days > _MAXORDINAL:
                raise OverflowError("date value out of range")
        if target is None:
            target = _session_zone(absolute)
        shift = target._offset_seconds() * _US_PER_SECOND
        days, rest = divmod(absolute + shift, _US_PER_DAY)
        hour, rest = divmod(rest, 3600 * _US_PER_SECOND)
        minute, rest = divmod(rest, 60 * _US_PER_SECOND)
        second, microsecond = divmod(rest, _US_PER_SECOND)
        return _DateTime._build(days + _EPOCH_ORDINAL, hour, minute, second, microsecond, target)

    def _naive_key(self) -> int:
        seconds = (
            (self._ordinal - _EPOCH_ORDINAL) * _SECONDS_PER_DAY
            + self._hour * 3600
            + self._minute * 60
            + self._second
        )
        return seconds * _US_PER_SECOND + self._microsecond

    def timetuple(self, *args: Any, **kwargs: Any) -> _StructTime:
        _no_args("datetime.timetuple", args, kwargs)
        return _struct_time_from_wall(self.timetuple_fields())

    def utctimetuple(self, *args: Any, **kwargs: Any) -> _StructTime:
        _no_args("datetime.utctimetuple", args, kwargs)
        utc = self.astimezone(_TimeZone.utc) if self._tzinfo is not None else self
        fields = utc._wall_fields()
        fields["isdst"] = 0
        return _struct_time_from_wall(fields)

    def replace(self, *args: Any, **kwargs: Any) -> _DateTime:
        bound = _bind(
            "replace",
            args,
            kwargs,
            ("year", "month", "day", "hour", "minute", "second", "microsecond", "tzinfo"),
            {
                "year": self.year,
                "month": self.month,
                "day": self.day,
                "hour": self._hour,
                "minute": self._minute,
                "second": self._second,
                "microsecond": self._microsecond,
                "tzinfo": self._tzinfo,
            },
            kwonly={"fold": _MISSING},
        )
        year = _as_component("int", bound["year"])
        month = _as_component("int", bound["month"])
        day = _as_component("int", bound["day"])
        hour = _as_component("int", bound["hour"])
        minute = _as_component("int", bound["minute"])
        second = _as_component("int", bound["second"])
        microsecond = _as_component("int", bound["microsecond"])
        tzinfo = bound["tzinfo"]
        if bound["fold"] is not _MISSING:
            _check_fold(_as_component("int", bound["fold"]))
        _check_year(year)
        _check_month(month)
        _check_day(year, month, day)
        _check_tzinfo("replace", tzinfo)
        _check_time_fields(hour, minute, second, microsecond)
        return _DateTime._build(
            _ordinal_from_ymd(year, month, day), hour, minute, second, microsecond, tzinfo
        )

    def __hash__(self) -> int:
        if self._tzinfo is not None:
            return hash(self._key())
        return hash(("datetime", self._naive_key()))

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, _DateTime):
            return False if isinstance(other, _Date) else NotImplemented
        aware = self._tzinfo is not None
        if aware != (other._tzinfo is not None):
            return False
        return self._key() == other._key()

    def __ne__(self, other: Any) -> bool:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def _comparison_key(self, other: Any) -> int:
        if not isinstance(other, _DateTime):
            if isinstance(other, _Date):
                raise TypeError(f"can't compare {_class_name(self)} to {_class_name(other)}")
            raise TypeError(f"can't compare {_class_name(self)} to {_type_label(other)}")
        if (self._tzinfo is None) != (other._tzinfo is None):
            raise TypeError("can't compare offset-naive and offset-aware datetimes")
        return other._key()

    def __lt__(self, other: Any) -> bool:
        return self._key() < self._comparison_key(other)

    def __le__(self, other: Any) -> bool:
        return self._key() <= self._comparison_key(other)

    def __gt__(self, other: Any) -> bool:
        return self._key() > self._comparison_key(other)

    def __ge__(self, other: Any) -> bool:
        return self._key() >= self._comparison_key(other)

    def __add__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            return _DateTime._from_absolute(self, other._total_us())
        return NotImplemented

    def __radd__(self, other: Any) -> Any:
        return self.__add__(other)

    def __sub__(self, other: Any) -> Any:
        if isinstance(other, _Delta):
            return _DateTime._from_absolute(self, -other._total_us())
        if isinstance(other, _DateTime):
            if (self._tzinfo is None) != (other._tzinfo is None):
                raise TypeError("can't subtract offset-naive and offset-aware datetimes")
            return _Delta._from_us(self._key() - other._key())
        return NotImplemented

    # -- class methods

    @classmethod
    def today(cls, *args: Any, **kwargs: Any) -> _DateTime:
        _no_args("datetime.today", args, kwargs)
        return cls.now()

    @classmethod
    def now(cls, *args: Any, **kwargs: Any) -> _DateTime:
        bound = _bind("now", args, kwargs, ("tz",), {"tz": None}, total_first=True)
        return _datetime_from_timestamp(_epoch_seconds(), bound["tz"], name="now")

    @classmethod
    def utcnow(cls, *args: Any, **kwargs: Any) -> _DateTime:
        _no_args("datetime.utcnow", args, kwargs)
        return _datetime_from_timestamp(_epoch_seconds(), None, name="utcnow", utc=True)

    @classmethod
    def fromtimestamp(cls, *args: Any, **kwargs: Any) -> _DateTime:
        bound = _bind(
            "fromtimestamp", args, kwargs, ("timestamp", "tz"), {"tz": None}, total_first=True
        )
        return _datetime_from_timestamp(bound["timestamp"], bound["tz"], name="fromtimestamp")

    @classmethod
    def utcfromtimestamp(cls, *args: Any, **kwargs: Any) -> _DateTime:
        _no_kwargs("datetime.utcfromtimestamp", kwargs)
        if len(args) != 1:
            raise TypeError(
                f"datetime.utcfromtimestamp() takes exactly one argument ({len(args)} given)"
            )
        return _datetime_from_timestamp(args[0], None, name="utcfromtimestamp", utc=True)

    @classmethod
    def fromisoformat(cls, *args: Any, **kwargs: Any) -> _DateTime:
        return _parse_iso_datetime(_one_argument("datetime.fromisoformat", args, kwargs))

    @classmethod
    def fromisocalendar(cls, *args: Any, **kwargs: Any) -> _DateTime:
        bound = _bind("fromisocalendar", args, kwargs, ("year", "week", "day"))
        date = _from_iso_calendar(
            _as_component("int", bound["year"]),
            _as_component("int", bound["week"]),
            _as_component("int", bound["day"]),
        )
        return _DateTime._build(date._ordinal, 0, 0, 0, 0, None)

    @classmethod
    def fromordinal(cls, *args: Any, **kwargs: Any) -> _DateTime:
        _one_int_argument("datetime.fromordinal", args, kwargs)
        ordinal = _as_component("int", args[0])
        if ordinal < 1:
            raise ValueError("ordinal must be >= 1")
        _Date._from_ordinal(ordinal)
        return _DateTime._build(ordinal, 0, 0, 0, 0, None)

    @classmethod
    def combine(cls, *args: Any, **kwargs: Any) -> _DateTime:
        bound = _bind("combine", args, kwargs, ("date", "time", "tzinfo"), {"tzinfo": _MISSING})
        date = bound["date"]
        clock = bound["time"]
        tzinfo = bound["tzinfo"]
        if not isinstance(date, _Date):
            raise TypeError(
                f"combine() argument 'date' must be datetime.date, not {_arg_name(date)}"
            )
        if not isinstance(clock, _Time):
            raise TypeError(
                f"combine() argument 'time' must be datetime.time, not {_arg_name(clock)}"
            )
        if tzinfo is _MISSING:
            tzinfo = clock._tzinfo
        _check_tzinfo("combine", tzinfo)
        year, month, day = date._ymd()
        return _DateTime._build(
            _ordinal_from_ymd(year, month, day),
            clock._hour,
            clock._minute,
            clock._second,
            clock._microsecond,
            tzinfo,
        )

    @classmethod
    def strptime(cls, *args: Any, **kwargs: Any) -> _DateTime:
        bound = _bind("strptime", args, kwargs, ("date_string", "format"))
        return _strptime(bound["date_string"], bound["format"])


# --- the session zone ----------------------------------------------------------------------


class _Zone:
    """One zone of the tz database, resolved through the host's IANA data.

    ``docs/limitations/datetime.md``: Monty resolves a session zone in the worker against the
    tz database under ``TZDIR``/``/usr/share/zoneinfo`` (or the copy bundled into its binary),
    so offsets, abbreviations and DST rules follow the same database CPython reads.
    ``zoneinfo`` is that lookup kernel here and the only host call besides the clocks: epoch
    seconds and wall-clock fields go in, plain ints and strings come out, and no host object
    reaches a snippet.
    """

    __slots__ = ("_info", "name")

    def __init__(self, name: str) -> None:
        import zoneinfo

        self._info = zoneinfo.ZoneInfo(name)
        self.name = name

    def at(self, epoch: int) -> tuple[int, str]:
        """The offset and abbreviation in force at the UTC instant ``epoch``."""
        import datetime as host_datetime

        when = host_datetime.datetime.fromtimestamp(epoch, tz=self._info)
        return _host_offset(when), when.tzname() or ""

    def offset_for_local(self, ordinal: int, hour: int, minute: int, second: int) -> int:
        """The offset a naive wall clock reads at, at its fold=0 reading.

        An ambiguous wall clock (a DST fold) takes its first occurrence and a skipped one (a
        gap) the offset from before the gap — CPython's ``fold=0``.
        """
        import datetime as host_datetime

        year, month, day = _ymd_from_ordinal(ordinal)
        when = host_datetime.datetime(year, month, day, hour, minute, second, tzinfo=self._info)
        return _host_offset(when)

    def constants(self, year: int) -> tuple[int, int, bool, tuple[str, str]]:
        """``time.timezone``, ``altzone``, ``daylight`` and ``tzname``, as CPython reads them.

        Standard time is the one further west, which swaps the halves in the southern
        hemisphere; the four values are read off 1 January and 1 July of ``year``.
        """
        january = self.at((_ordinal_from_ymd(year, 1, 1) - _EPOCH_ORDINAL) * _SECONDS_PER_DAY)
        july = self.at((_ordinal_from_ymd(year, 7, 1) - _EPOCH_ORDINAL) * _SECONDS_PER_DAY)
        standard, daylight_zone = (january, july) if january[0] < july[0] else (july, january)
        return (
            -standard[0],
            -daylight_zone[0],
            standard[0] != daylight_zone[0],
            (standard[1], daylight_zone[1]),
        )


def _host_offset(when: Any) -> int:
    """A zone-aware host datetime's offset in seconds; its ``tzinfo`` always answers."""
    offset = when.utcoffset()
    return 0 if offset is None else int(offset.total_seconds())


#: The largest fixed offset ``datetime.timezone`` accepts, in seconds.
_MAX_TIMEZONE_OFFSET = 86_399


class _FixedZone:
    """A ``{'offset_seconds': int, 'name': str}`` session zone: one offset, no DST rules."""

    __slots__ = ("name", "offset")

    def __init__(self, offset: int, name: str | None) -> None:
        self.offset = offset
        self.name = name if name is not None else _offset_name(offset)

    def at(self, epoch: int) -> tuple[int, str]:
        del epoch
        return self.offset, self.name

    def offset_for_local(self, ordinal: int, hour: int, minute: int, second: int) -> int:
        del ordinal, hour, minute, second
        return self.offset

    def constants(self, year: int) -> tuple[int, int, bool, tuple[str, str]]:
        del year
        return -self.offset, -self.offset, False, (self.name, self.name)


def _offset_name(offset: int) -> str:
    """``datetime.timezone``'s generated name for an offset, as ``tzname(None)`` reports it."""
    if offset == 0:
        return "UTC"
    sign = "-" if offset < 0 else "+"
    hours, rest = divmod(abs(offset), 3600)
    minutes, seconds = divmod(rest, 60)
    name = f"UTC{sign}{hours:02d}:{minutes:02d}"
    return name if not seconds else f"{name}:{seconds:02d}"


#: The zone in force for the sandbox code running on this thread; ``None`` is the default UTC.
#:
#: ``datetime`` and ``time`` read it from the value classes, which carry no interpreter, so it
#: lives on the thread. The interpreter installs its own session's zone at every entry point
#: (``Interpreter.run_module`` and each generator resume), so two sessions interleaved on one
#: thread each see the zone their checkout named.
_SESSION_ZONE = threading.local()


def _current_zone() -> Any:
    return getattr(_SESSION_ZONE, "zone", None)


def resolve_session_zone(value: Any) -> Any:
    """Validate a checkout's ``timezone`` argument, as ``datetime.md`` promises it is refused.

    The result is what ``Interpreter.session_zone`` carries: ``None`` for UTC (the default), an
    IANA name, or an ``(offset_seconds, name)`` pair for a fixed offset.
    """
    if value is None or value == "utc" or value == "UTC":
        return None
    if isinstance(value, str):
        try:
            import zoneinfo

            zoneinfo.ZoneInfo(value)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value
    if isinstance(value, dict):
        offset = value.get("offset_seconds")
        name = value.get("name")
        if not isinstance(offset, int) or isinstance(offset, bool):
            raise TypeError("timezone offset_seconds must be an int")
        if name is not None and not isinstance(name, str):
            raise TypeError("timezone name must be a str")
        if not -_MAX_TIMEZONE_OFFSET <= offset <= _MAX_TIMEZONE_OFFSET:
            raise ValueError(
                f"timezone offset_seconds must be within {-_MAX_TIMEZONE_OFFSET}..="
                f"{_MAX_TIMEZONE_OFFSET}, got {offset}"
            )
        extra = set(value) - {"offset_seconds", "name"}
        if extra:
            raise TypeError(f"timezone has no key {sorted(extra)[0]!r}")
        return (offset, name)
    raise TypeError(
        "timezone must be 'utc', an IANA zone name or {'offset_seconds': int, 'name': str}"
    )


#: Resolved zones, keyed by the checkout's setting, so each session resolves the database once.
_ZONE_CACHE: dict[Any, Any] = {}


def _zone_for(spec: Any) -> Any:
    if spec is None:
        return None
    if spec in _ZONE_CACHE:
        return _ZONE_CACHE[spec]
    zone = _FixedZone(*spec) if isinstance(spec, tuple) else _Zone(spec)
    _ZONE_CACHE[spec] = zone
    return zone


def _install_session_zone(interp: Any) -> None:
    """Put the session's ``timezone`` setting in force for the thread about to run its code."""
    spec = getattr(interp, "session_zone", None)
    _SESSION_ZONE.zone = _zone_for(spec)


def _adopt_session_zone(interp: Any) -> None:
    """Install the zone now, and again at every later entry point the interpreter runs."""
    interp.session_zone_installer = _install_session_zone
    _install_session_zone(interp)


def _local_offset(ordinal: int, hour: int, minute: int, second: int) -> int:
    """The session zone's offset for a naive wall clock, or 0 in the default UTC."""
    zone = _current_zone()
    if zone is None:
        return 0
    return zone.offset_for_local(ordinal, hour, minute, second)


def _instant_offset(epoch: int) -> int:
    """The session zone's offset at the UTC instant ``epoch``, or 0 in the default UTC."""
    zone = _current_zone()
    return 0 if zone is None else zone.at(epoch)[0]


def _zone_names() -> tuple[str, ...]:
    """The ``%Z`` names ``strptime`` accepts: UTC, GMT and the session zone's own."""
    zone = _current_zone()
    if zone is None:
        return _ZONE_NAMES
    year = _ymd_from_ordinal(_epoch_seconds() // _SECONDS_PER_DAY + _EPOCH_ORDINAL)[0]
    standard, daylight_zone = zone.constants(year)[3]
    return (*_ZONE_NAMES, standard, daylight_zone)


def _session_zone(absolute_us: int) -> _TimeZone:
    """The session zone as the ``timezone`` a value is attached to at ``absolute_us``."""
    zone = _current_zone()
    if zone is None:
        return _UTC_SESSION
    offset, name = zone.at(absolute_us // _US_PER_SECOND)
    return _TimeZone(_Delta._from_us(offset * _US_PER_SECOND), name)


def _year_error(year: int) -> ValueError:
    return ValueError(f"year must be in 1..9999, not {year}")


def _local_epoch_us(when: _DateTime) -> int:
    """The UTC instant a naive value's wall clock names in the session zone."""
    offset = _local_offset(when._ordinal, when._hour, when._minute, when._second)
    return when._naive_key() - offset * _US_PER_SECOND


def _probe_timestamp_range(when: _DateTime) -> None:
    """``datetime.timestamp()``'s range probes for a naive value."""
    offset = _local_offset(when._ordinal, when._hour, when._minute, when._second)
    if when._ordinal == 1:
        raise _year_error(0)
    shifted = _ymd_from_ordinal(when._ordinal - offset // _SECONDS_PER_DAY)
    if shifted[0] < _MINYEAR or shifted[0] > _MAXYEAR:
        raise _year_error(shifted[0])


def _probe_astimezone_range(ordinal: int) -> None:
    """``datetime.astimezone()``'s probes for a naive value, which ignore the offset."""
    if ordinal == 1:
        raise _year_error(0)
    if ordinal == _MAXORDINAL:
        raise _year_error(_MAXYEAR + 1)


# --- the clock -----------------------------------------------------------------------------


def _epoch_seconds() -> int:
    return _host_time.time_ns() // 1_000_000_000


def _epoch_us() -> int:
    return _host_time.time_ns() // 1000


def _today_ordinal() -> int:
    seconds = _epoch_seconds()
    return (
        seconds + _instant_offset(_clamp_to_civil(seconds))
    ) // _SECONDS_PER_DAY + _EPOCH_ORDINAL


def _epoch_of_number(value: Any) -> int:
    """The whole seconds of a clock argument, floored as ``gmtime`` floors them."""
    if isinstance(value, float):
        return int(value // 1)
    return int(value)


def _naive_from_timestamp(value: Any) -> tuple[int, int, int, int, int, int]:
    value = _clock_value(value)
    if isinstance(value, bool):
        seconds = int(value)
    elif isinstance(value, int):
        seconds = value
    elif isinstance(value, float):
        seconds = int(value // 1)
        micro = round((value - seconds) * _US_PER_SECOND)
        if micro >= _US_PER_SECOND:
            seconds += 1
            micro -= _US_PER_SECOND
    else:
        raise TypeError(f"fromtimestamp() argument must be a number, not {_type_label(value)}")
    ordinal = seconds // _SECONDS_PER_DAY + _EPOCH_ORDINAL
    if ordinal < 1 or ordinal > _MAXORDINAL:
        raise _beyond_civil_range(seconds)
    rest = seconds % _SECONDS_PER_DAY
    hour, rest = divmod(rest, 3600)
    minute, rest = divmod(rest, 60)
    microsecond = micro if isinstance(value, float) else 0
    return ordinal, hour, minute, rest, microsecond, 0


def _datetime_from_timestamp(
    value: Any, tzinfo: Any, *, name: str, utc: bool = False
) -> _DateTime:
    value = _clock_value(value)
    _check_tzinfo("fromtimestamp", tzinfo)
    value = _real_number(value)
    _check_tzinfo(name, tzinfo)
    if isinstance(value, float):
        if value != value:
            raise ValueError("cannot convert float NaN to integer")
        if value in (float("inf"), float("-inf")):
            raise OverflowError("cannot convert float infinity to integer")
        whole = int(value // 1)
        fraction = round((value - whole) * _US_PER_SECOND)
        if fraction >= _US_PER_SECOND:
            whole += 1
            fraction -= _US_PER_SECOND
        total_us = whole * _US_PER_SECOND + fraction
    elif isinstance(value, int):
        total_us = value * _US_PER_SECOND
    else:
        raise TypeError(f"{name}() argument must be a number, not {_type_label(value)}")
    utc_ordinal = total_us // _US_PER_DAY + _EPOCH_ORDINAL
    if utc_ordinal < 1 or utc_ordinal > _MAXORDINAL:
        raise _beyond_civil_range(total_us // _US_PER_SECOND)
    if tzinfo is not None:
        return _wall_at_offset(total_us, tzinfo._offset_seconds(), tzinfo, strict=True)
    if utc:
        return _wall_at_offset(total_us, 0, None, strict=False)
    seconds = total_us // _US_PER_SECOND
    offset = _instant_offset(_clamp_to_civil(seconds))
    wall = _wall_at_offset(total_us, offset, None, strict=False)
    # CPython probes a day earlier to detect a DST fold, which can raise at year 1.
    _wall_at_offset(total_us - _US_PER_DAY, offset, None, strict=False)
    return wall


def _clamp_to_civil(seconds: int) -> int:
    """``seconds`` clamped into years 1..9999, so a zone lookup always resolves.

    ``docs/limitations/datetime.md``: a named zone's rules are looked up at the instant, and
    an instant outside the civil range only reaches the rules through its nearest end.
    """
    low = (_ordinal_from_ymd(_MINYEAR, 1, 1) - _EPOCH_ORDINAL) * _SECONDS_PER_DAY
    high = (_ordinal_from_ymd(_MAXYEAR, 12, 31) + 1 - _EPOCH_ORDINAL) * _SECONDS_PER_DAY - 1
    return min(max(seconds, low), high)


def _wall_at_offset(total_us: int, offset: int, tzinfo: Any, *, strict: bool) -> _DateTime:
    """The wall clock ``offset`` seconds east of the instant, as CPython builds it.

    With an explicit ``tzinfo`` the shifted value is ``fromutc()``'s, so leaving the range is
    an overflow; a naive value's shifted days raise the year error the civil range uses.
    """
    days, rest = divmod(total_us + offset * _US_PER_SECOND, _US_PER_DAY)
    ordinal = days + _EPOCH_ORDINAL
    if ordinal < 1 or ordinal > _MAXORDINAL:
        if strict:
            raise OverflowError("date value out of range")
        raise _year_error(_ymd_from_ordinal(ordinal)[0])
    hour, rest = divmod(rest, 3600 * _US_PER_SECOND)
    minute, rest = divmod(rest, 60 * _US_PER_SECOND)
    second, microsecond = divmod(rest, _US_PER_SECOND)
    return _DateTime._build(ordinal, hour, minute, second, microsecond, tzinfo)


def _real_number(value: Any) -> Any:
    """A clock argument as an ``int``/``float``, with CPython's wordings."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        if value > _INT64_MAX or value < _INT64_MIN:
            raise OverflowError("timestamp out of range for platform time_t")
        return value
    if isinstance(value, float):
        if value != value:
            raise ValueError("Invalid value NaN (not a number)")
        if value in (float("inf"), float("-inf")) or abs(value) >= 2.0**63:
            raise OverflowError("timestamp out of range for platform time_t")
        return value
    raise TypeError(f"must be real number, not {_type_label(value)}")


def _beyond_civil_range(seconds: int) -> Exception:
    """The error an instant outside years 1..9999 raises.

    ``datetime.md``: CPython's ``localtime()`` still holds the year while ``year - 1900``
    fits a C ``int``, where it raises the year error; past that the C ``time_t`` overflow
    escapes instead.
    """
    year = _ymd_from_ordinal(seconds // _SECONDS_PER_DAY + _EPOCH_ORDINAL)[0]
    if -_C_INT_MAX - 1 <= year - 1900 <= _C_INT_MAX:
        return _year_error(year)
    return OverflowError("timestamp out of range for platform time_t")


def _clock_value(value: Any) -> Any:
    """Resolve a sandbox number's ``__float__``/``__index__`` so the clock can read it."""
    from pymonty.rt.classes import SandboxInstance

    if not isinstance(value, SandboxInstance):
        return value
    for dunder in ("__float__", "__index__"):
        found, method = value.cls.lookup(dunder)
        if found:
            return _clock_value(value.cls.interp.call(method, (value,), {}, None))
    raise TypeError(f"must be real number, not {value.cls.name}")


def _check_clock_argument(name: str, value: Any) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        return
    raise TypeError(f"{name}() argument must be a number, not {_type_label(value)}")


# --- vendored: CPython `Lib/token.py`, as the reference ships it ----------------------------

"""Token constants."""
# Auto-generated by Tools/build/generate_token.py

__all__ = ["tok_name", "ISTERMINAL", "ISNONTERMINAL", "ISEOF", "EXACT_TOKEN_TYPES"]  # noqa: RUF022

ENDMARKER = 0
NAME = 1
NUMBER = 2
STRING = 3
NEWLINE = 4
INDENT = 5
DEDENT = 6
LPAR = 7
RPAR = 8
LSQB = 9
RSQB = 10
COLON = 11
COMMA = 12
SEMI = 13
PLUS = 14
MINUS = 15
STAR = 16
SLASH = 17
VBAR = 18
AMPER = 19
LESS = 20
GREATER = 21
EQUAL = 22
DOT = 23
PERCENT = 24
LBRACE = 25
RBRACE = 26
EQEQUAL = 27
NOTEQUAL = 28
LESSEQUAL = 29
GREATEREQUAL = 30
TILDE = 31
CIRCUMFLEX = 32
LEFTSHIFT = 33
RIGHTSHIFT = 34
DOUBLESTAR = 35
PLUSEQUAL = 36
MINEQUAL = 37
STAREQUAL = 38
SLASHEQUAL = 39
PERCENTEQUAL = 40
AMPEREQUAL = 41
VBAREQUAL = 42
CIRCUMFLEXEQUAL = 43
LEFTSHIFTEQUAL = 44
RIGHTSHIFTEQUAL = 45
DOUBLESTAREQUAL = 46
DOUBLESLASH = 47
DOUBLESLASHEQUAL = 48
AT = 49
ATEQUAL = 50
RARROW = 51
ELLIPSIS = 52
COLONEQUAL = 53
EXCLAMATION = 54
OP = 55
TYPE_IGNORE = 56
TYPE_COMMENT = 57
SOFT_KEYWORD = 58
FSTRING_START = 59
FSTRING_MIDDLE = 60
FSTRING_END = 61
TSTRING_START = 62
TSTRING_MIDDLE = 63
TSTRING_END = 64
COMMENT = 65
NL = 66
# These aren't used by the C tokenizer but are needed for tokenize.py
ERRORTOKEN = 67
ENCODING = 68
N_TOKENS = 69
# Special definitions for cooperation with parser
NT_OFFSET = 256

tok_name = {
    value: name
    for name, value in locals().items()
    if isinstance(value, int) and not name.startswith("_")
}
__all__.extend(tok_name.values())

EXACT_TOKEN_TYPES = {
    "!": EXCLAMATION,
    "!=": NOTEQUAL,
    "%": PERCENT,
    "%=": PERCENTEQUAL,
    "&": AMPER,
    "&=": AMPEREQUAL,
    "(": LPAR,
    ")": RPAR,
    "*": STAR,
    "**": DOUBLESTAR,
    "**=": DOUBLESTAREQUAL,
    "*=": STAREQUAL,
    "+": PLUS,
    "+=": PLUSEQUAL,
    ",": COMMA,
    "-": MINUS,
    "-=": MINEQUAL,
    "->": RARROW,
    ".": DOT,
    "...": ELLIPSIS,
    "/": SLASH,
    "//": DOUBLESLASH,
    "//=": DOUBLESLASHEQUAL,
    "/=": SLASHEQUAL,
    ":": COLON,
    ":=": COLONEQUAL,
    ";": SEMI,
    "<": LESS,
    "<<": LEFTSHIFT,
    "<<=": LEFTSHIFTEQUAL,
    "<=": LESSEQUAL,
    "=": EQUAL,
    "==": EQEQUAL,
    ">": GREATER,
    ">=": GREATEREQUAL,
    ">>": RIGHTSHIFT,
    ">>=": RIGHTSHIFTEQUAL,
    "@": AT,
    "@=": ATEQUAL,
    "[": LSQB,
    "]": RSQB,
    "^": CIRCUMFLEX,
    "^=": CIRCUMFLEXEQUAL,
    "{": LBRACE,
    "|": VBAR,
    "|=": VBAREQUAL,
    "}": RBRACE,
    "~": TILDE,
}


def ISTERMINAL(x: int) -> bool:
    return x < NT_OFFSET


def ISNONTERMINAL(x: int) -> bool:
    return x >= NT_OFFSET


def ISEOF(x: int) -> bool:
    return x == ENDMARKER


# --- vendored: CPython `Lib/stat.py`, as the reference ships it -----------------------------

"""Constants/functions for interpreting results of os.stat() and os.lstat().

Suggested usage: from stat import *
"""

# Indices for stat struct members in the tuple returned by os.stat()

ST_MODE = 0
ST_INO = 1
ST_DEV = 2
ST_NLINK = 3
ST_UID = 4
ST_GID = 5
ST_SIZE = 6
ST_ATIME = 7
ST_MTIME = 8
ST_CTIME = 9

# Extract bits from the mode


def S_IMODE(mode):
    """Return the portion of the file's mode that can be set by
    os.chmod().
    """
    return mode & 0o7777


def S_IFMT(mode):
    """Return the portion of the file's mode that describes the
    file type.
    """
    return mode & 0o170000


# Constants used as S_IFMT() for various file types
# (not all are implemented on all systems)

S_IFDIR = 0o040000  # directory
S_IFCHR = 0o020000  # character device
S_IFBLK = 0o060000  # block device
S_IFREG = 0o100000  # regular file
S_IFIFO = 0o010000  # fifo (named pipe)
S_IFLNK = 0o120000  # symbolic link
S_IFSOCK = 0o140000  # socket file
# Fallbacks for uncommon platform-specific constants
S_IFDOOR = 0
S_IFPORT = 0
S_IFWHT = 0

# Functions to test for each file type


def S_ISDIR(mode):
    """Return True if mode is from a directory."""
    return S_IFMT(mode) == S_IFDIR


def S_ISCHR(mode):
    """Return True if mode is from a character special device file."""
    return S_IFMT(mode) == S_IFCHR


def S_ISBLK(mode):
    """Return True if mode is from a block special device file."""
    return S_IFMT(mode) == S_IFBLK


def S_ISREG(mode):
    """Return True if mode is from a regular file."""
    return S_IFMT(mode) == S_IFREG


def S_ISFIFO(mode):
    """Return True if mode is from a FIFO (named pipe)."""
    return S_IFMT(mode) == S_IFIFO


def S_ISLNK(mode):
    """Return True if mode is from a symbolic link."""
    return S_IFMT(mode) == S_IFLNK


def S_ISSOCK(mode):
    """Return True if mode is from a socket."""
    return S_IFMT(mode) == S_IFSOCK


def S_ISDOOR(mode):
    """Return True if mode is from a door."""
    return False


def S_ISPORT(mode):
    """Return True if mode is from an event port."""
    return False


def S_ISWHT(mode):
    """Return True if mode is from a whiteout."""
    return False


# Names for permission bits

S_ISUID = 0o4000  # set UID bit
S_ISGID = 0o2000  # set GID bit
S_ENFMT = S_ISGID  # file locking enforcement
S_ISVTX = 0o1000  # sticky bit
S_IREAD = 0o0400  # Unix V7 synonym for S_IRUSR
S_IWRITE = 0o0200  # Unix V7 synonym for S_IWUSR
S_IEXEC = 0o0100  # Unix V7 synonym for S_IXUSR
S_IRWXU = 0o0700  # mask for owner permissions
S_IRUSR = 0o0400  # read by owner
S_IWUSR = 0o0200  # write by owner
S_IXUSR = 0o0100  # execute by owner
S_IRWXG = 0o0070  # mask for group permissions
S_IRGRP = 0o0040  # read by group
S_IWGRP = 0o0020  # write by group
S_IXGRP = 0o0010  # execute by group
S_IRWXO = 0o0007  # mask for others (not in group) permissions
S_IROTH = 0o0004  # read by others
S_IWOTH = 0o0002  # write by others
S_IXOTH = 0o0001  # execute by others

# Names for file flags
UF_SETTABLE = 0x0000FFFF  # owner settable flags
UF_NODUMP = 0x00000001  # do not dump file
UF_IMMUTABLE = 0x00000002  # file may not be changed
UF_APPEND = 0x00000004  # file may only be appended to
UF_OPAQUE = 0x00000008  # directory is opaque when viewed through a union stack
UF_NOUNLINK = 0x00000010  # file may not be renamed or deleted
UF_COMPRESSED = 0x00000020  # macOS: file is compressed
UF_TRACKED = 0x00000040  # macOS: used for handling document IDs
UF_DATAVAULT = 0x00000080  # macOS: entitlement needed for I/O
UF_HIDDEN = 0x00008000  # macOS: file should not be displayed
SF_SETTABLE = 0xFFFF0000  # superuser settable flags
SF_ARCHIVED = 0x00010000  # file may be archived
SF_IMMUTABLE = 0x00020000  # file may not be changed
SF_APPEND = 0x00040000  # file may only be appended to
SF_RESTRICTED = 0x00080000  # macOS: entitlement needed for writing
SF_NOUNLINK = 0x00100000  # file may not be renamed or deleted
SF_SNAPSHOT = 0x00200000  # file is a snapshot file
SF_FIRMLINK = 0x00800000  # macOS: file is a firmlink
SF_DATALESS = 0x40000000  # macOS: file is a dataless object


_filemode_table = (
    # File type chars according to:
    # http://en.wikibooks.org/wiki/C_Programming/POSIX_Reference/sys/stat.h
    (
        (S_IFLNK, "l"),
        (S_IFSOCK, "s"),  # Must appear before IFREG and IFDIR as IFSOCK == IFREG | IFDIR
        (S_IFREG, "-"),
        (S_IFBLK, "b"),
        (S_IFDIR, "d"),
        (S_IFCHR, "c"),
        (S_IFIFO, "p"),
    ),
    ((S_IRUSR, "r"),),
    ((S_IWUSR, "w"),),
    ((S_IXUSR | S_ISUID, "s"), (S_ISUID, "S"), (S_IXUSR, "x")),
    ((S_IRGRP, "r"),),
    ((S_IWGRP, "w"),),
    ((S_IXGRP | S_ISGID, "s"), (S_ISGID, "S"), (S_IXGRP, "x")),
    ((S_IROTH, "r"),),
    ((S_IWOTH, "w"),),
    ((S_IXOTH | S_ISVTX, "t"), (S_ISVTX, "T"), (S_IXOTH, "x")),
)


def filemode(mode):
    """Convert a file's mode to a string of the form '-rwxrwxrwx'."""
    perm = []
    for index, table in enumerate(_filemode_table):
        for bit, char in table:
            if index == 0:
                if S_IFMT(mode) == bit:
                    perm.append(char)
                    break
            else:
                if mode & bit == bit:
                    perm.append(char)
                    break
        else:
            if index == 0:
                # Unknown filetype
                perm.append("?")
            else:
                perm.append("-")
    return "".join(perm)


# Windows FILE_ATTRIBUTE constants for interpreting os.stat()'s
# "st_file_attributes" member

FILE_ATTRIBUTE_ARCHIVE = 32
FILE_ATTRIBUTE_COMPRESSED = 2048
FILE_ATTRIBUTE_DEVICE = 64
FILE_ATTRIBUTE_DIRECTORY = 16
FILE_ATTRIBUTE_ENCRYPTED = 16384
FILE_ATTRIBUTE_HIDDEN = 2
FILE_ATTRIBUTE_INTEGRITY_STREAM = 32768
FILE_ATTRIBUTE_NORMAL = 128
FILE_ATTRIBUTE_NOT_CONTENT_INDEXED = 8192
FILE_ATTRIBUTE_NO_SCRUB_DATA = 131072
FILE_ATTRIBUTE_OFFLINE = 4096
FILE_ATTRIBUTE_READONLY = 1
FILE_ATTRIBUTE_REPARSE_POINT = 1024
FILE_ATTRIBUTE_SPARSE_FILE = 512
FILE_ATTRIBUTE_SYSTEM = 4
FILE_ATTRIBUTE_TEMPORARY = 256
FILE_ATTRIBUTE_VIRTUAL = 65536


# Linux STATX_ATTR constants for interpreting os.statx()'s
# "stx_attributes" and "stx_attributes_mask" members

STATX_ATTR_COMPRESSED = 0x00000004
STATX_ATTR_IMMUTABLE = 0x00000010
STATX_ATTR_APPEND = 0x00000020
STATX_ATTR_NODUMP = 0x00000040
STATX_ATTR_ENCRYPTED = 0x00000800
STATX_ATTR_AUTOMOUNT = 0x00001000
STATX_ATTR_MOUNT_ROOT = 0x00002000
STATX_ATTR_VERITY = 0x00100000
STATX_ATTR_DAX = 0x00200000
STATX_ATTR_WRITE_ATOMIC = 0x00400000


# --- errno: the Linux asm-generic table, in CPython 3.14 registration order -------------

_ERRNO_CODES: tuple[tuple[str, int], ...] = (
    ("ENODEV", 19),
    ("ENOCSI", 50),
    ("EHOSTUNREACH", 113),
    ("ENOMSG", 42),
    ("EUCLEAN", 117),
    ("EL2NSYNC", 45),
    ("EL2HLT", 51),
    ("ENODATA", 61),
    ("ENOTBLK", 15),
    ("ENOSYS", 38),
    ("EPIPE", 32),
    ("EINVAL", 22),
    ("EOVERFLOW", 75),
    ("EADV", 68),
    ("EINTR", 4),
    ("EUSERS", 87),
    ("ENOTEMPTY", 39),
    ("ENOBUFS", 105),
    ("EPROTO", 71),
    ("EREMOTE", 66),
    ("ENAVAIL", 119),
    ("ECHILD", 10),
    ("ELOOP", 40),
    ("EXDEV", 18),
    ("E2BIG", 7),
    ("ESRCH", 3),
    ("EMSGSIZE", 90),
    ("EAFNOSUPPORT", 97),
    ("EBADR", 53),
    ("EHOSTDOWN", 112),
    ("EPFNOSUPPORT", 96),
    ("ENOPROTOOPT", 92),
    ("EBUSY", 16),
    ("EWOULDBLOCK", 11),
    ("EBADFD", 77),
    ("EDOTDOT", 73),
    ("EISCONN", 106),
    ("ENOANO", 55),
    ("ESHUTDOWN", 108),
    ("ECHRNG", 44),
    ("ELIBBAD", 80),
    ("ENONET", 64),
    ("EBADE", 52),
    ("EBADF", 9),
    ("EMULTIHOP", 72),
    ("EIO", 5),
    ("EUNATCH", 49),
    ("EPROTOTYPE", 91),
    ("ENOSPC", 28),
    ("ENOEXEC", 8),
    ("EALREADY", 114),
    ("ENETDOWN", 100),
    ("ENOTNAM", 118),
    ("EACCES", 13),
    ("ELNRNG", 48),
    ("EILSEQ", 84),
    ("ENOTDIR", 20),
    ("ENOTUNIQ", 76),
    ("EPERM", 1),
    ("EDOM", 33),
    ("EXFULL", 54),
    ("ECONNREFUSED", 111),
    ("EISDIR", 21),
    ("EPROTONOSUPPORT", 93),
    ("EROFS", 30),
    ("EADDRNOTAVAIL", 99),
    ("EIDRM", 43),
    ("ECOMM", 70),
    ("ESRMNT", 69),
    ("EREMOTEIO", 121),
    ("EL3RST", 47),
    ("EBADMSG", 74),
    ("ENFILE", 23),
    ("ELIBMAX", 82),
    ("ESPIPE", 29),
    ("ENOLINK", 67),
    ("ENETRESET", 102),
    ("ETIMEDOUT", 110),
    ("ENOENT", 2),
    ("EEXIST", 17),
    ("EDQUOT", 122),
    ("ENOSTR", 60),
    ("EBADSLT", 57),
    ("EBADRQC", 56),
    ("ELIBACC", 79),
    ("EFAULT", 14),
    ("EFBIG", 27),
    ("EDEADLK", 35),
    ("ENOTCONN", 107),
    ("EDESTADDRREQ", 89),
    ("ELIBSCN", 81),
    ("ENOLCK", 37),
    ("EISNAM", 120),
    ("ECONNABORTED", 103),
    ("ENETUNREACH", 101),
    ("ESTALE", 116),
    ("ENOSR", 63),
    ("ENOMEM", 12),
    ("ENOTSOCK", 88),
    ("ESTRPIPE", 86),
    ("EMLINK", 31),
    ("ERANGE", 34),
    ("ELIBEXEC", 83),
    ("EL3HLT", 46),
    ("ECONNRESET", 104),
    ("EADDRINUSE", 98),
    ("EOPNOTSUPP", 95),
    ("EREMCHG", 78),
    ("EAGAIN", 11),
    ("ENAMETOOLONG", 36),
    ("ENOTTY", 25),
    ("ERESTART", 85),
    ("ESOCKTNOSUPPORT", 94),
    ("ETIME", 62),
    ("EBFONT", 59),
    ("EDEADLOCK", 35),
    ("ETOOMANYREFS", 109),
    ("EMFILE", 24),
    ("ETXTBSY", 26),
    ("EINPROGRESS", 115),
    ("ENXIO", 6),
    ("ENOPKG", 65),
    ("ENOMEDIUM", 123),
    ("EMEDIUMTYPE", 124),
    ("ECANCELED", 125),
    ("ENOKEY", 126),
    ("EHWPOISON", 133),
    ("EKEYEXPIRED", 127),
    ("EKEYREVOKED", 128),
    ("EKEYREJECTED", 129),
    ("EOWNERDEAD", 130),
    ("ENOTRECOVERABLE", 131),
    ("ERFKILL", 132),
    ("ENOTSUP", 95),
)
# --- struct_time and the shared wall-clock formatter ---------------------------------------

_STRUCT_TIME_FIELDS = (
    "tm_year",
    "tm_mon",
    "tm_mday",
    "tm_hour",
    "tm_min",
    "tm_sec",
    "tm_wday",
    "tm_yday",
    "tm_isdst",
    "tm_gmtoff",
    "tm_zone",
)


class _StructTime(tuple):
    """``time``'s eleven-item record: the nine CPython fields plus offset and zone."""

    __slots__ = ()

    def __new__(cls, values: Any) -> _StructTime:
        return tuple.__new__(cls, values)

    @property
    def tm_year(self) -> Any:
        return self[0]

    @property
    def tm_mon(self) -> Any:
        return self[1]

    @property
    def tm_mday(self) -> Any:
        return self[2]

    @property
    def tm_hour(self) -> Any:
        return self[3]

    @property
    def tm_min(self) -> Any:
        return self[4]

    @property
    def tm_sec(self) -> Any:
        return self[5]

    @property
    def tm_wday(self) -> Any:
        return self[6]

    @property
    def tm_yday(self) -> Any:
        return self[7]

    @property
    def tm_isdst(self) -> Any:
        return self[8]

    @property
    def tm_gmtoff(self) -> Any:
        return self[9]

    @property
    def tm_zone(self) -> Any:
        return self[10]

    def __repr__(self) -> str:
        inner = ", ".join(
            f"{name}={value!r}" for name, value in zip(_STRUCT_TIME_FIELDS, self, strict=False)
        )
        return f"namedtuple({inner})"


def _struct_time_from_wall(fields: dict[str, Any]) -> _StructTime:
    return _StructTime(
        (
            fields["year"],
            fields["month"],
            fields["day"],
            fields["hour"],
            fields["minute"],
            fields["second"],
            fields["weekday"],
            fields["yday"],
            fields["isdst"],
            fields["offset"],
            fields["zone"],
        )
    )


def _tuple_int(name: str, value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if not isinstance(value, int):
        raise TypeError(f"{name}: an integer is required (got type {_type_label(value)})")
    return int(value)


def _tuple_fields(values: Any, who: str, *, check_calendar: bool = True) -> dict[str, Any]:
    """Read a nine- or eleven-item time tuple, with Monty's validation of the fields it prints."""
    if not isinstance(values, tuple):
        raise TypeError("Tuple or struct_time argument required")
    if len(values) == 11:
        items = tuple(values)
    elif len(values) == 9:
        items = (*values, None, None)
    else:
        raise TypeError(f"{who}(): illegal time tuple argument")
    year = _tuple_int("year", items[0])
    if year > _C_INT_MAX:
        raise OverflowError("signed integer is greater than maximum")
    if year < -_C_INT_MAX - 1:
        raise OverflowError("signed integer is less than minimum")
    if year > _MAXYEAR or year < -_MAXYEAR:
        raise ValueError("year out of range")
    month = _tuple_int("month", items[1])
    if month < 1 or month > 12:
        raise ValueError("month out of range")
    weekday = _tuple_int("weekday", items[6])
    yday = _tuple_int("yday", items[7])
    if check_calendar:
        if weekday < -1:
            raise ValueError("day of week out of range")
        if yday < 0 or yday > 366:
            raise ValueError("day of year out of range")
    return {
        "year": year,
        "month": month,
        "day": _tuple_int("day", items[2]),
        "hour": _tuple_int("hour", items[3]),
        "minute": _tuple_int("minute", items[4]),
        "second": _tuple_int("second", items[5]),
        "weekday": weekday % 7,
        "yday": yday or 1,
        "isdst": items[8],
        "offset": items[9],
        "zone": items[10],
        "raw": True,
    }


def _format_wall(fields: dict[str, Any], fmt: str) -> str:
    out: list[str] = []
    index = 0
    size = len(fmt)
    while index < size:
        char = fmt[index]
        if char != "%":
            out.append(char)
            index += 1
            continue
        if index + 1 >= size:
            out.append("%")
            break
        at = index + 1
        flag = ""
        while at < size and fmt[at] in "-_0^#":
            flag = fmt[at]
            at += 1
        width = ""
        while at < size and fmt[at].isdigit():
            width += fmt[at]
            at += 1
        if at >= size:
            out.append(fmt[index:])
            break
        conversion = fmt[at]
        end = at + 1
        if conversion == ":" and at + 1 < size and fmt[at + 1] == "z":
            conversion = ":z"
            end = at + 2
        if flag == "#" and conversion == "z":
            raise ValueError("Invalid format string")
        rendered = _directive(conversion, flag, width, fields)
        out.append(fmt[index:end] if rendered is None else rendered)
        index = end
    return "".join(out)


def _numeric(text: str, flag: str, width: str, default_pad: str) -> str:
    del default_pad
    if flag == "-":
        return str(int(text))
    if height := int(width or 0):
        text = text.rjust(height, "0" if flag == "0" else " ")
    return text


def _directive(conversion: str, flag: str, width: str, fields: dict[str, Any]) -> str | None:
    if conversion == "%":
        return "%"
    if conversion == "n":
        return "\n"
    if conversion == "t":
        return "\t"
    if conversion == "f":
        return f"{fields['microsecond']:06d}"
    if conversion == "z":
        offset = fields["offset"]
        return "" if offset is None else _format_offset_compact(offset)
    if conversion == ":z":
        offset = fields["offset"]
        return "" if offset is None else _format_offset_colon(offset)
    if conversion == "Z":
        return fields["zone"] or ""
    if conversion == "s":
        return str(_epoch_from_wall(fields))
    weekday = fields["weekday"]
    day = fields["day"]
    if conversion == "a":
        return _DAY_NAMES[weekday][:3]
    if conversion == "A":
        return _DAY_NAMES[weekday]
    if conversion in ("b", "h"):
        return _MONTH_NAMES[fields["month"] - 1][:3]
    if conversion == "B":
        return _MONTH_NAMES[fields["month"] - 1]
    if conversion == "c":
        return (
            f"{_DAY_NAMES[weekday][:3]} {_MONTH_NAMES[fields['month'] - 1][:3]} {day:2d} "
            f"{fields['hour']:02d}:{fields['minute']:02d}:{fields['second']:02d} "
            f"{fields['year']:04d}"
        )
    if conversion == "x":
        return f"{fields['month']:02d}/{day:02d}/{fields['year'] % 100:02d}"
    if conversion == "X":
        return f"{fields['hour']:02d}:{fields['minute']:02d}:{fields['second']:02d}"
    if conversion == "D":
        return f"{fields['month']:02d}/{day:02d}/{fields['year'] % 100:02d}"
    if conversion == "F":
        return f"{fields['year']:04d}-{fields['month']:02d}-{day:02d}"
    if conversion == "R":
        return f"{fields['hour']:02d}:{fields['minute']:02d}"
    if conversion == "T":
        return f"{fields['hour']:02d}:{fields['minute']:02d}:{fields['second']:02d}"
    if conversion == "r":
        hour12 = fields["hour"] % 12 or 12
        half = "AM" if fields["hour"] < 12 else "PM"
        return f"{hour12:02d}:{fields['minute']:02d}:{fields['second']:02d} {half}"
    if conversion == "p":
        return "AM" if fields["hour"] < 12 else "PM"
    if conversion == "P":
        return "am" if fields["hour"] < 12 else "pm"
    if conversion == "Y":
        return _numeric(f"{fields['year']:04d}", flag, width, "0")
    if conversion == "y":
        return _numeric(f"{fields['year'] % 100:02d}", flag, width, "0")
    if conversion == "C":
        return _numeric(f"{fields['year'] // 100:02d}", flag, width, "0")
    if conversion == "m":
        return _numeric(f"{fields['month']:02d}", flag, width, "0")
    if conversion == "d":
        return _numeric(f"{day:02d}", flag, width, "0")
    if conversion == "e":
        return f"{day:2d}" if flag != "-" else str(day)
    if conversion == "H":
        return _numeric(f"{fields['hour']:02d}", flag, width, "0")
    if conversion == "k":
        return f"{fields['hour']:2d}" if flag != "-" else str(fields["hour"])
    if conversion == "I":
        return _numeric(f"{fields['hour'] % 12 or 12:02d}", flag, width, "0")
    if conversion == "l":
        hour12 = fields["hour"] % 12 or 12
        return f"{hour12:2d}" if flag != "-" else str(hour12)
    if conversion == "M":
        return _numeric(f"{fields['minute']:02d}", flag, width, "0")
    if conversion == "S":
        return _numeric(f"{fields['second']:02d}", flag, width, "0")
    if conversion == "j":
        return _numeric(f"{fields['yday']:03d}", flag, width, "0")
    if conversion == "w":
        return str((weekday + 1) % 7)
    if conversion == "u":
        return str(weekday + 1)
    if conversion == "U":
        return f"{(fields['yday'] + 6 - (weekday + 1) % 7) // 7:02d}"
    if conversion == "W":
        return f"{(fields['yday'] + 6 - weekday) // 7:02d}"
    if conversion in ("V", "G", "g"):
        iso_year, week, _ = _iso_week(
            fields["year"],
            fields["month"],
            min(day, _days_in_month(fields["year"], fields["month"])),
        )
        if conversion == "V":
            return f"{week:02d}"
        if conversion == "G":
            return f"{iso_year:04d}"
        return f"{iso_year % 100:02d}"
    return None


def _epoch_from_wall(fields: dict[str, Any]) -> int:
    seconds = (
        _days_from_civil(fields["year"], fields["month"], fields["day"]) * _SECONDS_PER_DAY
        + fields["hour"] * 3600
        + fields["minute"] * 60
        + fields["second"]
    )
    return seconds - (fields["offset"] or 0)


def _format_ctime(year: int, month: int, day: int, hour: int, minute: int, second: int) -> str:
    weekday = (_ordinal_from_ymd(year, month, day) - 1) % 7
    return (
        f"{_DAY_NAMES[weekday][:3]} {_MONTH_NAMES[month - 1][:3]} {day:2d} "
        f"{hour:02d}:{minute:02d}:{second:02d} {year:04d}"
    )


def _format_asctime(fields: dict[str, Any]) -> str:
    weekday = fields["weekday"]
    return (
        f"{_DAY_NAMES[weekday][:3]} {_MONTH_NAMES[fields['month'] - 1][:3]} {fields['day']:2d} "
        f"{fields['hour']:02d}:{fields['minute']:02d}:{fields['second']:02d} {fields['year']}"
    )


# --- ISO 8601 parsing ----------------------------------------------------------------------

_ISO_INVALID = "Invalid isoformat string: {!r}"


def _one_argument(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    _no_kwargs(name, kwargs)
    if len(args) != 1:
        raise TypeError(f"{name}() takes exactly one argument ({len(args)} given)")
    return args[0]


def _iso_text(argument: str, value: Any) -> str:
    if not isinstance(value, str):
        label = "None" if value is None else _type_label(value)
        raise TypeError(f"{argument}() argument must be str, not {label}")
    return value


def _parse_iso_date(text: Any) -> _Date:
    text = _iso_text("fromisoformat", text)
    body = text[1:] if text.startswith("+") else text
    parts = body.split("-")
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        year, month, day = (int(part) for part in parts)
        if len(parts[1]) == 2 and len(parts[2]) == 2:
            return _Date._from_ymd(year, month, day)
    if (
        len(parts) in (2, 3)
        and len(parts[1]) == 3
        and parts[1][0] == "W"
        and parts[1][1:].isdigit()
        and parts[0].isdigit()
    ):
        year = int(parts[0])
        week = int(parts[1][1:])
        day = 1
        if len(parts) == 3:
            if not (len(parts[2]) == 1 and parts[2].isdigit()):
                raise ValueError(_ISO_INVALID.format(text))
            day = int(parts[2])
        if year < _MINYEAR or year > _MAXYEAR:
            raise ValueError(_ISO_INVALID.format(text))
        try:
            return _from_iso_calendar(year, week, day)
        except ValueError as exc:
            if not str(exc).startswith("Invalid"):
                raise
            raise ValueError(_ISO_INVALID.format(text)) from None
    raise ValueError(_ISO_INVALID.format(text))


def _parse_iso_time(text: Any) -> _Time:
    text = _iso_text("fromisoformat", text)
    clock, offset = _split_iso_offset(text, text)
    fields = _split_iso_clock(clock)
    if fields is None:
        raise ValueError(_ISO_INVALID.format(text))
    hour, minute, second, microsecond = fields
    return _make_time(hour, minute, second, microsecond, offset, 0)


def _split_iso_offset(text: str, whole: str) -> tuple[str, _TimeZone | None]:
    if text.endswith(("Z", "z")):
        return text[:-1], _TimeZone.utc
    for index in range(len(text) - 1, 0, -1):
        char = text[index]
        if char in "+-":
            return text[:index], _parse_iso_offset(text[index:], whole)
    return text, None


def _parse_iso_offset(text: str, whole: str) -> _TimeZone:
    sign = -1 if text[0] == "-" else 1
    body = text[1:]
    if ":" in body:
        parts = body.split(":")
        if len(parts) != 2 or not all(part.isdigit() for part in parts):
            raise ValueError(_ISO_INVALID.format(whole))
        if len(parts[0]) != 2 or len(parts[1]) != 2:
            raise ValueError(_ISO_INVALID.format(whole))
        hours, minutes, seconds = int(parts[0]), int(parts[1]), 0
    else:
        if len(body) not in (2, 4):
            raise ValueError(_ISO_INVALID.format(whole))
        if len(body) == 2:
            hours, minutes, seconds = int(body), 0, 0
        else:
            if not body.isdigit():
                raise ValueError(_ISO_INVALID.format(whole))
            hours, minutes, seconds = int(body[:2]), int(body[2:4]), 0
    total = sign * (hours * 3600 + minutes * 60 + seconds)
    if abs(total) >= _SECONDS_PER_DAY:
        raise ValueError(_ISO_INVALID.format(whole))
    return _TimeZone(_Delta._from_us(total * _US_PER_SECOND))


def _split_iso_clock(text: str) -> tuple[int, int, int, int] | None:
    parts = text.split(":")
    if len(parts) not in (2, 3):
        return None
    if len(parts[0]) != 2 or len(parts[1]) != 2:
        return None
    if not parts[0].isdigit() or not parts[1].isdigit():
        return None
    hour, minute = int(parts[0]), int(parts[1])
    second = 0
    microsecond = 0
    if len(parts) == 3:
        clock = parts[2]
        if "." in clock:
            clock, fraction = clock.split(".", 1)
            if not fraction.isdigit() or len(fraction) > 6:
                return None
            microsecond = int(fraction.ljust(6, "0"))
        if len(clock) != 2 or not clock.isdigit():
            return None
        second = int(clock)
    if hour > 23 or minute > 59 or second > 59:
        return None
    return hour, minute, second, microsecond


def _parse_iso_datetime(text: Any) -> _DateTime:
    text = _iso_text("fromisoformat", text)
    body = text[1:] if text.startswith("+") else text
    separator = None
    for index, char in enumerate(body):
        if index > 0 and char in "T ":
            separator = index
            break
    if separator is None:
        date = _parse_iso_date(body)
        year, month, day = date._ymd()
        return _DateTime._build(_ordinal_from_ymd(year, month, day), 0, 0, 0, 0, None)
    date_text = body[:separator]
    rest = body[separator + 1 :]
    clock_text, offset = _split_iso_offset(rest, text)
    fields = _split_iso_clock(clock_text)
    if fields is None:
        raise ValueError(_ISO_INVALID.format(text))
    date = _parse_iso_date(date_text)
    year, month, day = date._ymd()
    hour, minute, second, microsecond = fields
    return _DateTime._build(
        _ordinal_from_ymd(year, month, day), hour, minute, second, microsecond, offset
    )


# --- strptime ------------------------------------------------------------------------------

_MONTH_ABBREVIATIONS = tuple(name[:3].lower() for name in _MONTH_NAMES)
_WEEKDAY_ABBREVIATIONS = tuple(name[:3].lower() for name in _DAY_NAMES)
#: CPython's ``_strptime`` table expands the locale and alias directives, in Monty's order.
_EXPANSIONS = {
    "c": "%a %b %e %H:%M:%S %Y",
    "D": "%m/%d/%y",
    "x": "%m/%d/%y",
    "F": "%Y-%m-%d",
    "X": "%H:%M:%S",
    "T": "%H:%M:%S",
    "r": "%I:%M:%S %p",
    "R": "%H:%M",
}
_DIRECTIVE_FLAGS = "-_0^#"
_SINGLE_DIRECTIVES = "%ABGHIMPRSTUVWXYZabcdefjklmpruwxyz"
_LOCALE_DIRECTIVES = "CHIMSdempwy"


def _directive_key(fmt: str, index: int) -> tuple[int, str]:
    """CPython's ``%[-_0^#]*[0-9]*([OE]?.?)``: the directive's end and its key.

    The key keeps the flags (``%-s`` reads ``-s``), since Monty's "bad directive" message
    quotes them, and ``%:z`` reads ``:z``.
    """
    at = index + 1
    while at < len(fmt) and (fmt[at] in _DIRECTIVE_FLAGS or fmt[at].isdigit()):
        at += 1
    if fmt.startswith(":z", at):
        return at + 2, ":z"
    modifier = 1 if at < len(fmt) and fmt[at] in "OE" else 0
    conversion = fmt[at + modifier : at + modifier + 1]
    if conversion.isspace() or not conversion:
        return at + modifier, fmt[index + 1 : at + modifier]
    return at + modifier + len(conversion), fmt[index + 1 : at + modifier + len(conversion)]


def _expand_format(fmt: str) -> str:
    """Validate every directive against CPython's table and expand the aliases."""
    out: list[str] = []
    rest = 0
    index = fmt.find("%")
    has_year = False
    has_day = False
    while index >= 0:
        out.append(fmt[rest:index])
        end, key = _directive_key(fmt, index)
        if key == "":
            raise ValueError(f"stray % in format '{fmt}'")
        if key == "%":
            out.append("%%")
        elif key == ":z":
            out.append("%q")
        elif key in _EXPANSIONS:
            out.append(_EXPANSIONS[key])
        elif len(key) == 2 and key[0] == "O" and key[1] in _LOCALE_DIRECTIVES:
            # docs/limitations/datetime.md: the ``%O`` locale forms never match.
            out.append(f"%O{key[1]}")
        elif len(key) == 1 and key in _SINGLE_DIRECTIVES:
            has_year = has_year or key in ("Y", "y", "G")
            has_day = has_day or key == "d"
            out.append(f"%{key}")
        else:
            raise ValueError(f"'{key}' is a bad directive in format '{fmt}'")
        rest = end
        index = fmt.find("%", rest)
    out.append(fmt[rest:])
    if has_day and not has_year:
        raise ValueError(
            "Day of month directive '%d' may not be used without a year directive. Parsing dates "
            "involving a day of month without a year is ambiguous and fails to parse leap day. "
            "Add a year to the input and format. See "
            "https://github.com/python/cpython/issues/70647."
        )
    return "".join(out)


def _compile_format(fmt: str) -> list[tuple[str, Any]]:
    fmt = _expand_format(fmt)
    parts: list[tuple[str, Any]] = []
    index = 0
    while index < len(fmt):
        char = fmt[index]
        if char == "%":
            end, key = _directive_key(fmt, index)
            if key == "%":
                parts.append(("lit", "%"))
            elif key == "q":
                parts.append(("dir", "q"))
            elif key.startswith("O"):
                parts.append(("locale", key))
            else:
                conversion = key.lstrip(_DIRECTIVE_FLAGS)
                parts.append(("dir", "p" if conversion == "P" else conversion))
            index = end
            continue
        if char.isspace():
            while index < len(fmt) and fmt[index].isspace():
                index += 1
            parts.append(("ws", None))
            continue
        parts.append(("lit", char))
        index += 1
    return parts


#: ``(width, low, high, single-digit-after-a-space)`` per directive, after CPython's patterns.
_NUMERIC_DIRECTIVES = {
    "Y": (4, 1, None, False),
    "y": (2, 0, None, False),
    "m": (2, 1, 12, False),
    "d": (2, 1, 31, True),
    "e": (2, 1, 31, True),
    "H": (2, 0, 23, True),
    "k": (2, 0, 23, True),
    "I": (2, 1, 12, True),
    "l": (2, 1, 12, True),
    "M": (2, 0, 59, False),
    "S": (2, 0, 61, False),
    "j": (3, 1, 366, False),
    "w": (1, 0, 6, False),
    "u": (1, 1, 7, False),
    "V": (2, 1, 53, False),
    "U": (2, 0, 53, False),
    "W": (2, 0, 53, False),
    "G": (4, 1, None, False),
    "s": (12, 0, None, False),
    "f": (6, 0, None, False),
}

_TIME_KEYS = {
    "H": "hour",
    "k": "hour",
    "I": "hour12",
    "l": "hour12",
    "M": "minute",
    "S": "second",
    "f": "microsecond",
    "m": "month",
    "d": "day",
    "e": "day",
    "Y": "year",
    "y": "year2",
    "G": "isoyear",
    "j": "yday",
    "w": "wday",
    "u": "isowday",
    "U": "week_sun",
    "W": "week_mon",
    "V": "isoweek",
    "s": "epoch",
}


def _match_format(
    parts: list[tuple[str, Any]], index: int, data: str, position: int, fields: dict[str, Any]
) -> tuple[int, dict[str, Any]] | None:
    if index == len(parts):
        return position, fields
    kind, payload = parts[index]
    if kind == "lit":
        if data.startswith(payload, position):
            return _match_format(parts, index + 1, data, position + len(payload), fields)
        return None
    if kind == "ws":
        at = position
        while at < len(data) and data[at].isspace():
            at += 1
        return _match_format(parts, index + 1, data, at, fields)
    if payload in _NUMERIC_DIRECTIVES:
        limit, low, high, spaced = _NUMERIC_DIRECTIVES[payload]
        candidates = [(width, 0) for width in range(limit, 0, -1)]
        if spaced and position < len(data) and data[position] == " ":
            candidates.append((1, 1))
        for width, skip in candidates:
            start = position + skip
            text = data[start : start + width]
            if len(text) < width or not text.isdigit():
                continue
            value = int(text)
            if high is not None and value > high:
                continue
            if value < low:
                continue
            updated = dict(fields)
            key = _TIME_KEYS[payload]
            if payload == "f":
                updated[key] = int(text.ljust(6, "0"))
            elif payload in ("I", "l"):
                updated["hour"] = value % 12 + (12 if updated.get("half") else 0)
                updated["uses12"] = True
            elif payload in ("H", "k"):
                updated["hour"] = value
                updated["uses12"] = False
            else:
                updated[key] = value
            result = _match_format(parts, index + 1, data, start + width, updated)
            if result is not None:
                return result
        return None
    if payload in ("a", "A"):
        if payload == "a":
            lowered = data[position : position + 3].lower()
            if len(lowered) == 3 and lowered in _WEEKDAY_ABBREVIATIONS:
                updated = dict(fields)
                updated["weekday_name"] = _WEEKDAY_ABBREVIATIONS.index(lowered)
                result = _match_format(parts, index + 1, data, position + 3, updated)
                if result is not None:
                    return result
            return None
        for weekday, name in enumerate(_DAY_NAMES):
            if data[position : position + len(name)].lower() == name.lower():
                updated = dict(fields)
                updated["weekday_name"] = weekday
                result = _match_format(parts, index + 1, data, position + len(name), updated)
                if result is not None:
                    return result
        return None
    if payload in ("b", "B", "h"):
        for month, name in enumerate(_MONTH_NAMES, start=1):
            lowered = data[position : position + len(name)].lower()
            if lowered == name.lower():
                updated = dict(fields)
                updated["month_name"] = month
                result = _match_format(parts, index + 1, data, position + len(name), updated)
                if result is not None:
                    return result
            abbreviation = data[position : position + 3].lower()
            if len(abbreviation) == 3 and abbreviation == name[:3].lower():
                updated = dict(fields)
                updated["month_name"] = month
                result = _match_format(parts, index + 1, data, position + 3, updated)
                if result is not None:
                    return result
        return None
    if payload == "p":
        for label, half in (("am", 0), ("pm", 1)):
            text = data[position : position + 2]
            if text.lower() == label:
                updated = dict(fields)
                updated["half"] = half
                if updated.get("uses12"):
                    updated["hour"] = updated["hour"] % 12 + (12 if half else 0)
                result = _match_format(parts, index + 1, data, position + 2, updated)
                if result is not None:
                    return result
        return None
    if payload == "Z":
        for name in _zone_names():
            if data[position : position + len(name)].lower() == name.lower():
                updated = dict(fields)
                updated["zone"] = name
                result = _match_format(parts, index + 1, data, position + len(name), updated)
                if result is not None:
                    return result
        return None
    if payload in ("z", "q"):
        candidates = _match_offset(data, position, require_colons=payload == "q")
        if any(
            data[position + length : position + length + 1] == "." for length, _, _ in candidates
        ):
            # datetime.md: a fractional ``%z`` is rejected outright rather than truncated.
            candidates = []
        for length, offset, consistent in reversed(candidates):
            updated = dict(fields)
            updated["offset"] = offset
            if payload == "q":
                updated["colon_offset"] = True
            if not consistent:
                updated["inconsistent"] = data[position : position + length]
            result = _match_format(parts, index + 1, data, position + length, updated)
            if result is not None:
                return result
        # CPython's ``%z`` is optional: unmatched offset text is left for the trailing-data check.
        return _match_format(parts, index + 1, data, position, fields)
    # Only CPython's ``%O`` locale forms reach here: docs/limitations/datetime.md says they
    # never match, since the C locale leaves the alternative digits empty.
    return None


def _match_offset(
    data: str, position: int, *, require_colons: bool = False
) -> list[tuple[int, int, bool]]:
    r"""Candidate ``(length, offset_seconds, separators agree)`` readings of a ``%z`` value.

    CPython's pattern is ``[+-]\d\d:?[0-5]\d(:?[0-5]\d)?``: the hour is bounded only by the
    timezone range, and each of the two separators is optional on its own, so ``+01:0203``
    matches here and is refused later as an inconsistent colon use.
    """
    if not require_colons and position < len(data) and data[position] == "Z":
        return [(1, 0, True)]
    if position >= len(data) or data[position] not in "+-":
        return []
    sign = -1 if data[position] == "-" else 1
    body = data[position + 1 :]
    digits = [True] * max(len(body), 1)
    for index, char in enumerate(body):
        digits[index] = char.isdigit()
    if len(body) < 4 or not (digits[0] and digits[1] and digits[3]):
        return []
    hour_colon = body[2] == ":"
    minute_start = 3 if hour_colon else 2
    if len(body) < minute_start + 2 or not digits[minute_start + 1]:
        return []
    hours = int(body[0:2])
    minutes = int(body[minute_start : minute_start + 2])
    if minutes > 59:
        return []
    if require_colons and not hour_colon:
        return []
    candidates = [(minute_start + 3, sign * (hours * 3600 + minutes * 60), True)]
    after = minute_start + 2
    if len(body) > after and body[after] in ":":
        second_colon = True
        second_start = after + 1
    else:
        second_colon = False
        second_start = after
    if (
        (not require_colons or second_colon)
        and len(body) > second_start + 1
        and digits[second_start]
        and digits[second_start + 1]
    ):
        seconds = int(body[second_start : second_start + 2])
        if seconds <= 59:
            candidates.append(
                (
                    second_start + 3,
                    sign * (hours * 3600 + minutes * 60 + seconds),
                    second_colon == hour_colon,
                )
            )
    return candidates


def _strptime_parse(text: Any, fmt: Any, *, leap_seconds: bool = False) -> dict[str, Any]:
    if not isinstance(text, str):
        raise TypeError(f"strptime() argument 1 must be str, not {_arg_name(text)}")
    if not isinstance(fmt, str):
        raise TypeError(f"strptime() argument 2 must be str, not {_arg_name(fmt)}")
    parts = _compile_format(fmt)
    result = _match_format(parts, 0, text, 0, {})
    if result is None:
        raise ValueError(f"time data {text!r} does not match format {fmt!r}")
    position, fields = result
    if position != len(text):
        if fields.get("colon_offset") and text[position] != ":":
            raise ValueError(f"Missing colon in %:z before {text[position:]!r}, got {text!r}")
        raise ValueError(f"unconverted data remains: {text[position:]}")
    if "inconsistent" in fields:
        raise ValueError(f"Inconsistent use of : in {fields['inconsistent']}")
    return _resolve_strptime(text, fmt, fields, leap_seconds=leap_seconds)


def _resolve_strptime(
    text: str, fmt: str, fields: dict[str, Any], *, leap_seconds: bool = False
) -> dict[str, Any]:
    """CPython's ``_strptime`` post-processing: missing fields, then ordinal or week dates."""
    year = fields.get("year")
    if year is None and "year2" in fields:
        year = 1900 + fields["year2"] if fields["year2"] >= 69 else 2000 + fields["year2"]
    iso_year = fields.get("isoyear")
    month = fields.get("month_name", fields.get("month", 1))
    day = fields.get("day", 1)
    hour = fields.get("hour", 0)
    minute = fields.get("minute", 0)
    second = fields.get("second", 0)
    microsecond = fields.get("microsecond", 0)
    if "epoch" in fields:
        ordinal = fields["epoch"] // _SECONDS_PER_DAY + _EPOCH_ORDINAL
        year, month, day = _ymd_from_ordinal(ordinal)
        rest = fields["epoch"] % _SECONDS_PER_DAY
        hour, rest = divmod(rest, 3600)
        minute, second = divmod(rest, 60)
    weekday = _dictated_weekday(fields)
    julian = fields.get("yday")
    leap_year_fix = False
    if year is None:
        if month == 2 and day == 29:
            # CPython reads a February 29 without a year as 1904, then reports 1900 back.
            year = 1904
            leap_year_fix = True
        else:
            year = 1900
    if julian is None and weekday is not None:
        if "week_mon" in fields or "week_sun" in fields:
            week = fields["week_mon"] if "week_mon" in fields else fields["week_sun"]
            julian = _julian_from_week(
                year, week, weekday, week_starts_monday="week_mon" in fields
            )
        elif iso_year is not None and "isoweek" in fields:
            date = _from_iso_calendar(iso_year, fields["isoweek"], weekday + 1)
            year, month, day = date._ymd()
        if julian is not None and julian <= 0:
            # A week 0 day before January 1 belongs to the previous year's last week.
            year -= 1
            julian += 366 if _is_leap(year) else 365
    if julian is None:
        ordinal = _ordinal_from_ymd(year, month, day)
    else:
        ordinal = _ordinal_from_ymd(year, 1, 1) + julian - 1
        year, month, day = _ymd_from_ordinal(ordinal)
    if year < _MINYEAR or year > _MAXYEAR:
        raise ValueError(f"year must be in 1..9999, not {year}")
    _check_month(month)
    _check_day(year, month, day)
    if second > 59 and not leap_seconds:
        raise ValueError(f"second must be in 0..59, not {second}")
    _check_time_fields(hour, minute, 0, microsecond)
    return {
        "year": 1900 if leap_year_fix else year,
        "month": month,
        "day": day,
        "hour": hour,
        "minute": minute,
        "second": second,
        "microsecond": microsecond,
        "weekday": weekday if weekday is not None else (ordinal - 1) % 7,
        "yday": _day_of_year(year, month, day),
        "offset": fields.get("offset"),
    }


def _dictated_weekday(fields: dict[str, Any]) -> int | None:
    """The weekday a ``%A``/``%a``/``%w``/``%u`` directive named, Monday as 0."""
    if "weekday_name" in fields:
        return fields["weekday_name"]
    if "wday" in fields:
        return 6 if fields["wday"] == 0 else fields["wday"] - 1
    if "isowday" in fields:
        return fields["isowday"] - 1
    return None


def _julian_from_week(year: int, week: int, weekday: int, *, week_starts_monday: bool) -> int:
    """CPython's ``_calc_julian_from_U_or_W``: the day of the year a week number names."""
    first_weekday = (_ordinal_from_ymd(year, 1, 1) - 1) % 7
    if not week_starts_monday:
        first_weekday = (first_weekday + 1) % 7
        weekday = (weekday + 1) % 7
    if week == 0:
        return 1 + weekday - first_weekday
    week_0_length = (7 - first_weekday) % 7
    return 1 + week_0_length + 7 * (week - 1) + weekday


def _strptime_time(data_string: Any, format: Any = None) -> _StructTime:
    """``time.strptime``: the default format is ``asctime``'s own."""
    if format is None:
        format = "%a %b %d %H:%M:%S %Y"
    fields = _strptime_parse(data_string, format, leap_seconds=True)
    return _StructTime(
        (
            fields["year"],
            fields["month"],
            fields["day"],
            fields["hour"],
            fields["minute"],
            fields["second"],
            fields["weekday"],
            fields["yday"],
            -1,
            None,
            None,
        )
    )


def _strptime(value: Any, fmt: Any) -> _DateTime:
    fields = _strptime_parse(value, fmt)
    offset = fields.get("offset")
    tzinfo = None if offset is None else _TimeZone(_Delta._from_us(offset * _US_PER_SECOND))
    return _DateTime._build(
        _ordinal_from_ymd(fields["year"], fields["month"], fields["day"]),
        fields["hour"],
        fields["minute"],
        fields["second"],
        fields["microsecond"],
        tzinfo,
    )


# --- method descriptors ---------------------------------------------------------------------

_INSTANCE_METHODS: dict[str, tuple[str, ...]] = {
    "datetime.date": (
        "isoformat",
        "strftime",
        "ctime",
        "replace",
        "weekday",
        "isoweekday",
        "isocalendar",
        "toordinal",
        "timetuple",
    ),
    "datetime.datetime": (
        "isoformat",
        "strftime",
        "ctime",
        "replace",
        "weekday",
        "isoweekday",
        "isocalendar",
        "toordinal",
        "timetuple",
        "utctimetuple",
        "utcoffset",
        "tzname",
        "dst",
        "timestamp",
        "astimezone",
        "date",
        "time",
        "timetz",
    ),
    "datetime.time": ("isoformat", "strftime", "replace", "utcoffset", "tzname", "dst"),
    "datetime.timedelta": ("total_seconds",),
    "datetime.timezone": ("utcoffset", "tzname", "dst"),
}


class _MethodDescriptor:
    """A stdlib class's method, read the way CPython's C descriptors read.

    ``date.replace`` reprs as ``<method 'replace' of 'datetime.date' objects>`` and takes the
    receiver as its first argument; ``date.isoformat(None)`` is CPython's
    ``descriptor 'isoformat' for 'datetime.date' objects doesn't apply to a ... object``.
    """

    __slots__ = ("__name__", "__objclass__", "__qualname__", "_cls", "_func", "_owner")

    def __init__(self, name: str, owner: str, func: Any, cls: type) -> None:
        self.__name__ = name
        self.__qualname__ = f"{owner.rsplit('.', 1)[-1]}.{name}"
        self._owner = owner
        self._func = func
        self.__objclass__ = cls
        # ``cls`` is where the method is defined: `datetime.weekday` is `date`'s, so a plain
        # date still suits it, while `datetime.isoformat` only takes a datetime.
        self._cls = cls

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        if instance is None:
            return self
        return self._func.__get__(instance, type(instance))

    def __repr__(self) -> str:
        return f"<method '{self.__name__}' of '{self._owner}' objects>"

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if not args:
            raise TypeError(f"unbound method {self.__qualname__}() needs an argument")
        receiver = args[0]
        if not isinstance(receiver, self._cls):
            raise TypeError(
                f"descriptor '{self.__name__}' for '{self._owner}' objects doesn't apply "
                f"to a '{_type_label(receiver)}' object"
            )
        return self._func(receiver, *args[1:], **kwargs)


#: ``(owner, method)`` pairs whose descriptor accepts a wider receiver than the defining class.
_ACCEPTED: dict[tuple[str, str], type] = {("datetime.datetime", "strftime"): _Date}


def _install_method_descriptors() -> None:
    classes: dict[str, type] = {
        "datetime.date": _Date,
        "datetime.datetime": _DateTime,
        "datetime.time": _Time,
        "datetime.timedelta": _Delta,
        "datetime.timezone": _TimeZone,
    }
    resolved: dict[str, dict[str, tuple[Any, type]]] = {}
    for owner, names in _INSTANCE_METHODS.items():
        cls = classes[owner]
        resolved[owner] = {}
        for name in names:
            defining = next(base for base in cls.__mro__ if name in base.__dict__)
            # CPython's `datetime.strftime` takes a date receiver too; every other datetime
            # descriptor insists on a real datetime.
            resolved[owner][name] = (getattr(cls, name), _ACCEPTED.get((owner, name), defining))
    for owner, methods in resolved.items():
        for name, (func, defining) in methods.items():
            setattr(classes[owner], name, _MethodDescriptor(name, owner, func, defining))


_install_method_descriptors()


# --- the clock constants -------------------------------------------------------------------

# CPython's operand and attribute errors name these types qualified, so the class names carry
# the module the way Monty's own types do.
_Delta.__name__ = "datetime.timedelta"
_Date.__name__ = "datetime.date"
_Time.__name__ = "datetime.time"
_DateTime.__name__ = "datetime.datetime"
_TimeZone.__name__ = "datetime.timezone"

_UTC = object.__new__(_TimeZone)
_UTC._offset = _Delta._from_us(0)
_UTC._name = None
_TimeZone.utc = _UTC
_TimeZone.min = _Constant(lambda: _TimeZone(_Delta._from_us(-86340 * _US_PER_SECOND)))
_TimeZone.max = _Constant(lambda: _TimeZone(_Delta._from_us(86340 * _US_PER_SECOND)))
_UTC_SESSION = _TimeZone(_Delta._from_us(0), "UTC")
_ZONE_NAMES = ("UTC", "GMT")

_Delta.min = _Constant(lambda: _Delta._from_us(-999999999 * _US_PER_DAY))
_Delta.max = _Constant(lambda: _Delta._from_us(999999999 * _US_PER_DAY + _US_PER_DAY - 1))
_Delta.resolution = _Constant(lambda: _Delta._from_us(1))

# --- the ``time`` module -------------------------------------------------------------------


def _no_kwargs(name: str, kwargs: dict[str, Any]) -> None:
    if kwargs:
        raise TypeError(f"{name}() takes no keyword arguments")


def _no_args(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
    if kwargs:
        raise TypeError(f"{name}() takes no keyword arguments")
    if args:
        raise TypeError(f"{name}() takes no arguments ({len(args)} given)")


def _at_most(name: str, args: tuple[Any, ...], limit: int) -> None:
    if len(args) > limit:
        raise TypeError(f"{name}() takes at most {limit} argument ({len(args)} given)")


_PYTIME_MAX = 2**63 / 1_000_000


def _number(interp: Any, value: Any, *, word: str) -> float:
    """A real number, resolving a sandbox value's ``__index__``/``__float__``."""
    if interp.is_sandbox_instance(value):
        for dunder in ("__float__", "__index__"):
            found, method = value.cls.lookup(dunder)
            if found:
                converted = interp.call(method, (value,), {}, None)
                return _number(interp, converted, word=word)
        raise TypeError(f"must be real number, not {value.cls.name}")
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, int):
        if value > 10**30 or value < -(10**30):
            raise OverflowError("timestamp out of range for C PyTime_t")
        return float(value)
    if isinstance(value, float):
        if value != value:
            raise ValueError("Invalid value NaN (not a number)")
        return value
    raise TypeError(f"must be real number, not {_type_label(value)}")


def _epoch_of(interp: Any, value: Any) -> int:
    number = _number(interp, value, word="timestamp")
    if number in (float("inf"), float("-inf")) or abs(number) > 1e18:
        raise OverflowError("timestamp out of range for platform time_t")
    return int(number // 1)


def _time_from_epoch(seconds: int) -> dict[str, Any]:
    ordinal = seconds // _SECONDS_PER_DAY + _EPOCH_ORDINAL
    if ordinal < 1 or ordinal > _MAXORDINAL:
        raise OverflowError("timestamp out of range for platform time_t")
    year, month, day = _ymd_from_ordinal(ordinal)
    rest = seconds % _SECONDS_PER_DAY
    hour, rest = divmod(rest, 3600)
    minute, second = divmod(rest, 60)
    return {
        "year": year,
        "month": month,
        "day": day,
        "hour": hour,
        "minute": minute,
        "second": second,
        "microsecond": 0,
        "weekday": (ordinal - 1) % 7,
        "yday": _day_of_year(year, month, day),
        "isdst": 0,
        "offset": 0,
        "zone": "UTC",
    }


def _time_constants() -> tuple[int, int, bool, tuple[str, str]]:
    """``time``'s zone constants: seconds west of UTC, and the two names."""
    zone = _current_zone()
    if zone is None:
        return 0, 0, False, ("UTC", "UTC")
    year = _ymd_from_ordinal(_epoch_seconds() // _SECONDS_PER_DAY + _EPOCH_ORDINAL)[0]
    west, altzone_west, daylight, names = zone.constants(year)
    return west, altzone_west, daylight, names


def _zone_half(isdst: Any) -> tuple[int, str]:
    """The session zone's daylight or standard half, chosen by ``tm_isdst``."""
    zone = _current_zone()
    if zone is None:
        return 0, "UTC"
    year = _ymd_from_ordinal(_epoch_seconds() // _SECONDS_PER_DAY + _EPOCH_ORDINAL)[0]
    west, altzone_west, _daylight, names = zone.constants(year)
    if isdst == 1:
        return -altzone_west, names[1]
    return -west, names[0]


def _local_from_epoch(seconds: int) -> dict[str, Any]:
    """One instant's session-local wall clock, as ``localtime`` reports it."""
    zone = _current_zone()
    if zone is None:
        return _time_from_epoch(seconds)
    offset, name = zone.at(_clamp_to_civil(seconds))
    fields = _time_from_epoch(seconds + offset)
    standard = zone.constants(fields["year"])[0]
    fields["isdst"] = 0 if -standard == offset else 1
    fields["offset"] = offset
    fields["zone"] = name
    return fields


def _gmtime(interp: Any, *args: Any, **kwargs: Any) -> _StructTime:
    _no_kwargs("gmtime", kwargs)
    _at_most("gmtime", args, 1)
    seconds = _epoch_seconds() if not args else _epoch_of(interp, args[0])
    return _struct_time_from_wall(_time_from_epoch(seconds))


def _localtime(interp: Any, *args: Any, **kwargs: Any) -> _StructTime:
    _no_kwargs("localtime", kwargs)
    _at_most("localtime", args, 1)
    seconds = _epoch_seconds() if not args else _epoch_of(interp, args[0])
    return _struct_time_from_wall(_local_from_epoch(seconds))


def _mktime(interp: Any, *args: Any, **kwargs: Any) -> float:
    del interp
    _no_kwargs("mktime", kwargs)
    if len(args) != 1:
        raise TypeError(f"time.mktime() takes exactly one argument ({len(args)} given)")
    fields = _tuple_fields(args[0], "mktime", check_calendar=False)
    if fields["year"] > _MAXYEAR:
        raise OverflowError("mktime argument out of range")
    if fields["offset"] is None:
        fields["offset"] = _local_offset(
            _ordinal_from_ymd(fields["year"], fields["month"], fields["day"]),
            fields["hour"],
            fields["minute"],
            fields["second"],
        )
    return float(_epoch_from_wall(fields))


def _asctime(interp: Any, *args: Any, **kwargs: Any) -> str:
    del interp
    _no_kwargs("asctime", kwargs)
    if len(args) > 1:
        raise TypeError(f"asctime expected at most 1 argument, got {len(args)}")
    if not args:
        return _format_asctime(_local_from_epoch(_epoch_seconds()))
    return _format_asctime(_tuple_fields(args[0], "asctime"))


def _ctime(interp: Any, *args: Any, **kwargs: Any) -> str:
    _no_kwargs("ctime", kwargs)
    _at_most("ctime", args, 1)
    seconds = _epoch_seconds() if not args else _epoch_of(interp, args[0])
    return _format_asctime(_local_from_epoch(seconds))


def _time_strftime(interp: Any, *args: Any, **kwargs: Any) -> str:
    del interp
    _no_kwargs("strftime", kwargs)
    if not args:
        raise TypeError("strftime() takes at least 1 argument (0 given)")
    if len(args) > 2:
        raise TypeError(f"strftime() takes at most 2 arguments ({len(args)} given)")
    fmt = args[0]
    if not isinstance(fmt, str):
        raise TypeError(f"strftime() argument 1 must be str, not {_arg_name(fmt)}")
    if len(args) == 1:
        fields = _local_from_epoch(_epoch_seconds())
    else:
        fields = _tuple_fields(args[1], "strftime")
        if isinstance(args[1], tuple) and len(args[1]) == 9:
            # time.md: a bare nine-item tuple takes %Z/%z from the session zone's half.
            fields["offset"], fields["zone"] = _zone_half(fields["isdst"])
    return _format_wall(fields, fmt)


def _process_time(*args: Any, **kwargs: Any) -> float:
    del args, kwargs
    return 0.0


def _process_time_ns(*args: Any, **kwargs: Any) -> int:
    del args, kwargs
    return 0


_SLEEP_MAX = 10.0


def _sleep(interp: Any, *args: Any, **kwargs: Any) -> None:
    _no_kwargs("time.sleep", kwargs)
    if len(args) != 1:
        raise TypeError(f"time.sleep() takes exactly one argument ({len(args)} given)")
    delay = _number(interp, args[0], word="seconds")
    if delay != delay:
        raise ValueError("Invalid value NaN (not a number)")
    if delay in (float("inf"), float("-inf")) or abs(delay) > _PYTIME_MAX:
        raise OverflowError("timestamp out of range for C PyTime_t")
    if delay < 0:
        raise ValueError("sleep length must be non-negative")
    if delay > _SLEEP_MAX:
        delay = _SLEEP_MAX
    resources = getattr(interp, "resources", None)
    if resources is not None:
        resources.sandbox_sleep(delay)
    if delay:
        _host_time.sleep(delay)
    return None


def build_datetime(interp: Any) -> SandboxModule:
    _adopt_session_zone(interp)
    attrs = {
        "date": klass(interp, "date", _Date, "datetime.date"),
        "datetime": klass(interp, "datetime", _DateTime, "datetime.datetime"),
        "time": klass(interp, "time", _Time, "datetime.time"),
        "timedelta": klass(interp, "timedelta", _Delta, "datetime.timedelta"),
        "timezone": klass(interp, "timezone", _TimeZone, "datetime.timezone"),
        "UTC": _TimeZone.utc,
        "__name__": "datetime",
    }
    _register_named_tuple(interp)
    return module("datetime", attrs)


def _zero_arg_clock(name: str, getter: Any) -> Any:
    def clock(*args: Any, **kwargs: Any) -> Any:
        _no_args(name, args, kwargs)
        return getter()

    return clock


def _with_interp(interp: Any, member: Any) -> Any:
    def call(*args: Any, **kwargs: Any) -> Any:
        return member(interp, *args, **kwargs)

    return call


def _register_named_tuple(interp: Any) -> None:
    wrapper = klass(interp, "namedtuple", _StructTime)
    interp.native_classes.setdefault(_IsoCalendarDate, wrapper)


def build_time(interp: Any) -> SandboxModule:
    _register_named_tuple(interp)
    _adopt_session_zone(interp)
    timezone_west, altzone_west, daylight, tzname = _time_constants()
    attrs: dict[str, Any] = {
        "timezone": timezone_west,
        "altzone": altzone_west,
        "daylight": int(daylight),
        "tzname": tzname,
    }
    for name, value in (
        ("time", _host_time.time),
        ("time_ns", _host_time.time_ns),
        ("monotonic", _host_time.time),
        ("monotonic_ns", _host_time.time_ns),
        ("perf_counter", _host_time.time),
        ("perf_counter_ns", _host_time.time_ns),
        ("process_time", _process_time),
        ("process_time_ns", _process_time_ns),
        ("thread_time", _process_time),
        ("thread_time_ns", _process_time_ns),
    ):
        attrs[name] = fn(name, _zero_arg_clock(f"time.{name}", value))
    for name, member in (
        ("sleep", _sleep),
        ("gmtime", _gmtime),
        ("localtime", _localtime),
        ("mktime", _mktime),
        ("asctime", _asctime),
        ("ctime", _ctime),
        ("strftime", _time_strftime),
    ):
        attrs[name] = fn(name, _with_interp(interp, member))
    attrs["strptime"] = fn("strptime", _strptime_time)
    attrs["__name__"] = "time"
    return module("time", attrs)


# --- ``stat`` and ``token``: the reference's vendored sources -------------------------------


def build_stat(interp: Any) -> SandboxModule:
    del interp
    attrs = {name: value for name, value in globals().items() if _is_stat_name(name)}
    attrs["__name__"] = "stat"
    return module("stat", attrs)


def _is_stat_name(name: str) -> bool:
    return name.startswith(
        ("S_", "ST_", "UF_", "SF_", "FILE_ATTRIBUTE_", "STATX_ATTR_")
    ) or name in ("filemode",)


def build_token(interp: Any) -> SandboxModule:
    del interp
    # Exactly the vendored module's own names: this file also holds `stat`'s and `errno`'s
    # constants, and a name test loose enough to catch them would leak both modules.
    attrs = {name: globals()[name] for name in __all__}
    attrs["__all__"] = list(__all__)
    attrs["__name__"] = "token"
    attrs["__file__"] = "<stdlib>/token.py"
    return module("token", attrs)


# --- ``errno`` -----------------------------------------------------------------------------


def build_errno(interp: Any) -> SandboxModule:
    del interp
    errorcode: dict[int, str] = {}
    attrs: dict[str, Any] = {}
    for name, code in _ERRNO_CODES:
        attrs[name] = code
        errorcode[code] = name
    attrs["errorcode"] = errorcode
    attrs["__name__"] = "errno"
    return module("errno", attrs)


# --- ``types`` -----------------------------------------------------------------------------


def build_types(interp: Any) -> SandboxModule:
    from pymonty.rt import builtins as _builtins
    from pymonty.rt import typing_rt
    from pymonty.rt.stdlib import aio as _aio

    # The interpreter's own type objects, so `type(x) is types.Y` holds for each: a fresh
    # wrapper would compare unequal to what `type()` answers.
    function_type = _builtins._FUNCTION_TYPE
    builtin_type = _builtins._BUILTIN_FUNCTION_TYPE
    return module(
        "types",
        {
            "FunctionType": function_type,
            "LambdaType": function_type,
            "GeneratorType": _builtins._GENERATOR_TYPE,
            "CoroutineType": _aio.Coroutine,
            "BuiltinFunctionType": builtin_type,
            "BuiltinMethodType": builtin_type,
            "ModuleType": klass(interp, "ModuleType", SandboxModule),
            "NoneType": klass(interp, "NoneType", type(None)),
            "EllipsisType": klass(interp, "EllipsisType", type(Ellipsis)),
            "NotImplementedType": klass(interp, "NotImplementedType", type(NotImplemented)),
            "UnionType": typing_rt.UNION_TYPE,
            "GenericAlias": typing_rt.GENERIC_ALIAS_TYPE,
            "resolve_bases": fn("resolve_bases", _resolve_bases(interp)),
            "prepare_class": fn("prepare_class", _prepare_class(interp)),
            "new_class": fn("new_class", _new_class(interp)),
            "get_original_bases": fn("get_original_bases", _get_original_bases),
        },
    )


def _resolve_bases(interp: Any) -> Any:
    def resolve_bases(bases: Any) -> Any:
        if not isinstance(bases, tuple):
            raise TypeError(f"resolve_bases() argument 1 must be a tuple, not {_arg_name(bases)}")
        resolved: list[Any] = []
        changed = False
        for base in bases:
            found, hook = _lookup_dunder(base, "__mro_entries__")
            if not found:
                resolved.append(base)
                continue
            changed = True
            outcome = interp.call(hook, _mro_entries_arguments(base, hook, bases), {}, None)
            if not isinstance(outcome, tuple):
                raise TypeError(f"__mro_entries__ must return a tuple, not {_type_label(outcome)}")
            resolved.extend(outcome)
        return tuple(resolved) if changed else bases

    return resolve_bases


def _metaclass_of(interp: Any) -> Any:
    """The metaclass a sandbox class is built with: ``type``, the only one this model has."""
    return interp.builtins["type"]


def _prepare_class(interp: Any) -> Any:
    def prepare_class(name: Any, bases: Any = (), kwds: Any = None) -> Any:
        """CPython's pure-Python ``prepare_class``, over this model's single metaclass."""
        if not isinstance(name, str):
            raise TypeError(f"prepare_class() argument 1 must be str, not {_arg_name(name)}")
        if not isinstance(bases, tuple):
            raise TypeError(f"prepare_class() argument 2 must be tuple, not {_arg_name(bases)}")
        if kwds is None:
            namespace_kwds: dict[str, Any] = {}
        elif isinstance(kwds, dict):
            namespace_kwds = dict(kwds)
        else:
            raise TypeError(f"prepare_class() argument 3 must be dict, not {_arg_name(kwds)}")
        meta = namespace_kwds.pop("metaclass", None)
        if meta is None:
            meta = _metaclass_of(interp)
        found, prepare = _lookup_dunder(meta, "__prepare__")
        namespace = interp.call(prepare, (name, bases), namespace_kwds, None) if found else {}
        return meta, namespace, namespace_kwds

    return prepare_class


def _new_class(interp: Any) -> Any:
    resolve_bases = _resolve_bases(interp)
    prepare_class = _prepare_class(interp)

    def new_class(name: Any, bases: Any = (), kwds: Any = None, exec_body: Any = None) -> Any:
        """CPython's ``new_class``: resolve the bases, prepare, fill and build the class."""
        resolved = resolve_bases(bases)
        meta, namespace, class_kwds = prepare_class(name, resolved, kwds)
        if exec_body is not None:
            interp.call(exec_body, (namespace,), {}, None)
        if resolved is not bases:
            namespace["__orig_bases__"] = bases
        return interp.call(meta, (name, resolved, namespace), class_kwds, None)

    return new_class


def _lookup_dunder(value: Any, name: str) -> tuple[bool, Any]:
    if isinstance(value, SandboxInstance):
        return value.cls.lookup(name)
    return value.lookup(name) if isinstance(value, SandboxClass) else (False, None)


def _mro_entries_arguments(base: Any, hook: Any, bases: Any) -> tuple[Any, ...]:
    """``base.__mro_entries__(bases)``, with the instance prepended to an unbound hook."""
    from pymonty.rt.classes import BoundMethod

    if isinstance(hook, BoundMethod) or not isinstance(base, SandboxInstance):
        return (bases,)
    return (base, bases)


def _get_original_bases(cls: Any) -> Any:
    if not isinstance(cls, SandboxClass):
        raise TypeError(f"get_original_bases() argument must be a class, not {_arg_name(cls)}")
    found, value = cls.lookup("__orig_bases__")
    if found and isinstance(value, tuple):
        return value
    return tuple(cls.bases)


# --- ``ast`` -------------------------------------------------------------------------------


class _BundledFunction:
    """A bundled module's function value: callable, and reprs like a plain function."""

    __slots__ = ("__name__", "_func")

    def __init__(self, name: str, func: Any) -> None:
        self.__name__ = name
        self._func = func

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._func(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<function {self.__name__} at 0x{id(self):x}>"


def build_ast(interp: Any) -> SandboxModule:
    del interp

    def literal_eval(node_or_string: Any) -> Any:
        if not isinstance(node_or_string, str):
            raise ValueError("malformed node or string")
        source = node_or_string.lstrip(" \t")
        if "\0" in source:
            raise SyntaxError("source code string cannot contain null bytes")
        if source.startswith("\ufeff"):
            raise SyntaxError("invalid non-printable character U+FEFF (<unknown>, line 1)")
        try:
            tree = ast.parse(source, mode="eval")
        except SyntaxError as exc:
            raise SyntaxError(
                exc.msg, ("<unknown>", exc.lineno or 1, exc.offset, exc.text)
            ) from None
        return _literal_value(tree.body)

    return module(
        "ast", {"literal_eval": _BundledFunction("literal_eval", literal_eval), "__name__": "ast"}
    )


_NUMBER_TYPES = (int, float, complex)


def _literal_number(value: Any) -> bool:
    return isinstance(value, _NUMBER_TYPES) and not isinstance(value, bool)


def _literal_expr(node: Any) -> bool:
    """Whether the whole expression is made of literals, as CPython's ``is_literal_expr``."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Invert)):
        return _literal_expr(node.operand)
    return isinstance(node, (ast.Tuple, ast.List, ast.Set, ast.Dict))


def _malformed(node: Any) -> ValueError:
    """``ast.md``: Monty reports the offending node's line, not CPython's node repr."""
    return ValueError(f"malformed node or string on line {getattr(node, 'lineno', 1)}")


def _signed_number(node: Any) -> tuple[Any, bool]:
    """Unwrap one sign, which both interpreters accept only over a number literal."""
    negative = False
    operand = node
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        negative = isinstance(node.op, ast.USub)
        operand = node.operand
    if isinstance(operand, ast.Constant) and _literal_number(operand.value):
        if isinstance(operand.value, complex) and negative:
            # Negation flips the real zero too, so `-0j` reads `(-0-0j)`.
            return complex(-0.0, -operand.value.imag), False
        return operand.value, negative
    raise _malformed(node)


def _literal_value(node: Any) -> Any:
    """CPython's literal grammar in Monty's order, so a refusal names the same node."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp):
        value, negative = _signed_number(node)
        return -value if negative else value
    if (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, (ast.Add, ast.Sub))
        and _literal_expr(node.right)
    ):
        left = node.left
        if isinstance(left, ast.UnaryOp) or (
            isinstance(left, ast.Constant) and _literal_number(left.value)
        ):
            value, negative = _signed_number(left)
            if negative:
                value = -value
            right = node.right
            if not (isinstance(right, ast.Constant) and _literal_number(right.value)):
                raise _malformed(node)
            if isinstance(value, complex) or not isinstance(right.value, complex):
                raise _malformed(node)
            return value + right.value if isinstance(node.op, ast.Add) else value - right.value
        raise _malformed(node)
    if isinstance(node, ast.Tuple):
        return tuple(_literal_value(item) for item in node.elts)
    if isinstance(node, ast.List):
        return [_literal_value(item) for item in node.elts]
    if isinstance(node, ast.Dict):
        return _literal_dict(node)
    if isinstance(node, ast.Set):
        return _literal_set(node)
    if (
        isinstance(node, ast.Call)
        and not node.args
        and not node.keywords
        and isinstance(node.func, ast.Name)
        and node.func.id == "set"
    ):
        return set()
    raise _malformed(node)


def _literal_dict(node: Any) -> dict[Any, Any]:
    outcome: dict[Any, Any] = {}
    for key, value in zip(node.keys, node.values, strict=False):
        if key is None:
            raise ValueError("malformed node or string: None")
        resolved = _literal_value(key)
        try:
            hash(resolved)
        except TypeError:
            name = _literal_type_name(resolved)
            raise TypeError(
                f"cannot use '{name}' as a dict key (unhashable type: '{name}')"
            ) from None
        outcome[resolved] = _literal_value(value)
    return outcome


def _literal_set(node: Any) -> set[Any]:
    outcome: set[Any] = set()
    for item in node.elts:
        resolved = _literal_value(item)
        try:
            outcome.add(resolved)
        except TypeError:
            name = _literal_type_name(resolved)
            raise TypeError(
                f"cannot use '{name}' as a set element (unhashable type: '{name}')"
            ) from None
    return outcome


def _literal_type_name(value: Any) -> str:
    """The type name Monty's unhashable-literal messages carry."""
    for kind, name in ((list, "list"), (dict, "dict"), (set, "set"), (tuple, "tuple")):
        if isinstance(value, kind):
            return name
    return type(value).__name__
