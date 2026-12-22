"""A type hint becomes a validator tree, as the reference's ``build.rs`` does."""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import NativeClass, SandboxClass
from pymonty.rt.stdlib.pydantic_rt.errors import schema_error
from pymonty.rt.stdlib.pydantic_rt.validate import Validator

#: The builtin hint classes and the validator each one builds.
_BUILTIN_KINDS = {bool: "bool", bytes: "bytes", float: "float", int: "int", str: "str"}


def _none_type(interp: Any) -> Any:
    from pymonty.rt.modules import import_module

    return import_module(interp, "types").attrs["NoneType"]


def _typing_any(interp: Any) -> Any:
    from pymonty.rt.modules import import_module

    return import_module(interp, "typing").attrs["Any"]


def _decimal_hint(interp: Any) -> Any:
    from pymonty.rt.modules import import_module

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
        kind = _BUILTIN_KINDS.get(hint.cls)
        if kind is not None:
            return Validator(kind)
    if isinstance(hint, SandboxClass):
        name = hint.name
        if name == "Decimal":
            return Validator("decimal")
    raise schema_error(_unsupported_message(hint))


def _unsupported_message(hint: Any) -> str:
    from pymonty.rt.formatting import repr_of

    return f"Unable to generate pydantic-core schema for {hint!r}"
