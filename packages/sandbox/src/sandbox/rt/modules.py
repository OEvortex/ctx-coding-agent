"""The import gate: the modules the sandbox implements, then the host's, then nothing.

Real ``os``, ``sys``, ``socket``, ``subprocess`` and ``importlib`` never exist here, so the gate
resolves names against the table in :mod:`sandbox.rt.stdlib` first, then against the session's
``external_modules`` and the working directory's module files (:mod:`sandbox.rt.hostmodules`). A
module the reference has but this port leaves out says why it is missing.

Dotted names work the way CPython's do: ``import html.entities`` binds ``html`` and attaches the
child to it, ``os.path`` is the same object as ``posixpath``, and a resolved module is created once
per session so its module-level state persists.
"""

from __future__ import annotations

from keyword import iskeyword
from typing import Any

from sandbox.rt import ops
from sandbox.rt.classes import SandboxInstance
from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from sandbox.rt.stdlib import ALIASES, BLOCKED, BUILDERS, UNSUPPORTED
from sandbox.rt.stdlib._facade import SandboxModule, stamp_module

__all__ = [
    "SandboxModule",
    "available",
    "build_dataclasses",
    "import_from",
    "import_from_name",
    "import_module",
    "star_bind",
]


def build_dataclasses(interp: Any) -> SandboxModule:
    from sandbox.rt.dataclass import build_module

    return build_module(interp, SandboxModule)


_REGISTRY: dict[str, Any] = {**BUILDERS, "dataclasses": build_dataclasses}


def import_module(interp: Any, dotted: str) -> SandboxModule:
    """Resolve ``import dotted``: the sandbox's own modules first, then the host's."""
    canonical = ALIASES.get(dotted, dotted)
    module = interp._modules.get(canonical)
    if module is None:
        factory = _REGISTRY.get(canonical)
        if factory is None:
            factory = _opt_in_host_builder(interp, canonical)
        if factory is None:
            return _import_host(interp, dotted)
        module = factory(interp)
        module.name = canonical
        stamp_module(canonical, module.attrs)
        interp._modules[canonical] = module
        if canonical == "dataclasses":
            builtins = getattr(interp, "builtins", None)
            if builtins is not None:
                builtins.setdefault("dataclass", module.attrs["dataclass"])
                builtins.setdefault("field", module.attrs["field"])
    _attach(interp, canonical, module)
    _attach_children(interp, canonical, module)
    return module


def import_from(interp: Any, module_name: str, level: int, frame: Any = None) -> SandboxModule:
    """Resolve the module half of ``from ... import ...``, relative dots included."""
    if level or not module_name:
        module_name = _relative_name(interp, module_name, level, frame)
    return import_module(interp, module_name)


def import_from_name(interp: Any, module: Any, name: str) -> Any:
    """One name of ``from <module> import <name>``, which may be a submodule of a package.

    A package answers a name it does not hold as an attribute by importing it as a submodule, and
    a name neither has reads as the reference's ``cannot import name`` — naming the file for a
    module file and the circular import for a module still being initialised.
    """
    from sandbox.rt.hostmodules import module_attr, module_location

    try:
        return module_attr(interp, module, name)
    except MontyExit as exc:
        if not isinstance(exc.value, AttributeError):
            raise
        entries = exc.entries
    try:
        submodule = import_module(interp, f"{module.name}.{name}")
    except MontyExit as exc:
        if not isinstance(exc.value, ModuleNotFoundError):
            raise exc
        if not isinstance(exc.value, ImportError):
            raise exc
    else:
        if getattr(submodule, "name", None) == f"{module.name}.{name}":
            return submodule
    raise MontyExit(
        EXCEPTION_CLASSES["ImportError"](
            f"cannot import name {name!r} from {module_location(module)}"
        ),
        entries,
    )


def star_bind(interp: Any, module: Any, frame: Any) -> None:
    """``from <module> import *``: bind ``__all__``'s names, or the public ones.

    ``__all__`` is read one index at a time, so the names before a bad entry are already bound
    when the error is raised, which is what the reference's case file pins.
    """
    from sandbox.rt.hostmodules import module_attr, module_names

    names = module_names(interp, module)
    if "__all__" in names:
        for name in _all_names(interp, module, module_attr(interp, module, "__all__")):
            frame.store(name, module_attr(interp, module, name))
        return
    for name in names:
        if not name.startswith("_"):
            frame.store(name, module_attr(interp, module, name))


#: The mapping types whose ``__all__`` reads "is not a sequence" rather than indexing.
_NOT_A_SEQUENCE = frozenset({"dict", "collections.defaultdict"})


