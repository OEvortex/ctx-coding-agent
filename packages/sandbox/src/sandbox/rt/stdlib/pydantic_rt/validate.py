"""The validators: a hint becomes a small tree, and a value walks it.

Only the scalar leaves exist so far; the containers and dataclasses follow the same shape, as in
the reference's ``validate.rs``.
"""

from __future__ import annotations

from typing import Any, NoReturn

from sandbox.rt.stdlib.pydantic_rt import coerce
from sandbox.rt.stdlib.pydantic_rt.catalogue import LineError, line


class ValidationFailure(Exception):
    """One validator's refusal, carrying the line error the caller records."""

    def __init__(self, error: LineError) -> None:
        self.error = error


class State:
    """``strict=`` from the call, and the recursion guard."""

    __slots__ = ("recursion", "strict")

    def __init__(self, strict: bool) -> None:
        self.strict = strict
        self.recursion: list[tuple[int, int]] = []


def _decimal_value(value: Any) -> Any:
    """The ``_D`` behind a sandbox ``Decimal`` instance, or ``None``."""
    from sandbox.rt.stdlib.maths import _D, _DecInstance

    if isinstance(value, _DecInstance):
        return value.decimal
    del _D
    return None


def _decimal_class(interp: Any) -> Any:
    from sandbox.rt.modules import import_module

    return import_module(interp, "decimal").attrs["Decimal"]


class Validator:
    """One node of a hint's validator tree."""

    __slots__ = ("args", "kind")

    def __init__(self, kind: str, args: tuple[Validator, ...] = ()) -> None:
        self.kind = kind
        self.args = args

    def name(self) -> str:
        if self.kind == "dict":
            return f"dict[{self.args[0].name()},{self.args[1].name()}]"
        if self.args:
            return f"{self.kind}[{','.join(child.name() for child in self.args)}]"
        return self.kind

    def validate(self, value: Any, state: State, interp: Any) -> Any:
        handler = _SCALARS.get(self.kind) or _CONTAINERS.get(self.kind)
        if handler is None:  # pragma: no cover - the container kinds arrive next
            raise NotImplementedError(f"no validator for {self.kind}")
        from sandbox.rt.stdlib.pydantic_rt.temporal import _Failure

        try:
            return handler(self, value, state, interp)
        except _Failure as failure:
            if failure.message:
                self.fail(failure.error_type, value, error=failure.message)
            self.fail(failure.error_type, value)

    def fail(self, error_type: str, value: Any, **ctx: Any) -> NoReturn:
        raise ValidationFailure(line(error_type, value, **ctx))


def _any(validator: Validator, value: Any, state: State, interp: Any) -> Any:
    del validator, state, interp
    return value


def _none(validator: Validator, value: Any, state: State, interp: Any) -> Any:
    del state, interp
    if value is not None:
        validator.fail("none_required", value)
    return None


def _bool(validator: Validator, value: Any, state: State, interp: Any) -> bool:
    del interp
    if isinstance(value, bool):
        return value
    if not state.strict:
        text = _text_of(value)
        if _text_like(value) and text is None:
            validator.fail("bool_parsing", value)
        if text is not None:
            found, why = coerce.str_as_bool(text)
            if found is None or why is not None:
                validator.fail(why or "bool_parsing", value)
            return found
        integer = _as_int(value)
        if integer is not None:
            found, why = coerce.int_as_bool(integer)
            if found is None or why is not None:
                validator.fail(why or "bool_parsing", value)
            return found
        whole = _as_float(value)
        if whole is not None:
            # Only a whole number this fits is a candidate; anything else falls through to the
            # type error, as the reference's ``if let Ok(..)`` does.
            integer, why = coerce.float_as_int(whole)
            if why is None and integer is not None:
                found, why = coerce.int_as_bool(integer)
                if why is None:
                    return bool(found)
                validator.fail(why, value)
    validator.fail("bool_type", value)


def _int(validator: Validator, value: Any, state: State, interp: Any) -> int:
    if isinstance(value, bool):
        if state.strict:
            validator.fail("int_type", value)
        return int(value)
    if isinstance(value, int):
        return value
    if not state.strict:
        text = _text_of(value)
        if _text_like(value) and text is None:
            validator.fail("int_parsing", value)
        if text is not None:
            found, why = coerce.str_as_int(text)
            if found is None or why is not None:
                validator.fail(why or "int_parsing", value)
            return found
        if isinstance(value, float):
            found, why = coerce.float_as_int(value)
            if found is None or why is not None:
                validator.fail(why or "int_parsing", value)
            return found
        decimal = _decimal_value(value)
        if decimal is not None:
            if not decimal.is_finite():
                validator.fail("finite_number", value)
            integer = _decimal_as_int(decimal)
            if integer is None:
                validator.fail("int_from_float", value)
            return integer
    del interp
    validator.fail("int_type", value)


