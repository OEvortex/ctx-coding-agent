"""The temporal validators: ``datetime``, ``date``, ``time`` and ``timedelta``.

The reference reads text through ``speedate``, whose wording this ports: an ISO 8601 date, time or
datetime (with ``Z`` or a numeric offset), ISO 8601 durations beside the ``HH:MM:SS`` and
``1 day, 1:00:00`` forms, and unix timestamps for the numeric inputs. Every failure carries the
catalogue's error type and the parser's message, which ``errors()`` reports under ``ctx``.
"""

from __future__ import annotations

from typing import Any

from sandbox.rt.stdlib.pydantic_rt.validate import State, Validator

_US_PER_SECOND = 1_000_000
_US_PER_DAY = 86_400 * _US_PER_SECOND
_MAX_DAYS = 999_999_999


def _classes(interp: Any) -> dict[str, Any]:
    """The sandbox ``datetime`` classes, as the host types the values actually are."""
    from sandbox.rt.modules import import_module

    module = import_module(interp, "datetime")
    return {
        name: getattr(module.attrs[name], "cls", module.attrs[name])
        for name in ("date", "datetime", "time", "timedelta", "timezone")
    }


def _timezone_utc(interp: Any) -> Any:
    """``datetime.timezone.utc`` as a sandbox value, read off the class object."""
    from sandbox.rt.modules import import_module

    timezone_class = import_module(interp, "datetime").attrs["timezone"]
    return interp.getattr(timezone_class, "utc")


def _build(
    interp: Any, kind: str, args: tuple[Any, ...], kwargs: dict[str, Any] | None = None
) -> Any:
    from sandbox.rt.modules import import_module

    cls = import_module(interp, "datetime").attrs[kind]
    return interp.call(cls, args, kwargs or {}, None)


# -- parsing --------------------------------------------------------------------------------


class ParseFailure(Exception):
    """A parse failure, carrying speedate's message for ``ctx['error']``."""

    def __init__(self, message: str) -> None:
        self.message = message


class CalendarFailure(ParseFailure):
    """A calendar refusal (year zero), which reports as the type's own parsing error."""


def _digits(text: str, start: int, count: int) -> int:
    end = start + count
    if end > len(text):
        raise ParseFailure("input is too short")
    part = text[start:end]
    if not part.isdigit():
        raise ParseFailure("invalid digit")
    return int(part)


def parse_date(text: str) -> tuple[int, int, int]:
    """``YYYY-MM-DD``; a year outside ``1..9999`` is speedate's own calendar error."""
    if len(text) < 10:
        raise ParseFailure("input is too short")
    year = _digits(text, 0, 4)
    if text[4] != "-":
        raise ParseFailure("invalid digit")
    month = _digits(text, 5, 2)
    if text[7] != "-":
        raise ParseFailure("invalid digit")
    day = _digits(text, 8, 2)
    if len(text) > 10:
        raise ParseFailure("trailing characters")
    _check_date(year, month, day)
    return year, month, day


def _check_date(year: int, month: int, day: int) -> None:
    if year == 0:
        raise CalendarFailure("year 0 is out of range")
    if year > 9999:
        raise ParseFailure("year value is outside expected range of 1-9999")
    if not 1 <= month <= 12:
        raise ParseFailure("month value is outside expected range of 1-12")
    length = _days_in_month(year, month)
    if not 1 <= day <= length:
        raise ParseFailure(f"day value is outside expected range of 1-{length}")


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return 29 if leap else 28
    return 30 if month in (4, 6, 9, 11) else 31


def parse_time(text: str) -> tuple[int, int, int, int, int | None]:
    """``HH:MM[:SS[.ffffff]][Z|±HH:MM]``: hours, minutes, seconds, microseconds, offset seconds."""
    if len(text) < 5:
        raise ParseFailure("input is too short")
    hour = _digits(text, 0, 2)
    if text[2] != ":":
        raise ParseFailure("invalid digit")
    minute = _digits(text, 3, 2)
    if hour > 23:
        raise ParseFailure("hour value is outside expected range of 0-23")
    if minute > 59:
        raise ParseFailure("minute value is outside expected range of 0-59")
    position = 5
    second = 0
    microsecond = 0
    if position < len(text) and text[position] == ":":
        second = _digits(text, position + 1, 2)
        if second > 59:
            raise ParseFailure("second value is outside expected range of 0-59")
        position += 3
        if position < len(text) and text[position] == ".":
            start = position + 1
            end = start
            while end < len(text) and text[end].isdigit():
                end += 1
            if end == start:
                raise ParseFailure("invalid digit")
            fraction = text[start:end]
            microsecond = int((fraction + "000000")[:6])
            position = end
    offset = _parse_offset(text[position:])
    return hour, minute, second, microsecond, offset