def _all_names(interp: Any, module: Any, all_: Any) -> Any:
    """The names ``__all__`` lists, read by index until it runs out."""
    from sandbox.rt.hostmodules import module_label, module_name_value

    # Mappings are not sequences to CPython's `PySequence_GetItem`, but a `Counter` gains
    # integer indexing as a Python subclass of `dict`, which is why the reference indexes it.
    if _type_label(interp, all_) in _NOT_A_SEQUENCE:
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](f"{_type_label(interp, all_)} is not a sequence")
        )
    if hasattr(type(all_), "__getitem__") or isinstance(all_, (list, tuple)):
        label = module_label(module)
        if not label:
            name = module_name_value(module)
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"module __name__ must be a string, not {_type_label(interp, name)}"
                )
            )
        index = 0
        while True:
            try:
                item = ops.getitem(interp, all_, index)
            except MontyExit as exc:
                if isinstance(exc.value, IndexError):
                    return
                if isinstance(exc.value, TypeError) and "not subscriptable" in str(exc.value):
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            f"{_type_label(interp, all_)!r} object does not support indexing"
                        )
                    ) from None
                raise
            if not isinstance(item, str):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"Item in {label}.__all__ must be str, not {interp.type_name(item)}"
                    )
                )
            yield item
            index += 1
    raise MontyExit(
        EXCEPTION_CLASSES["TypeError"](
            f"{_type_label(interp, all_)!r} object does not support indexing"
        )
    )


def _type_label(interp: Any, value: Any) -> str:
    """The type name a star import's errors spell, which is a class's bare name."""
    if isinstance(value, SandboxInstance):
        # A snippet's class reports its bare name, as CPython's `tp_name` does.
        return value.cls.name.rpartition(".")[2]
    return interp.type_name(value)


def _relative_name(interp: Any, module_name: str, level: int, frame: Any) -> str:
    """Resolve ``from ...x`` against the importing module's package, as CPython does."""
    package = _package_of(interp, frame)
    if not package:
        raise MontyExit(
            EXCEPTION_CLASSES["ImportError"](
                "attempted relative import with no known parent package"
            )
        )
    parts = package.split(".")
    if level > len(parts):
        raise MontyExit(
            EXCEPTION_CLASSES["ImportError"]("attempted relative import beyond top-level package")
        )
    base = parts[: len(parts) - (level - 1)]
    for index, part in enumerate(base):
        if part.isidentifier() and not iskeyword(part):
            continue
        # The first component names itself; a bad component below a good one names the whole name.
        label = base[0] if index == 0 else ".".join(base)
        raise MontyExit(EXCEPTION_CLASSES["ModuleNotFoundError"](f"No module named '{label}'"))
    joined = ".".join(base)
    return f"{joined}.{module_name}" if module_name else joined


def _package_of(interp: Any, frame: Any) -> str:
    """The package a relative import resolves against, from the frame's globals.

    A feed's own module scope has no package however it is written, while a module file's frame
    carries its own and ``exec()`` with an explicit namespace reads that namespace.
    """
    from sandbox.rt.frame import Frame

    if not isinstance(frame, Frame):
        return ""
    # A function defined in a module file imports against that module's package, so the answer
    # comes from the enclosing module frame when this one is not it.
    enclosing: Any = frame
    while enclosing is not None:
        if enclosing.module_package is not None:
            return enclosing.module_package
        enclosing = enclosing.parent
    if not frame.explicit_ns:
        return ""
    names = frame.globals
    package = names.get("__package__")
    if package is None:
        name = names.get("__name__")
        if name is None:
            raise MontyExit(EXCEPTION_CLASSES["KeyError"]("'__name__' not in globals"))
        if not isinstance(name, str):
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("__name__ must be a string"))
        if "__path__" in names:
            return name
        return name.rpartition(".")[0]
    if not isinstance(package, str):
        raise MontyExit(EXCEPTION_CLASSES["TypeError"]("package must be a string"))
    return package


def available() -> list[str]:
    return sorted(_REGISTRY)


def _opt_in_host_builder(interp: Any, canonical: str) -> Any:
    """A machine-facing host module, built only when the session opted into host access."""
    if not getattr(interp, "allow_host_modules", False):
        return None
    from sandbox.rt.stdlib import UNSAFE_HOST_MODULES, build_unsafe_host

    if canonical not in UNSAFE_HOST_MODULES:
        return None
    return build_unsafe_host(canonical)


def _attach_children(interp: Any, canonical: str, module: SandboxModule) -> None:
    """A parent module exposes the children this port implements, as CPython's import does."""
    prefix = f"{canonical}."
    names = list(_REGISTRY)
    if getattr(interp, "allow_host_modules", False):
        from sandbox.rt.stdlib import UNSAFE_HOST_MODULES

        names.extend(name for name in sorted(UNSAFE_HOST_MODULES) if name not in _REGISTRY)
    for name in names:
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
        factory = _REGISTRY.get(parent_name) or _opt_in_host_builder(interp, parent_name)
        if factory is None:
            return
        parent = factory(interp)
        parent.name = parent_name
        interp._modules[parent_name] = parent
    if isinstance(parent, SandboxModule):
        parent.attrs.setdefault(child, module)


def _import_host(interp: Any, dotted: str) -> SandboxModule:
    """A module no builder implements: the host's answer, its file, or ``ModuleNotFoundError``."""
    from sandbox.rt.hostmodules import import_host_module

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
                f"No module named '{dotted}': sandbox leaves it out because it {reason}"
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
