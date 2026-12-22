"""Data modules: ``json``, ``csv``, ``tomllib``, ``base64``, ``binascii`` and ``hashlib``.

``json`` is Monty's own scanner and encoder rather than the host's (``docs/limitations/json.md``):
four entry points, three number hooks, a nesting limit, and no ``JSONEncoder``/``JSONDecoder``.
Every message is CPython's wording, which is what ``reff/crates/monty/test_cases/json__*.py``
pins, except where the limitations page documents a divergence. The remaining modules delegate to
the host for the parts whose behaviour is identical.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import re
import tomllib
from typing import Any

from pymonty.rt import exceptions
from pymonty.rt.classes import (
    BoundMethod,
    NativeClass,
    NativeFunction,
    SandboxClass,
    SandboxFunction,
    SandboxInstance,
)
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.stdlib._facade import SandboxModule, fn, klass, module

_MISSING = object()


# ---------------------------------------------------------------------------
# json
# ---------------------------------------------------------------------------

_JSON_RECURSION_LIMIT = 200
_JSON_WHITESPACE = re.compile(r"[ \t\n\r]*")
_JSON_NUMBER = re.compile(r"(-?(?:0|[1-9]\d*))(\.\d+)?([eE][-+]?\d+)?")
_JSON_CHUNK = re.compile(r'(.*?)(["\\\x00-\x1f])', re.DOTALL)
_JSON_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_JSON_CONSTANTS = {"NaN": float("nan"), "Infinity": float("inf"), "-Infinity": float("-inf")}


class JSONDecodeError(ValueError):
    """``json.JSONDecodeError``: a ``ValueError`` carrying only its message in the sandbox."""

    __slots__ = ()

    def __init__(self, *args: Any) -> None:
        if len(args) != 1:
            raise TypeError("JSONDecodeError takes a single message")
        super().__init__(args[0])


#: ``type(exc).__name__`` for ``MontyRuntimeError``, which names a native exception by its first
#: registered class. A module-scoped exception has no entry in the core table, so it reports the
#: bare ``ValueError`` the reference does not; see the seam report for the hook this should use.
exceptions._BY_CLASS.setdefault(JSONDecodeError, "JSONDecodeError")


def _decode_error(message: str, text: str, index: int) -> JSONDecodeError:
    index = min(index, len(text))
    lineno = text.count("\n", 0, index) + 1
    column = index + 1 if lineno == 1 else index - text.rindex("\n", 0, index)
    return JSONDecodeError(f"{message}: line {lineno} column {column} (char {index})")


def _json_skip_space(text: str, index: int) -> int:
    match = _JSON_WHITESPACE.match(text, index)
    return len(text) if match is None else match.end()


def _json_string(text: str, index: int) -> tuple[str, int]:
    """Scan one string literal, ``index`` sitting just past its opening quote."""
    begin = index - 1
    chunks: list[str] = []
    while True:
        match = _JSON_CHUNK.match(text, index)
        if match is None:
            raise _decode_error("Unterminated string starting at", text, begin)
        content, terminator = match.groups()
        index = match.end()
        if content:
            chunks.append(content)
        if terminator == '"':
            return "".join(chunks), index
        if terminator != "\\":
            raise _decode_error("Invalid control character at", text, index - 1)
        escaped = text[index : index + 1]
        if not escaped:
            raise _decode_error("Unterminated string starting at", text, begin)
        if escaped != "u":
            try:
                chunks.append(_JSON_ESCAPES[escaped])
            except KeyError:
                raise _decode_error("Invalid \\escape", text, index - 1) from None
            index += 1
            continue
        digits = text[index + 1 : index + 5]
        if len(digits) != 4:
            raise _decode_error("Invalid \\uXXXX escape", text, index)
        try:
            code = int(digits, 16)
        except ValueError:
            raise _decode_error("Invalid \\uXXXX escape", text, index) from None
        index += 5
        if 0xD800 <= code <= 0xDBFF and text[index : index + 2] == "\\u":
            low = text[index + 2 : index + 6]
            try:
                low_code = int(low, 16) if len(low) == 4 else -1
            except ValueError:
                low_code = -1
            if 0xDC00 <= low_code <= 0xDFFF:
                code = 0x10000 + ((code - 0xD800) << 10) + (low_code - 0xDC00)
                index += 6
        chunks.append(chr(code))


class _JsonScanner:
    """The decoder behind ``json.loads``: Monty's limits over CPython's message wording."""

    __slots__ = ("constant_hook", "float_hook", "int_hook", "text")

    def __init__(self, text: str, float_hook: Any, int_hook: Any, constant_hook: Any) -> None:
        self.text = text
        self.float_hook = float_hook
        self.int_hook = int_hook
        self.constant_hook = constant_hook

    def document(self) -> Any:
        text = self.text
        index = _json_skip_space(text, 0)
        value, index = self.value(index, 0)
        index = _json_skip_space(text, index)
        if index != len(text):
            raise _decode_error("Extra data", text, index)
        return value

    def value(self, index: int, depth: int) -> tuple[Any, int]:
        text = self.text
        if index >= len(text):
            raise _decode_error("Expecting value", text, index)
        char = text[index]
        if char == '"':
            return _json_string(text, index + 1)
        if char == "{":
            return self.object(index + 1, depth)
        if char == "[":
            return self.array(index + 1, depth)
        if text.startswith("null", index):
            return None, index + 4
        if text.startswith("true", index):
            return True, index + 4
        if text.startswith("false", index):
            return False, index + 5
        return self.number(index)

    def peek(self, index: int) -> None:
        """Validate that a value can start at ``index``, as ``jiter`` peeks before the limit."""
        text = self.text
        if index >= len(text):
            raise _decode_error("Expecting value", text, index)
        if text[index] in '"{[' or text.startswith(("null", "true", "false"), index):
            return
        if _JSON_NUMBER.match(text, index) or text.startswith(
            ("NaN", "Infinity", "-Infinity"), index
        ):
            return
        raise _decode_error("Expecting value", text, index)

    def first_value_index(self, index: int) -> int:
        """Where an object's first value starts; fails as ``jiter`` does before the limit."""
        text = self.text
        _, index = _json_string(text, index + 1)
        index = _json_skip_space(text, index)
        if text[index : index + 1] != ":":
            raise _decode_error("Expecting ':' delimiter", text, index)
        index = _json_skip_space(text, index + 1)
        self.peek(index)
        return index

    def number(self, index: int) -> tuple[Any, int]:
        text = self.text
        match = _JSON_NUMBER.match(text, index)
        if match is not None:
            integer, fraction, exponent = match.groups()
            if fraction or exponent:
                token = integer + (fraction or "") + (exponent or "")
                value = self.float_hook(token) if self.float_hook else float(token)
            else:
                value = self.int_hook(integer) if self.int_hook else int(integer)
            return value, match.end()
        for literal in ("NaN", "Infinity", "-Infinity"):
            if text.startswith(literal, index):
                value = (
                    self.constant_hook(literal) if self.constant_hook else _JSON_CONSTANTS[literal]
                )
                return value, index + len(literal)
        raise _decode_error("Expecting value", text, index)

    def array(self, index: int, depth: int) -> tuple[list[Any], int]:
        text = self.text
        index = _json_skip_space(text, index)
        if text[index : index + 1] == "]":
            return [], index + 1
        if depth >= _JSON_RECURSION_LIMIT:
            self.peek(index)
            raise _decode_error("recursion limit exceeded", text, index)
        values: list[Any] = []
        while True:
            value, index = self.value(index, depth + 1)
            values.append(value)
            index = _json_skip_space(text, index)
            char = text[index : index + 1]
            if char == "]":
                return values, index + 1
            if char != ",":
                raise _decode_error("Expecting ',' delimiter", text, index)
            comma = index
            index = _json_skip_space(text, index + 1)
            if text[index : index + 1] == "]":
                raise _decode_error("Illegal trailing comma before end of array", text, comma)

    def object(self, index: int, depth: int) -> tuple[dict[Any, Any], int]:
        text = self.text
        index = _json_skip_space(text, index)
        if text[index : index + 1] == "}":
            return {}, index + 1
        if text[index : index + 1] != '"':
            raise _decode_error("Expecting property name enclosed in double quotes", text, index)
        if depth >= _JSON_RECURSION_LIMIT:
            index = self.first_value_index(index)
            raise _decode_error("recursion limit exceeded", text, index)
        result: dict[Any, Any] = {}
        while True:
            key, index = _json_string(text, index + 1)
            index = _json_skip_space(text, index)
            if text[index : index + 1] != ":":
                raise _decode_error("Expecting ':' delimiter", text, index)
            index = _json_skip_space(text, index + 1)
            value, index = self.value(index, depth + 1)
            result[key] = value
            index = _json_skip_space(text, index)
            char = text[index : index + 1]
            if char == "}":
                return result, index + 1
            if char != ",":
                raise _decode_error("Expecting ',' delimiter", text, index)
            comma = index
            index = _json_skip_space(text, index + 1)
            if text[index : index + 1] == "}":
                raise _decode_error("Illegal trailing comma before end of object", text, comma)
            if text[index : index + 1] != '"':
                raise _decode_error(
                    "Expecting property name enclosed in double quotes", text, index
                )


def _json_text(interp: Any, source: Any) -> str:
    """The document text of a ``loads``/``load`` argument, with Monty's BOM rules."""
    if isinstance(source, str):
        if source.startswith("\ufeff"):
            raise _decode_error("Unexpected UTF-8 BOM (decode using utf-8-sig)", source, 0)
        return source
    if isinstance(source, bytes | bytearray):
        text = bytes(source).decode("utf-8")
        return text[1:] if text.startswith("\ufeff") else text
    raise TypeError(
        f"the JSON object must be str, bytes or bytearray, not {interp.type_name(source)}"
    )


def _number_hook(interp: Any, value: Any) -> Any:
    """A sandbox callback for a number token, or ``None`` when the hook is not set.

    Monty truth-tests each hook, once, in ``parse_float``/``parse_int``/``parse_constant`` order.
    """
    if value is _MISSING or not interp.truth(value):
        return None
    return lambda token: interp.call(value, (token,), {}, None)


def _json_scanner(interp: Any, text: str, kwargs: dict[str, Any]) -> _JsonScanner:
    float_hook = _number_hook(interp, kwargs.pop("parse_float", _MISSING))
    int_hook = _number_hook(interp, kwargs.pop("parse_int", _MISSING))
    constant_hook = _number_hook(interp, kwargs.pop("parse_constant", _MISSING))
    if kwargs:
        name = next(iter(kwargs))
        raise TypeError(f"JSONDecoder.__init__() got an unexpected keyword argument {name!r}")
    return _JsonScanner(text, float_hook, int_hook, constant_hook)