def _parse_offset(text: str) -> int | None:
    """A timezone suffix in seconds east of UTC, or ``None`` for a naive value."""
    if not text:
        return None
    if text == "Z":
        return 0
    if text[0] not in "+-":
        raise ParseFailure("invalid timezone offset")
    sign = 1 if text[0] == "+" else -1
    body = text[1:]
    if len(body) == 5 and body[2] == ":":
        hours = _digits(body, 0, 2)
        minutes = _digits(body, 3, 2)
    elif len(body) == 2:
        hours, minutes = _digits(body, 0, 2), 0
    else:
        raise ParseFailure("invalid timezone offset")
    if hours > 23 or minutes > 59:
        raise ParseFailure("invalid timezone offset")
    return sign * (hours * 3600 + minutes * 60)


def parse_datetime(
    text: str,
) -> tuple[tuple[int, int, int], tuple[int, int, int, int, int | None]]:
    """A date, optionally followed by ``T`` or a space and a time."""
    if len(text) < 10:
        raise ParseFailure("input is too short")
    date = parse_date(text[:10])
    rest = text[10:]
    if not rest:
        return date, (0, 0, 0, 0, None)
    if rest[0] not in "T ":
        raise ParseFailure("invalid digit")
    return date, parse_time(rest[1:])


_DURATION_UNITS = {
    "d": _US_PER_DAY,
    "h": 3_600 * _US_PER_SECOND,
    "m": 60 * _US_PER_SECOND,
    "s": _US_PER_SECOND,
}


def parse_duration(text: str) -> int:
    """Microseconds for an ISO 8601 duration, ``HH:MM:SS`` or ``1 day, 1:00:00``."""
    text = text.strip()
    if not text:
        raise ParseFailure("input is too short")
    sign = 1
    body = text
    if body[0] == "-":
        sign = -1
        body = body[1:]
    elif body[0] == "+":
        body = body[1:]
    if not body:
        raise ParseFailure("input is too short")
    if body[0] in "pP":
        return sign * _parse_iso_duration(body[1:])
    if body[0].isdigit():
        return sign * _parse_clock_duration(body)
    raise ParseFailure("invalid digit in duration")


def _parse_iso_duration(body: str) -> int:
    total = 0
    digits = ""
    seen = False
    in_time = False
    for char in body:
        if char.isdigit():
            digits += char
        elif char == ".":
            if not digits:
                raise ParseFailure("invalid digit in duration")
            digits += char
        elif char in "Tt":
            in_time = True
        elif char.lower() in "dhms":
            if not digits:
                raise ParseFailure("invalid digit in duration")
            if char.lower() == "m" and not in_time:
                raise ParseFailure("invalid digit in duration")
            total += _unit_microseconds(digits, char.lower())
            digits = ""
            seen = True
        else:
            raise ParseFailure("invalid digit in duration")
    if digits or not seen:
        raise ParseFailure("invalid digit in duration")
    return total


def _unit_microseconds(digits: str, unit: str) -> int:
    """``digits`` of ``unit`` in microseconds, exactly for a whole count.

    A nine-digit day count multiplied through a float loses microseconds, so an integer count is
    scaled as an integer and only a fractional one goes through ``float``.
    """
    scale = _DURATION_UNITS[unit]
    if "." not in digits:
        return int(digits) * scale
    try:
        return round(float(digits) * scale)
    except ValueError:
        raise ParseFailure("invalid digit in duration") from None


def _parse_clock_duration(text: str) -> int:
    """``HH:MM:SS`` forms, with an optional ``N days,`` prefix."""
    body = text
    days = 0
    if "day" in body:
        head, _, tail = body.partition("day")
        number = head.strip()
        if not number.isdigit():
            raise ParseFailure("invalid digit in duration")
        days = int(number)
        rest = tail.strip()
        if rest.startswith("s"):
            rest = rest[1:].strip()
        if not rest:
            return days * _US_PER_DAY
        if not rest.startswith(","):
            raise ParseFailure("invalid digit in duration")
        body = rest[1:].strip()
    parts = body.split(":")
    if len(parts) < 2 or len(parts) > 3:
        raise ParseFailure("invalid digit in duration")
    seconds = 0.0
    for part in parts:
        if not part or not (part.replace(".", "", 1).isdigit()):
            raise ParseFailure("invalid digit in duration")
        seconds = seconds * 60 + float(part)
    return days * _US_PER_DAY + round(seconds * _US_PER_SECOND)


# -- validators -----------------------------------------------------------------------------


def _float_of(value: Any) -> float | None:
    """``float(value)`` for an int too large for one is no number at all."""
    try:
        return float(value)
    except OverflowError:
        return None


