"""Helpers for building a sandbox module out of host objects.

Every module the sandbox can import is assembled here rather than being handed over whole, so
the surface a snippet sees is the one ``docs/limitations/modules.md`` describes. Host types
become :class:`~pymonty.rt.classes.NativeClass` (so ``type(x)`` reports a Monty name) and host
callables become :class:`~pymonty.rt.classes.NativeFunction` (so errors and ``repr`` look like
builtins).
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import NativeClass, NativeFunction


class SandboxModule:
    """A module object: a name and the attributes it exports."""

    __slots__ = ("attrs", "name")

    def __init__(self, name: str, attrs: dict[str, Any]) -> None:
        self.name = name
        self.attrs = attrs

    def export_all(self, frame: Any) -> None:
        for name, value in self.attrs.items():
            if not name.startswith("_"):
                frame.store(name, value)

    def names(self) -> list[str]:
        return sorted(self.attrs)

    def __repr__(self) -> str:
        return f"<module '{self.name}'>"


def fn(name: str, func: Any) -> NativeFunction:
    return NativeFunction(name, func)


def klass(interp: Any, name: str, cls: type) -> NativeClass:
    """Wrap a host type, registering it so ``type()`` reports the Monty name."""
    wrapper = NativeClass(name, cls)
    interp.native_classes.setdefault(cls, wrapper)
    return wrapper


def is_type(value: Any) -> bool:
    return isinstance(value, type)


def wrap(interp: Any, name: str, value: Any) -> Any:
    if is_type(value):
        return klass(interp, name, value)
    if callable(value):
        return fn(name, value)
    return value


def expose(interp: Any, host: Any, names: list[str]) -> dict[str, Any]:
    """Export ``names`` of a host module, wrapping each one for the sandbox."""
    return {name: wrap(interp, name, getattr(host, name)) for name in names}


def expose_public(interp: Any, host: Any, *, skip: tuple[str, ...] = ()) -> dict[str, Any]:
    """Export every public name of a host module whose behaviour is pure computation."""
    return {
        name: wrap(interp, name, getattr(host, name))
        for name in dir(host)
        if not name.startswith("_") and name not in skip
    }


def module(name: str, attrs: dict[str, Any]) -> SandboxModule:
    return SandboxModule(name, attrs)