def _float(validator: Validator, value: Any, state: State, interp: Any) -> float:
    del interp
    if isinstance(value, float):
        return value
    if not state.strict:
        text = _text_of(value)
        if _text_like(value) and text is None:
            validator.fail("float_parsing", value)
        if text is not None:
            found, why = coerce.str_as_float(text)
            if found is None or why is not None:
                validator.fail(why or "float_parsing", value)
            return found
    whole = _as_float(value)
    if whole is not None:
        if isinstance(value, bool) and state.strict:
            validator.fail("float_type", value)
        return whole
    validator.fail("float_type", value)


def _str(validator: Validator, value: Any, state: State, interp: Any) -> str:
    del interp
    if isinstance(value, str):
        return value
    if not state.strict and isinstance(value, bytes):
        try:
            return value.decode()
        except UnicodeDecodeError:
            validator.fail("string_unicode", value)
    validator.fail("string_type", value)


def _bytes(validator: Validator, value: Any, state: State, interp: Any) -> bytes:
    del interp
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if not state.strict and isinstance(value, str):
        return value.encode()
    validator.fail("bytes_type", value)


def _decimal(validator: Validator, value: Any, state: State, interp: Any) -> Any:
    decimal = _decimal_value(value)
    if decimal is not None:
        if not decimal.is_finite():
            validator.fail("finite_number", value)
        return value
    if state.strict:
        validator.fail("is_instance_of", value, **{"class": "Decimal"})
    text = _text_of(value)
    if text is not None:
        made = _make_decimal(interp, text)
        if made is None:
            validator.fail("decimal_parsing", value)
        if not _decimal_value(made).is_finite():
            validator.fail("finite_number", value)
        return made
    if isinstance(value, bool):
        validator.fail("decimal_type", value)
    if isinstance(value, int):
        made = _make_decimal(interp, value)
        return made
    if isinstance(value, float):
        made = _make_decimal(interp, repr(value))
        return made
    if isinstance(value, tuple) and len(value) == 3:
        made = _tuple_decimal(interp, value)
        if made is None:
            validator.fail("decimal_type", value)
        if not _decimal_value(made).is_finite():
            validator.fail("finite_number", value)
        return made
    validator.fail("decimal_type", value)


def _make_decimal(interp: Any, value: Any) -> Any:
    """``decimal.Decimal(value)`` inside the sandbox, or ``None`` when it refuses."""
    from sandbox.rt.exceptions import MontyExit

    cls = _decimal_class(interp)
    try:
        return interp.call(cls, (value,), {}, None)
    except MontyExit:
        return None


def _tuple_decimal(interp: Any, value: tuple[Any, ...]) -> Any:
    from sandbox.rt.exceptions import MontyExit

    cls = _decimal_class(interp)
    try:
        return interp.call(cls, (value,), {}, None)
    except MontyExit:
        return None


def _text_of(value: Any) -> str | None:
    """The text a lax coercion reads: a ``str``, or ``bytes`` decoded as UTF-8."""
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        try:
            return value.decode()
        except UnicodeDecodeError:
            return None
    return None


def _text_like(value: Any) -> bool:
    """Whether the input is text at all, so a decode failure is a parsing error not a type one."""
    return isinstance(value, str | bytes)


def _as_int(value: Any) -> int | None:
    """``int``/``bool`` as an ``i64``-bounded integer, the range the reference reads."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int) and -(2**63) <= value < 2**63:
        return value
    return None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return coerce.float_as_f64(value)
    decimal = _decimal_value(value)
    if decimal is not None and decimal.is_infinite():
        return float("-inf") if decimal.sign else float("inf")
    if decimal is not None and decimal.is_finite():
        try:
            magnitude = coerce.float_as_f64(int(decimal.coeff)) * (10.0**decimal.exp)
        except (OverflowError, ValueError):
            return None
        return None if magnitude is None else _decimal_sign(decimal) * magnitude
    return None


def _decimal_sign(decimal: Any) -> int:
    """The port's ``_D`` stores the sign as ``0`` for positive and ``1`` for negative."""
    return -1 if decimal.sign else 1