def _number_seconds(value: Any, error_type: str, negative: str, too_big: str) -> int:
    """An int, float or Decimal as microseconds, refused outside a day or a duration."""
    from sandbox.rt.stdlib.pydantic_rt.validate import _as_float, _decimal_value

    if isinstance(value, int) and not isinstance(value, bool):
        number = _float_of(value)
        if number is None:
            raise _Failure(error_type, too_big)
        exact = value
    else:
        number = _as_float(value)
        exact = None
    if number is None:
        raise _Failure(error_type, negative)
    if number < 0:
        raise _Failure(error_type, negative)
    if exact is not None:
        return exact * _US_PER_SECOND
    del _decimal_value
    return round(number * _US_PER_SECOND)


class _Failure(Exception):
    def __init__(self, error_type: str, message: str) -> None:
        self.error_type = error_type
        self.message = message


def validate_datetime(validator: Validator, value: Any, state: State, interp: Any) -> Any:
    classes = _classes(interp)
    if isinstance(value, classes["datetime"]):
        return value
    if not state.strict:
        text = _text(value)
        if text is not None:
            try:
                date_part, (hour, minute, second, micro, offset) = parse_datetime(text)
            except CalendarFailure as failure:
                raise _Failure("datetime_parsing", failure.message) from None
            except ParseFailure as failure:
                raise _Failure("datetime_from_date_parsing", failure.message) from None
            tzinfo = None if offset is None else _offset(interp, offset)
            try:
                return _build(
                    interp,
                    "datetime",
                    (*date_part, hour, minute, second, micro),
                    {"tzinfo": tzinfo},
                )
            except Exception as exc:  # a calendar refusal, e.g. a year speedate allows
                raise _Failure("datetime_parsing", _calendar_text(exc)) from None
        if isinstance(value, bool):
            raise _Failure("datetime_type", "")
        timestamp = _timestamp_of(value)
        if timestamp is not None:
            return _from_timestamp(interp, timestamp)
        if isinstance(value, classes["date"]):
            year, month, day = value.year, value.month, value.day
            return _build(interp, "datetime", (year, month, day))
    raise _Failure("datetime_type", "")


