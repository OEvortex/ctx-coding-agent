"""``repr``, ``str`` and ``format`` for sandbox values.

Values that are host objects print exactly as CPython prints them (they *are* the same objects).
Sandbox classes, instances and functions add the Monty renderings from
``docs/limitations/classes.md``: a bare class name, so ``repr(Foo)`` is ``<class 'Foo'>`` rather
than ``<class '__main__.Foo'>``.
"""

from __future__ import annotations

import math
import operator
from typing import Any

from sandbox.rt.classes import (
    BoundMethod,
    NativeClass,
    NativeFunction,
    SandboxClass,
    SandboxFunction,
    SandboxInstance,
    SuperProxy,
)
from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from sandbox.rt.resources import ResourceError


def _dunder(interp: Any, name: str, value: Any) -> Any:
    """``value.<name>()`` for a sandbox instance, or ``None`` when the type declines."""
    from sandbox.rt.ops import NOT_IMPLEMENTED

    result = interp.call_dunder(value, name, ())
    return None if result is NOT_IMPLEMENTED else result


def repr_of(interp: Any, value: Any) -> str:
    if isinstance(value, SandboxInstance):
        return interp.repr_instance(value)
    if isinstance(value, SandboxClass):
        return f"<class '{value.name}'>"
    if isinstance(value, SandboxFunction):
        # CPython spells a lambda ``<function <lambda> at 0x…>``, not ``<lambda …>``.
        return f"<function {value.qualname} at {hex(id(value))}>"
    if isinstance(value, BoundMethod):
        return "<bound method>"
    if isinstance(value, NativeFunction):
        return value.display_repr()
    if isinstance(value, NativeClass):
        return f"<class '{value.qualified()}'>"
    if isinstance(value, SuperProxy):
        return value.__repr__()
    try:
        return repr(value)
    except MontyExit:
        raise
    except Exception as exc:
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](f"__repr__ returned non-string ({exc})")
        ) from None


def str_of(interp: Any, value: Any) -> str:
    if isinstance(value, SandboxInstance):
        return interp.str_instance(value)
    if isinstance(
        value, SandboxClass | SandboxFunction | NativeFunction | NativeClass | BoundMethod
    ):
        return repr_of(interp, value)
    try:
        return str(value)
    except MontyExit:
        raise
    except Exception as exc:
        raise MontyExit(exc) from None


def format_of(interp: Any, value: Any, spec: Any) -> str:
    if not isinstance(spec, str):
        # CPython checks the spec's type before the value's own ``__format__`` can object.
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"format() argument 2 must be str, not {interp.type_name(spec)}"
            )
        )
    if isinstance(value, SandboxInstance):
        found, method = value.cls.lookup("__format__")
        if found:
            result = interp.call(method, (value, spec), {}, None)
            if not isinstance(result, str):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"__format__ must return a str, not {interp.type_name(result)}"
                    )
                )
            return result
        if spec:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"unsupported format string passed to {value.cls.name}.__format__"
                )
            )
        return interp.str_instance(value)
    if isinstance(
        value, SandboxClass | SandboxFunction | NativeFunction | NativeClass | BoundMethod
    ):
        if spec:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"unsupported format string passed to {interp.type_name(value)}.__format__"
                )
            )
        return repr_of(interp, value)
    check_float_precision(value, spec)
    host_spec, separator = _host_spec(spec)
    try:
        text = format(value, host_spec)
    except MontyExit:
        raise
    except Exception as exc:
        raise MontyExit(exc) from None
    return text if separator is None else _group_fraction(text, separator)


#: The type codes 3.14's fractional grouping applies to: the digits after the point are grouped.
_FRACTIONAL_TYPES = ("f", "F", "%", "e", "E")


