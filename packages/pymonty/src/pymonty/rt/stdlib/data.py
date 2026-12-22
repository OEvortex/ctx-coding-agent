"""Data modules: ``json``, ``csv``, ``tomllib``, ``base64``, ``binascii`` and ``hashlib``.

The host does the encoding and hashing. ``json`` is the one module that reaches back into the
sandbox — ``default=`` and ``object_hook=`` may be sandbox functions — so its entry points are
wrapped here and every failure names the sandbox class, not a host wrapper object.
"""

from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import json
import tomllib
from typing import Any

from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.stdlib._facade import SandboxModule, expose, fn, module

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
    "encodebytes",
    "decodebytes",
    "urlsafe_b64encode",
    "urlsafe_b64decode",
    "standard_b64encode",
    "standard_b64decode",
]

_BINASCII_NAMES = [
    "hexlify",
    "unhexlify",
    "b2a_base64",
    "a2b_base64",
    "b2a_hex",
    "a2b_hex",
    "crc32",
    "crc_hqx",
    "Error",
    "Incomplete",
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
    "algorithms_guaranteed",
    "algorithms_available",
    "file_digest",
]

_CSV_NAMES = [
    "reader",
    "writer",
    "DictReader",
    "DictWriter",
    "Dialect",
    "excel",
    "excel_tab",
    "unix_dialect",
    "register_dialect",
    "unregister_dialect",
    "get_dialect",
    "list_dialects",
    "field_size_limit",
    "Error",
    "QUOTE_MINIMAL",
    "QUOTE_ALL",
    "QUOTE_NONNUMERIC",
    "QUOTE_NONE",
    "QUOTE_STRINGS",
    "QUOTE_NOTNULL",
]


def build_json(interp: Any) -> SandboxModule:
    attrs = {
        "dumps": fn("dumps", _dumps(interp)),
        "dump": fn("dump", _dump(interp)),
        "loads": fn("loads", _loads(interp)),
        "load": fn("load", _load(interp)),
        "JSONDecodeError": json.JSONDecodeError,
        "JSONEncoder": expose(interp, json, ["JSONEncoder"])["JSONEncoder"],
        "JSONDecoder": expose(interp, json, ["JSONDecoder"])["JSONDecoder"],
    }
    return module("json", attrs)


def _json_callable(interp: Any, value: Any, name: str, args: tuple[Any, ...]) -> Any:
    return interp.call(value, args, {}, None)


def _is_sandbox_callable(value: Any) -> bool:
    from pymonty.rt.classes import NativeClass, SandboxClass, SandboxFunction, SandboxInstance

    return isinstance(value, SandboxFunction | SandboxClass | SandboxInstance | NativeClass)


def _json_default(interp: Any, default: Any) -> Any:
    if default is None:

        def rejected(value: Any) -> Any:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"Object of type {interp.type_name(value)} is not JSON serializable"
                )
            )

        return rejected
    if _is_sandbox_callable(default):
        return lambda value: _json_callable(interp, default, "default", (value,))
    return default


def _dumps(interp: Any) -> Any:
    def dumps_(obj: Any, **kwargs: Any) -> str:
        kwargs["default"] = _json_default(interp, kwargs.get("default"))
        try:
            return json.dumps(obj, **kwargs)
        except MontyExit:
            raise
        except (TypeError, ValueError) as exc:
            raise MontyExit(EXCEPTION_CLASSES[type(exc).__name__](str(exc))) from None

    return dumps_


def _dump(interp: Any) -> Any:
    def dump_(obj: Any, fp: Any, **kwargs: Any) -> None:
        fp.write(_dumps(interp)(obj, **kwargs))

    return dump_


def _loads(interp: Any) -> Any:
    def loads_(text: Any, **kwargs: Any) -> Any:
        for hook in ("object_hook", "object_pairs_hook"):
            value = kwargs.get(hook)
            if value is not None and _is_sandbox_callable(value):
                kwargs[hook] = _hook(interp, value)
        for hook in ("parse_float", "parse_int", "parse_constant"):
            value = kwargs.get(hook)
            if value is not None and _is_sandbox_callable(value):
                kwargs[hook] = _hook(interp, value)
        try:
            return json.loads(text, **kwargs)
        except MontyExit:
            raise
        except (TypeError, ValueError) as exc:
            raise MontyExit(EXCEPTION_CLASSES[type(exc).__name__](str(exc))) from None

    return loads_


def _hook(interp: Any, value: Any) -> Any:
    return lambda argument: interp.call(value, (argument,), {}, None)


def _load(interp: Any) -> Any:
    def load_(fp: Any, **kwargs: Any) -> Any:
        return _loads(interp)(fp.read(), **kwargs)

    return load_


def build_csv(interp: Any) -> SandboxModule:
    return module("csv", expose(interp, csv, _CSV_NAMES))


def build_tomllib(interp: Any) -> SandboxModule:
    return module(
        "tomllib",
        {
            "loads": fn("loads", tomllib.loads),
            "load": fn("load", tomllib.load),
            "TOMLDecodeError": tomllib.TOMLDecodeError,
        },
    )


def build_base64(interp: Any) -> SandboxModule:
    return module("base64", expose(interp, base64, _BASE64_NAMES))


def build_binascii(interp: Any) -> SandboxModule:
    return module("binascii", expose(interp, binascii, _BINASCII_NAMES))


def build_hashlib(interp: Any) -> SandboxModule:
    return module("hashlib", expose(interp, hashlib, _HASHLIB_NAMES))