def _text(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        try:
            return value.decode()
        except UnicodeDecodeError:
            return ""
    return None


def _calendar_text(exc: BaseException) -> str:
    text = str(exc)
    if "year 0 is out of range" in text:
        return "year 0 is out of range"
    return text


def _timestamp_of(value: Any) -> float | None:
    from sandbox.rt.stdlib.pydantic_rt.validate import _as_float, _decimal_value

    if isinstance(value, bool):
        return None
    decimal = _decimal_value(value)
    if decimal is not None:
        if not decimal.is_finite():
            return float("nan")
        return _as_float(value)
    if isinstance(value, int | float):
        return _as_float(value)
    return None


def _from_timestamp(interp: Any, timestamp: float) -> Any:
    if timestamp != timestamp:
        raise _Failure("datetime_parsing", "NaN values not permitted")
    seconds = timestamp
    if abs(seconds) >= 2e10:
        # A timestamp this large is milliseconds, as speedate reads it.
        seconds = seconds / 1000.0
    from sandbox.rt.stdlib.times import _datetime_from_timestamp

    try:
        return _datetime_from_timestamp(seconds, _timezone_utc(interp), name="pydantic")
    except Exception as exc:
        message = str(exc)
        if "out of range" in message or "year" in message:
            if seconds < 0:
                raise _Failure(
                    "datetime_parsing", "dates before 0000 are not supported as unix timestamps"
                ) from None
            raise _Failure(
                "datetime_parsing", "dates after 9999 are not supported as unix timestamps"
            ) from None
        raise _Failure("datetime_type", "") from None


def _offset(interp: Any, seconds: int) -> Any:
    if seconds == 0:
        return _timezone_utc(interp)
    return _build(interp, "timezone", (_build(interp, "timedelta", (0, seconds)),))


def validate_date(validator: Validator, value: Any, state: State, interp: Any) -> Any:
    classes = _classes(interp)
    if isinstance(value, classes["date"]) and not isinstance(value, classes["datetime"]):
        return value
    if not state.strict:
        text = _text(value)
        if text is not None:
            try:
                year, month, day = parse_date(text[:10]) if len(text) >= 10 else parse_date(text)
            except CalendarFailure as failure:
                raise _Failure("date_parsing", failure.message) from None
            except ParseFailure as failure:
                raise _Failure("date_from_datetime_parsing", failure.message) from None
            if len(text) > 10:
                try:
                    _, (hour, minute, second, micro, _offset_value) = parse_datetime(text)
                except ParseFailure as failure:
                    raise _Failure("date_from_datetime_parsing", failure.message) from None
                if (hour, minute, second, micro) != (0, 0, 0, 0):
                    raise _Failure("date_from_datetime_inexact", "")
            try:
                return _build(interp, "date", (year, month, day))
            except Exception as exc:
                raise _Failure("date_parsing", _calendar_text(exc)) from None
        if isinstance(value, bool):
            raise _Failure("date_type", "")
        if isinstance(value, classes["datetime"]):
            if (value.hour, value.minute, value.second, value.microsecond) != (0, 0, 0, 0):
                raise _Failure("date_from_datetime_inexact", "")
            return _build(interp, "date", (value.year, value.month, value.day))
        timestamp = _timestamp_of(value)
        if timestamp is not None:
            try:
                moment = _from_timestamp(interp, timestamp)
            except _Failure as failure:
                raise _Failure("date_from_datetime_parsing", failure.message) from None
            if (moment.hour, moment.minute, moment.second, moment.microsecond) != (0, 0, 0, 0):
                raise _Failure("date_from_datetime_inexact", "")
            return _build(interp, "date", (moment.year, moment.month, moment.day))
    raise _Failure("date_type", "")


def validate_time(validator: Validator, value: Any, state: State, interp: Any) -> Any:
    classes = _classes(interp)
    if isinstance(value, classes["time"]):
        return value
    if not state.strict:
        text = _text(value)
        if text is not None:
            try:
                hour, minute, second, micro, offset = parse_time(text)
            except ParseFailure as failure:
                raise _Failure("time_parsing", failure.message) from None
            tzinfo = None if offset is None else _offset(interp, offset)
            return _build(interp, "time", (hour, minute, second, micro), {"tzinfo": tzinfo})
        if isinstance(value, bool):
            raise _Failure("time_type", "")
        microseconds = None
        if isinstance(value, int | float):
            number = _float_of(value)
            microseconds = None if number is None else round(number * _US_PER_SECOND)
            if microseconds is None:
                raise _Failure("time_type", "")
        else:
            number = _timestamp_of(value)
            if number is not None:
                microseconds = round(number * _US_PER_SECOND)
        if microseconds is not None:
            if microseconds < 0:
                raise _Failure("time_parsing", "time in seconds should be positive")
            if microseconds >= _US_PER_DAY:
                raise _Failure("time_parsing", "numeric times may not exceed 86,399 seconds")
            seconds, micro = divmod(microseconds, _US_PER_SECOND)
            minute, second = divmod(seconds, 60)
            hour, minute = divmod(minute, 60)
            return _build(
                interp, "time", (hour, minute, second, micro), {"tzinfo": _timezone_utc(interp)}
            )
    raise _Failure("time_type", "")


def validate_timedelta(validator: Validator, value: Any, state: State, interp: Any) -> Any:
    classes = _classes(interp)
    if isinstance(value, classes["timedelta"]):
        return value
    if not state.strict:
        text = _text(value)
        if text is not None:
            try:
                microseconds = parse_duration(text)
            except ParseFailure as failure:
                raise _Failure("time_delta_parsing", failure.message) from None
            return _delta(interp, microseconds)
        if isinstance(value, bool):
            raise _Failure("time_delta_type", "")
        if isinstance(value, int):
            if _float_of(value) is None:
                # An integer no float can hold is not a duration at all, as the reference reads it.
                raise _Failure("time_delta_type", "")
            # Seconds keep their precision as an integer: a big count of days must not be
            # rounded through a float on its way to microseconds.
            return _delta(interp, value * _US_PER_SECOND)
        number = _timestamp_of(value)
        if number is not None:
            return _delta(interp, round(number * _US_PER_SECOND))
    raise _Failure("time_delta_type", "")


def _delta(interp: Any, microseconds: int) -> Any:
    """A duration in microseconds, refused past the reference's 999,999,999 days.

    The day count is the magnitude's integer quotient, as the reference computes it: a quotient
    past the ceiling is *reported*, while one at the ceiling whose seconds fall below
    ``timedelta.min`` is *raised*, because the constructor overflows instead.
    """
    magnitude = abs(microseconds)
    if magnitude // _US_PER_DAY > _MAX_DAYS:
        raise _Failure("time_delta_parsing", "durations may not exceed 999,999,999 days")
    sign = -1 if microseconds < 0 else 1
    days, rest = divmod(magnitude, _US_PER_DAY)
    seconds, micro = divmod(rest, _US_PER_SECOND)
    try:
        return _build(interp, "timedelta", (sign * days, sign * seconds, sign * micro))
    except Exception:
        raise OverflowError(
            f"days={sign * (days + 1)}; must have magnitude <= 999999999"
        ) from None
