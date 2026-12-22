"""The import gate: only modules the sandbox itself implements are reachable.

Real ``os``, ``sys``, ``socket``, ``subprocess`` and ``importlib`` never exist here, so the gate
resolves names only against the table in :mod:`pymonty.rt.stdlib`. A module the reference has but
this port does not, and a host module that arrives in phase P3, get different errors: the first
says why it is missing, the second names the phase that will add it.

Dotted names work the way CPython's do: ``import html.entities`` binds ``html`` and attaches the
child to it, ``os.path`` is the same object as ``posixpath``, and a resolved module is created once
per session so its module-level state persists.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import NativeFunction
from pymonty.rt.dataclass import field_marker, make_dataclass_decorator
from pymonty.rt.exceptions import EXCEPTION_CLASSES, FrozenInstanceError, MontyExit
from pymonty.rt.stdlib import ALIASES, BLOCKED, BUILDERS, UNSUPPORTED
from pymonty.rt.stdlib._facade import SandboxModule

__all__ = ["SandboxModule", "available", "build_dataclasses", "import_from", "import_module"]


def build_dataclasses(interp: Any) -> SandboxModule:
    return SandboxModule(
        "dataclasses",
        {
            "dataclass": NativeFunction("dataclass", make_dataclass_decorator(interp)),
            "field": NativeFunction("field", field_marker),
            "FrozenInstanceError": FrozenInstanceError,
        },
    )


_REGISTRY: dict[str, Any] = {**BUILDERS, "dataclasses": build_dataclasses}


def import_module(interp: Any, dotted: str) -> SandboxModule:
    """Resolve ``import dotted`` against the allowlist."""
    canonical = ALIASES.get(dotted, dotted)
    module = interp._modules.get(canonical)
    if module is None:
        factory = _REGISTRY.get(canonical)
        if factory is None:
            raise _missing(dotted)
        module = factory(interp)
        module.name = canonical
        interp._modules[canonical] = module
        if canonical == "dataclasses":
            builtins = getattr(interp, "builtins", None)
            if builtins is not None:
                builtins.setdefault("dataclass", module.attrs["dataclass"])
                builtins.setdefault("field", module.attrs["field"])
    _attach(interp, canonical, module)
    _attach_children(interp, canonical, module)
    return module


def import_from(interp: Any, module_name: str, level: int) -> SandboxModule:
    """Resolve the module half of ``from ... import ...``."""
    if level:
        raise MontyExit(
            EXCEPTION_CLASSES["ImportError"](
                "relative imports need a package, and a snippet is always a top-level module"
            )
        )
    if not module_name:
        raise MontyExit(EXCEPTION_CLASSES["ImportError"]("relative imports need a package"))
    return import_module(interp, module_name)


def available() -> list[str]:
    return sorted(_REGISTRY)


def _attach_children(interp: Any, canonical: str, module: SandboxModule) -> None:
    """A parent module exposes the children this port implements, as CPython's import does."""
    prefix = f"{canonical}."
    for name in list(_REGISTRY):
        if name.startswith(prefix):
            child = import_module(interp, name)
            module.attrs.setdefault(name[len(prefix) :], child)


def _attach(interp: Any, canonical: str, module: SandboxModule) -> None:
    """``import html.entities`` must also leave ``html.entities`` reachable on the parent."""
    if "." not in canonical:
        return
    parent_name = canonical.rsplit(".", 1)[0]
    child = canonical.rsplit(".", 1)[1]
    parent = interp._modules.get(parent_name)
    if parent is None:
        factory = _REGISTRY.get(parent_name)
        if factory is None:
            return
        parent = factory(interp)
        parent.name = parent_name
        interp._modules[parent_name] = parent
    if isinstance(parent, SandboxModule):
        parent.attrs.setdefault(child, module)


def _missing(dotted: str) -> MontyExit:
    top = dotted.split(".")[0]
    if dotted == "gc" or top in BLOCKED:
        return MontyExit(EXCEPTION_CLASSES["ModuleNotFoundError"](f"No module named '{dotted}'"))
    if dotted in UNSUPPORTED or top in UNSUPPORTED:
        reason = UNSUPPORTED.get(dotted) or UNSUPPORTED[top]
        return MontyExit(
            EXCEPTION_CLASSES["ModuleNotFoundError"](
                f"No module named '{dotted}': pymonty leaves it out because it {reason}"
            )
        )
    if "." in dotted and top in _REGISTRY:
        # CPython names the missing child alone under a package, and says the top module is not
        # a package when it has no submodules at all.
        packages = {name.rsplit(".", 1)[0] for name in _REGISTRY if "." in name}
        if top in packages:
            return MontyExit(
                EXCEPTION_CLASSES["ModuleNotFoundError"](f"No module named '{dotted}'")
            )
        return MontyExit(
            EXCEPTION_CLASSES["ModuleNotFoundError"](
                f"No module named '{dotted}'; '{top}' is not a package"
            )
        )
    return MontyExit(
        EXCEPTION_CLASSES["ModuleNotFoundError"](
            f"No module named '{dotted}' (host modules arrive in phase P3)"
        )
    )