def _decimal_as_int(decimal: Any) -> int | None:
    """A finite decimal's integer value when it has no fraction, as ``int(Decimal)``."""
    if not decimal.is_finite():
        return None
    if decimal.exp >= 0:
        return _decimal_sign(decimal) * decimal.coeff * 10**decimal.exp
    divisor = 10 ** (-decimal.exp)
    if decimal.coeff % divisor:
        return None
    return _decimal_sign(decimal) * (decimal.coeff // divisor)


class _ItemFailure(Exception):
    """A nested validator's failure, with the step the enclosing container prefixes."""

    def __init__(self, error: LineError, step: Any) -> None:
        self.error = error
        self.step = step


def _collect(failures: list[LineError], exc: BaseException, step: Any) -> None:
    """Record a nested failure's line errors, prefixing each with the step it failed under."""
    if isinstance(exc, _MultiFailure):
        for error in exc.errors:
            error.with_outer_loc(step)
            failures.append(error)
        return
    error = getattr(exc, "error", None)
    if isinstance(error, LineError):
        error.with_outer_loc(step)
        failures.append(error)


def _dict(validator: Validator, value: Any, state: State, interp: Any) -> Any:
    if not isinstance(value, dict):
        validator.fail("dict_type", value)
    key_validator, value_validator = validator.args
    result: dict[Any, Any] = {}
    failures: list[LineError] = []
    for key, item in value.items():
        try:
            checked_key = key_validator.validate(key, state, interp)
        except (ValidationFailure, _MultiFailure) as exc:
            _collect(failures, exc, key)
            continue
        try:
            result[checked_key] = value_validator.validate(item, state, interp)
        except (ValidationFailure, _MultiFailure) as exc:
            _collect(failures, exc, key)
    if failures:
        raise _MultiFailure(failures)
    return result


def _list(validator: Validator, value: Any, state: State, interp: Any) -> Any:
    if not isinstance(value, list | tuple):
        validator.fail("list_type", value)
    item_validator = validator.args[0]
    result = []
    failures: list[LineError] = []
    for index, item in enumerate(value):
        try:
            result.append(item_validator.validate(item, state, interp))
        except (ValidationFailure, _MultiFailure) as exc:
            _collect(failures, exc, index)
    if failures:
        raise _MultiFailure(failures)
    return result


def _sequence(kind: str, expected: Any, error_type: str) -> Any:
    def run(validator: Validator, value: Any, state: State, interp: Any) -> Any:
        if not isinstance(value, expected):
            validator.fail(error_type, value)
        item_validator = validator.args[0] if validator.args else Validator("any")
        result = []
        failures: list[LineError] = []
        for index, item in enumerate(value):
            try:
                result.append(item_validator.validate(item, state, interp))
            except (ValidationFailure, _MultiFailure) as exc:
                _collect(failures, exc, index)
        if failures:
            raise _MultiFailure(failures)
        return kind_builder(kind, result)

    return run


def kind_builder(kind: str, items: list[Any]) -> Any:
    if kind == "set":
        return set(items)
    if kind == "frozenset":
        return frozenset(items)
    return tuple(items)


def _temporal(handler: str) -> Any:
    """A temporal validator from :mod:`sandbox.rt.stdlib.pydantic_rt.temporal`."""

    def run(validator: Validator, value: Any, state: State, interp: Any) -> Any:
        from sandbox.rt.stdlib.pydantic_rt import temporal

        return getattr(temporal, handler)(validator, value, state, interp)

    return run


class _MultiFailure(Exception):
    """Several line errors from one container, raised together."""

    def __init__(self, errors: list[LineError]) -> None:
        self.errors = errors


_CONTAINERS = {
    "dict": _dict,
    "list": _list,
    "set": _sequence("set", set | frozenset, "set_type"),
    "frozenset": _sequence("frozenset", set | frozenset, "frozenset_type"),
    "tuple": _sequence("tuple", tuple | list, "tuple_type"),
}


_SCALARS = {
    "any": _any,
    "none": _none,
    "bool": _bool,
    "int": _int,
    "float": _float,
    "str": _str,
    "bytes": _bytes,
    "decimal": _decimal,
    "datetime": _temporal("validate_datetime"),
    "date": _temporal("validate_date"),
    "time": _temporal("validate_time"),
    "timedelta": _temporal("validate_timedelta"),
}
