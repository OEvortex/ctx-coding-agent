"""The import gate: only modules the sandbox itself implements are reachable.

Real ``os``, ``sys``, ``socket``, ``subprocess`` and ``importlib`` never exist here, so the gate
resolves names only against this registry. Phase P1 needs ``dataclasses`` for ``@dataclass``; the
rest of ``docs/limitations/modules.md`` arrives in phase P2, and asking a *host* for a module is
phase P3 — both raise a ``NotImplementedError`` that names the phase rather than an empty module.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import NativeFunction
from pymonty.rt.dataclass import field_marker, make_dataclass_decorator
from pymonty.rt.exceptions import EXCEPTION_CLASSES, FrozenInstanceError, MontyExit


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

    def __repr__(self) -> str:
        return f"<module '{self.name}'>"


def build_dataclasses(interp: Any) -> SandboxModule:
    return SandboxModule(
        "dataclasses",
        {
            "dataclass": NativeFunction("dataclass", make_dataclass_decorator(interp)),
            "field": NativeFunction("field", field_marker),
            "FrozenInstanceError": FrozenInstanceError,
        },
    )


_REGISTRY: dict[str, Any] = {"dataclasses": build_dataclasses}

#: Modules Monty implements in later phases; naming them gives a useful error now.
_DEFERRED = {
    "math",
    "json",
    "re",
    "itertools",
    "functools",
    "collections",
    "string",
    "statistics",
    "decimal",
    "datetime",
    "time",
    "random",
    "base64",
    "bisect",
    "copy",
    "csv",
    "hashlib",
    "heapq",
    "html",
    "io",
    "keyword",
    "operator",
    "os",
    "pathlib",
    "shlex",
    "stat",
    "textwrap",
    "tomllib",
    "types",
    "typing",
    "unicodedata",
    "asyncio",
}

_BLOCKED = {
    "socket",
    "subprocess",
    "multiprocessing",
    "threading",
    "ctypes",
    "sys",
    "importlib",
    "ctypes.util",
}


def import_module(interp: Any, dotted: str) -> SandboxModule:
    """Resolve ``import dotted`` against the allowlist."""
    top = dotted.split(".")[0]
    module = interp._modules.get(top)
    if module is None:
        factory = _REGISTRY.get(top)
        if factory is None:
            raise _missing(dotted, top)
        module = factory(interp)
        interp._modules[top] = module
        builtins = getattr(interp, "builtins", None)
        if builtins is not None and top == "dataclasses":
            builtins.setdefault("dataclass", module.attrs["dataclass"])
            builtins.setdefault("field", module.attrs["field"])
    if dotted != top:
        raise MontyExit(
            EXCEPTION_CLASSES["NotImplementedError"](
                f"import {dotted}: submodules of {top!r} are added in phase P2"
            )
        )
    return module


def import_from(interp: Any, module_name: str, level: int) -> SandboxModule:
    del level
    if not module_name:
        raise MontyExit(EXCEPTION_CLASSES["ImportError"]("relative imports need a package"))
    return import_module(interp, module_name)


def _missing(dotted: str, top: str) -> MontyExit:
    if top in _BLOCKED:
        return MontyExit(EXCEPTION_CLASSES["ModuleNotFoundError"](f"No module named '{dotted}'"))
    if top in _DEFERRED:
        return MontyExit(
            EXCEPTION_CLASSES["NotImplementedError"](
                f"import {dotted}: the reimplemented standard library lands in phase P2"
            )
        )
    return MontyExit(
        EXCEPTION_CLASSES["ModuleNotFoundError"](
            f"No module named '{dotted}' (host modules arrive in phase P3)"
        )
    )
