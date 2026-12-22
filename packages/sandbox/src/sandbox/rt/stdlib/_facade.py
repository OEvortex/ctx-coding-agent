"""Helpers for building a sandbox module out of host objects.

Every module the sandbox can import is assembled here rather than being handed over whole, so
the surface a snippet sees is the one ``docs/limitations/modules.md`` describes. Host types
become :class:`~sandbox.rt.classes.NativeClass` (so ``type(x)`` reports a Monty name) and host
callables become :class:`~sandbox.rt.classes.NativeFunction` (so errors and ``repr`` look like
builtins).
"""

from __future__ import annotations

from typing import Any

from sandbox.rt.classes import ModuleFunction, NativeClass, NativeFunction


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
    """A function of a reimplemented module; ``repr`` spells it ``<function name at 0x..>``."""
    return ModuleFunction(name, func)


def klass(interp: Any, name: str, cls: type, display: str | None = None) -> NativeClass:
    """Wrap a host type, registering it so ``type()`` reports the Monty name.

    ``display`` is the qualified spelling ``repr(type(x))`` uses; a module's builder settles it
    when the type reports itself under a name CPython would not derive (``_asyncio.Task``).
    """
    wrapper = NativeClass(name, cls, display, interp)
    interp.native_classes.setdefault(cls, wrapper)
    if display is not None:
        from sandbox.rt.classes import register_type_display

        register_type_display(cls, display)
    return wrapper


def is_type(value: Any) -> bool:
    return isinstance(value, type)


def _register_exception(name: str, cls: type) -> None:
    """A module's exception class answers to its own name, not to the base it derives from."""
    if issubclass(cls, BaseException):
        from sandbox.rt.exceptions import register_exception_class

        register_exception_class(name, cls)


def wrap(interp: Any, name: str, value: Any) -> Any:
    if is_type(value):
        _register_exception(name, value)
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


def stamp_module(name: str, attrs: dict[str, Any]) -> None:
    """Give every function of a module its ``__module__``, as CPython's own do."""
    from sandbox.rt.classes import NativeFunction

    for value in attrs.values():
        if isinstance(value, NativeFunction) and value.module is None:
            value.module = name


def module(name: str, attrs: dict[str, Any]) -> SandboxModule:
    """Assemble a module, giving every type it exports the qualified name CPython would show."""
    stamp_module(name, attrs)
    for key, attribute in attrs.items():
        if not isinstance(attribute, NativeClass) or attribute.display is not None:
            continue
        # A type exported under a different name than it answers to is deliberately named: the
        # reference has pathlib.Path report itself as PosixPath, so qualification must not undo it.
        attribute.display = (
            attribute.name
            if key != attribute.name
            else qualified_name(attribute.cls, name, attribute.name)
        )
    # Every module answers ``__name__`` with the name it was imported under, as CPython's does.
    attrs.setdefault("__name__", name)
    from sandbox.rt.stdlib.all_names import all_names

    names = all_names(name)
    if names is not None:
        # A star import binds `__all__` when the module has one, so a bundled module publishes the
        # reference's cut of CPython's list rather than whatever a builder happened to set.
        attrs["__all__"] = list(names)
    return SandboxModule(name, attrs)


def qualified_name(cls: type, module_name: str, bare: str) -> str:
    """The ``tp_name`` CPython gives a C type: its own module, else the module that exports it."""
    host_module = getattr(cls, "__module__", "") or ""
    qualname = getattr(cls, "__qualname__", "") or ""
    native = host_module and host_module != "builtins" and not host_module.startswith("sandbox")
    if native and qualname and "." not in qualname:
        return f"{host_module}.{qualname}"
    if module_name == "builtins":
        return bare
    return f"{module_name}.{bare}"
