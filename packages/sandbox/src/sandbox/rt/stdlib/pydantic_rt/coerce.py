"""The lax coercions pydantic-core applies to text and numbers, ported from the reference.

Each helper returns the catalogue error type on failure rather than raising, since only the
caller holds the input to attach it to.
"""

from __future__ import annotations

from typing import Any

_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1

#: More than this many digits in a text integer is ``int_parsing_size``.
_MAX_DIGITS = 4300


def str_as_bool(text: str) -> tuple[bool | None, str | None]:
    """``'true'``, ``'1'``, ``'yes'``, ``'on'``, ``'t'``, ``'y'`` and their negatives."""
    lowered = text.lower()
    if text == "0" or lowered in ("f", "n", "no", "off", "false"):
        return False, None
    if text == "1" or lowered in ("t", "y", "on", "yes", "true"):
        return True, None
    return None, "bool_parsing"


def int_as_bool(value: int) -> tuple[bool | None, str | None]:
    """Only ``0`` and ``1`` are booleans."""
    if value == 0:
        return False, None
    if value == 1:
        return True, None
    return None, "bool_parsing"


def float_as_int(value: float) -> tuple[int | None, str | None]:
    """An integral float as an ``int``; a fraction, infinity or NaN is refused."""
    if value != value or value in (float("inf"), float("-inf")):
        return None, "finite_number"
    if value % 1.0 != 0.0:
        return None, "int_from_float"
    if _INT64_MIN < value < _INT64_MAX:
        return int(value), None
    return None, "int_parsing_size"


def parse_digits(text: str) -> tuple[int | None, str | None]:
    """An optionally negative run of ASCII digits, as ``jiter``'s integer reader takes it."""
    digits = text[1:] if text.startswith("-") else text
    run = 0
    for char in digits:
        if not (char.isascii() and char.isdigit()):
            break
        run += 1
    if run == 0 or (run > 1 and digits.startswith("0")):
        return None, "not_digits"
    if run > _MAX_DIGITS:
        return None, "too_long"
    if run != len(digits):
        return None, "not_digits"
    return int(text), None


def strip_underscores(text: str) -> str | None:
    """``1_000`` becomes ``1000``; a leading, trailing or doubled underscore disqualifies it."""
    if text.startswith("_") or text.endswith("_") or "_" not in text or "__" in text:
        return None
    return text.replace("_", "")


def strip_leading_zeros(text: str) -> str | None:
    """Drop leading zeros (and the underscores among them), keeping one zero for ``0``."""
    if not text:
        return None
    first = text[0]
    if first == "0":
        for index, char in enumerate(text[1:], start=1):
            if char in "0_":
                continue
            if char in "123456789-":
                return text[index:]
            if char == ".":
                return text[index - 1 :]
            return None
        return text[-1:]
    if ("1" <= first <= "9") or first == "-":
        return text
    return None


def clean_int_str(text: str) -> str | None:
    """The digits of an integer with whitespace, a sign, leading zeros or a ``.000`` fraction."""
    length_before = len(text)
    stripped = text.strip()
    if stripped.startswith("+"):
        rest = stripped[1:]
        if rest.startswith("-"):
            return None
        stripped = rest
    negative = False
    if stripped.startswith("-"):
        rest = stripped[1:]
        if rest.startswith("-") or rest.startswith("+"):
            return None
        negative = True
        stripped = rest
    zeros_removed = strip_leading_zeros(stripped)
    if zeros_removed is None:
        return None
    stripped = zeros_removed
    dot = stripped.find(".")
    if dot != -1:
        fraction = stripped[dot + 1 :]
        if fraction and all(char == "0" for char in fraction):
            stripped = stripped[:dot]
    sign = "-" if negative else ""
    underscores = strip_underscores(stripped)
    if underscores is not None:
        return f"{sign}{underscores}"
    if length_before == len(stripped):
        return None
    return f"{sign}{stripped}"


def str_as_int(text: str) -> tuple[int | None, str | None]:
    """Text as an ``int``: plain digits, then pydantic's cleaned form."""
    value, why = parse_digits(text)
    if why is None:
        return value, None
    if why == "too_long":
        return None, "int_parsing_size"
    cleaned = clean_int_str(text)
    if cleaned is None:
        return None, "int_parsing"
    value, why = parse_digits(cleaned)
    if why is None:
        return value, None
    return None, "int_parsing"


def str_as_float(text: str) -> tuple[float | None, str | None]:
    """Text as a ``float``: the host parser after trimming, then with ``_`` separators removed."""
    try:
        return float(text.strip()), None
    except ValueError:
        pass
    stripped = strip_underscores(text)
    if stripped is not None:
        try:
            return float(stripped), None
        except ValueError:
            pass
    return None, "float_parsing"


def float_as_f64(value: Any) -> float | None:
    """``float(value)`` as pydantic-core's ``extract::<f64>`` reads it, or ``None``."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, int):
        try:
            return float(value)
        except OverflowError:
            return None
    if isinstance(value, float):
        return value
    return None