def _loads(interp: Any) -> Any:
    def loads_(*args: Any, **kwargs: Any) -> Any:
        if len(args) > 1:
            raise TypeError(f"loads() takes 1 positional argument but {len(args)} were given")
        if args:
            if "s" in kwargs:
                raise TypeError("loads() got multiple values for argument 's'")
            source = args[0]
        else:
            if "s" not in kwargs:
                raise TypeError("loads() missing 1 required positional argument: 's'")
            source = kwargs.pop("s")
        scanner = _json_scanner(interp, _json_text(interp, source), kwargs)
        return scanner.document()

    return loads_


def _load(interp: Any) -> Any:
    def load_(*args: Any, **kwargs: Any) -> Any:
        if len(args) > 1:
            raise TypeError(f"load() takes 1 positional argument but {len(args)} were given")
        if args:
            if "fp" in kwargs:
                raise TypeError("load() got multiple values for argument 'fp'")
            source = args[0]
        else:
            if "fp" not in kwargs:
                raise TypeError("load() missing 1 required positional argument: 'fp'")
            source = kwargs.pop("fp")
        if kwargs:
            name = next(iter(kwargs))
            raise TypeError(f"JSONDecoder.__init__() got an unexpected keyword argument {name!r}")
        text = interp.call(interp.getattr(source, "read"), (), {}, None)
        return _JsonScanner(_json_text(interp, text), None, None, None).document()

    return load_


class _EncoderOptions:
    """One ``dumps``/``dump`` call's encoder configuration."""

    __slots__ = (
        "allow_nan",
        "allow_nan_value",
        "default",
        "deferred",
        "ensure_ascii",
        "indent",
        "item_separator",
        "key_separator",
        "skipkeys",
        "skipkeys_value",
        "sort_keys",
        "sort_keys_value",
    )

    def __init__(self) -> None:
        self.indent: str | None = None
        self.item_separator = ", "
        self.key_separator = ": "
        self.ensure_ascii = True
        self.allow_nan = True
        self.sort_keys = False
        self.skipkeys = False
        self.default: Any = None
        self.deferred = False
        self.allow_nan_value: Any = None
        self.sort_keys_value: Any = None
        self.skipkeys_value: Any = None


def _json_sequence(interp: Any, value: Any) -> list[Any] | None:
    del interp
    if isinstance(value, list | tuple | str):
        return list(value)
    return None


def _json_separator(interp: Any, value: Any, position: int) -> str:
    if not isinstance(value, str):
        raise TypeError(
            f"make_encoder() argument {position} must be str, not {interp.type_name(value)}"
        )
    return value


def _json_indent(interp: Any, value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, bool | int):
        return " " * max(int(value), 0)
    raise TypeError(f"can't multiply sequence by non-int of type '{interp.type_name(value)}'")


def _encoder_options(
    interp: Any, obj: Any, kwargs: dict[str, Any], *, dump: bool
) -> _EncoderOptions:
    """``JSONEncoder.__init__``'s option handling, in CPython's order (see ``json/dump.rs``)."""
    indent = kwargs.pop("indent", None)
    sort_keys = kwargs.pop("sort_keys", False)
    ensure_ascii = kwargs.pop("ensure_ascii", True)
    allow_nan = kwargs.pop("allow_nan", True)
    separators = kwargs.pop("separators", None)
    skipkeys = kwargs.pop("skipkeys", False)
    default = kwargs.pop("default", None)
    if kwargs:
        name = next(iter(kwargs))
        raise TypeError(f"JSONEncoder.__init__() got an unexpected keyword argument {name!r}")
    options = _EncoderOptions()
    if (
        not interp.truth(skipkeys)
        and interp.truth(ensure_ascii)
        and interp.truth(allow_nan)
        and indent is None
        and separators is None
        and default is None
        and not interp.truth(sort_keys)
    ):
        return options
    is_str = isinstance(obj, str)
    checks_indent = dump or not is_str
    checks_separators = not is_str
    _json_separators_shape(interp, separators)
    options.ensure_ascii = interp.truth(ensure_ascii)
    if checks_indent:
        options.indent = _json_indent(interp, indent)
    if checks_separators:
        pair = _json_separators_pair(interp, separators)
        if pair is not None:
            options.item_separator, options.key_separator = pair
    options.default = default
    if dump:
        options.deferred = True
        options.allow_nan_value = allow_nan
        options.sort_keys_value = sort_keys
        options.skipkeys_value = skipkeys
    elif checks_separators:
        options.sort_keys = interp.truth(sort_keys)
        options.skipkeys = interp.truth(skipkeys)
        options.allow_nan = interp.truth(allow_nan)
    if options.indent is not None and separators is None:
        options.item_separator = ","
        options.key_separator = ": "
    return options


def _json_separator_items(interp: Any, value: Any) -> list[Any] | None:
    """``separators`` as the two items it unpacks to, or ``None`` for ``None``."""
    if value is None:
        return None
    items = _json_sequence(interp, value)
    if items is None:
        raise TypeError(f"cannot unpack non-iterable {interp.type_name(value)} object")
    if len(items) != 2:
        raise ValueError(
            f"too many values to unpack (expected 2, got {len(items)})"
            if len(items) > 2
            else f"not enough values to unpack (expected 2, got {len(items)})"
        )
    return items


def _json_separators_shape(interp: Any, value: Any) -> None:
    """The unpacking check ``JSONEncoder.__init__`` makes before it touches ``indent``."""
    _json_separator_items(interp, value)


def _json_separators_pair(interp: Any, value: Any) -> tuple[str, str] | None:
    """The separators as strings, after the shape has been accepted."""
    items = _json_separator_items(interp, value)
    if items is None:
        return None
    return _json_separator(interp, items[0], 6), _json_separator(interp, items[1], 5)


def _json_key_allowed(value: Any) -> bool:
    return value is None or isinstance(value, str | bool | int | float)


def _json_encode_string(text: str, ensure_ascii: bool) -> str:
    out = ['"']
    for char in text:
        code = ord(char)
        if char == '"':
            out.append('\\"')
        elif char == "\\":
            out.append("\\\\")
        elif char == "\n":
            out.append("\\n")
        elif char == "\r":
            out.append("\\r")
        elif char == "\t":
            out.append("\\t")
        elif char == "\b":
            out.append("\\b")
        elif char == "\f":
            out.append("\\f")
        elif code < 0x20:
            out.append(f"\\u{code:04x}")
        elif not ensure_ascii or (0x20 <= code < 0x7F):
            out.append(char)
        elif code <= 0xFFFF:
            out.append(f"\\u{code:04x}")
        else:
            astral = code - 0x10000
            out.append(f"\\u{0xD800 + (astral >> 10):04x}\\u{0xDC00 + (astral & 0x3FF):04x}")
    out.append('"')
    return "".join(out)


class _JsonEncoder:
    """Monty's encoder: one pass into chunks, containers marked for cycle detection."""

    __slots__ = ("active", "chunks", "interp", "options")

    def __init__(self, interp: Any, options: _EncoderOptions) -> None:
        self.interp = interp
        self.options = options
        self.chunks: list[str] = []
        self.active: set[int] = set()

    def document(self, value: Any) -> str:
        self.value(value, 0)
        return "".join(self.chunks)

    def value(self, value: Any, depth: int) -> None:
        if depth > self.interp.max_depth:
            raise EXCEPTION_CLASSES["RecursionError"]("maximum recursion depth exceeded")
        if value is None:
            self.chunks.append("null")
        elif isinstance(value, str):
            self.chunks.append(_json_encode_string(value, self.options.ensure_ascii))
        elif isinstance(value, bool):
            self.chunks.append("true" if value else "false")
        elif isinstance(value, int):
            self.chunks.append(str(int(value)))
        elif isinstance(value, float):
            self.chunks.append(self.float_text(value))
        elif isinstance(value, list | tuple):
            self.array(value, depth)
        elif isinstance(value, dict):
            self.object(value, depth)
        else:
            self.fallback(value, depth)

    def float_text(self, value: float) -> str:
        if value != value:
            token, name = "NaN", "nan"
        elif value == float("inf"):
            token, name = "Infinity", "inf"
        elif value == float("-inf"):
            token, name = "-Infinity", "-inf"
        else:
            return repr(value)
        options = self.options
        allowed = (
            self.interp.truth(options.allow_nan_value) if options.deferred else options.allow_nan
        )
        if not allowed:
            raise ValueError(f"Out of range float values are not JSON compliant: {name}")
        return token

    def indent(self, depth: int) -> None:
        indent = self.options.indent
        if indent is not None:
            self.chunks.append("\n")
            for _ in range(depth):
                self.chunks.append(indent)

    def array(self, items: Any, depth: int) -> None:
        identity = id(items)
        if identity in self.active:
            raise ValueError("Circular reference detected")
        self.active.add(identity)
        try:
            self.chunks.append("[")
            first = True
            for item in items:
                if not first:
                    self.chunks.append(self.options.item_separator)
                first = False
                self.indent(depth + 1)
                self.value(item, depth + 1)
            if not first:
                self.indent(depth)
            self.chunks.append("]")
        finally:
            self.active.discard(identity)

    def object(self, mapping: dict[Any, Any], depth: int) -> None:
        options = self.options
        identity = id(mapping)
        if identity in self.active:
            raise ValueError("Circular reference detected")
        self.active.add(identity)
        try:
            entries = list(mapping.items())
            sort_keys = (
                bool(entries) and self.interp.truth(options.sort_keys_value)
                if options.deferred
                else options.sort_keys
            )
            if not options.deferred:
                if options.skipkeys:
                    entries = [(k, v) for k, v in entries if _json_key_allowed(k)]
                else:
                    for key, _ in entries:
                        if not _json_key_allowed(key):
                            self.invalid_key(key)
            if sort_keys:
                entries.sort(key=_json_entry_key)
            self.chunks.append("{")
            index = 0
            for key, value in entries:
                if (
                    options.deferred
                    and not _json_key_allowed(key)
                    and self.interp.truth(options.skipkeys_value)
                ):
                    continue
                if index:
                    self.chunks.append(options.item_separator)
                self.indent(depth + 1)
                self.key(key)
                self.chunks.append(options.key_separator)
                self.value(value, depth + 1)
                index += 1
            if index:
                self.indent(depth)
            self.chunks.append("}")
        finally:
            self.active.discard(identity)

    def key(self, key: Any) -> None:
        if isinstance(key, str):
            self.chunks.append(_json_encode_string(key, self.options.ensure_ascii))
            return
        self.chunks.append('"')
        if key is None:
            self.chunks.append("null")
        elif isinstance(key, bool):
            self.chunks.append("true" if key else "false")
        elif isinstance(key, int):
            self.chunks.append(str(int(key)))
        elif isinstance(key, float):
            self.chunks.append(self.float_text(key))
        else:
            self.invalid_key(key)
            return
        self.chunks.append('"')

    def invalid_key(self, key: Any) -> None:
        raise TypeError(
            f"keys must be str, int, float, bool or None, not {self.interp.type_name(key)}"
        )

    def fallback(self, value: Any, depth: int) -> None:
        default = self.options.default
        if default is None:
            name = self.interp.type_name(value)
            if not self.interp.is_sandbox_instance(value):
                name = name.rsplit(".", 1)[-1]
            raise TypeError(f"Object of type {name} is not JSON serializable")
        identity = id(value)
        marked = not isinstance(
            value,
            NativeFunction | NativeClass | SandboxClass | SandboxFunction | BoundMethod | type,
        )
        if marked:
            if identity in self.active:
                raise ValueError("Circular reference detected")
            self.active.add(identity)
        try:
            replacement = self.interp.call(default, (value,), {}, None)
            self.value(replacement, depth)
        finally:
            if marked:
                self.active.discard(identity)


