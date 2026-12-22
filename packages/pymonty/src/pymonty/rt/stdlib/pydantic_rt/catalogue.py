"""pydantic-core's line-error catalogue: each ``type`` string, its context fields and its message.

Copied from the reference module's ``catalogue.rs``, which copies pydantic-core's
``errors/types.rs``, so ``errors()`` shows pydantic's own wording byte for byte.
"""

from __future__ import annotations

from typing import Any

#: The documentation link every line error ends with, for the pydantic version copied.
ERROR_URL_PREFIX = "https://errors.pydantic.dev/2.14/v/"


class LineError:
    """One failure found during validation, before it is snapshotted for the exception.

    ``loc`` is innermost-first while the error climbs out of the validators and reversed when
    raised, exactly as the reference collects it.
    """

    __slots__ = ("ctx", "error_type", "input", "loc", "message")

    def __init__(
        self, error_type: str, message: str, input: Any, ctx: dict[str, Any] | None = None
    ) -> None:
        self.error_type = error_type
        self.message = message
        self.input = input
        self.ctx = ctx
        self.loc: list[Any] = []

    def with_outer_loc(self, item: Any) -> LineError:
        self.loc.append(item)
        return self

    def with_union_member(self, name: str) -> LineError:
        self.loc.append(("union", name))
        return self

    def as_dict(self, include_url: bool = True) -> dict[str, Any]:
        """The dict ``errors()`` reports, its location outermost-first."""
        loc = tuple(
            step[1] if isinstance(step, tuple) and step[0] == "union" else step
            for step in reversed(self.loc)
        )
        entry: dict[str, Any] = {"type": self.error_type, "loc": loc, "msg": self.message}
        entry["input"] = self.input
        if self.ctx is not None:
            entry["ctx"] = dict(self.ctx)
        if include_url:
            entry["url"] = f"{ERROR_URL_PREFIX}{self.error_type}"
        return entry


def _error(
    error_type: str, message: str, ctx: dict[str, Any] | None = None
) -> tuple[str, str, Any]:
    return error_type, message, ctx


#: Message templates, keyed by the ``type`` string pydantic reports.
TEMPLATES: dict[str, str] = {
    "int_type": "Input should be a valid integer",
    "int_parsing": "Input should be a valid integer, unable to parse string as an integer",
    "int_parsing_size": "Unable to parse input string as an integer, exceeded maximum size",
    "int_from_float": "Input should be a valid integer, got a number with a fractional part",
    "float_type": "Input should be a valid number",
    "float_parsing": "Input should be a valid number, unable to parse string as a number",
    "finite_number": "Input should be a finite number",
    "bool_type": "Input should be a valid boolean",
    "bool_parsing": "Input should be a valid boolean, unable to interpret input",
    "string_type": "Input should be a valid string",
    "string_unicode": (
        "Input should be a valid string, unable to parse raw data as a unicode string"
    ),
    "bytes_type": "Input should be a valid bytes",
    "none_required": "Input should be None",
    "decimal_type": "Decimal input should be an integer, float, string or Decimal object",
    "decimal_parsing": "Input should be a valid decimal",
    "is_instance_of": "Input should be an instance of {class}",
    "dict_type": "Input should be a valid dictionary",
    "list_type": "Input should be a valid list",
    "set_type": "Input should be a valid set",
    "frozenset_type": "Input should be a valid frozenset",
    "tuple_type": "Input should be a valid tuple",
    "json_invalid": "Invalid JSON: {error}",
    "json_type": "JSON input should be string, bytes or bytearray",
    "datetime_type": "Input should be a valid datetime",
    "datetime_parsing": "Input should be a valid datetime, {error}",
    "datetime_from_date_parsing": "Input should be a valid datetime or date, {error}",
    "date_type": "Input should be a valid date",
    "date_parsing": "Input should be a valid date in the format YYYY-MM-DD, {error}",
    "date_from_datetime_parsing": "Input should be a valid date or datetime, {error}",
    "date_from_datetime_inexact": (
        "Datetimes provided to dates should have zero time - e.g. be exact dates"
    ),
    "time_type": "Input should be a valid time",
    "time_parsing": "Input should be in a valid time format, {error}",
    "time_delta_type": "Input should be a valid timedelta",
    "time_delta_parsing": "Input should be a valid timedelta, {error}",
}


def line(error_type: str, input: Any, **ctx: Any) -> LineError:
    """A line error for ``error_type``, its message rendered from the template."""
    template = TEMPLATES[error_type]
    message = template.format(**ctx) if ctx else template
    return LineError(error_type, message, input, ctx or None)
