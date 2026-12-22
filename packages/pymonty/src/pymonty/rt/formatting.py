"""``repr``, ``str`` and ``format`` for sandbox values.

Values that are host objects print exactly as CPython prints them (they *are* the same objects).
Sandbox classes, instances and functions add the Monty renderings from
``docs/limitations/classes.md``: a bare class name, so ``repr(Foo)`` is ``<class 'Foo'>`` rather
than ``<class '__main__.Foo'>``.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import (
    BoundMethod,
    NativeClass,
    NativeFunction,
    SandboxClass,
    SandboxFunction,
    SandboxInstance,
    SuperProxy,
)
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit


def repr_of(interp: Any, value: Any) -> str:
    if isinstance(value, SandboxInstance):
        return interp.repr_instance(value)
    if isinstance(value, SandboxClass):
        return f"<class '{value.name}'>"
    if isinstance(value, SandboxFunction):
        kind = "lambda" if value.is_lambda else "function"
        return f"<{kind} {value.qualname} at {hex(id(value))}>"
    if isinstance(value, BoundMethod):
        return "<bound method>"
    if isinstance(value, NativeFunction):
        return f"<built-in function {value.name}>"
    if isinstance(value, NativeClass):
        return f"<class '{value.name}'>"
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


def format_of(interp: Any, value: Any, spec: str) -> str:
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
    try:
        return format(value, spec)
    except MontyExit:
        raise
    except Exception as exc:
        raise MontyExit(exc) from None
