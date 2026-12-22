"""The sandbox ``pydantic`` module: ``TypeAdapter`` validation with pydantic's own messages.

The reference implements this module in Rust against its own heap; the contract here is that
module's behaviour (there is no ``docs/limitations`` page for it), so the error catalogue and the
coercion rules are copied from ``crates/monty/src/modules/pydantic/`` and mirror its file split.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.stdlib._facade import klass, module
from pymonty.rt.stdlib.pydantic_rt import build as _build
from pymonty.rt.stdlib.pydantic_rt import errors as _errors
from pymonty.rt.stdlib.pydantic_rt.validate import State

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
        failure = None
        try:
            return self.validator.validate(value, state, self.interp)
        except _validate_failure() as exc:
            failure = exc.error
        raise _errors.raise_lines(self.title, [failure])

    def __repr__(self) -> str:
        return f"TypeAdapter({self.hint!r})"


def _validate_failure() -> type[Exception]:
    from pymonty.rt.stdlib.pydantic_rt.validate import ValidationFailure

    return ValidationFailure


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
            interp,
            "PydanticUserError",
            _errors._PydanticUserError,
            "pydantic.PydanticUserError",
        ),
        "TypeAdapter": _type_adapter_class(interp),
        "VERSION": PYDANTIC_VERSION,
        "ValidationError": klass(
            interp,
            "ValidationError",
            _errors._ValidationError,
            "pydantic.ValidationError",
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
