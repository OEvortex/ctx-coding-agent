"""The importable standard library: host CPython modules plus the sandbox-native runtime ones.

Pure-computation modules (``math``, ``json``, ``datetime``, ``re``, ...) are imported from the host
interpreter and wrapped for the sandbox by :func:`_host_builder`. The modules that must stay
sandbox-native because they touch the machine or the sandbox's own identity — ``sys``, ``io``,
``typing``, ``builtins``, ``asyncio`` and ``gc`` — come from :mod:`builtin_mods` and
:mod:`aio`.
"""

from __future__ import annotations

import importlib
from typing import Any

from sandbox.rt.classes import SandboxClass
from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from sandbox.rt.stdlib import aio, builtin_mods
from sandbox.rt.stdlib._facade import SandboxModule, fn, klass, module

#: Machine-facing host modules that stay closed by default and open only when a session is
#: checked out with ``allow_host_modules=True``.
UNSAFE_HOST_MODULES: frozenset[str] = frozenset({"os", "os.path", "pathlib", "posixpath"})

#: Host CPython modules a snippet may import. Everything here is pure computation; modules that
#: reach the filesystem, process, network or host interpreter (`os`, `sys`, `io`, `importlib`,
#: `subprocess`, `socket`, ...) are deliberately absent and handled by ``BLOCKED`` below.
HOST_MODULES: frozenset[str] = frozenset(
    {
        "ast",
        "base64",
        "binascii",
        "bisect",
        "collections",
        "colorsys",
        "copy",
        "csv",
        "datetime",
        "decimal",
        "difflib",
        "errno",
        "fnmatch",
        "functools",
        "hashlib",
        "heapq",
        "html",
        "itertools",
        "json",
        "keyword",
        "math",
        "operator",
        "quopri",
        "random",
        "re",
        "shlex",
        "stat",
        "statistics",
        "string",
        "textwrap",
        "this",
        "time",
        "token",
        "tomllib",
        "types",
        "unicodedata",
    }
)

#: Submodules of a host package that may be imported by their dotted name.
HOST_SUBMODULES: frozenset[str] = frozenset({"html.entities", "html.parser"})


def build_gc(interp: Any) -> SandboxModule:
    """``gc``: the reference's test-hook collector surface over a heap this port does not own."""
    del interp
    state = {"enabled": True}

    def zero(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"](f"{name}() takes no keyword arguments"))
        if args:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"{name}() takes no arguments ({len(args)} given)")
            )

    def collect(*args: Any, **kwargs: Any) -> int:
        zero("gc.collect", args, kwargs)
        return 0

    def disable(*args: Any, **kwargs: Any) -> None:
        zero("gc.disable", args, kwargs)
        state["enabled"] = False

    def enable(*args: Any, **kwargs: Any) -> None:
        zero("gc.enable", args, kwargs)
        state["enabled"] = True

    def isenabled(*args: Any, **kwargs: Any) -> bool:
        zero("gc.isenabled", args, kwargs)
        return state["enabled"]

    return SandboxModule(
        "gc",
        {
            "collect": fn("collect", collect),
            "disable": fn("disable", disable),
            "enable": fn("enable", enable),
            "isenabled": fn("isenabled", isenabled),
        },
    )


def _wrap_host(interp: Any, name: str, value: Any) -> Any:
    """A host module attribute as the sandbox sees it: types wrapped once, callables as
    module functions, constants as themselves."""
    import types as host_types

    if isinstance(value, host_types.ModuleType):
        allowed = HOST_MODULES | HOST_SUBMODULES | UNSAFE_HOST_MODULES
        if value.__name__ not in allowed:
            return SandboxModule(value.__name__, {})
        try:
            return _build_host(interp, value.__name__)
        except MontyExit:
            return SandboxModule(value.__name__, {})
    if isinstance(value, type):
        if issubclass(value, BaseException):
            from sandbox.rt.exceptions import register_exception_class

            register_exception_class(name, value)
        existing = interp.native_classes.get(value)
        if existing is not None:
            return existing
        return klass(interp, name, value)
    if callable(value):
        return fn(name, value)
    return value