def _host_spec(spec: str) -> tuple[str, str | None]:
    """The spec this host's parser accepts, and the fractional separator it cannot express.

    3.14 puts a grouping character *after* the precision (``'.6_f'`` groups the fraction, and
    ``'._f'`` with no precision groups the default six) and reads an empty precision before a
    grouping character as no precision at all. 3.13 rejects both, so the separator is removed
    here and the rendered fraction grouped by :func:`_group_fraction`. A width is left alone:
    padding a grouped fraction is not a rewrite this shim can make faithfully.
    """
    dot = spec.find(".")
    if dot < 0:
        return spec, None
    end = dot + 1
    while end < len(spec) and spec[end].isdigit():
        end += 1
    if end == len(spec) or spec[end] not in ",_":
        return spec, None
    rest = spec[end + 1 :]
    if not any(char.isdigit() for char in spec[:dot]):
        prefix = spec[:dot] if end == dot + 1 else spec[:end]
        if rest in _FRACTIONAL_TYPES:
            return prefix + rest, spec[end]
        if end == dot + 1:
            return prefix + rest, None
    return spec, None


def _group_fraction(text: str, separator: str) -> str:
    """Insert ``separator`` every three digits of the rendered fraction."""
    dot = text.find(".")
    if dot < 0:
        return text
    end = dot + 1
    while end < len(text) and text[end].isdigit():
        end += 1
    digits = text[dot + 1 : end]
    if len(digits) <= 3:
        return text
    grouped = separator.join(digits[index : index + 3] for index in range(0, len(digits), 3))
    return f"{text[: dot + 1]}{grouped}{text[end:]}"


def check_float_precision(value: Any, spec: Any) -> None:
    """Refuse a float precision past ``INT_MAX - 1024``, which 3.13's formatter still accepts.

    The reference checks it before looking at the value, so ``inf``/``nan``, ints formatted as
    floats and complex values all hit it, while a ``str`` precision is a plain truncation.
    """
    if not isinstance(spec, str) or isinstance(value, str | bytes | bytearray):
        return
    dot = spec.find(".")
    if dot < 0:
        return
    end = dot + 1
    while end < len(spec) and spec[end].isdigit():
        end += 1
    if end == dot + 1:
        return
    cursor = end
    while cursor < len(spec) and spec[cursor] in ",_":
        cursor += 1
    type_char = spec[cursor : cursor + 1]
    if type_char and type_char not in "eEfFgGn%":
        return
    if not type_char and isinstance(value, int):
        return
    if int(spec[dot + 1 : end]) > _MAX_FLOAT_PRECISION:
        raise MontyExit(EXCEPTION_CLASSES["ValueError"]("precision too big"))


# -- printf-style ``%`` formatting -------------------------------------------------------
#
# ``docs/limitations/format.md``: CPython's directives, flags, widths, ``*`` operands and
# ``%(key)`` lookups, with Monty's wording for every refusal ("format argument: %d requires
# a real number, not str" rather than CPython's "%d format: a real number is required").

#: The largest precision CPython's integer formatter accepts (``INT_MAX - 3``), above which
#: ``%d`` and friends raise ``OverflowError`` rather than zero-extending.
_MAX_INTEGER_PRECISION = 2**31 - 4
#: The bounds a literal width (``ssize_t``) and precision (C ``int``) may reach.
_ISIZE_MAX = 2**63 - 1
_I32_MAX = 2**31 - 1
#: The largest precision the float formatter accepts (``INT_MAX - 1024``).
_MAX_FLOAT_PRECISION = 2**31 - 1025

#: The types ``%(key)s`` may index, mirroring the reference's mapping check: a user class is
#: never a mapping, and a ``bytes`` operand maps only for a ``str`` template.
_MAPPINGS = (dict, list, range)


