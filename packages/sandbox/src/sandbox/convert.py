"""Host <-> sandbox value conversion.

Sandbox values are ordinary Python objects (``int``, ``str``, ``list``, ...), so conversion is
about *validating* and *copying*, not re-encoding: a value the host hands in is deep-copied so the
snippet cannot mutate host state, and a value the snippet returns is exported with Monty's nesting
guard (beyond 1000 levels the rest becomes the string ``'<deeply nested>'``).
Both directions are iterative. The reference implementation crosses values as a flat arena
precisely so that deeply nested values do not hit a recursion limit, and the ported ``test_inputs``
deep-nesting cases rely on that. Copying is a post-order walk with explicit markers: children are
copied before the container that holds them is built, so a tuple stays a tuple at any depth and no
Python frame is ever pushed per level.
"""

from __future__ import annotations

from typing import Any

from sandbox.errors import MontyConversionError, MontyRuntimeError

MAX_EXPORT_DEPTH = 1000
DEEPLY_NESTED = "<deeply nested>"

_SCALARS = (bool, int, float, complex, str, bytes, frozenset, bytearray, range, slice)
_CONTAINERS = (list, tuple, dict, set, frozenset)


def type_name(value: object) -> str:
    """The dotted type name Monty uses in messages, e.g. ``builtins.object``."""
    cls = type(value)
    module = getattr(cls, "__module__", "builtins")
    name = getattr(cls, "__qualname__", getattr(cls, "__name__", "object"))
    return f"{module}.{name}"


def _is_convertible(value: object) -> bool:
    if value is None or value is NotImplemented or value is Ellipsis:
        return True
    return isinstance(value, _SCALARS + _CONTAINERS)


def _is_sandbox_object(value: object) -> bool:
    from sandbox.rt.classes import SandboxClass, SandboxFunction, SandboxInstance

    return isinstance(value, SandboxClass | SandboxInstance | SandboxFunction)


def _unconvertible(value: object) -> MontyConversionError:
    return MontyConversionError(
        f"Cannot convert {type_name(value)} to Monty value — "
        "wrap class instances in pydantic_monty.ClassInstance(...)"
    )


def _empty_for(source: Any) -> Any:
    """A mutable placeholder matching ``source``'s kind, so children can be filled in."""
    if isinstance(source, dict):
        return {}
    if isinstance(source, set | frozenset):
        return set()
    return []


def _finish(source: Any, built: Any) -> Any:
    if isinstance(source, tuple):
        return tuple(built)
    if isinstance(source, frozenset):
        return frozenset(built)
    return built


def _assign(container: Any, slot: Any, value: Any) -> None:
    if isinstance(container, dict):
        container[slot] = value
    elif isinstance(container, set):
        container.add(value)
    else:
        container[slot] = value


def _copy_tree(
    root: Any, *, max_depth: int | None = None, reject_cycles: bool = True, validate: bool = True
) -> Any:
    """Copy ``root``'s container tree without recursing.

    ``max_depth`` cuts subtrees off as :data:`DEEPLY_NESTED`; ``reject_cycles`` turns a
    self-referencing value into Monty's ``ValueError: Circular reference detected``; ``validate``
    rejects values the sandbox cannot represent.
    Children fill a mutable placeholder; a ``close`` marker then swaps the finished tuple/frozenset
    into its parent, which is always mutable, so tuples keep their type at any depth without a
    Python frame per level.
    """
    root_built = _prepare(root)
    # (source, built, parent, slot, depth, closing)
    stack: list[tuple[Any, Any, Any, Any, int, bool]] = [(root, root_built, None, None, 0, False)]
    open_ids: set[int] = {id(root)} if reject_cycles else set()
    result: Any = root_built
    while stack:
        source, built, parent, slot, depth, closing = stack.pop()
        if closing:
            final = _finish(source, built)
            if parent is None:
                result = final
            elif final is not built:
                _assign(parent, slot, final)
            if reject_cycles:
                open_ids.discard(id(source))
            continue
        stack.append((source, built, parent, slot, depth, True))
        entries = list(source.items()) if isinstance(source, dict) else list(enumerate(source))
        for child_slot, child in entries:
            if isinstance(child, _CONTAINERS):
                if isinstance(built, set):
                    raise MontyRuntimeError("TypeError", f"unhashable type: {type_name(child)!r}")
                if max_depth is not None and depth + 1 >= max_depth:
                    _assign(built, child_slot, DEEPLY_NESTED)
                    continue
                if reject_cycles and id(child) in open_ids:
                    raise MontyRuntimeError("ValueError", "Circular reference detected")
                child_built = _prepare(child)
                _assign(built, child_slot, child_built)
                if reject_cycles:
                    open_ids.add(id(child))
                stack.append((child, child_built, built, child_slot, depth + 1, False))
                continue
            if validate and not _is_convertible(child) and not _is_sandbox_object(child):
                raise _unconvertible(child)
            _assign(built, child_slot, child)
    return result


def _prepare(source: Any) -> Any:
    built = _empty_for(source)
    if isinstance(built, list):
        built.extend([None] * len(source))
    elif isinstance(built, dict):
        for key in source:
            built[key] = None
    return built


def import_value(value: object) -> Any:
    """Validate and deep-copy a host value into the sandbox."""
    if not _is_convertible(value) and not _is_sandbox_object(value):
        raise _unconvertible(value)
    if not isinstance(value, _CONTAINERS):
        return value
    if isinstance(value, set | frozenset) and any(isinstance(item, _CONTAINERS) for item in value):
        raise _unconvertible(value)
    return _copy_tree(value)


def import_inputs(inputs: object) -> dict[str, Any]:
    """Convert a ``feed_run(inputs=...)`` mapping."""
    if inputs is None:
        return {}
    if not isinstance(inputs, dict):
        raise TypeError(f"inputs must be a dict or None, not {type(inputs).__name__}")
    converted: dict[str, Any] = {}
    for key, value in inputs.items():
        if not isinstance(key, str):
            raise MontyRuntimeError("TypeError", "inputs keys must be str")
        converted[key] = import_value(value)
    return converted


def export_value(value: Any) -> Any:
    """Copy a sandbox value out to the host, applying the 1000-level nesting guard."""
    if not isinstance(value, _CONTAINERS):
        return value
    if isinstance(value, set | frozenset) and any(isinstance(item, _CONTAINERS) for item in value):
        return value
    return _copy_tree(value, max_depth=MAX_EXPORT_DEPTH, reject_cycles=False, validate=False)


def import_external_result(value: object) -> Any:
    """Convert the value an ``external_lookup`` host callable returned."""
    return import_value(value)


def import_external_table(table: object) -> dict[str, Any]:
    if table is None:
        return {}
    if not isinstance(table, dict):
        raise TypeError(f"external_lookup must be a dict or None, not {type(table).__name__}")
    return dict(table)