def _read_attr(host: Any, attr: str) -> tuple[bool, Any]:
    try:
        return True, getattr(host, attr)
    except Exception:
        return False, None


def _build_host(interp: Any, name: str) -> SandboxModule:
    """Import ``name`` from the host and expose its public attributes to the sandbox."""
    building = getattr(interp, "_host_building", None)
    if building is None:
        building = set()
        interp._host_building = building  # dynamic attribute
    if name in building:
        return SandboxModule(name, {})
    try:
        host = importlib.import_module(name)
    except ImportError:
        raise MontyExit(
            EXCEPTION_CLASSES["ModuleNotFoundError"](f"No module named '{name}'")
        ) from None
    building.add(name)
    try:
        attrs: dict[str, Any] = {}
        for attr in dir(host):
            if attr.startswith("_"):
                continue
            ok, value = _read_attr(host, attr)
            if not ok:
                continue
            attrs[attr] = _wrap_host(interp, attr, value)
        all_ = getattr(host, "__all__", None)
        if isinstance(all_, list | tuple) and all(isinstance(item, str) for item in all_):
            attrs["__all__"] = list(all_)
    finally:
        building.discard(name)
    return module(name, attrs)


def _host_builder(name: str) -> Any:
    def build(interp: Any) -> SandboxModule:
        return _build_host(interp, name)

    return build


def build_types(interp: Any) -> SandboxModule:
    """``types``: host CPython's module, with the port's own value types kept in place."""
    from sandbox.rt import builtins as sandbox_builtins

    built = _host_builder("types")(interp)
    built.attrs["GeneratorType"] = sandbox_builtins._GENERATOR_TYPE
    built.attrs["FunctionType"] = sandbox_builtins._FUNCTION_TYPE
    built.attrs["BuiltinFunctionType"] = sandbox_builtins._BUILTIN_FUNCTION_TYPE
    built.attrs["BuiltinMethodType"] = sandbox_builtins._BUILTIN_FUNCTION_TYPE
    return built


BUILDERS: dict[str, Any] = {
    "annotationlib": builtin_mods.build_annotationlib,
    "asyncio": aio.build_asyncio,
    "builtins": builtin_mods.build_builtins_module,
    "gc": build_gc,
    "io": builtin_mods.build_io,
    "_io": builtin_mods.build_under_io,
    "sys": builtin_mods.build_sys,
    "types": build_types,
    "typing": builtin_mods.build_typing,
}
for _name in sorted(HOST_MODULES | HOST_SUBMODULES):
    BUILDERS.setdefault(_name, _host_builder(_name))


def build_unsafe_host(name: str) -> Any:
    """The builder for an opt-in machine module, kept separate from the safe allowlist."""
    return _host_builder(name)


def _declare_module(builder: Any) -> Any:
    """Wrap a builder so each sandbox class it exports reports the module that defines it.

    ``datetime.date.__module__`` is ``datetime`` even though a sandbox-native builder creates the
    class in ``sandbox.rt.stdlib``. A builder that already names a module keeps its own answer.
    """

    def build(interp: Any) -> SandboxModule:
        module_obj = builder(interp)
        for value in module_obj.attrs.values():
            if isinstance(value, SandboxClass):
                existing = value.namespace.get("__module__")
                if not isinstance(existing, str) or existing.startswith("sandbox"):
                    value.namespace["__sandbox_module__"] = module_obj.name
        return module_obj

    return build


BUILDERS = {name: _declare_module(builder) for name, builder in BUILDERS.items()}

#: Reference modules this port does not implement, each with the reason.
UNSUPPORTED: dict[str, str] = {}

#: Dotted names that resolve to a top-level module, as CPython's aliasing does.
ALIASES: dict[str, str] = {"os.path": "posixpath"}

#: Host packages the sandbox must never reach, whatever the allowlist says.
BLOCKED = frozenset(
    {
        "ctypes",
        "ctypes.util",
        "__future__",
        "importlib",
        "multiprocessing",
        "socket",
        "ssl",
        "subprocess",
        "threading",
    }
)
