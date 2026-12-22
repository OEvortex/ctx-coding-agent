"""The sandbox ``pydantic`` module: ``TypeAdapter`` validation with pydantic's own messages.

The reference implements this module in Rust against its own heap; the contract here is that
module's behaviour (there is no ``docs/limitations`` page for it), so the error catalogue and the
coercion rules are copied from ``crates/monty/src/modules/pydantic/`` and mirror its file split.
"""

from __future__ import annotations

from typing import Any

from sandbox.rt.stdlib._facade import klass, module
from sandbox.rt.stdlib.pydantic_rt import build as _build
from sandbox.rt.stdlib.pydantic_rt import errors as _errors
from sandbox.rt.stdlib.pydantic_rt import serialize as _serialize
from sandbox.rt.stdlib.pydantic_rt.validate import State, ValidationFailure, _MultiFailure

#: The pydantic version whose messages, URLs and API the module follows.
PYDANTIC_VERSION = "2.14.4"


class _TypeAdapter:
    """``pydantic.TypeAdapter``: validates any hint through the tree built for it."""

    __slots__ = ("hint", "interp", "title", "validator")

    def __init__(self, interp: Any, hint: Any) -> None:
        self.interp = interp
        self.hint = hint
        self.validator = _build.build(hint, interp)
        self.title = self.validator.name()

    def validate_python(self, value: Any, *, strict: bool | None = None, **_kwargs: Any) -> Any:
        state = State(bool(strict))
        try:
            return self.validator.validate(value, state, self.interp)
        except ValidationFailure as exc:
            raise _errors.raise_lines(self.title, [exc.error]) from None
        except _MultiFailure as exc:
            raise _errors.raise_lines(self.title, exc.errors) from None

    def validate_json(self, data: Any, *, strict: bool | None = None, **_kwargs: Any) -> Any:
        """Validate a JSON document, as the reference's JSON-input path does."""
        value = _parse_json(self.title, data)
        return self.validate_python(value, strict=strict)

    def dump_python(
        self, value: Any, *, mode: Any = "python", exclude_none: Any = False, **_kwargs: Any
    ) -> Any:
        """``dump_python``: the value as Python objects, or JSON-compatible ones."""
        del exclude_none
        return _serialize.dump_python(self.interp, self.hint, value, mode=mode)

    def dump_json(self, value: Any, *, indent: Any = None, **_kwargs: Any) -> Any:
        """``dump_json``: the value as a JSON document, in bytes."""
        return _serialize.dump_json(self.interp, self.hint, value, indent=indent)

    def __repr__(self) -> str:
        return f"TypeAdapter({self.hint!r})"


def _parse_json(title: str, data: Any) -> Any:
    """The value a JSON document holds, or a ``json_invalid`` line error at its offset."""
    import json as _json

    from sandbox.rt.stdlib.pydantic_rt.catalogue import line

    text = data if isinstance(data, str) else None
    if text is None:
        raise _errors.raise_lines(title, [line("json_type", data)])
    try:
        return _json.loads(text)
    except ValueError as exc:
        failure = line("json_invalid", data, error=str(exc))
        failure.loc.append(0)
        raise _errors.raise_lines(title, [failure]) from None


def build_pydantic(interp: Any) -> Any:
    """The ``pydantic`` module: ``TypeAdapter``, its exception classes and the version."""
    _errors.register(interp)
    attrs: dict[str, Any] = {
        "PydanticSchemaGenerationError": klass(
            interp,
            "PydanticSchemaGenerationError",
            _errors._PydanticSchemaGenerationError,
            "pydantic.PydanticSchemaGenerationError",
        ),
        "PydanticUserError": klass(
            interp, "PydanticUserError", _errors._PydanticUserError, "pydantic.PydanticUserError"
        ),
        "TypeAdapter": _type_adapter_class(interp),
        "VERSION": PYDANTIC_VERSION,
        "ValidationError": klass(
            interp, "ValidationError", _errors._ValidationError, "pydantic.ValidationError"
        ),
        "__version__": PYDANTIC_VERSION,
        "__name__": "pydantic",
    }
    return module("pydantic", attrs)


def _type_adapter_class(interp: Any) -> Any:
    class TypeAdapter(_TypeAdapter):
        """``TypeAdapter(hint)`` bound to this session's interpreter."""

        def __init__(self, hint: Any) -> None:
            super().__init__(interp, hint)

    return klass(interp, "TypeAdapter", TypeAdapter, "pydantic.TypeAdapter")
