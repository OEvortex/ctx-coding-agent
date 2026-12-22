"""The import gate: only modules the sandbox itself implements are reachable.

Real ``os``, ``sys``, ``socket``, ``subprocess`` and ``importlib`` never exist here, so the gate
resolves names only against the table in :mod:`pymonty.rt.stdlib`. A module the reference has but
this port does not, and a host module that arrives in phase P3, get different errors: the first
says why it is missing, the second names the phase that will add it.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import NativeFunction
from pymonty.rt.dataclass import field_marker, make_dataclass_decorator
from pymonty.rt.exceptions import EXCEPTION_CLASSES, FrozenInstanceError, MontyExit
from pymonty.rt.stdlib import ALIASES, BLOCKED, BUILDERS, UNSUPPORTED
from pymonty.rt.stdlib._facade import SandboxModule

__all__ = ["SandboxModule", "build_dataclasses", "import_from", "import_module"]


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
    return module


def import_from(interp: Any, module_name: str, level: int) -> SandboxModule:
    del level
    if not module_name:
        raise MontyExit(EXCEPTION_CLASSES["ImportError"]("relative imports need a package"))
    if module_name.endswith(".*"):
        return import_module(interp, module_name[:-2])
    return import_module(interp, module_name)


def available() -> list[str]:
    return sorted(_REGISTRY)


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
    return MontyExit(
        EXCEPTION_CLASSES["ModuleNotFoundError"](
            f"No module named '{dotted}' (host modules arrive in phase P3)"
        )
    )