def _json_entry_key(entry: tuple[Any, Any]) -> Any:
    return entry[0]


def _arity_error(name: str, allowed: int, given: int, keyword_only: int) -> TypeError:
    """CPython's "takes N positional arguments but M ... were given" wording."""
    text = f"{name}() takes {allowed} positional argument{'' if allowed == 1 else 's'}"
    if keyword_only:
        return TypeError(
            f"{text} but {given} positional argument{'' if given == 1 else 's'} "
            f"(and {keyword_only} keyword-only argument{'' if keyword_only == 1 else 's'})"
            " were given"
        )
    return TypeError(f"{text} but {given} were given")


def _dumps(interp: Any) -> Any:
    def dumps_(*args: Any, **kwargs: Any) -> str:
        if len(args) > 1:
            raise _arity_error("dumps", 1, len(args), len(kwargs))
        if args:
            if "obj" in kwargs:
                raise TypeError("dumps() got multiple values for argument 'obj'")
            obj = args[0]
        else:
            if "obj" not in kwargs:
                raise TypeError("dumps() missing 1 required positional argument: 'obj'")
            obj = kwargs.pop("obj")
        options = _encoder_options(interp, obj, kwargs, dump=False)
        return _JsonEncoder(interp, options).document(obj)

    return dumps_


def _dump(interp: Any) -> Any:
    def dump_(*args: Any, **kwargs: Any) -> None:
        if len(args) > 2:
            raise _arity_error("dump", 2, len(args), len(kwargs))
        bound = list(args)
        for name in ("obj", "fp")[len(args) :]:
            if name not in kwargs:
                raise TypeError(f"dump() missing 1 required positional argument: '{name}'")
            bound.append(kwargs.pop(name))
        obj, fp = bound
        options = _encoder_options(interp, obj, kwargs, dump=True)
        # Monty reaches the file object before a container's contents and last for a scalar.
        write = interp.getattr(fp, "write") if isinstance(obj, list | tuple | dict) else None
        text = _JsonEncoder(interp, options).document(obj)
        if write is None:
            write = interp.getattr(fp, "write")
        interp.call(write, (text,), {}, None)
        return None

    return dump_


def build_json(interp: Any) -> SandboxModule:
    attrs = {
        "dumps": fn("dumps", _dumps(interp)),
        "dump": fn("dump", _dump(interp)),
        "loads": fn("loads", _loads(interp)),
        "load": fn("load", _load(interp)),
        "JSONDecodeError": JSONDecodeError,
    }
    return module("json", attrs)


# ---------------------------------------------------------------------------
# csv
# ---------------------------------------------------------------------------

#: CPython's default `csv.field_size_limit()`, which the reference never lets change.
_CSV_FIELD_LIMIT = 131_072
_QUOTE_MINIMAL = 0
_QUOTE_ALL = 1
_QUOTE_NONNUMERIC = 2
_QUOTE_NONE = 3
_QUOTE_STRINGS = 4
_QUOTE_NOTNULL = 5
_CSV_DIALECT_NAMES = ("excel", "excel-tab", "unix")
_CSV_PARAMETERS = (
    "delimiter",
    "doublequote",
    "escapechar",
    "lineterminator",
    "quotechar",
    "quoting",
    "skipinitialspace",
    "strict",
)


class CsvError(Exception):
    """``_csv.Error``."""


CsvError.__module__ = "_csv"
CsvError.__qualname__ = "Error"
CsvError.__name__ = "Error"


class _DialectState:
    """The resolved formatting parameters a reader or writer runs with."""

    __slots__ = _CSV_PARAMETERS

    def __init__(self, interp: Any, base: Any, params: dict[str, Any]) -> None:
        supplied = _csv_parameters(interp, base, params)
        self.delimiter = _csv_required_char(
            interp, supplied, "delimiter", ",", "a unicode character"
        )
        self.doublequote = _csv_flag(interp, supplied, "doublequote", True)
        self.escapechar = _csv_optional_char(interp, supplied, "escapechar", None)
        self.lineterminator = _csv_text(interp, supplied, "lineterminator", "\r\n")
        self.quotechar = _csv_optional_char(interp, supplied, "quotechar", '"')
        self.quoting = _csv_quoting(interp, supplied)
        self.skipinitialspace = _csv_flag(interp, supplied, "skipinitialspace", False)
        self.strict = _csv_flag(interp, supplied, "strict", False)
        # An explicit `quotechar=None` with no `quoting` turns quoting off.
        if supplied["quotechar"] is None and supplied["quoting"] is _MISSING:
            self.quoting = _QUOTE_NONE
        if self.quoting != _QUOTE_NONE and self.quotechar is None:
            raise TypeError("quotechar must be set if quoting enabled")
        _csv_check_chars(self)

    def copy(self) -> _DialectState:
        clone = object.__new__(_DialectState)
        for parameter in _CSV_PARAMETERS:
            setattr(clone, parameter, getattr(self, parameter))
        return clone


def _csv_excel() -> _DialectState:
    dialect = object.__new__(_DialectState)
    dialect.delimiter = ","
    dialect.doublequote = True
    dialect.escapechar = None
    dialect.lineterminator = "\r\n"
    dialect.quotechar = '"'
    dialect.quoting = _QUOTE_MINIMAL
    dialect.skipinitialspace = False
    dialect.strict = False
    return dialect


def _csv_named_dialect(name: Any) -> _DialectState:
    if not isinstance(name, str) or name not in _CSV_DIALECT_NAMES:
        raise CsvError("unknown dialect")
    dialect = _csv_excel()
    if name == "excel-tab":
        dialect.delimiter = "\t"
    elif name == "unix":
        dialect.lineterminator = "\n"
        dialect.quoting = _QUOTE_ALL
    return dialect


