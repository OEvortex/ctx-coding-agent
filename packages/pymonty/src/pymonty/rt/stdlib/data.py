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
from pymonty.rt.stdlib import _hash_core
from pymonty.rt.stdlib._facade import SandboxModule, fn, module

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


class _ReaderState:
    """What a ``_csv.reader`` keeps: the line source, the dialect and the line count."""

    __slots__ = ("dialect", "line_num", "source", "wrapped")

    def __init__(
        self, source: Any, dialect: _DialectState, wrapped: _DialectState | None = None
    ) -> None:
        self.source = source
        self.dialect = dialect
        self.wrapped = dialect if wrapped is None else wrapped
        self.line_num = 0

    def next_fields(self) -> list[Any]:
        """The next record's fields; ``StopIteration`` once the source is exhausted."""
        dialect = self.dialect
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


class _WriterState:
    """What a ``_csv.writer`` keeps: the target, its ``write`` and the dialect."""

    __slots__ = ("dialect", "interp", "target", "wrapped", "write")

    def __init__(
        self, interp: Any, target: Any, write: Any, dialect: _DialectState, wrapped: Any = None
    ) -> None:
        self.interp = interp
        self.target = target
        self.write = write
        self.dialect = dialect
        self.wrapped = dialect if wrapped is None else wrapped

    def writerow(self, *args: Any, **kwargs: Any) -> Any:
        if kwargs:
            raise TypeError("writer.writerow() takes no keyword arguments")
        if len(args) != 1:
            raise TypeError(f"writer.writerow() takes exactly one argument ({len(args)} given)")
        return self.write_row(_csv_row_items(self.interp, args[0]))

    def writerows(self, *args: Any, **kwargs: Any) -> None:
        if kwargs:
            raise TypeError("writer.writerows() takes no keyword arguments")
        if len(args) != 1:
            raise TypeError(f"writer.writerows() takes exactly one argument ({len(args)} given)")
        for row in _csv_iter(self.interp, args[0]):
            self.write_row(_csv_row_items(self.interp, row))
        return None

    def write_row(self, items: list[Any]) -> Any:
        line = _csv_format_row(self.dialect, items)
        return self.interp.call(self.write, (line,), {}, None)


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

    def __init__(self, reader: Any, names: Any, restkey: Any, restval: Any, dialect: Any) -> None:
        self.reader = reader
        self.fieldnames = names
        self.restkey = restkey
        self.restval = restval
        self.dialect = dialect


class _DictWriterState:
    """What a ``csv.DictWriter`` keeps: the wrapped writer and its attributes."""

    __slots__ = ("extrasaction", "fieldnames", "restval", "writer")

    def __init__(self, writer: Any, names: Any, restval: Any, extrasaction: str) -> None:
        self.writer = writer
        self.fieldnames = names
        self.restval = restval
        self.extrasaction = extrasaction