class _Failure(Exception):
    """A refused directive; ``kind`` names the sandbox exception class it becomes."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


class _Argument:
    """Where a value came from, for the ``format argument ...`` prefix on its errors."""

    __slots__ = ("key", "position")

    def __init__(self, key: Any = None, position: int | None = None) -> None:
        self.key = key
        self.position = position

    def error(self, kind: str, message: str) -> _Failure:
        prefix = "format argument"
        if self.key is not None:
            prefix += f" {self.key!r}"
        elif self.position is not None:
            prefix += f" {self.position}"
        return _Failure(kind, f"{prefix}: {message}")


class _Directive:
    """The flags, width and precision of one ``%`` directive."""

    __slots__ = ("alternate", "left", "precision", "sign", "width", "zero")

    def __init__(self) -> None:
        self.alternate = False
        self.left = False
        self.precision: int | None = None
        self.sign: str | None = None
        self.width = 0
        self.zero = False


def _char(template: Any, index: int) -> str:
    """The directive character at ``index``: a one-character string for either target."""
    char = template[index]
    return char if isinstance(char, str) else chr(char)


def _find_key_end(template: Any, start: int) -> int | None:
    """The ``)`` closing a ``%(key)``, allowing nested parentheses in the key."""
    depth = 0
    for offset in range(start, len(template)):
        char = _char(template, offset)
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                return offset
            depth -= 1
    return None


def _parse_number(
    template: Any, start: int, maximum: int, field: str, offset: int
) -> tuple[int, int]:
    """A run of decimal digits: a width is bounded by ``ssize_t``, a precision by ``int``."""
    index = start
    number = 0
    while index < len(template):
        char = _char(template, index)
        if not char.isascii() or not char.isdigit():
            break
        number = number * 10 + int(char)
        if number > maximum:
            raise _Failure("ValueError", f"{field} too big at position {offset}")
        index += 1
    return number, index


def _as_bytes(value: Any) -> bytes | None:
    """A ``%s``/``%b`` operand of a bytes template: bytes and bytearray only, as Monty does."""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    return None


def _index_of(interp: Any, value: Any) -> int | None:
    """``__index__`` of a value, or ``None`` when its type has none."""
    if isinstance(value, SandboxInstance):
        result = _dunder(interp, "__index__", value)
        return None if result is None else int(result)
    try:
        return operator.index(value)
    except TypeError:
        return None


def _int_of(interp: Any, value: Any) -> int | None:
    """``__int__`` of a value, or ``None``: the decimal directives accept any real number."""
    if isinstance(value, SandboxInstance):
        result = _dunder(interp, "__int__", value)
        return None if result is None else int(result)
    if isinstance(value, str | bytes | bytearray) or getattr(type(value), "__int__", None) is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_of(interp: Any, value: Any) -> float | None:
    """``__float__`` of a value, else its ``__index__``, or ``None`` when it is neither."""
    if isinstance(value, SandboxInstance):
        result = _dunder(interp, "__float__", value)
        if result is not None:
            return float(result)
        index = _index_of(interp, value)
        return None if index is None else float(index)
    if isinstance(value, str | bytes | bytearray):
        return None
    try:
        return float(value)
    except OverflowError as error:
        # `'%f' % 10**400` is CPython's own "int too large to convert to float".
        raise _Failure("OverflowError", str(error)) from None
    except (TypeError, ValueError):
        return None


class _PercentFormat:
    """One ``template % args`` render, for a ``str`` or a ``bytes``/``bytearray`` template."""

    def __init__(self, interp: Any, template: Any, args: Any) -> None:
        self.interp = interp
        self.template = template
        self.is_bytes = isinstance(template, bytes | bytearray)
        self.parts: list[Any] = []
        if isinstance(args, tuple):
            self.positional = list(args)
            self.tuple_operand = True
        else:
            self.positional = [args]
            self.tuple_operand = False
        self.mapping = args if self._is_mapping(args) else None
        self.next = 0
        self.keyed = False
        self.pending: Any = None
        self.has_pending = False

    def _is_mapping(self, args: Any) -> bool:
        if isinstance(args, bytes):
            return not self.is_bytes
        return isinstance(args, _MAPPINGS)

    # -- target fragments

    def _text(self, text: str) -> Any:
        return text if not self.is_bytes else text.encode("ascii")

    def _fill(self, char: str, count: int) -> Any:
        if count <= 0:
            return b"" if self.is_bytes else ""
        return self._text(char * count)

    def _finish(self) -> Any:
        joined = (b"" if self.is_bytes else "").join(self.parts)
        return bytearray(joined) if isinstance(self.template, bytearray) else joined

    def _check_size(self, count: int) -> None:
        """Refuse a width or precision whose output the memory budget cannot hold."""
        tracker = getattr(self.interp, "resources", None)
        if tracker is None or tracker.max_memory is None or count <= 0:
            return
        try:
            tracker.check_repeat_size(1, count)
        except ResourceError as error:
            raise self.interp.resource_exit(error) from None

    # -- the walk

    def run(self) -> Any:
        template = self.template
        length = len(template)
        marker = 37 if self.is_bytes else "%"
        index = 0
        while index < length:
            found = template.find(marker, index)
            if found < 0:
                found = length
            if found > index:
                self.parts.append(template[index:found])
            if found >= length:
                break
            index = found + 1
            if index < length and template[index] == marker:
                self.parts.append(self._text("%"))
                index += 1
                continue
            index = self._directive(index, found)
        if self.mapping is None and self.next < len(self.positional):
            noun = "bytes" if self.is_bytes else "string"
            raise _Failure(
                "TypeError",
                f"not all arguments converted during {noun} formatting "
                f"(required {self.next}, got {len(self.positional)})",
            )
        return self._finish()

    def _directive(self, start: int, offset: int) -> int:
        """Renders the directive whose ``%`` sits at ``offset``; returns the index after it."""
        template = self.template
        key: Any = None
        index = start
        if index < len(template) and _char(template, index) == "(":
            if self.mapping is None:
                raise _Failure(
                    "TypeError", f"format requires a mapping, not {self._positional_type()}"
                )
            key_end = _find_key_end(template, index + 1)
            if key_end is None:
                raise _Failure(
                    "ValueError", f"stray % or incomplete format key at position {offset}"
                )
            key = template[index + 1 : key_end]
            index = key_end + 1
            self._lookup(key)
        elif self.keyed:
            raise _Failure(
                "ValueError", f"format requires a parenthesised mapping key at position {offset}"
            )
        spec, conversion, index = self._parse(index, offset)
        value = self._next_argument(True)
        argument = _Argument(key, self.next if self.tuple_operand else None)
        if conversion == "s" or (conversion == "b" and self.is_bytes):
            rendered = self._text_operand(value, spec, argument)
        elif conversion in ("r", "a"):
            rendered = self._repr_operand(value, conversion, spec)
        elif conversion == "c":
            rendered = self._char_operand(value, spec, argument)
        elif conversion in ("d", "i", "u"):
            rendered = self._integer(value, 10, conversion, spec, argument)
        elif conversion == "o":
            rendered = self._integer(value, 8, conversion, spec, argument)
        elif conversion in ("x", "X"):
            rendered = self._integer(value, 16, conversion, spec, argument)
        elif conversion in ("e", "E", "f", "F", "g", "G"):
            rendered = self._float(value, conversion, spec, argument)
        else:
            raise self._unsupported(offset, index - 1)
        self.parts.append(rendered)
        return index

    def _positional_type(self) -> str:
        if self.tuple_operand or not self.positional:
            return "tuple"
        return self.interp.type_name(self.positional[0])

    def _lookup(self, key: Any) -> None:
        from sandbox.rt.ops import getitem

        self.pending = getitem(self.interp, self.mapping, key)
        self.has_pending = True
        self.keyed = True

    def _next_argument(self, allow_single: bool) -> Any:
        if self.has_pending:
            self.has_pending = False
            value, self.pending = self.pending, None
            return value
        if (
            not self.keyed
            and (allow_single or self.tuple_operand)
            and self.next < len(self.positional)
        ):
            self.next += 1
            return self.positional[self.next - 1]
        raise _Failure(
            "TypeError", f"not enough arguments for format string (got {len(self.positional)})"
        )

    def _parse(self, start: int, offset: int) -> tuple[_Directive, str, int]:
        template = self.template
        length = len(template)
        spec = _Directive()
        index = start
        while index < length:
            flag = _char(template, index)
            if flag == "-":
                spec.left = True
            elif flag == "+":
                spec.sign = "+"
            elif flag == " ":
                if spec.sign is None:
                    spec.sign = " "
            elif flag == "#":
                spec.alternate = True
            elif flag == "0":
                spec.zero = True
            else:
                break
            index += 1
        if index < length and _char(template, index) == "*":
            width = self._star("width", _ISIZE_MAX, offset)
            spec.left |= width < 0
            spec.width = abs(width)
            index += 1
        else:
            spec.width, index = _parse_number(template, index, _ISIZE_MAX, "width", offset)
        if index < length and _char(template, index) == ".":
            index += 1
            if index < length and _char(template, index) == "*":
                spec.precision = max(self._star("precision", _I32_MAX, offset), 0)
                index += 1
            else:
                spec.precision, index = _parse_number(
                    template, index, _I32_MAX, "precision", offset
                )
        if index < length and _char(template, index) in ("h", "l", "L"):
            index += 1
        if index >= length:
            raise _Failure("ValueError", f"stray % at position {offset}")
        return spec, _char(template, index), index + 1

    def _star(self, field: str, maximum: int, offset: int) -> int:
        """The value a ``*`` width or precision names."""
        if self.keyed:
            raise _Failure(
                "ValueError",
                f"* cannot be used with a parenthesised mapping key at position {offset}",
            )
        value = self._next_argument(False)
        argument = _Argument(position=self.next)
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, int):
            if abs(value) <= maximum or (field == "precision" and value == -_I32_MAX - 1):
                return value
            raise argument.error("OverflowError", f"too big for {field}")
        raise argument.error("TypeError", f"* requires int, not {self.interp.type_name(value)}")

    def _unsupported(self, start: int, index: int) -> _Failure:
        conversion = _char(self.template, index) if index < len(self.template) else "%"
        if self.is_bytes:
            if conversion.isascii() and conversion.isalpha():
                return _Failure(
                    "ValueError", f"unsupported format %{conversion} at position {start}"
                )
            code = ord(conversion)
            description = f"'{conversion}'" if 0x20 <= code <= 0x7E else f"with code 0x{code:02x}"
        else:
            if conversion.isascii() and conversion.isalpha():
                return _Failure(
                    "ValueError", f"unsupported format %{conversion} at position {start}"
                )
            if conversion == "'":
                description = '"\'"'
            elif " " <= conversion <= "~":
                description = f"'{conversion}'"
            elif conversion.isprintable():
                description = f"'{conversion}' (U+{ord(conversion):04X})"
            else:
                description = f"U+{ord(conversion):04X}"
        return _Failure(
            "ValueError",
            f"stray % at position {start} or unexpected format character {description} "
            f"at position {index}",
        )

    # -- padding

    def _pad(
        self, sign: str, prefix: str, body: Any, body_len: int, zero_fill: bool, spec: _Directive
    ) -> Any:
        padding = spec.width - len(sign) - len(prefix) - body_len
        if padding <= 0 and not sign and not prefix:
            return body
        self._check_size(padding)
        sign_part = self._text(sign)
        prefix_part = self._text(prefix)
        if spec.left:
            return sign_part + prefix_part + body + self._fill(" ", padding)
        if zero_fill:
            return sign_part + prefix_part + self._fill("0", padding) + body
        return self._fill(" ", padding) + sign_part + prefix_part + body

    # -- the conversions

    def _text_operand(self, value: Any, spec: _Directive, argument: _Argument) -> Any:
        if self.is_bytes:
            data = _as_bytes(value)
            if data is None:
                raise argument.error(
                    "TypeError",
                    "%b requires a bytes-like object, or an object that implements __bytes__, "
                    f"not {self.interp.type_name(value)}",
                )
            if spec.precision is not None:
                data = data[: spec.precision]
            return self._pad("", "", data, len(data), False, spec)
        text = str_of(self.interp, value)
        if spec.precision is not None:
            text = text[: spec.precision]
        return self._pad("", "", self._text(text), len(text), False, spec)

    def _repr_operand(self, value: Any, conversion: str, spec: _Directive) -> Any:
        text = repr_of(self.interp, value)
        if self.is_bytes or conversion == "a":
            text = text.encode("ascii", "backslashreplace").decode("ascii")
        if spec.precision is not None:
            text = text[: spec.precision]
        return self._pad("", "", self._text(text), len(text), False, spec)

    def _char_operand(self, value: Any, spec: _Directive, argument: _Argument) -> Any:
        if self.is_bytes:
            return self._pad("", "", bytes([self._byte_char(value, argument)]), 1, False, spec)
        return self._pad("", "", self._text(self._char_text(value, argument)), 1, False, spec)

    def _char_text(self, value: Any, argument: _Argument) -> str:
        if isinstance(value, bool):
            return chr(int(value))
        if isinstance(value, int):
            return _char_from_code(value, argument)
        if isinstance(value, str):
            if len(value) == 1:
                return value
            raise argument.error(
                "TypeError",
                "%c requires an integer or a unicode character, "
                f"not a string of length {len(value)}",
            )
        index = _index_of(self.interp, value)
        if index is not None:
            return self._char_text(index, argument)
        raise argument.error(
            "TypeError",
            f"%c requires an integer or a unicode character, not {self.interp.type_name(value)}",
        )

    def _byte_char(self, value: Any, argument: _Argument) -> int:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, int):
            if 0 <= value <= 0xFF:
                return value
            raise argument.error("OverflowError", "%c argument not in range(256)")
        data = _as_bytes(value)
        if data is not None:
            if len(data) == 1:
                return data[0]
            raise argument.error(
                "TypeError",
                "%c requires an integer in range(256) or a single byte, "
                f"not a {self.interp.type_name(value)} object of length {len(data)}",
            )
        index = _index_of(self.interp, value)
        if index is not None:
            return self._byte_char(index, argument)
        raise argument.error(
            "TypeError",
            "%c requires an integer in range(256) or a single byte, "
            f"not {self.interp.type_name(value)}",
        )

    def _integer(
        self, value: Any, base: int, conversion: str, spec: _Directive, argument: _Argument
    ) -> Any:
        decimal = conversion in ("d", "i", "u")
        operand = self._integer_operand(value, conversion, decimal, argument)
        if spec.precision is not None and spec.precision > _MAX_INTEGER_PRECISION:
            raise _Failure("OverflowError", "precision too large")
        try:
            if base == 10:
                # Only decimal is bounded by CPython's 4300-digit conversion limit.
                digits = str(abs(operand))
            elif base == 8:
                digits = format(abs(operand), "o")
            elif conversion == "X":
                digits = format(abs(operand), "X")
            else:
                digits = format(abs(operand), "x")
        except ValueError as error:
            raise _Failure("ValueError", str(error)) from None
        if spec.precision is not None and len(digits) < spec.precision:
            self._check_size(spec.precision)
            digits = digits.rjust(spec.precision, "0")
        prefix = ""
        if spec.alternate:
            if base == 8:
                prefix = "0o"
            elif base == 16:
                prefix = "0X" if conversion == "X" else "0x"
        return self._pad(
            _number_sign(operand < 0, spec),
            prefix,
            self._text(digits),
            len(digits),
            spec.zero,
            spec,
        )

    def _integer_operand(
        self, value: Any, conversion: str, decimal: bool, argument: _Argument
    ) -> int:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, int):
            return value
        if decimal:
            if isinstance(value, float):
                # Truncates toward zero, and raises CPython's infinity/NaN errors itself.
                try:
                    return int(value)
                except (OverflowError, ValueError) as error:
                    raise _Failure(type(error).__name__, str(error)) from None
            number = _int_of(self.interp, value)
            if number is not None:
                return number
        index = _index_of(self.interp, value)
        if index is not None:
            return index
        requirement = "a real number" if decimal else "an integer"
        raise argument.error(
            "TypeError",
            f"%{conversion} requires {requirement}, not {self.interp.type_name(value)}",
        )

    def _float(self, value: Any, conversion: str, spec: _Directive, argument: _Argument) -> Any:
        number = _float_of(self.interp, value)
        if number is None:
            raise argument.error(
                "TypeError",
                f"%{conversion} requires a real number, not {self.interp.type_name(value)}",
            )
        precision = 6 if spec.precision is None else spec.precision
        if precision > _MAX_FLOAT_PRECISION:
            raise _Failure("ValueError", "precision too big")
        if math.isfinite(number):
            self._check_size(precision)
        # The mini-language's own order, ``[[fill]align][sign][#][0][width][.precision][type]``:
        # a ``+`` before ``<`` would read as the fill character.
        align = "<" if spec.left else ""
        sign = spec.sign or ""
        alternate = "#" if spec.alternate else ""
        zero = "0" if spec.zero and not spec.left else ""
        width = str(spec.width) if spec.width else ""
        try:
            text = format(number, f"{align}{sign}{alternate}{zero}{width}.{precision}{conversion}")
        except (OverflowError, ValueError) as error:
            raise _Failure(type(error).__name__, str(error)) from None
        return self._text(text)


def _char_from_code(code: int, argument: _Argument) -> str:
    """The character for a ``str`` ``%c`` code point; surrogates are rejected like ``chr()``."""
    if 0 <= code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF:
        return chr(code)
    raise argument.error("OverflowError", "%c argument not in range(0x110000)")


def _number_sign(negative: bool, spec: _Directive) -> str:
    """The sign printf emits: ``-`` for negatives, else ``+`` or a space on request."""
    if negative:
        return "-"
    if spec.sign == "+":
        return "+"
    if spec.sign == " ":
        return " "
    return ""


def percent_format(interp: Any, template: Any, args: Any) -> Any:
    """``template % args`` for a ``str``, ``bytes`` or ``bytearray`` template."""
    try:
        return _PercentFormat(interp, template, args).run()
    except _Failure as failure:
        raise interp.fail(EXCEPTION_CLASSES[failure.kind](failure.message)) from None


def str_maketrans(interp: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    """``str.maketrans(x, y=None, z=None)``: the table ``str.translate`` reads."""
    if kwargs:
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"]("str.maketrans() takes no keyword arguments")
        )
    if not args:
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"]("maketrans expected at least 1 argument, got 0")
        )
    if len(args) > 3:
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"maketrans expected at most 3 arguments, got {len(args)}"
            )
        )
    table: dict[int, Any] = {}
    if len(args) == 1:
        source = args[0]
        if not isinstance(source, dict):
            raise interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    "if you give only one argument to maketrans it must be a dict"
                )
            )
        for key, value in source.items():
            table[_translate_key(interp, key)] = value
        return table
    first, second = args[0], args[1]
    if not isinstance(first, str):
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                "first maketrans argument must be a string if there is a second argument"
            )
        )
    if not isinstance(second, str):
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"maketrans() argument 2 must be str, not {interp.type_name(second)}"
            )
        )
    if len(first) != len(second):
        raise interp.fail(
            EXCEPTION_CLASSES["ValueError"](
                "the first two maketrans arguments must have equal length"
            )
        )
    for source, target in zip(first, second, strict=True):
        table[ord(source)] = ord(target)
    if len(args) == 3:
        deleted = args[2]
        if not isinstance(deleted, str):
            raise interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    f"maketrans() argument 3 must be str, not {interp.type_name(deleted)}"
                )
            )
        for source in deleted:
            table[ord(source)] = None
    return table


def _translate_key(interp: Any, key: Any) -> int:
    """A ``maketrans`` table key as a code point, with the reference's two refusals."""
    if isinstance(key, str):
        if len(key) != 1:
            raise interp.fail(
                EXCEPTION_CLASSES["ValueError"](
                    "string keys in translatetable must be of length 1"
                )
            )
        return ord(key)
    if isinstance(key, int):
        return int(key)
    raise interp.fail(
        EXCEPTION_CLASSES["TypeError"]("keys in translate table mustbe strings or integers")
    )


