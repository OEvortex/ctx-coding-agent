"""The import gate: the modules the sandbox implements, then the host's, then nothing.

Real ``os``, ``sys``, ``socket``, ``subprocess`` and ``importlib`` never exist here, so the gate
resolves names against the table in :mod:`pymonty.rt.stdlib` first, then against the session's
``external_modules`` and the working directory's module files (:mod:`pymonty.rt.hostmodules`). A
module the reference has but this port leaves out says why it is missing.

Dotted names work the way CPython's do: ``import html.entities`` binds ``html`` and attaches the
child to it, ``os.path`` is the same object as ``posixpath``, and a resolved module is created once
per session so its module-level state persists.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.stdlib import ALIASES, BLOCKED, BUILDERS, UNSUPPORTED
from pymonty.rt.stdlib._facade import SandboxModule

__all__ = ["SandboxModule", "available", "build_dataclasses", "import_from", "import_module"]


def build_dataclasses(interp: Any) -> SandboxModule:
    from pymonty.rt.dataclass import build_module

    return build_module(interp, SandboxModule)


_REGISTRY: dict[str, Any] = {**BUILDERS, "dataclasses": build_dataclasses}


def import_module(interp: Any, dotted: str) -> SandboxModule:
    """Resolve ``import dotted``: the sandbox's own modules first, then the host's."""
    canonical = ALIASES.get(dotted, dotted)
    module = interp._modules.get(canonical)
    if module is None:
        factory = _REGISTRY.get(canonical)
        if factory is None:
            return _import_host(interp, dotted)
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
    if level or not module_name:
        # CPython's wording when a snippet, which is always a top-level module, uses `from .`.
        raise MontyExit(
            EXCEPTION_CLASSES["ImportError"](
                "attempted relative import with no known parent package"
            )
        )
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


def _import_host(interp: Any, dotted: str) -> SandboxModule:
    """A module no builder implements: the host's answer, its file, or ``ModuleNotFoundError``."""
    from pymonty.rt.hostmodules import import_host_module

    hosted = import_host_module(interp, dotted)
    if hosted is None:
        raise _missing(dotted)
    return hosted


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
    parts = dotted.split(".")
    if _canonical(parts[0]) not in _REGISTRY:
        # The top-level name is the one that is missing, whatever follows it.
        return MontyExit(EXCEPTION_CLASSES["ModuleNotFoundError"](f"No module named '{parts[0]}'"))
    for index in range(1, len(parts)):
        parent = ".".join(parts[:index])
        child = ".".join(parts[: index + 1])
        if _canonical(child) in _REGISTRY:
            continue
        # The first component that does not resolve names the error; a parent with no
        # submodules at all says so, which is CPython's wording too.
        if _is_package(parent):
            return MontyExit(
                EXCEPTION_CLASSES["ModuleNotFoundError"](f"No module named '{child}'")
            )
        return MontyExit(
            EXCEPTION_CLASSES["ModuleNotFoundError"](
                f"No module named '{child}'; '{parent}' is not a package"
            )
        )
    return MontyExit(EXCEPTION_CLASSES["ModuleNotFoundError"](f"No module named '{dotted}'"))


def _canonical(name: str) -> str:
    return ALIASES.get(name, name)


def _is_package(name: str) -> bool:
    """Whether a bundled module has submodules of its own.

    ``os.path`` is the same module as ``posixpath``, so it is an attribute of ``os`` rather than a
    package child: the reference reports ``os`` as not a package and ``html`` as one.
    """
    prefix = f"{name}."
    return any(child.startswith(prefix) and child not in ALIASES for child in _REGISTRY)