def _csv_parameters(interp: Any, base: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Fill every unset parameter from ``base``, then convert them all (``dialect_new``)."""
    supplied = {name: params.get(name, _MISSING) for name in _CSV_PARAMETERS}
    if base is not None:
        source: Any = _csv_named_dialect(base) if isinstance(base, str) else base
        for name in _CSV_PARAMETERS:
            if supplied[name] is _MISSING:
                supplied[name] = _csv_attribute(interp, source, name)
    return supplied


def _csv_attribute(interp: Any, base: Any, name: str) -> Any:
    try:
        return interp.getattr(base, name)
    except MontyExit as exc:
        if isinstance(exc.value, AttributeError):
            return _MISSING
        raise


def _csv_char(
    interp: Any, supplied: dict[str, Any], name: str, default: str | None, expected: str
) -> str | None:
    value = supplied[name]
    if value is _MISSING:
        return default
    if not isinstance(value, str):
        raise TypeError(f'"{name}" must be {expected}, not {interp.type_name(value)}')
    if len(value) != 1:
        raise TypeError(f'"{name}" must be {expected}, not a string of length {len(value)}')
    return value


def _csv_required_char(
    interp: Any, supplied: dict[str, Any], name: str, default: str, expected: str
) -> str:
    value = _csv_char(interp, supplied, name, default, expected)
    assert value is not None
    return value


def _csv_optional_char(
    interp: Any, supplied: dict[str, Any], name: str, default: str | None
) -> str | None:
    value = supplied[name]
    if value is _MISSING:
        return default
    if value is None:
        return None
    return _csv_char(interp, supplied, name, None, "a unicode character or None")


def _csv_flag(interp: Any, supplied: dict[str, Any], name: str, default: bool) -> bool:
    value = supplied[name]
    return default if value is _MISSING else interp.truth(value)


def _csv_text(interp: Any, supplied: dict[str, Any], name: str, default: str) -> str:
    value = supplied[name]
    if value is _MISSING:
        return default
    if not isinstance(value, str):
        raise TypeError(f'"{name}" must be a string, not {interp.type_name(value)}')
    return value


def _csv_quoting(interp: Any, supplied: dict[str, Any]) -> int:
    value = supplied["quoting"]
    if value is _MISSING:
        return _QUOTE_MINIMAL
    if isinstance(value, bool):
        raise TypeError('"quoting" must be an integer, not bool')
    if isinstance(value, int):
        if not -(2**31) <= value < 2**31:
            raise OverflowError("Python int too large to convert to C int")
        if not 0 <= value <= 5:
            raise TypeError('bad "quoting" value')
        return value
    raise TypeError(f'"quoting" must be an integer, not {interp.type_name(value)}')


def _csv_check_chars(dialect: _DialectState) -> None:
    _csv_check_char(dialect, "delimiter", dialect.delimiter, True)
    _csv_check_char(dialect, "escapechar", dialect.escapechar, not dialect.skipinitialspace)
    _csv_check_char(dialect, "quotechar", dialect.quotechar, not dialect.skipinitialspace)
    _csv_distinct("delimiter", "escapechar", dialect.delimiter, dialect.escapechar)
    _csv_distinct("delimiter", "quotechar", dialect.delimiter, dialect.quotechar)
    _csv_distinct("escapechar", "quotechar", dialect.escapechar, dialect.quotechar)


def _csv_check_char(
    dialect: _DialectState, name: str, char: str | None, allow_space: bool
) -> None:
    if char is None:
        return
    if char in ("\r", "\n") or (char == " " and not allow_space):
        raise ValueError(f"bad {name} value")
    if char in dialect.lineterminator:
        raise ValueError(f"bad {name} or lineterminator value")


def _csv_distinct(name: str, other: str, first: str | None, second: str | None) -> None:
    if first is not None and first == second:
        raise ValueError(f"bad {name} or {other} value")


class _CsvParser:
    """CPython's ``parse_process_char`` state machine, one instance per record."""

    __slots__ = ("dialect", "field", "state", "unquoted")

    def __init__(self, dialect: _DialectState) -> None:
        self.dialect = dialect
        self.state = "start_record"
        self.field: list[str] = []
        self.unquoted = False

    @property
    def field_length(self) -> int:
        return len(self.field)

    def process(self, char: str | None, fields: list[Any]) -> None:
        dialect = self.dialect
        state = self.state
        if state == "start_record":
            if char is None:
                return
            if char in ("\n", "\r"):
                self.state = "eat_crnl"
                return
            self.state = "start_field"
            self.process(char, fields)
        elif state == "start_field":
            self.unquoted = True
            if char is None or char in ("\n", "\r"):
                self.save(fields)
                self.state = "start_record" if char is None else "eat_crnl"
            elif dialect.quoting != _QUOTE_NONE and char == dialect.quotechar:
                self.unquoted = False
                self.state = "in_quoted"
            elif char == dialect.escapechar:
                self.state = "escaped_char"
            elif char == " " and dialect.skipinitialspace:
                pass
            elif char == dialect.delimiter:
                self.save(fields)
            else:
                self.add(char)
                self.state = "in_field"
        elif state == "escaped_char":
            if char is None:
                self.add("\n")
                self.state = "in_field"
            elif char in ("\n", "\r"):
                self.add(char)
                self.state = "after_escaped_crnl"
            else:
                self.add(char)
                self.state = "in_field"
        elif state == "after_escaped_crnl":
            if char is not None:
                self.state = "in_field"
                self.process(char, fields)
        elif state == "in_field":
            if char is None or char in ("\n", "\r"):
                self.save(fields)
                self.state = "start_record" if char is None else "eat_crnl"
            elif char == dialect.escapechar:
                self.state = "escaped_char"
            elif char == dialect.delimiter:
                self.save(fields)
                self.state = "start_field"
            else:
                self.add(char)
        elif state == "in_quoted":
            if char is None:
                return
            if char == dialect.escapechar:
                self.state = "escape_in_quoted"
            elif dialect.quoting != _QUOTE_NONE and char == dialect.quotechar:
                self.state = "quote_in_quoted" if dialect.doublequote else "in_field"
            else:
                self.add(char)
        elif state == "escape_in_quoted":
            if char is None:
                self.add("\n")
            else:
                self.add(char)
            self.state = "in_quoted"
        elif state == "quote_in_quoted":
            if char is not None and dialect.quoting != _QUOTE_NONE and char == dialect.quotechar:
                self.add(char)
                self.state = "in_quoted"
            elif char == dialect.delimiter:
                self.save(fields)
                self.state = "start_field"
            elif char is None or char in ("\n", "\r"):
                self.save(fields)
                self.state = "start_record" if char is None else "eat_crnl"
            elif dialect.strict:
                raise CsvError(f"'{dialect.delimiter}' expected after '{dialect.quotechar}'")
            else:
                self.add(char)
                self.state = "in_field"
        else:
            # eat_crnl: swallow the rest of the terminator, and nothing else.
            if char is None:
                self.state = "start_record"
            elif char not in ("\n", "\r"):
                raise CsvError(
                    "new-line character seen in unquoted field - do you need to open the "
                    "file with newline=''?"
                )

    def add(self, char: str) -> None:
        if len(self.field) >= _CSV_FIELD_LIMIT:
            raise CsvError(f"field larger than field limit ({_CSV_FIELD_LIMIT})")
        self.field.append(char)

    def save(self, fields: list[Any]) -> None:
        text = "".join(self.field)
        quoting = self.dialect.quoting
        value: Any
        if self.unquoted and text and quoting in (_QUOTE_NONNUMERIC, _QUOTE_STRINGS):
            value = _csv_float(text)
        elif self.unquoted and not text and quoting in (_QUOTE_NOTNULL, _QUOTE_STRINGS):
            value = None
        else:
            value = text
        self.field = []
        self.unquoted = False
        fields.append(value)


def _csv_float(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"could not convert string to float: {text!r}") from None


class _Reader:
    """``_csv.reader``: parses records from an iterator of lines."""

    __slots__ = ("_dialect", "_wrapped", "line_num", "source")

    def __init__(
        self, source: Any, dialect: _DialectState, wrapped: _DialectState | None = None
    ) -> None:
        self.source = source
        self._dialect = dialect
        self._wrapped = dialect if wrapped is None else wrapped
        self.line_num = 0

    @property
    def dialect(self) -> Any:
        return self._wrapped

    def __iter__(self) -> _Reader:
        return self

    def __next__(self) -> list[Any]:
        return self.next_fields()

    def __repr__(self) -> str:
        return f"<_csv.reader object at {hex(id(self))}>"

    def next_fields(self) -> list[Any]:
        """The next record's fields; ``StopIteration`` once the source is exhausted."""
        dialect = self._dialect
        fields: list[Any] = []
        parser = _CsvParser(dialect)
        while True:
            try:
                line = next(self.source)
            except StopIteration:
                if parser.field_length or parser.state == "in_quoted":
                    if dialect.strict:
                        raise CsvError("unexpected end of data") from None
                    parser.save(fields)
                    return fields
                raise
            if not isinstance(line, str):
                raise CsvError(
                    f"iterator should return strings, not {type(line).__name__} "
                    "(the file should be opened in text mode)"
                )
            self.line_num += 1
            for char in line:
                parser.process(char, fields)
            parser.process(None, fields)
            if parser.state == "start_record":
                return fields


class _Writer:
    """``_csv.writer``: formats records and hands each line to the target's ``write()``."""

    __slots__ = ("_dialect", "_interp", "_wrapped", "target", "write")

    def __init__(
        self, interp: Any, target: Any, write: Any, dialect: _DialectState, wrapped: Any = None
    ) -> None:
        self._interp = interp
        self.target = target
        self.write = write
        self._dialect = dialect
        self._wrapped = dialect if wrapped is None else wrapped

    @property
    def dialect(self) -> Any:
        return self._wrapped

    def __repr__(self) -> str:
        return f"<_csv.writer object at {hex(id(self))}>"

    def writerow(self, *args: Any, **kwargs: Any) -> Any:
        if kwargs:
            raise TypeError("writer.writerow() takes no keyword arguments")
        if len(args) != 1:
            raise TypeError(f"writer.writerow() takes exactly one argument ({len(args)} given)")
        return self.write_row(_csv_row_items(self._interp, args[0]))

    def writerows(self, *args: Any, **kwargs: Any) -> None:
        if kwargs:
            raise TypeError("writer.writerows() takes no keyword arguments")
        if len(args) != 1:
            raise TypeError(f"writer.writerows() takes exactly one argument ({len(args)} given)")
        for row in _csv_iter(self._interp, args[0]):
            self.write_row(_csv_row_items(self._interp, row))
        return None

    def write_row(self, items: list[Any]) -> Any:
        line = _csv_format_row(self._dialect, items)
        return self._interp.call(self.write, (line,), {}, None)


def _csv_format_row(dialect: _DialectState, items: list[Any]) -> str:
    terminator_chars = set(dialect.lineterminator)
    out: list[str] = []
    for index, item in enumerate(items):
        quoted = _csv_field_quoted(dialect, item)
        text = "" if item is None else str(item)
        text, quoted = _csv_escape_field(dialect, terminator_chars, text, quoted)
        if index:
            out.append(dialect.delimiter)
        if quoted:
            quotechar = _csv_quotechar(dialect)
            out.append(quotechar + text + quotechar)
        else:
            out.append(text)
    if len(items) == 1 and not "".join(out):
        if dialect.quoting in (_QUOTE_NONE, _QUOTE_STRINGS, _QUOTE_NOTNULL):
            raise CsvError("single empty field record must be quoted")
        out.append(_csv_quotechar(dialect) * 2)
    return "".join(out) + dialect.lineterminator


def _csv_quotechar(dialect: _DialectState) -> str:
    """The quote character a quoted field uses; a quoting dialect always has one."""
    assert dialect.quotechar is not None
    return dialect.quotechar


def _csv_field_quoted(dialect: _DialectState, item: Any) -> bool:
    quoting = dialect.quoting
    if quoting == _QUOTE_ALL:
        return True
    if quoting == _QUOTE_NONNUMERIC:
        return not _csv_is_number(item)
    if quoting == _QUOTE_STRINGS:
        return isinstance(item, str)
    if quoting == _QUOTE_NOTNULL:
        return item is not None
    return False


def _csv_escape_field(
    dialect: _DialectState, terminator_chars: set[str], text: str, quoted: bool
) -> tuple[str, bool]:
    """Escape one field's text, returning it with the (possibly raised) quoting decision."""
    special = {dialect.delimiter, "\n", "\r", *terminator_chars}
    if dialect.escapechar is not None:
        special.add(dialect.escapechar)
    if dialect.quotechar is not None:
        special.add(dialect.quotechar)
    out: list[str] = []
    for char in text:
        if char not in special:
            out.append(char)
            continue
        want_escape = dialect.quoting == _QUOTE_NONE
        if not want_escape:
            if char == dialect.quotechar:
                if dialect.doublequote:
                    out.append(char)
                else:
                    want_escape = True
            elif char == dialect.escapechar:
                want_escape = True
            if not want_escape:
                quoted = True
        if want_escape:
            if dialect.escapechar is None:
                raise CsvError("need to escape, but no escapechar set")
            out.append(dialect.escapechar)
        out.append(char)
    return "".join(out), quoted


def _csv_is_number(value: Any) -> bool:
    """``PyNumber_Check``: host numbers, and instances whose class defines a numeric dunder."""
    if isinstance(value, bool | int | float | complex):
        return True
    if isinstance(value, SandboxInstance):
        return any(value.cls.lookup(dunder)[0] for dunder in ("__int__", "__float__", "__index__"))
    return False


def _csv_is_callable(value: Any) -> bool:
    if isinstance(
        value, NativeFunction | NativeClass | SandboxClass | SandboxFunction | BoundMethod | type
    ):
        return True
    if isinstance(value, SandboxInstance):
        return value.cls.lookup("__call__")[0]
    return callable(value)


class _SandboxRows:
    """Drives a sandbox iterator's ``__next__`` without the core's self-returning recursion."""

    __slots__ = ("_interp", "_iterator")

    def __init__(self, interp: Any, iterator: Any) -> None:
        self._interp = interp
        self._iterator = iterator

    def __iter__(self) -> _SandboxRows:
        return self

    def __next__(self) -> Any:
        _, method = self._iterator.cls.lookup("__next__")
        try:
            return self._interp.call(method, (self._iterator,), {}, None)
        except MontyExit as exc:
            if isinstance(exc.value, StopIteration):
                raise StopIteration from None
            raise


def _csv_iter(interp: Any, value: Any) -> Any:
    """``iter(value)``, driven locally when the value is a sandbox object."""
    if isinstance(value, SandboxInstance) and value.cls.lookup("__iter__")[0]:
        iterator = interp.call_dunder(value, "__iter__", ())
        if isinstance(iterator, SandboxInstance) and iterator.cls.lookup("__next__")[0]:
            return _SandboxRows(interp, iterator)
        return iterator
    return interp.iterate(value)


def _csv_list(interp: Any, value: Any) -> list[Any]:
    return list(_csv_iter(interp, value))


def _csv_row_items(interp: Any, row: Any) -> list[Any]:
    """A row's fields: the row's own items, as CPython reads them."""
    if isinstance(row, list | tuple):
        return list(row)
    try:
        return _csv_list(interp, row)
    except MontyExit as exc:
        if isinstance(exc.value, TypeError):
            raise CsvError(f"iterable expected, not {interp.type_name(row)}") from None
        raise


def _csv_write_method(interp: Any, target: Any) -> Any:
    try:
        write = interp.getattr(target, "write")
    except MontyExit as exc:
        if isinstance(exc.value, AttributeError):
            raise TypeError('argument 1 must have a "write" method') from None
        raise
    if not _csv_is_callable(write):
        raise TypeError('argument 1 must have a "write" method')
    return write


def _csv_fieldnames(interp: Any, names: Any) -> Any:
    """A ``fieldnames`` argument: an iterator read once, or the given sequence unchanged."""
    if names is None:
        return None
    if isinstance(names, SandboxInstance) and names.cls.lookup("__iter__")[0]:
        if interp.call_dunder(names, "__iter__", ()) is names:
            return _csv_list(interp, names)
        return names
    if isinstance(names, list | tuple | str):
        return names
    return _csv_list(interp, names)


class _DictReaderState:
    """What a ``csv.DictReader`` keeps: the wrapped reader and its attributes."""

    __slots__ = ("dialect", "fieldnames", "reader", "restkey", "restval")

    def __init__(
        self, reader: _Reader, names: Any, restkey: Any, restval: Any, dialect: Any
    ) -> None:
        self.reader = reader
        self.fieldnames = names
        self.restkey = restkey
        self.restval = restval
        self.dialect = dialect


class _DictWriterState:
    """What a ``csv.DictWriter`` keeps: the wrapped writer and its attributes."""

    __slots__ = ("extrasaction", "fieldnames", "restval", "writer")

    def __init__(self, writer: _Writer, names: Any, restval: Any, extrasaction: str) -> None:
        self.writer = writer
        self.fieldnames = names
        self.restval = restval
        self.extrasaction = extrasaction


def build_csv(interp: Any) -> SandboxModule:
    klass(interp, "_csv.reader", _Reader)
    klass(interp, "_csv.writer", _Writer)
    dialect_hooks = _dialect_hooks()
    dialect_hooks["__new__"] = NativeFunction(
        "__new__", lambda cls, *a, **k: make_dialect(*a, **k)
    )
    dialect_hooks["__init__"] = NativeFunction("__init__", lambda instance, *a, **k: None)
    dialect_hooks["__module__"] = "_csv"
    dialect_hooks["__repr__"] = NativeFunction(
        "__repr__", lambda instance: f"<_csv.Dialect object at {hex(id(instance))}>"
    )
    dialect_class = SandboxClass("Dialect", "Dialect", (), dialect_hooks, interp)
    reader_class = SandboxClass(
        "csv.DictReader", "csv.DictReader", (), _dict_reader_hooks(interp), interp
    )
    writer_class = SandboxClass(
        "csv.DictWriter", "csv.DictWriter", (), _dict_writer_hooks(interp), interp
    )

    def make_dialect(*args: Any, **kwargs: Any) -> Any:
        if len(args) > 1:
            raise _arity_error("Dialect", 1, len(args), len(kwargs))
        base = args[0] if args else None
        params = {name: kwargs.pop(name) for name in _CSV_PARAMETERS if name in kwargs}
        if kwargs:
            unexpected = next(iter(kwargs))
            raise TypeError(f"this function got an unexpected keyword argument {unexpected!r}")
        return wrap_dialect(_DialectState(interp, base, params))

    def wrap_dialect(state: _DialectState) -> Any:
        """A fresh `_csv.Dialect` object over ``state``, as CPython rebuilds it per access."""
        instance = SandboxInstance(dialect_class)
        instance.attrs["_csv"] = state
        return instance

    def resolve(dialect: Any, params: dict[str, Any]) -> _DialectState:
        return _DialectState(interp, dialect, params)

    def positionals(
        name: str, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> tuple[Any, Any, dict[str, Any]]:
        if not args:
            raise TypeError(f"{name} expected at least 1 argument, got 0")
        if len(args) > 2:
            raise TypeError(f"{name} expected at most 2 arguments, got {len(args)}")
        target = args[0]
        dialect = args[1] if len(args) > 1 else _MISSING
        if "dialect" in kwargs:
            if dialect is not _MISSING:
                raise TypeError("argument for function given by name ('dialect') and position (2)")
            dialect = kwargs.pop("dialect")
        params = {name: kwargs.pop(name) for name in _CSV_PARAMETERS if name in kwargs}
        if kwargs:
            unexpected = next(iter(kwargs))
            raise TypeError(f"this function got an unexpected keyword argument {unexpected!r}")
        return target, dialect, params

    def reader(*args: Any, **kwargs: Any) -> _Reader:
        source, dialect, params = positionals("reader", args, kwargs)
        lines = _csv_iter(interp, source)
        state = resolve(dialect, params)
        return _Reader(lines, state, wrap_dialect(state))

    def writer(*args: Any, **kwargs: Any) -> _Writer:
        target, dialect, params = positionals("writer", args, kwargs)
        state = resolve(dialect, params)
        write = _csv_write_method(interp, target)
        return _Writer(interp, target, write, state, wrap_dialect(state))

    def dialect_constructor(*args: Any, **kwargs: Any) -> Any:
        return make_dialect(*args, **kwargs)

    def get_dialect(*args: Any, **kwargs: Any) -> Any:
        if len(args) + len(kwargs) > 1:
            if not args:
                raise TypeError(
                    f"get_dialect() takes at most 1 keyword argument ({len(kwargs)} given)"
                )
            raise TypeError(
                f"get_dialect() takes at most 1 argument ({len(args) + len(kwargs)} given)"
            )
        if args:
            name = args[0]
        elif "name" in kwargs:
            name = kwargs["name"]
        else:
            raise TypeError("get_dialect() missing required argument 'name' (pos 1)")
        return wrap_dialect(_csv_named_dialect(name))

    def list_dialects(*args: Any, **kwargs: Any) -> list[str]:
        if args or kwargs:
            raise TypeError("list_dialects() takes no arguments")
        return list(_CSV_DIALECT_NAMES)

    def field_size_limit(*args: Any, **kwargs: Any) -> int:
        if len(args) > 1:
            raise TypeError(f"field_size_limit() takes at most 1 argument ({len(args)} given)")
        if not args and not kwargs:
            return _CSV_FIELD_LIMIT
        if args:
            limit = args[0]
        elif "new_limit" in kwargs:
            limit = kwargs.pop("new_limit")
        else:
            limit = _MISSING
        if kwargs:
            unexpected = next(iter(kwargs))
            raise TypeError(
                f"field_size_limit() got an unexpected keyword argument {unexpected!r}"
            )
        if limit is _MISSING or not isinstance(limit, int) or isinstance(limit, bool):
            raise TypeError("limit must be an integer")
        raise NotImplementedError("field_size_limit(): changing the limit is not supported")

    def dict_reader(*args: Any, **kwargs: Any) -> Any:
        return _dict_reader_new(interp, reader_class, wrap_dialect, args, kwargs)

    def dict_writer(*args: Any, **kwargs: Any) -> Any:
        return _dict_writer_new(interp, writer_class, wrap_dialect, args, kwargs)

    attrs = {
        "reader": fn("reader", reader),
        "writer": fn("writer", writer),
        "DictReader": fn("DictReader", dict_reader),
        "DictWriter": fn("DictWriter", dict_writer),
        "Dialect": fn("Dialect", dialect_constructor),
        "excel": wrap_dialect(_csv_excel()),
        "excel_tab": wrap_dialect(_csv_named_dialect("excel-tab")),
        "unix_dialect": wrap_dialect(_csv_named_dialect("unix")),
        "get_dialect": fn("get_dialect", get_dialect),
        "list_dialects": fn("list_dialects", list_dialects),
        "field_size_limit": fn("field_size_limit", field_size_limit),
        "Error": CsvError,
        "QUOTE_MINIMAL": _QUOTE_MINIMAL,
        "QUOTE_ALL": _QUOTE_ALL,
        "QUOTE_NONNUMERIC": _QUOTE_NONNUMERIC,
        "QUOTE_NONE": _QUOTE_NONE,
        "QUOTE_STRINGS": _QUOTE_STRINGS,
        "QUOTE_NOTNULL": _QUOTE_NOTNULL,
        "__version__": "1.0",
    }
    return module("csv", attrs)


def _dialect_hooks() -> dict[str, Any]:
    def getattr_(instance: Any, name: str) -> Any:
        state = instance.attrs["_csv"]
        if name in _CSV_PARAMETERS:
            return getattr(state, name)
        raise AttributeError(f"'_csv.Dialect' object has no attribute {name!r}")

    def setattr_(instance: Any, name: str, value: Any) -> None:
        del value
        if name in _CSV_PARAMETERS:
            raise AttributeError(f"attribute '{name}' of '_csv.Dialect' objects is not writable")
        raise AttributeError(f"'_csv.Dialect' object has no attribute {name!r}")

    return {
        "__getattr__": NativeFunction("__getattr__", getattr_),
        "__setattr__": NativeFunction("__setattr__", setattr_),
    }


def _dict_reader_hooks(interp: Any) -> dict[str, Any]:
    def getattr_(instance: Any, name: str) -> Any:
        state = instance.attrs["_csv"]
        if name == "reader":
            return state.reader
        if name == "line_num":
            return state.reader.line_num
        if name == "fieldnames":
            if state.fieldnames is None:
                with contextlib.suppress(StopIteration):
                    state.fieldnames = state.reader.next_fields()
            return state.fieldnames
        if name in ("restkey", "restval", "dialect"):
            return getattr(state, name)
        raise AttributeError(f"'csv.DictReader' object has no attribute {name!r}")

    def setattr_(instance: Any, name: str, value: Any) -> None:
        state = instance.attrs["_csv"]
        if name == "fieldnames":
            state.fieldnames = None if value is None else _csv_fieldnames(interp, value)
            return
        if name in ("restkey", "restval", "dialect"):
            setattr(state, name, value)
            return
        if name in ("reader", "line_num"):
            raise AttributeError("readonly attribute")
        raise AttributeError(
            f"'csv.DictReader' object has no attribute {name!r} "
            "and no __dict__ for setting new attributes"
        )

    def iter_(instance: Any) -> Any:
        return _dict_reader_rows(interp, instance)

    def next_(instance: Any) -> Any:
        return _dict_reader_row(interp, instance)

    return {
        "__getattr__": NativeFunction("__getattr__", getattr_),
        "__setattr__": NativeFunction("__setattr__", setattr_),
        "__iter__": NativeFunction("__iter__", iter_),
        "__next__": NativeFunction("__next__", next_),
    }


_CSV_DICT_READER_ARGS = ("f", "fieldnames", "restkey", "restval", "dialect")
_CSV_DICT_WRITER_ARGS = ("f", "fieldnames", "restval", "extrasaction", "dialect")


def _csv_bind(
    name: str, names: tuple[str, ...], args: tuple[Any, ...], kwargs: dict[str, Any], interp: Any
) -> list[Any]:
    """Bind a DictReader/DictWriter constructor's positionals, then its keywords."""
    if len(args) > len(names):
        raise _arity_error(name, len(names), len(args), len(kwargs))
    bound: list[Any] = list(args)
    for parameter in names[len(args) :]:
        bound.append(kwargs.pop(parameter, _MISSING))
    if bound[0] is _MISSING and "f" in kwargs:
        bound[0] = kwargs.pop("f")
    if bound[0] is _MISSING:
        raise TypeError(f"{name}() missing 1 required positional argument: 'f'")
    params = {
        parameter: kwargs.pop(parameter) for parameter in _CSV_PARAMETERS if parameter in kwargs
    }
    if kwargs:
        unexpected = next(iter(kwargs))
        raise TypeError(f"this function got an unexpected keyword argument {unexpected!r}")
    del interp
    return [*bound, params]


def _dict_reader_new(
    interp: Any,
    reader_class: SandboxClass,
    wrap_dialect: Any,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> Any:
    bound = _csv_bind("DictReader.__init__", _CSV_DICT_READER_ARGS, args, kwargs, interp)
    source, names, restkey, restval, dialect, params = bound
    dialect_state = _DialectState(interp, None if dialect is _MISSING else dialect, params)
    reader = _Reader(_csv_iter(interp, source), dialect_state, wrap_dialect(dialect_state))
    state = _DictReaderState(
        reader,
        None if names is _MISSING else _csv_fieldnames(interp, names),
        None if restkey is _MISSING else restkey,
        None if restval is _MISSING else restval,
        "excel" if dialect is _MISSING or not isinstance(dialect, str) else dialect,
    )
    instance = SandboxInstance(reader_class)
    instance.attrs["_csv"] = state
    return instance


def _dict_reader_row(interp: Any, instance: Any) -> dict[Any, Any]:
    del interp
    state = instance.attrs["_csv"]
    names = state.fieldnames
    if names is None:
        names = state.reader.next_fields()
        state.fieldnames = names
    fields = state.reader.next_fields()
    # A blank line is not a record: its fields are empty and it is skipped.
    while not fields:
        fields = state.reader.next_fields()
    row: dict[Any, Any] = {}
    for index, name in enumerate(names):
        row[name] = fields[index] if index < len(fields) else state.restval
    if len(fields) > len(names):
        row[state.restkey] = fields[len(names) :]
    return row


def _dict_reader_rows(interp: Any, instance: Any) -> Any:
    def rows() -> Any:
        while True:
            try:
                yield _dict_reader_row(interp, instance)
            except MontyExit as exc:
                if isinstance(exc.value, StopIteration):
                    return
                raise
            except StopIteration:
                return

    return rows()


def _dict_writer_hooks(interp: Any) -> dict[str, Any]:
    def getattr_(instance: Any, name: str) -> Any:
        state = instance.attrs["_csv"]
        if name == "writer":
            return state.writer
        if name in ("fieldnames", "restval", "extrasaction"):
            return getattr(state, name)
        if name == "writerow":
            return NativeFunction("writerow", lambda row: _dict_writer_row(interp, state, row))
        if name == "writerows":
            return NativeFunction("writerows", lambda rows: _dict_writerows(interp, state, rows))
        if name == "writeheader":
            return NativeFunction("writeheader", lambda: _dict_writeheader(interp, state))
        raise AttributeError(f"'csv.DictWriter' object has no attribute {name!r}")

    def setattr_(instance: Any, name: str, value: Any) -> None:
        state = instance.attrs["_csv"]
        if name == "fieldnames":
            state.fieldnames = None if value is None else _csv_fieldnames(interp, value)
            return
        if name in ("restval", "extrasaction"):
            setattr(state, name, value)
            return
        if name == "writer":
            raise AttributeError("readonly attribute")
        raise AttributeError(
            f"'csv.DictWriter' object has no attribute {name!r} "
            "and no __dict__ for setting new attributes"
        )

    return {
        "__getattr__": NativeFunction("__getattr__", getattr_),
        "__setattr__": NativeFunction("__setattr__", setattr_),
    }


def _dict_writer_new(
    interp: Any,
    writer_class: SandboxClass,
    wrap_dialect: Any,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> Any:
    if len(args) < 2 and "fieldnames" not in kwargs:
        missing = "f" if not args and "f" not in kwargs else "fieldnames"
        raise TypeError(
            f"DictWriter.__init__() missing 1 required positional argument: '{missing}'"
        )
    bound = _csv_bind("DictWriter.__init__", _CSV_DICT_WRITER_ARGS, args, kwargs, interp)
    target, names, restval, extrasaction, dialect, params = bound
    if names is _MISSING:
        raise TypeError(
            "DictWriter.__init__() missing 1 required positional argument: 'fieldnames'"
        )
    write = _csv_write_method(interp, target)
    dialect_state = _DialectState(interp, None if dialect is _MISSING else dialect, params)
    writer = _Writer(interp, target, write, dialect_state, wrap_dialect(dialect_state))
    extras = "raise" if extrasaction is _MISSING else str(extrasaction).lower()
    if extras not in ("raise", "ignore"):
        raise ValueError(f"extrasaction ({extrasaction}) must be 'raise' or 'ignore'")
    state = _DictWriterState(
        writer, _csv_fieldnames(interp, names), "" if restval is _MISSING else restval, extras
    )
    instance = SandboxInstance(writer_class)
    instance.attrs["_csv"] = state
    return instance


def _csv_unhashable(interp: Any, value: Any) -> str | None:
    """The innermost type CPython names for a value that refuses to hash."""
    if isinstance(value, list | dict | set):
        return interp.type_name(value)
    if isinstance(value, tuple):
        for item in value:
            culprit = _csv_unhashable(interp, item)
            if culprit is not None:
                return culprit
        return None
    if isinstance(value, SandboxInstance) and not value.cls.lookup("__hash__")[0]:
        return interp.type_name(value)
    return None


def _csv_hashed(interp: Any, value: Any, role: str) -> Any:
    """The hashable stand-in for a name, or CPython's ``cannot use ...`` TypeError."""
    if isinstance(value, SandboxInstance) and value.cls.lookup("__hash__")[0]:
        return interp.call_dunder(value, "__hash__", ())
    try:
        hash(value)
    except TypeError:
        culprit = _csv_unhashable(interp, value) or interp.type_name(value)
        raise TypeError(
            f"cannot use '{interp.type_name(value)}' as a {role} (unhashable type: '{culprit}')"
        ) from None
    return value


def _dict_writer_row(interp: Any, state: _DictWriterState, row: Any) -> Any:
    if state.extrasaction == "raise":
        keys = _csv_row_method(interp, row, "keys")
        known = {
            _csv_hashed(interp, name, "set element")
            for name in _csv_iter(interp, state.fieldnames)
        }
        unknown = [key for key in interp.call(keys, (), {}, None) if key not in known]
        if unknown:
            raise ValueError(
                "dict contains fields not in fieldnames: "
                + ", ".join(interp.repr_value(key) for key in unknown)
            )
    items: list[Any] = []
    get: Any = None
    for name in interp.iterate(state.fieldnames):
        # CPython resolves `row.get` once the names are already being iterated.
        if get is None:
            get = _csv_row_method(interp, row, "get")
        items.append(interp.call(get, (name, state.restval), {}, None))
    return state.writer.write_row(items)


def _csv_row_method(interp: Any, row: Any, name: str) -> Any:
    try:
        return interp.getattr(row, name)
    except MontyExit as exc:
        if isinstance(exc.value, AttributeError):
            raise AttributeError(
                f"'{interp.type_name(row)}' object has no attribute '{name}'"
            ) from None
        raise


def _dict_writerows(interp: Any, state: _DictWriterState, rows: Any) -> None:
    for row in _csv_iter(interp, rows):
        _dict_writer_row(interp, state, row)
    return None


def _dict_writeheader(interp: Any, state: _DictWriterState) -> Any:
    header: dict[Any, Any] = {}
    for name in _csv_iter(interp, state.fieldnames):
        header[_csv_hashed(interp, name, "dict key")] = name
    return _dict_writer_row(interp, state, header)


# ---------------------------------------------------------------------------
# tomllib, base64, binascii, hashlib
# ---------------------------------------------------------------------------

_BASE64_NAMES = [
    "b64encode",
    "b64decode",
    "b32encode",
    "b32decode",
    "b32hexencode",
    "b32hexdecode",
    "b16encode",
    "b16decode",
    "a85encode",
    "a85decode",
    "b85encode",
    "b85decode",
    "z85encode",
    "z85decode",
    "encodebytes",
    "decodebytes",
    "standard_b64encode",
    "standard_b64decode",
]

_BINASCII_NAMES = [
    "b2a_base64",
    "a2b_base64",
    "crc32",
    "crc_hqx",
    "b2a_uu",
    "a2b_uu",
    "b2a_qp",
    "a2b_qp",
]

_HASHLIB_NAMES = [
    "md5",
    "sha1",
    "sha224",
    "sha256",
    "sha384",
    "sha512",
    "sha3_224",
    "sha3_256",
    "sha3_384",
    "sha3_512",
    "blake2b",
    "blake2s",
    "shake_128",
    "shake_256",
    "new",
    "pbkdf2_hmac",
]


def _toml_argument(
    interp: Any, name: str, parameter: str, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> Any:
    """`tomllib`'s positional-only signature: one argument, no keywords."""
    if kwargs:
        key = next(iter(kwargs))
        raise TypeError(f"{name}() got an unexpected keyword argument {key!r}")
    if not args:
        raise TypeError(f"{name}() missing 1 required positional argument: '{parameter}'")
    if len(args) > 1:
        raise TypeError(f"{name}() takes 1 positional argument but {len(args)} were given")
    return args[0]


def _toml_loads(interp: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    text = _toml_argument(interp, "loads", "s", args, kwargs)
    if not isinstance(text, str):
        raise TypeError(f"Expected str object, not '{interp.type_name(text)}'")
    return tomllib.loads(text)


def _toml_load(interp: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    source = _toml_argument(interp, "load", "fp", args, kwargs)
    if isinstance(source, str):
        raise TypeError("File must be opened in binary mode, e.g. use `open('foo.toml', 'rb')`")
    return tomllib.load(source)



def build_tomllib(interp: Any) -> SandboxModule:
    return module(
        "tomllib",
        {
            "loads": fn("loads", lambda *args, **kwargs: _toml_loads(interp, args, kwargs)),
            "load": fn("load", lambda *args, **kwargs: _toml_load(interp, args, kwargs)),
            "TOMLDecodeError": tomllib.TOMLDecodeError,
        },
    )


class BinasciiError(ValueError):
    """``binascii.Error``: the ``ValueError`` the codecs raise."""


BinasciiError.__module__ = "binascii"
BinasciiError.__qualname__ = "Error"
BinasciiError.__name__ = "Error"


class IncompleteError(Exception):
    """``binascii.Incomplete``: not a ``ValueError``, and nothing raises it anymore."""


IncompleteError.__module__ = "binascii"
IncompleteError.__qualname__ = "Incomplete"
IncompleteError.__name__ = "Incomplete"

exceptions._BY_CLASS.setdefault(BinasciiError, "Error")
exceptions._BY_CLASS.setdefault(IncompleteError, "Incomplete")


def _binascii_raise(func: Any, *args: Any, **kwargs: Any) -> Any:
    """A host ``binascii`` call with its errors rebuilt as the sandbox class."""
    try:
        return func(*args, **kwargs)
    except binascii.Error as exc:
        raise BinasciiError(str(exc)) from None


def _binascii_forward(func: Any) -> Any:
    def call(*args: Any, **kwargs: Any) -> Any:
        return _binascii_raise(func, *args, **kwargs)

    return call


def _binascii_width(value: Any) -> Any:
    """A ``bytes_per_sep`` a C ``int`` cannot hold groups nothing, as in ``bytes.hex``."""
    if isinstance(value, int) and not -(2**31) <= value < 2**31:
        return 0
    return value


def _binascii_hexlify(*args: Any, **kwargs: Any) -> Any:
    if "bytes_per_sep" in kwargs:
        kwargs["bytes_per_sep"] = _binascii_width(kwargs["bytes_per_sep"])
    elif len(args) == 3:
        args = (args[0], args[1], _binascii_width(args[2]))
    return _binascii_raise(binascii.hexlify, *args, **kwargs)


def _binascii_unhexlify(name: str) -> Any:
    def call(*args: Any, **kwargs: Any) -> Any:
        if "ignorechars" in kwargs:
            raise NotImplementedError(f"{name}() does not yet support keyword arguments")
        data = args[0] if args else kwargs.get("data")
        if isinstance(data, str):
            try:
                data = data.encode("ascii")
            except UnicodeEncodeError:
                raise ValueError("string argument should contain only ASCII characters") from None
        if isinstance(data, bytes | bytearray):
            # CPython scans the digits first, so an invalid one outranks a bad length.
            upper = bytes(data).upper()
            if any(byte not in b"0123456789ABCDEF" for byte in upper):
                raise BinasciiError("Non-hexadecimal digit found")
            if len(upper) % 2:
                raise BinasciiError("Odd number of hexadecimal digits")
            return bytes.fromhex(upper.decode("ascii"))
        return _binascii_raise(getattr(binascii, name), *args, **kwargs)

    return call


def _base64_forward(name: str) -> Any:
    """A host ``base64`` call, with CPython's C-level wording folded to the reference's."""

    def call(*args: Any, **kwargs: Any) -> Any:
        try:
            return _binascii_raise(getattr(base64, name), *args, **kwargs)
        except TypeError as exc:
            message = str(exc)
            if message.startswith("memoryview: "):
                raise TypeError(message.removeprefix("memoryview: ")) from None
            if name in ("b85decode", "a85decode") and message.startswith(
                "argument should be a bytes-like object or ASCII string"
            ):
                raise TypeError(
                    message.replace(
                        "argument should be a bytes-like object or ASCII string",
                        "argument should be bytes, buffer or ASCII string",
                        1,
                    )
                ) from None
            raise
        except ValueError as exc:
            message = str(exc)
            if message.startswith("bad base85 "):
                raise ValueError("bad Base85 " + message[len("bad base85 ") :]) from None
            if message.startswith("base85 overflow"):
                raise ValueError("Base85 overflow" + message[len("base85 overflow") :]) from None
            raise

    return call


def _base64_arguments(
    name: str, parameters: tuple[str, ...], args: tuple[Any, ...], kwargs: dict[str, Any]
) -> list[Any]:
    """Bind a ``base64`` helper's arguments, positional or by keyword."""
    if len(args) > len(parameters):
        raise TypeError(
            f"{name}() takes {len(parameters)} positional arguments but {len(args)} were given"
        )
    bound = dict(zip(parameters, args, strict=False))
    for key, value in kwargs.items():
        if key not in parameters:
            raise TypeError(f"{name}() got an unexpected keyword argument {key!r}")
        if key in bound:
            raise TypeError(f"{name}() got multiple values for argument {key!r}")
        bound[key] = value
    if parameters[0] not in bound:
        raise TypeError(f"{name}() missing 1 required positional argument: '{parameters[0]}'")
    return [bound.get(parameter) for parameter in parameters]


def _base64_urlsafe_encode(*args: Any, **kwargs: Any) -> Any:
    data, altchars, padded = _base64_arguments(
        "urlsafe_b64encode", ("s", "altchars", "padded"), args, kwargs
    )
    encoded = _binascii_raise(base64.b64encode, data, b"-_" if altchars is None else altchars)
    return encoded if padded is None or padded else encoded.rstrip(b"=")


def _base64_urlsafe_decode(*args: Any, **kwargs: Any) -> Any:
    data, altchars, padded = _base64_arguments(
        "urlsafe_b64decode", ("s", "altchars", "padded"), args, kwargs
    )
    _base64_altchars(altchars)
    altchars = b"-_" if altchars is None else altchars
    if padded:
        return _binascii_raise(base64.b64decode, data, altchars)
    if isinstance(data, str):
        data = data + "=" * (-len(data) % 4)
    elif isinstance(data, bytes | bytearray):
        data = bytes(data) + b"=" * (-len(data) % 4)
    return _binascii_raise(base64.b64decode, data, altchars)


_A85_WHITESPACE = b" \t\n\r\x0b"


def _a85_error(message: str) -> BinasciiError:
    return BinasciiError(message)


def _a85_decode(data: bytes, foldspaces: Any, ignorechars: Any) -> bytes:
    """CPython's Ascii85 loop, whose partial groups and ``z``/``y`` forms differ from it here."""
    if isinstance(ignorechars, bytes | bytearray):
        ignored = set(ignorechars) | set(b" \t\n\r\x0b")
    elif ignorechars is None:
        ignored = set(b" \t\n\r\x0b")
    else:
        raise TypeError("ignorechars should be bytes")
    out = bytearray()
    acc = 0
    digits = 0
    for byte in data:
        if 33 <= byte <= 117:
            acc = acc * 85 + (byte - 33)
            digits += 1
            if digits == 5:
                if acc > 0xFFFFFFFF:
                    raise _a85_error("Ascii85 overflow")
                out += acc.to_bytes(4, "big")
                acc = 0
                digits = 0
        elif byte == 0x7A:
            if digits:
                raise _a85_error("'z' inside Ascii85 5-tuple")
            out += b"\x00\x00\x00\x00"
        elif foldspaces and byte == 0x79:
            if digits:
                raise _a85_error("'y' inside Ascii85 5-tuple")
            out += b"    "
        elif byte not in ignored:
            raise _a85_error(f"Non-Ascii85 digit found: {chr(byte)}")
    if digits == 1:
        raise _a85_error("Incomplete Ascii85 group")
    if digits:
        # A partial group is padded with `u`, then trimmed to the bytes it carries.
        carried = digits - 1
        while digits < 5:
            acc = acc * 85 + 84
            digits += 1
        if acc > 0xFFFFFFFF:
            raise _a85_error("Ascii85 overflow")
        out += acc.to_bytes(4, "big")[:carried]
    return bytes(out)


def _a85_body(data: bytes, adobe: Any) -> bytes:
    """The digits between the Adobe framing, whose terminator alone is required."""
    if not adobe:
        return data
    if not data.endswith(b"~>"):
        raise _a85_error("Ascii85 encoded byte sequences must end with b'~>'")
    end = len(data) - 2
    start = 2 if data[:end].startswith(b"<~") else 0
    return data[start:end]


def _base64_a85encode(*args: Any, **kwargs: Any) -> Any:
    if len(args) > 1:
        raise TypeError(f"a85encode() takes 1 positional argument but {len(args)} were given")
    data = args[0] if args else kwargs.get("b", kwargs.get("s"))
    if isinstance(data, str):
        raise TypeError("a bytes-like object is required, not 'str'")
    for key in kwargs:
        if key not in ("b", "s", "foldspaces", "wrapcol", "pad", "adobe"):
            raise TypeError(f"a85encode() got an unexpected keyword argument {key!r}")
    width = kwargs.get("wrapcol", 0)
    if not isinstance(width, int) or isinstance(width, bool):
        kind = "float" if isinstance(width, float) else "str"
        raise TypeError(f"'{kind}' object cannot be interpreted as an integer")
    if width < 0:
        raise ValueError("Cannot convert negative int")
    if width >= 2**64:
        raise OverflowError("Python int too large for C size_t")
    return _binascii_raise(base64.a85encode, *args, **kwargs)


def _base64_a85decode(*args: Any, **kwargs: Any) -> Any:
    if len(args) > 1:
        raise TypeError(f"a85decode() takes 1 positional argument but {len(args)} were given")
    data = args[0] if args else kwargs.get("b", kwargs.get("s"))
    if isinstance(data, str):
        data = data.encode("ascii", "strict")
    elif not isinstance(data, bytes | bytearray):
        raise TypeError(
            f"argument should be bytes, buffer or ASCII string, not '{type(data).__name__}'"
        )
    for key in kwargs:
        if key not in ("b", "s", "foldspaces", "adobe", "ignorechars"):
            raise TypeError(f"a85decode() got an unexpected keyword argument {key!r}")
    folded = kwargs.get("foldspaces", False)
    ignorechars = kwargs.get("ignorechars")
    if isinstance(ignorechars, str) or (
        "ignorechars" in kwargs and not isinstance(ignorechars, bytes | bytearray)
    ):
        raise TypeError(f"a bytes-like object is required, not '{_type_of(ignorechars)}'")
    return _a85_decode(_a85_body(data, kwargs.get("adobe", False)), folded, ignorechars)


def _type_of(value: Any) -> str:
    return "NoneType" if value is None else type(value).__name__


def _base64_b85decode(*args: Any, **kwargs: Any) -> Any:
    data = args[0] if args else kwargs.get("b")
    if isinstance(data, bytes | bytearray) and len(data) % 5 == 1:
        raise BinasciiError("Incomplete Base85 group")
    return _base64_forward("b85decode")(*args, **kwargs)


def _base64_z85decode(*args: Any, **kwargs: Any) -> Any:
    try:
        return _binascii_raise(base64.z85decode, *args, **kwargs)
    except ValueError as exc:
        message = str(exc)
        if message.startswith("bad z85 character"):
            raise ValueError(message.replace("z85", "Base85", 1)) from None
        if message.startswith("z85 overflow"):
            raise ValueError(message.replace("z85", "Base85", 1)) from None
        raise


def _base64_b64encode(*args: Any, **kwargs: Any) -> Any:
    altchars = args[1] if len(args) > 1 else kwargs.get("altchars")
    if isinstance(altchars, str):
        # CPython's translate path concatenates the altchars with a bytes table.
        raise TypeError("can't concat str to bytes")
    _base64_altchars(altchars)
    return _binascii_raise(base64.b64encode, *args, **kwargs)


def _base64_altchars(value: Any) -> None:
    """``b64decode``'s altchars shape check, which CPython writes as an ``assert``."""
    if value is None:
        return
    if isinstance(value, str):
        value = value.encode("ascii")
    if len(value) != 2:
        raise ValueError(f"invalid altchars: {value!r}")


def _base64_b32decode(name: str) -> Any:
    """``b32decode``/``b32hexdecode`` with the messages the reference pins."""

    def call(*args: Any, **kwargs: Any) -> Any:
        data = args[0] if args else kwargs.get("s")
        if name == "b32decode":
            map01 = args[2] if len(args) > 2 else kwargs.get("map01")
            if map01 is not None:
                digits = map01.encode("ascii") if isinstance(map01, str) else bytes(map01)
                if len(digits) != 1:
                    raise ValueError("maketrans arguments must have same length")
        try:
            return _binascii_raise(getattr(base64, name), *args, **kwargs)
        except BinasciiError as exc:
            message = str(exc)
            if message == "Non-base32 digit found":
                raise BinasciiError("Only base32 data is allowed") from None
            if message == "Incorrect padding" and isinstance(data, bytes | bytearray):
                left = len(bytes(data).rstrip(b"="))
                if left % 8 in (1, 3, 6):
                    raise BinasciiError(
                        "Invalid base32-encoded string: number of data characters "
                        f"({left}) cannot be 1, 3, or 6 more than a multiple of 8"
                    ) from None
            raise

    return call


def _base64_b64decode(*args: Any, **kwargs: Any) -> Any:
    _base64_altchars(args[1] if len(args) > 1 else kwargs.get("altchars"))
    return _binascii_raise(base64.b64decode, *args, **kwargs)


def _base64_b16decode(*args: Any, **kwargs: Any) -> Any:
    data = args[0] if args else kwargs.get("s")
    folded = args[1] if len(args) > 1 else kwargs.get("casefold", False)
    try:
        if folded and isinstance(data, bytes | bytearray):
            # CPython folds the case into a string first, so an invalid digit wins over
            # the odd length that the hex decoder checks first.
            upper = bytes(data).upper()
            if any(byte not in b"0123456789ABCDEF" for byte in upper):
                raise BinasciiError("Non-hexadecimal digit found")
            return _binascii_raise(binascii.unhexlify, upper)
        return _binascii_raise(base64.b16decode, *args, **kwargs)
    except BinasciiError as exc:
        if str(exc) == "Odd-length string":
            raise BinasciiError("Odd number of hexadecimal digits") from None
        raise


def build_base64(interp: Any) -> SandboxModule:
    attrs: dict[str, Any] = {name: fn(name, _base64_forward(name)) for name in _BASE64_NAMES}
    attrs["a85encode"] = fn("a85encode", _base64_a85encode)
    attrs["a85decode"] = fn("a85decode", _base64_a85decode)
    attrs["b85decode"] = fn("b85decode", _base64_b85decode)
    attrs["z85decode"] = fn("z85decode", _base64_z85decode)
    attrs["b64encode"] = fn("b64encode", _base64_b64encode)
    attrs["b64decode"] = fn("b64decode", _base64_b64decode)
    attrs["b32decode"] = fn("b32decode", _base64_b32decode("b32decode"))
    attrs["b32hexdecode"] = fn("b32hexdecode", _base64_b32decode("b32hexdecode"))
    attrs["b16decode"] = fn("b16decode", _base64_b16decode)
    attrs["urlsafe_b64encode"] = fn("urlsafe_b64encode", _base64_urlsafe_encode)
    attrs["urlsafe_b64decode"] = fn("urlsafe_b64decode", _base64_urlsafe_decode)
    attrs["MAXBINSIZE"] = 57
    attrs["MAXLINESIZE"] = 76
    return module("base64", attrs)


def build_binascii(interp: Any) -> SandboxModule:
    attrs: dict[str, Any] = {
        name: fn(name, _binascii_forward(getattr(binascii, name))) for name in _BINASCII_NAMES
    }
    attrs["hexlify"] = fn("hexlify", _binascii_hexlify)
    attrs["b2a_hex"] = fn("b2a_hex", _binascii_hexlify)
    attrs["unhexlify"] = fn("unhexlify", _binascii_unhexlify("unhexlify"))
    attrs["a2b_hex"] = fn("a2b_hex", _binascii_unhexlify("a2b_hex"))
    attrs["Error"] = BinasciiError
    attrs["Incomplete"] = IncompleteError
    return module("binascii", attrs)


#: The algorithms the reference implements itself, so `algorithms_available` has no extras.
_HASHLIB_ALGORITHMS = frozenset(
    {
        "blake2b",
        "blake2s",
        "md5",
        "sha1",
        "sha224",
        "sha256",
        "sha384",
        "sha3_224",
        "sha3_256",
        "sha3_384",
        "sha3_512",
        "sha512",
        "shake_128",
        "shake_256",
    }
)

#: `new()` spellings, normalised as `name.lower().replace('-', '').replace('_', '')`.
_HASHLIB_NEW_NAMES = {name.replace("_", ""): name for name in _HASHLIB_ALGORITHMS} | {
    "blake2b512": "blake2b",
    "blake2s256": "blake2s",
}


def _hashlib_canonical(name: Any) -> str:
    """The algorithm a `new()`/`pbkdf2_hmac()` name selects, or the reference's `ValueError`."""
    canonical = _HASHLIB_NEW_NAMES.get(name.lower().replace("-", "").replace("_", ""))
    if canonical is None:
        raise ValueError(f"unsupported hash algorithm {name}")
    return canonical


def _hashlib_new(interp: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    parameters = ("name", "data", "string", "usedforsecurity")
    if len(args) > 2:
        raise TypeError(f"new() takes at most 2 arguments ({len(args)} given)")
    bound = dict(zip(parameters, args, strict=False))
    extra: dict[str, Any] = {}
    for key, value in kwargs.items():
        if key in bound:
            raise TypeError(f"new() got multiple values for argument {key!r}")
        if key in parameters:
            bound[key] = value
        else:
            extra[key] = value
    if "name" not in bound:
        raise TypeError("new() missing 1 required positional argument: 'name'")
    canonical = _hashlib_canonical(bound["name"])
    data = bound.get("string", bound.get("data"))
    blake = canonical.startswith("blake2")
    for key in extra:
        if not blake or key in ("data", "string"):
            raise TypeError(f"new() got an unexpected keyword argument {key!r}")
    factory = getattr(hashlib, canonical)
    call_args = () if data is None else (data,)
    return factory(*call_args, **extra)


def _hashlib_pbkdf2_hmac(interp: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    parameters = ("hash_name", "password", "salt", "iterations", "dklen")
    if len(args) > len(parameters):
        raise TypeError(
            f"pbkdf2_hmac() takes at most {len(parameters)} arguments ({len(args)} given)"
        )
    bound = dict(zip(parameters, args, strict=False))
    for key, value in kwargs.items():
        if key in bound:
            raise TypeError(f"pbkdf2_hmac() got multiple values for argument {key!r}")
        if key not in parameters:
            raise TypeError(f"pbkdf2_hmac() got an unexpected keyword argument {key!r}")
        bound[key] = value
    for parameter in parameters[:4]:
        if parameter not in bound:
            raise TypeError(f"pbkdf2_hmac() missing required argument: '{parameter}'")
    canonical = _hashlib_canonical(bound["hash_name"])
    return hashlib.pbkdf2_hmac(
        canonical, bound["password"], bound["salt"], bound["iterations"], bound.get("dklen")
    )


def build_hashlib(interp: Any) -> SandboxModule:
    attrs: dict[str, Any] = {
        name: fn(name, _binascii_forward(getattr(hashlib, name))) for name in _HASHLIB_NAMES
    }
    attrs["new"] = fn("new", lambda *args, **kwargs: _hashlib_new(interp, args, kwargs))
    attrs["pbkdf2_hmac"] = fn(
        "pbkdf2_hmac", lambda *args, **kwargs: _hashlib_pbkdf2_hmac(interp, args, kwargs)
    )
    attrs["algorithms_guaranteed"] = set(_HASHLIB_ALGORITHMS)
    attrs["algorithms_available"] = set(_HASHLIB_ALGORITHMS)
    return module("hashlib", attrs)