def build_csv(interp: Any) -> SandboxModule:
    dialect_hooks = _dialect_hooks()
    dialect_hooks["__new__"] = NativeFunction(
        "__new__", lambda cls, *a, **k: make_dialect(*a, **k)
    )
    dialect_hooks["__init__"] = NativeFunction("__init__", lambda instance, *a, **k: None)
    dialect_hooks["__module__"] = "_csv"
    dialect_hooks["__repr__"] = NativeFunction(
        "__repr__", lambda instance: f"<_csv.Dialect object at {hex(id(instance))}>"
    )
    dialect_class = SandboxClass("_csv.Dialect", "Dialect", (), dialect_hooks, interp)
    reader_class = SandboxClass("_csv.reader", "_csv.reader", (), {}, interp)
    writer_class = SandboxClass("_csv.writer", "_csv.writer", (), {}, interp)
    reader_class.namespace.update(_reader_hooks())
    writer_class.namespace.update(_writer_hooks())
    dict_reader_class = SandboxClass(
        "csv.DictReader", "csv.DictReader", (), _dict_reader_hooks(interp), interp
    )
    dict_writer_class = SandboxClass(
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

    def make_reader(source: Any, dialect: Any, params: dict[str, Any]) -> Any:
        lines = _csv_iter(interp, source)
        state = resolve(None if dialect is _MISSING else dialect, params)
        return _wrap_state(reader_class, _ReaderState(lines, state, wrap_dialect(state)))

    def make_writer(target: Any, dialect: Any, params: dict[str, Any]) -> Any:
        state = resolve(None if dialect is _MISSING else dialect, params)
        write = _csv_write_method(interp, target)
        return _wrap_state(
            writer_class, _WriterState(interp, target, write, state, wrap_dialect(state))
        )

    def reader(*args: Any, **kwargs: Any) -> Any:
        return make_reader(*positionals("reader", args, kwargs))

    def writer(*args: Any, **kwargs: Any) -> Any:
        return make_writer(*positionals("writer", args, kwargs))

    reader_class.namespace["__new__"] = NativeFunction(
        "__new__", lambda cls, *a, **k: make_reader(*positionals("reader", a, k))
    )
    writer_class.namespace["__new__"] = NativeFunction(
        "__new__", lambda cls, *a, **k: make_writer(*positionals("writer", a, k))
    )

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
        return _dict_reader_new(interp, dict_reader_class, make_reader, wrap_dialect, args, kwargs)

    def dict_writer(*args: Any, **kwargs: Any) -> Any:
        return _dict_writer_new(interp, dict_writer_class, make_writer, wrap_dialect, args, kwargs)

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


def _wrap_state(cls: SandboxClass, state: Any) -> SandboxInstance:
    """A fresh sandbox object over a ``_csv.reader``/``_csv.writer``'s state."""
    instance = SandboxInstance(cls)
    instance.attrs["_csv"] = state
    return instance


def _reader_state(reader: Any) -> _ReaderState:
    return reader.attrs["_csv"]


def _writer_state(writer: Any) -> _WriterState:
    return writer.attrs["_csv"]


def _reader_hooks() -> dict[str, Any]:
    def getattr_(instance: Any, name: str) -> Any:
        state = _reader_state(instance)
        if name == "line_num":
            return state.line_num
        if name == "dialect":
            return state.wrapped
        raise AttributeError(f"'_csv.reader' object has no attribute {name!r}")

    def setattr_(instance: Any, name: str, value: Any) -> None:
        del instance, value
        if name in ("line_num", "dialect"):
            raise AttributeError("readonly attribute")
        raise AttributeError(
            f"'_csv.reader' object has no attribute {name!r} "
            "and no __dict__ for setting new attributes"
        )

    def iter_(instance: Any) -> Any:
        return instance

    def next_(instance: Any) -> Any:
        return _reader_state(instance).next_fields()

    return {
        "__getattr__": NativeFunction("__getattr__", getattr_),
        "__setattr__": NativeFunction("__setattr__", setattr_),
        "__iter__": NativeFunction("__iter__", iter_),
        "__next__": NativeFunction("__next__", next_),
        "__repr__": NativeFunction(
            "__repr__", lambda instance: f"<_csv.reader object at {hex(id(instance))}>"
        ),
    }


def _writer_hooks() -> dict[str, Any]:
    def getattr_(instance: Any, name: str) -> Any:
        state = _writer_state(instance)
        if name == "dialect":
            return state.wrapped
        if name == "writerow":
            return NativeFunction("writerow", state.writerow)
        if name == "writerows":
            return NativeFunction("writerows", state.writerows)
        raise AttributeError(f"'_csv.writer' object has no attribute {name!r}")

    def setattr_(instance: Any, name: str, value: Any) -> None:
        del instance, value
        if name == "dialect":
            raise AttributeError("readonly attribute")
        raise AttributeError(
            f"'_csv.writer' object has no attribute {name!r} "
            "and no __dict__ for setting new attributes"
        )

    return {
        "__getattr__": NativeFunction("__getattr__", getattr_),
        "__setattr__": NativeFunction("__setattr__", setattr_),
        "__repr__": NativeFunction(
            "__repr__", lambda instance: f"<_csv.writer object at {hex(id(instance))}>"
        ),
    }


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
            return _reader_state(state.reader).line_num
        if name == "fieldnames":
            if state.fieldnames is None:
                with contextlib.suppress(StopIteration):
                    state.fieldnames = _reader_state(state.reader).next_fields()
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
        return instance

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
    make_reader: Any,
    wrap_dialect: Any,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> Any:
    bound = _csv_bind("DictReader.__init__", _CSV_DICT_READER_ARGS, args, kwargs, interp)
    source, names, restkey, restval, dialect, params = bound
    reader = make_reader(source, _MISSING if dialect is _MISSING else dialect, params)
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
    reader = _reader_state(state.reader)
    names = state.fieldnames
    if names is None:
        names = reader.next_fields()
        state.fieldnames = names
    fields = reader.next_fields()
    # A blank line is not a record: its fields are empty and it is skipped.
    while not fields:
        fields = reader.next_fields()
    row: dict[Any, Any] = {}
    for index, name in enumerate(names):
        row[name] = fields[index] if index < len(fields) else state.restval
    if len(fields) > len(names):
        row[state.restkey] = fields[len(names) :]
    return row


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
    make_writer: Any,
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
    writer = make_writer(target, _MISSING if dialect is _MISSING else dialect, params)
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
    return _writer_state(state.writer).write_row(items)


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


#: Every algorithm `hashlib` exposes, with the C constructor name the reference reports.
_HASH_ALGORITHMS: dict[str, tuple[str, Any, str, bool]] = {
    "md5": ("openssl_md5", _hash_core.Md5, "_hashlib.HASH", False),
    "sha1": ("openssl_sha1", _hash_core.Sha1, "_hashlib.HASH", False),
    "sha224": ("openssl_sha224", _hash_core.Sha224, "_hashlib.HASH", False),
    "sha256": ("openssl_sha256", _hash_core.Sha256, "_hashlib.HASH", False),
    "sha384": ("openssl_sha384", _hash_core.Sha384, "_hashlib.HASH", False),
    "sha512": ("openssl_sha512", _hash_core.Sha512, "_hashlib.HASH", False),
    "sha3_224": ("openssl_sha3_224", _hash_core.Sha3_224, "_hashlib.HASH", False),
    "sha3_256": ("openssl_sha3_256", _hash_core.Sha3_256, "_hashlib.HASH", False),
    "sha3_384": ("openssl_sha3_384", _hash_core.Sha3_384, "_hashlib.HASH", False),
    "sha3_512": ("openssl_sha3_512", _hash_core.Sha3_512, "_hashlib.HASH", False),
    "shake_128": ("openssl_shake_128", _hash_core.Shake128, "_hashlib.HASHXOF", True),
    "shake_256": ("openssl_shake_256", _hash_core.Shake256, "_hashlib.HASHXOF", True),
}

#: The names `new()` and `pbkdf2_hmac()` resolve exactly, as `HashAlgorithm::name` reports them.
_HASH_CANONICAL = frozenset(_HASH_ALGORITHMS) | {"blake2b", "blake2s"}

#: OpenSSL's digest names, which `new()` and `pbkdf2_hmac()` also accept case-insensitively.
_HASH_ALIASES = {
    "md5": "md5",
    "ssl3-md5": "md5",
    "sha1": "sha1",
    "sha-1": "sha1",
    "ssl3-sha1": "sha1",
    "sha224": "sha224",
    "sha-224": "sha224",
    "sha2-224": "sha224",
    "sha256": "sha256",
    "sha-256": "sha256",
    "sha2-256": "sha256",
    "sha384": "sha384",
    "sha-384": "sha384",
    "sha2-384": "sha384",
    "sha512": "sha512",
    "sha-512": "sha512",
    "sha2-512": "sha512",
    "sha3-224": "sha3_224",
    "sha3-256": "sha3_256",
    "sha3-384": "sha3_384",
    "sha3-512": "sha3_512",
    "shake128": "shake_128",
    "shake-128": "shake_128",
    "shake256": "shake_256",
    "shake-256": "shake_256",
    "blake2b512": "blake2b",
    "blake2b-512": "blake2b",
    "blake2s256": "blake2s",
    "blake2s-256": "blake2s",
}


def _hash_canonical(name: str) -> str | None:
    """The algorithm a name selects: exact first, then OpenSSL's aliases."""
    if name in _HASH_CANONICAL:
        return name
    return _HASH_ALIASES.get(name.lower())


#: The size constants each BLAKE2 class carries, which its instances inherit.
_BLAKE2_CONSTANTS = {
    "blake2b": {"MAX_DIGEST_SIZE": 64, "MAX_KEY_SIZE": 64, "SALT_SIZE": 16, "PERSON_SIZE": 16},
    "blake2s": {"MAX_DIGEST_SIZE": 32, "MAX_KEY_SIZE": 32, "SALT_SIZE": 8, "PERSON_SIZE": 8},
}

_DATA_STRING_MESSAGE = (
    "'data' and 'string' are mutually exclusive and support for 'string' keyword parameter "
    "is slated for removal in a future version."
)


class _HashState:
    """One hash object: its streaming core plus the names it reports."""

    __slots__ = ("block_size", "core", "digest_size", "method_prefix", "name", "type_name", "xof")

    def __init__(
        self, name: str, core: Any, type_name: str, xof: bool, method_prefix: str
    ) -> None:
        self.name = name
        self.core = core
        self.type_name = type_name
        self.xof = xof
        self.method_prefix = method_prefix
        self.digest_size = core.digest_size
        self.block_size = core.block_size

    def clone(self) -> _HashState:
        return _HashState(
            self.name, self.core.copy(), self.type_name, self.xof, self.method_prefix
        )


def _hash_state(instance: Any) -> _HashState:
    return instance.attrs["_hash"]


def _hash_bytes(value: Any) -> bytes:
    """`hashlib`'s input check: `bytes`/`bytearray` only, with the two messages it uses."""
    if isinstance(value, bytes | bytearray):
        return bytes(value)
    if isinstance(value, str):
        raise TypeError("Strings must be encoded before hashing")
    raise TypeError("object supporting the buffer API required")


def _blake2_bytes(value: Any) -> bytes:
    """BLAKE2's keyword buffers, which report a plain bytes-like message."""
    if isinstance(value, bytes | bytearray):
        return bytes(value)
    raise TypeError(f"a bytes-like object is required, not '{_type_of(value)}'")


def _hash_int(value: Any) -> int:
    """Argument Clinic's `int` converter, which holds a C `int`."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        if not -(2**31) <= value < 2**31:
            raise OverflowError("Python int too large to convert to C int")
        return value
    raise TypeError(f"'{_type_of(value)}' object cannot be interpreted as an integer")


def _hash_unsigned(value: Any, c_type: str) -> int:
    """Argument Clinic's `unsigned long` / `unsigned long long` converter."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        if value < 0:
            raise ValueError("Cannot convert negative int")
        if value >= 2**64:
            raise OverflowError(f"Python int too large for C {c_type}")
        return value
    raise TypeError(f"'{_type_of(value)}' object cannot be interpreted as an integer")


def _hash_length(value: Any) -> int:
    """A SHAKE output length, rejected with `_sha3`'s wording."""
    if isinstance(value, bool):
        length = int(value)
    elif isinstance(value, int):
        length = value
    else:
        raise TypeError(f"'{_type_of(value)}' object cannot be interpreted as an integer")
    if length < 0:
        raise ValueError("Cannot convert negative int")
    if length >= 2**64:
        raise OverflowError("Python int too large for C unsigned long")
    if length >= 2**29:
        raise ValueError("length is too large")
    return length


def _hash_no_arguments(state: _HashState, method: str, given: int, kwargs: Any) -> None:
    if kwargs:
        raise TypeError(f"{state.method_prefix}.{method}() takes no keyword arguments")
    if given:
        raise TypeError(f"{state.method_prefix}.{method}() takes no arguments ({given} given)")


def _hash_update(instance: Any, *args: Any, **kwargs: Any) -> None:
    state = _hash_state(instance)
    if kwargs:
        raise TypeError(f"{state.method_prefix}.update() takes no keyword arguments")
    if len(args) != 1:
        raise TypeError(
            f"{state.method_prefix}.update() takes exactly one argument ({len(args)} given)"
        )
    state.core.update(_hash_bytes(args[0]))
    return None


def _hash_digest(instance: Any, *args: Any, **kwargs: Any) -> bytes:
    state = _hash_state(instance)
    _hash_no_arguments(state, "digest", len(args), kwargs)
    return state.core.digest()


def _hash_hexdigest(instance: Any, *args: Any, **kwargs: Any) -> str:
    state = _hash_state(instance)
    _hash_no_arguments(state, "hexdigest", len(args), kwargs)
    return state.core.hexdigest()


def _hash_copy(instance: Any, *args: Any, **kwargs: Any) -> Any:
    state = _hash_state(instance)
    if state.type_name.startswith("_blake2"):
        if args or kwargs:
            raise TypeError("copy() takes no arguments")
    else:
        _hash_no_arguments(state, "copy", len(args), kwargs)
    clone = SandboxInstance(instance.cls)
    clone.attrs["_hash"] = state.clone()
    return clone


def _hash_xof_length(name: str, args: Any, kwargs: Any) -> int:
    """The `length` argument of a SHAKE's `digest()`/`hexdigest()`."""
    if not args and "length" not in kwargs:
        raise TypeError(f"{name}() missing required argument 'length' (pos 1)")
    total = len(args) + len(kwargs)
    if total > 1:
        kind = "argument" if args else "keyword argument"
        raise TypeError(f"{name}() takes at most 1 {kind} ({total} given)")
    return _hash_length(args[0] if args else kwargs["length"])


def _hash_xof_digest(instance: Any, *args: Any, **kwargs: Any) -> bytes:
    state = _hash_state(instance)
    return state.core.digest_xof(_hash_xof_length("digest", args, kwargs))


def _hash_xof_hexdigest(instance: Any, *args: Any, **kwargs: Any) -> str:
    state = _hash_state(instance)
    return state.core.digest_xof(_hash_xof_length("hexdigest", args, kwargs)).hex()


def _hash_repr(instance: Any) -> str:
    state = _hash_state(instance)
    if state.type_name.startswith("_blake2"):
        return f"<{state.type_name} object at {hex(id(instance))}>"
    return f"<{state.name} {state.type_name} object @ {hex(id(instance))}>"


def _hash_getattr(instance: Any, name: str) -> Any:
    state = _hash_state(instance)
    if name == "name":
        return state.name
    if name == "digest_size":
        return state.digest_size
    if name == "block_size":
        return state.block_size
    if name == "update":
        return NativeFunction("update", lambda *a, **k: _hash_update(instance, *a, **k))
    if name == "digest":
        method = _hash_xof_digest if state.xof else _hash_digest
        return NativeFunction("digest", lambda *a, **k: method(instance, *a, **k))
    if name == "hexdigest":
        method = _hash_xof_hexdigest if state.xof else _hash_hexdigest
        return NativeFunction("hexdigest", lambda *a, **k: method(instance, *a, **k))
    if name == "copy":
        return NativeFunction("copy", lambda *a, **k: _hash_copy(instance, *a, **k))
    raise AttributeError(f"'{state.type_name}' object has no attribute {name!r}")


def _hash_setattr(instance: Any, name: str, value: Any) -> None:
    del value
    state = _hash_state(instance)
    if name in ("name", "digest_size", "block_size"):
        raise AttributeError(f"attribute '{name}' of '{state.type_name}' objects is not writable")
    raise AttributeError(
        f"'{state.type_name}' object has no attribute {name!r} "
        "and no __dict__ for setting new attributes"
    )


def _hash_cannot_construct(interp: Any, cls: Any, *args: Any, **kwargs: Any) -> Any:
    del interp, args, kwargs
    raise TypeError(f"cannot create '{cls.name}' instances")


def _hash_hooks(xof: bool, type_name: str) -> dict[str, Any]:
    hooks: dict[str, Any] = {
        "__getattr__": NativeFunction("__getattr__", _hash_getattr),
        "__setattr__": NativeFunction("__setattr__", _hash_setattr),
        "__repr__": NativeFunction("__repr__", _hash_repr),
        "__new__": NativeFunction(
            "__new__", lambda cls, *a, **k: _hash_cannot_construct(None, cls, *a, **k)
        ),
    }
    del type_name
    return hooks


def _blake2_hooks(kind: str, interp: Any) -> dict[str, Any]:
    """One `_blake2` class: its constructor plus the hash methods it shares."""
    hooks = _hash_hooks(False, f"_blake2.{kind}")
    hooks.update(_BLAKE2_CONSTANTS[kind])
    hooks["__new__"] = NativeFunction(
        "__new__", lambda cls, *a, **k: _blake2_construct(interp, kind, cls, a, k)
    )
    hooks["__init__"] = NativeFunction("__init__", lambda instance, *a, **k: None)
    return hooks


def _with_buffer_exports(buffers: tuple[Any, ...], body: Any) -> Any:
    """Run ``body`` while real exports are held on any ``bytearray`` it might resize."""
    exports = [memoryview(value) for value in buffers if isinstance(value, bytearray)]
    try:
        return body()
    finally:
        for token in exports:
            token.release()


def _blake2_construct(interp: Any, kind: str, cls: Any, args: tuple[Any, ...], kwargs: Any) -> Any:
    """`blake2b(...)`/`blake2s(...)`, converting and checking in CPython's order."""
    if len(args) > 1:
        raise TypeError(f"{kind}() takes at most 1 positional argument ({len(args)} given)")
    keywords = (
        "data",
        "digest_size",
        "key",
        "salt",
        "person",
        "fanout",
        "depth",
        "leaf_size",
        "node_offset",
        "node_depth",
        "inner_size",
        "last_node",
        "usedforsecurity",
        "string",
    )
    total = len(args) + len(kwargs)
    if total > len(keywords):
        raise TypeError(f"{kind}() takes at most {len(keywords)} arguments ({total} given)")
    given = dict(kwargs)
    for key in given:
        if key not in keywords:
            raise TypeError(f"{kind}() got an unexpected keyword argument {key!r}")
    if args:
        if "data" in given:
            raise TypeError(f"{kind}() got multiple values for argument 'data'")
        given["data"] = args[0]
    max_digest = _BLAKE2_CONSTANTS[kind]["MAX_DIGEST_SIZE"]
    salt_size = _BLAKE2_CONSTANTS[kind]["SALT_SIZE"]
    max_offset = 2**64 - 1 if kind == "blake2b" else 2**48 - 1
    digest_size = max_digest if "digest_size" not in given else _hash_int(given["digest_size"])
    for buffer_name in ("key", "salt", "person"):
        if buffer_name in given:
            _blake2_bytes(given[buffer_name])
    fanout = 1 if "fanout" not in given else _hash_int(given["fanout"])
    depth = 1 if "depth" not in given else _hash_int(given["depth"])
    leaf_size = (
        0 if "leaf_size" not in given else _hash_unsigned(given["leaf_size"], "unsigned long")
    )
    node_offset = (
        0
        if "node_offset" not in given
        else _hash_unsigned(given["node_offset"], "unsigned long long")
    )
    node_depth = 0 if "node_depth" not in given else _hash_int(given["node_depth"])
    inner_size = 0 if "inner_size" not in given else _hash_int(given["inner_size"])
    # CPython exports the keyword buffers before it converts the flags, so a `__bool__` that
    # resizes one of them fails with BufferError instead of quietly changing the digest.
    last_node = _with_buffer_exports(
        (given.get("key"), given.get("salt"), given.get("person")),
        lambda: bool(given.get("last_node", False)),
    )
    _with_buffer_exports(
        (given.get("key"), given.get("salt"), given.get("person")),
        lambda: bool(given.get("usedforsecurity", True)),
    )
    data = given.get("data", _MISSING)
    string = given.get("string", _MISSING)
    if data is not _MISSING and string is not _MISSING:
        raise TypeError(_DATA_STRING_MESSAGE)
    initial = data if data is not _MISSING else string
    if not 1 <= digest_size <= max_digest:
        raise ValueError(
            f"digest_size for {kind} must be between 1 and {max_digest} bytes, got {digest_size}"
        )
    key = _blake2_bytes(given.get("key", b""))
    salt = _blake2_bytes(given.get("salt", b""))
    person = _blake2_bytes(given.get("person", b""))
    if len(key) > max_digest:
        raise ValueError(f"maximum key length is {max_digest} bytes, got {len(key)}")
    if len(salt) > salt_size:
        raise ValueError(f"maximum salt length is {salt_size} bytes, got {len(salt)}")
    if len(person) > salt_size:
        raise ValueError(f"maximum person length is {salt_size} bytes, got {len(person)}")
    if not 0 <= fanout <= 255:
        raise ValueError("'fanout' must be between 0 and 255")
    if not 1 <= depth <= 255:
        raise ValueError("'depth' must be between 1 and 255")
    if leaf_size >= 2**32:
        raise OverflowError("'leaf_size' is too large")
    if not 0 <= node_depth <= 255:
        raise ValueError("'node_depth' must be between 0 and 255")
    if not 0 <= inner_size <= max_digest:
        raise ValueError(f"'inner_size' must be between 0 and {max_digest}")
    if node_offset > max_offset:
        raise OverflowError("'node_offset' is too large")
    factory = _hash_core.Blake2b if kind == "blake2b" else _hash_core.Blake2s
    core = factory(
        digest_size=digest_size,
        key=key,
        salt=salt,
        person=person,
        fanout=fanout,
        depth=depth,
        leaf_size=leaf_size,
        node_offset=node_offset,
        node_depth=node_depth,
        inner_size=inner_size,
        last_node=last_node,
    )
    if initial is not _MISSING:
        core.update(_hash_bytes(initial))
    instance = SandboxInstance(cls)
    instance.attrs["_hash"] = _HashState(kind, core, f"_blake2.{kind}", False, kind)
    return instance


def _openssl_constructor(name: str, spec: tuple[str, Any, str, bool], cls: Any) -> Any:
    """One `_hashlib` constructor: `data=b'', *, usedforsecurity=True, string=None`."""

    def call(*args: Any, **kwargs: Any) -> Any:
        c_name = spec[0]
        if len(args) > 1:
            raise TypeError(f"{c_name}() takes at most 1 positional argument ({len(args)} given)")
        total = len(args) + len(kwargs)
        if total > 3:
            kind = "arguments" if args else "keyword arguments"
            raise TypeError(f"{c_name}() takes at most 3 {kind} ({total} given)")
        given = dict(kwargs)
        if args:
            if "data" in given:
                raise TypeError(f"{c_name}() got multiple values for argument 'data'")
            given["data"] = args[0]
        for key in given:
            if key not in ("data", "usedforsecurity", "string"):
                raise TypeError(f"{c_name}() got an unexpected keyword argument {key!r}")
        data = given.get("data", _MISSING)
        string = given.get("string", _MISSING)
        if data is not _MISSING and string is not _MISSING:
            raise TypeError(_DATA_STRING_MESSAGE)
        initial = data if data is not _MISSING else string
        state = _HashState(name, spec[1](), spec[2], spec[3], "HASH")
        if initial is not _MISSING:
            state.core.update(_hash_bytes(initial))
        instance = SandboxInstance(cls)
        instance.attrs["_hash"] = state
        return instance

    return call


def _hashlib_new(interp: Any, classes: dict[str, Any], args: tuple[Any, ...], kwargs: Any) -> Any:
    """`hashlib.new()`: BLAKE2 names to their constructors, everything else to `_hashlib`."""
    given = dict(kwargs)
    if "name" in given:
        if args:
            raise TypeError("__hash_new() got multiple values for argument 'name'")
        name = given.pop("name")
        rest = ()
    elif args:
        name = args[0]
        rest = args[1:]
    else:
        raise TypeError("__hash_new() missing 1 required positional argument: 'name'")
    kind = _blake2_kind(name) if isinstance(name, str) else None
    if kind is not None:
        return _blake2_construct(interp, kind, classes[kind], rest, given)
    if len(rest) > 1:
        raise TypeError(f"new() takes at most 2 positional arguments ({len(rest) + 1} given)")
    total = 1 + len(rest) + len(given)
    if total > 4:
        raise TypeError(f"new() takes at most 4 arguments ({total} given)")
    if not isinstance(name, str):
        raise TypeError(f"new() argument 'name' must be str, not {_type_of(name)}")
    for key in given:
        if key not in ("data", "usedforsecurity", "string"):
            raise TypeError(f"new() got an unexpected keyword argument {key!r}")
    data = rest[0] if rest else given.get("data", _MISSING)
    string = given.get("string", _MISSING)
    if rest and "data" in given:
        raise TypeError("new() got multiple values for argument 'data'")
    if data is not _MISSING and string is not _MISSING:
        raise TypeError(_DATA_STRING_MESSAGE)
    initial = data if data is not _MISSING else string
    # The data is converted before the name is resolved, as `_hashlib.new` does.
    payload = None if initial is _MISSING else _hash_bytes(initial)
    canonical = _hash_canonical(name)
    if canonical is None:
        raise ValueError(f"unsupported hash algorithm {name}")
    if canonical.startswith("blake2"):
        hasher = _blake2_construct(interp, canonical, classes[canonical], (), {})
        if payload is not None:
            _hash_update(hasher, payload)
        return hasher
    spec = _HASH_ALGORITHMS[canonical]
    state = _HashState(canonical, spec[1](), spec[2], spec[3], "HASH")
    if payload is not None:
        state.core.update(payload)
    instance = SandboxInstance(classes[spec[2]])
    instance.attrs["_hash"] = state
    return instance


def _blake2_kind(name: str) -> str | None:
    return name if name in ("blake2b", "blake2s") else None


def _hash_index(value: Any) -> int:
    """Argument Clinic's `long` converter."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        if not -(2**63) <= value < 2**63:
            raise OverflowError("Python int too large to convert to C long")
        return value
    raise TypeError(f"'{_type_of(value)}' object cannot be interpreted as an integer")


def _hash_factory(canonical: str) -> tuple[Any, bool]:
    """The core factory for an algorithm name, and whether it is a XOF."""
    if canonical == "blake2b":
        return _hash_core.Blake2b, False
    if canonical == "blake2s":
        return _hash_core.Blake2s, False
    spec = _HASH_ALGORITHMS[canonical]
    return spec[1], spec[3]


def _hashlib_pbkdf2_hmac(interp: Any, args: tuple[Any, ...], kwargs: Any) -> bytes:
    parameters = ("hash_name", "password", "salt", "iterations", "dklen")
    total = len(args) + len(kwargs)
    if total > len(parameters):
        kind = "arguments" if args else "keyword arguments"
        raise TypeError(f"pbkdf2_hmac() takes at most 5 {kind} ({total} given)")
    given = dict(zip(parameters, args, strict=False))
    for key, value in kwargs.items():
        if key in given:
            raise TypeError(f"pbkdf2_hmac() got multiple values for argument {key!r}")
        if key not in parameters:
            raise TypeError(f"pbkdf2_hmac() got an unexpected keyword argument {key!r}")
        given[key] = value
    for position, parameter in enumerate(parameters[:4], 1):
        if parameter not in given:
            raise TypeError(
                f"pbkdf2_hmac() missing required argument '{parameter}' (pos {position})"
            )
    name = given["hash_name"]
    if not isinstance(name, str):
        raise TypeError(f"pbkdf2_hmac() argument 'hash_name' must be str, not {_type_of(name)}")
    password = _pbkdf2_bytes(given["password"])
    salt = _pbkdf2_bytes(given["salt"])
    iterations = _hash_index(given["iterations"])
    canonical = _hash_canonical(name)
    if canonical is None:
        raise ValueError(f"unsupported hash algorithm {name}")
    if iterations < 1:
        raise ValueError("iteration value must be greater than 0.")
    if iterations >= 2**31:
        raise OverflowError("iteration value is too great.")
    factory, xof = _hash_factory(canonical)
    if "dklen" in given and given["dklen"] is not None:
        dklen = _hash_index(given["dklen"])
        if dklen >= 2**31:
            raise OverflowError("key length is too great.")
        dklen = max(0, dklen)
    else:
        dklen = factory().digest_size
    if dklen == 0:
        raise ValueError("key length must be greater than 0.")
    if xof:
        raise ValueError("[Provider routines] xof digests not allowed")
    return _hash_core.pbkdf2(factory, password, salt, iterations, dklen)


def _pbkdf2_bytes(value: Any) -> bytes:
    if isinstance(value, bytes | bytearray):
        return bytes(value)
    raise TypeError(f"a bytes-like object is required, not '{_type_of(value)}'")


def build_hashlib(interp: Any) -> SandboxModule:
    hash_class = SandboxClass(
        "_hashlib.HASH", "_hashlib.HASH", (), _hash_hooks(False, "_hashlib.HASH"), interp
    )
    xof_class = SandboxClass(
        "_hashlib.HASHXOF", "_hashlib.HASHXOF", (), _hash_hooks(True, "_hashlib.HASHXOF"), interp
    )
    blake2b_class = SandboxClass(
        "_blake2.blake2b", "_blake2.blake2b", (), _blake2_hooks("blake2b", interp), interp
    )
    blake2s_class = SandboxClass(
        "_blake2.blake2s", "_blake2.blake2s", (), _blake2_hooks("blake2s", interp), interp
    )
    classes: dict[str, Any] = {
        "_hashlib.HASH": hash_class,
        "_hashlib.HASHXOF": xof_class,
        "blake2b": blake2b_class,
        "blake2s": blake2s_class,
    }
    attrs: dict[str, Any] = {}
    for name, spec in _HASH_ALGORITHMS.items():
        cls = xof_class if spec[3] else hash_class
        attrs[name] = fn(name, _openssl_constructor(name, spec, cls))
    attrs["blake2b"] = blake2b_class
    attrs["blake2s"] = blake2s_class
    attrs["new"] = fn("new", lambda *args, **kwargs: _hashlib_new(interp, classes, args, kwargs))
    attrs["pbkdf2_hmac"] = fn(
        "pbkdf2_hmac", lambda *args, **kwargs: _hashlib_pbkdf2_hmac(interp, args, kwargs)
    )
    names = frozenset(_HASH_ALGORITHMS) | {"blake2b", "blake2s"}
    attrs["algorithms_guaranteed"] = set(names)
    attrs["algorithms_available"] = set(names)
    return module("hashlib", attrs)
