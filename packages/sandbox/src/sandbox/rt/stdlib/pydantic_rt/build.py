"""A type hint becomes a validator tree, as the reference's ``build.rs`` does."""

from __future__ import annotations

from typing import Any

from sandbox.rt.classes import NativeClass, SandboxClass
from sandbox.rt.stdlib.pydantic_rt.errors import schema_error
from sandbox.rt.stdlib.pydantic_rt.validate import Validator

#: The sandbox classes that are hints in their own right, by the name they answer to.
_SANDBOX_KINDS = {
    "Decimal": "decimal",
    "date": "date",
    "datetime": "datetime",
    "time": "time",
    "timedelta": "timedelta",
}

#: The builtin hint classes and the validator each one builds.
_BUILTIN_KINDS = {bool: "bool", bytes: "bytes", float: "float", int: "int", str: "str"}


def _none_type(interp: Any) -> Any:
    from sandbox.rt.modules import import_module

    return import_module(interp, "types").attrs["NoneType"]


def _typing_any(interp: Any) -> Any:
    from sandbox.rt.modules import import_module

    return import_module(interp, "typing").attrs["Any"]


def _decimal_hint(interp: Any) -> Any:
    from sandbox.rt.modules import import_module

    return import_module(interp, "decimal").attrs["Decimal"]


def build(hint: Any, interp: Any) -> Validator:
    """The validator tree for ``hint``, or ``PydanticSchemaGenerationError``."""
    if hint is None:
        return Validator("none")
    if hint is _typing_any(interp):
        return Validator("any")
    if hint is _decimal_hint(interp):
        return Validator("decimal")
    if hint is _none_type(interp):
        return Validator("none")
    if isinstance(hint, NativeClass):
        kind = _BUILTIN_KINDS.get(hint.cls) or _SANDBOX_KINDS.get(hint.name)
        if kind is not None:
            return Validator(kind)
    if isinstance(hint, SandboxClass):
        kind = _SANDBOX_KINDS.get(hint.name)
        if kind is not None:
            return Validator(kind)
    alias = _alias_of(hint, interp)
    if alias is not None:
        origin, args = alias
        kind = _ORIGIN_KINDS.get(origin)
        if kind is not None:
            if kind == "dict":
                if len(args) != 2:
                    raise schema_error("dict[...] takes exactly two type arguments")
                return Validator("dict", (build(args[0], interp), build(args[1], interp)))
            if len(args) != 1:
                raise schema_error(f"{origin}[...] takes exactly one type argument")
            return Validator(kind, (build(args[0], interp),))
    raise schema_error(_unsupported_message(hint))


_ORIGIN_KINDS = {
    "dict": "dict",
    "list": "list",
    "set": "set",
    "frozenset": "frozenset",
    "tuple": "tuple",
}


def _alias_of(hint: Any, interp: Any) -> tuple[str, tuple[Any, ...]] | None:
    """A ``dict[str, int]``/``list[int]`` hint as its origin's name and its arguments."""
    from sandbox.rt.exceptions import MontyExit

    try:
        origin = interp.getattr(hint, "__origin__")
        args = interp.getattr(hint, "__args__")
    except (MontyExit, AttributeError):
        return None
    name = getattr(origin, "name", None) or getattr(origin, "__name__", None)
    if not isinstance(name, str) or not isinstance(args, tuple):
        return None
    return name, args


def _unsupported_message(hint: Any) -> str:
    return f"Unable to generate pydantic-core schema for {hint!r}"