def str_translate(interp: Any, text: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    """``str.translate(table)``: a lookup miss keeps the character, ``None`` drops it."""
    from sandbox.rt.ops import getitem

    if kwargs:
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"]("str.translate() takes no keyword arguments")
        )
    if not args:
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"]("str.translate() takes exactly one argument (0 given)")
        )
    if len(args) > 1:
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"str.translate() takes exactly one argument ({len(args)} given)"
            )
        )
    table = args[0]
    pieces: list[str] = []
    for character in text:
        try:
            mapped = getitem(interp, table, ord(character))
        except MontyExit as exc:
            if isinstance(exc.value, LookupError):
                pieces.append(character)
                continue
            raise
        pieces.append(_translated(interp, mapped))
    return "".join(pieces)


def _translated(interp: Any, mapped: Any) -> str:
    """One ``translate`` value: a replacement string, a code point, or nothing at all."""
    if mapped is None:
        return ""
    if isinstance(mapped, str):
        return mapped
    if isinstance(mapped, bool):
        return chr(int(mapped))
    if isinstance(mapped, int):
        if not 0 <= mapped < 0x110000 or 0xD800 <= mapped <= 0xDFFF:
            raise interp.fail(
                EXCEPTION_CLASSES["ValueError"]("character mapping must be in range(0x110000)")
            )
        return chr(mapped)
    raise interp.fail(
        EXCEPTION_CLASSES["TypeError"]("character mapping must return integer, None or str")
    )
