"""The host boundary for external calls: what an ``external_lookup`` entry may exchange with a
snippet.

A snippet reaches the host only through a name it never defined. That name resolves to a host
callable (a *host function*, called synchronously by ``feed_run`` or through the pause/resume
protocol by ``feed_start``) or to a host value (cached in the sandbox namespace). Everything that
crosses the boundary in either direction is converted here, under the reference's rules
(``docs/host-functions.md``, ``docs/limitations/host-values.md``):

* **Arguments** cross as copies, so a host callable cannot mutate the snippet's objects. Repeated
  references within one message share one copy, a self-reference becomes a placeholder string
  (``'[...]'``, ``'{...}'``, ``'(...)'``), and a value past the nesting guard becomes
  ``'<deeply nested>'``.
* **Results** cross as copies too, with the same sharing. A cycle in a result raises
  ``ValueError`` and a value the sandbox cannot model raises ``TypeError`` — both *inside* the
  sandbox, from the call site, so an ordinary ``except`` clause catches one. A name-lookup value
  that cannot convert instead fails host-side with ``MontyConversionError``, because the host
  supplied it rather than a snippet computing it.
* **Exceptions** carry over by class, not by identity: the reference maps a host exception through
  CPython's hierarchy onto its own fixed class set, so a host ``class MyError(Exception)`` arrives
  as ``Exception`` and a library's own error class never puts a host object in a snippet's hands.
  Only the message travels; host tracebacks do not.

:class:`HostFunction` is the object a snippet sees for a host callable: a function value with a
name and nothing else (``add_ints.missing`` is an ``AttributeError`` naming ``'function'``).
"""

from __future__ import annotations

from typing import Any

from pymonty.convert import DEEPLY_NESTED, MAX_EXPORT_DEPTH
from pymonty.rt.classes import NativeFunction

#: The type name the reference gives a host-function proxy in its messages.
HOST_FUNCTION_TYPE = "function"

_CONTAINERS = (list, tuple, dict, set, frozenset)
_SCALARS = (bool, int, float, complex, str, bytes, bytearray, range, slice)

#: What one entry of a container contributes: a dict entry contributes both its key and its value.
_KEY = 0
_VALUE = 1
_ITEM = 2

#: Cycle placeholders, as the reference's export writes them.
_PLACEHOLDER = "[...]"
_PLACEHOLDERS = ((dict, "{...}"), (tuple, "(...)"))


class HostFunction(NativeFunction):
    """A snippet's view of an ``external_lookup`` callable.

    ``name`` is the lookup key, not the callable's ``__name__``: the reference resolves calls by
    key, so a proxy keeps working after the host rebinds the entry. The class exists so a host
    function reports Monty's type name for it (``function``) rather than a builtin's
    (``builtin_function_or_method``), which is what its error messages spell.
    """

    __slots__ = ()
    type_display = HOST_FUNCTION_TYPE


class HostCallable:
    """The body of a :class:`HostFunction`: it dispatches by name against the feed's lookup.

    A proxy resolves its name again on every call, so replacing the ``external_lookup`` entry
    changes the target of a proxy the snippet retained, and a non-callable entry raises
    ``TypeError`` from the call — which is what the reference documents. A name the host has
    since removed raises ``NameError``.
    """

    __slots__ = ("interp", "name")

    def __init__(self, interp: Any, name: str) -> None:
        self.interp = interp
        self.name = name

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
        from pymonty.rt.suspension import external_result

        lookup = self.interp.external_lookup
        if self.name not in lookup:
            raise MontyExit(EXCEPTION_CLASSES["NameError"](f"name '{self.name}' is not defined"))
        # Resolving a host name is a host round trip: it spends ``max_suspensions``.
        self.interp.note_host_interaction()
        return external_result(self.interp, self.name, lookup[self.name], args, kwargs)

    def __repr__(self) -> str:
        return self.name


# -- the shared tree walk ------------------------------------------------------------------


class _Node:
    """One container of a tree being converted: its source and its resolved children."""

    __slots__ = ("built", "depth", "refs", "source")

    def __init__(self, source: Any, depth: int) -> None:
        self.source = source
        self.depth = depth
        self.refs: list[tuple[int, Any]] = []
        self.built: Any = None


def _children(source: Any) -> list[tuple[int, Any]]:
    if isinstance(source, dict):
        pairs: list[tuple[int, Any]] = []
        for key, value in source.items():
            pairs.append((_KEY, key))
            pairs.append((_VALUE, value))
        return pairs
    return [(_ITEM, child) for child in source]


def _leaf_conversion(store: Any) -> Any:
    """The import walk's leaf hook: a nested wrapper becomes a sandbox instance."""
    from pymonty.rt.hostobjects import ClassInstance, ClassType

    if store is None:
        return None

    def convert(value: Any) -> Any:
        if isinstance(value, ClassInstance):
            return store.import_instance(value)
        if isinstance(value, ClassType):
            return store.class_state(value.cls, value).native
        return value

    return convert


def _export_leaf(store: Any) -> Any:
    """The export walk's leaf hook: a sandbox host instance leaves as the host's own object."""
    from pymonty.rt.hostobjects import HostInstance

    if store is None:
        return None

    def convert(value: Any) -> Any:
        if isinstance(value, HostInstance):
            original = store.original(value)
            return value if original is None else original
        return value

    return convert


def _collect(
    root: Any,
    refuse: Any = None,
    max_depth: int | None = None,
    placeholder: Any = None,
    convert: Any = None,
) -> list[_Node]:
    """Walk ``root``'s container tree into nodes ordered children-first.

    ``refuse`` rejects a leaf for the sandbox (``None`` accepts anything). ``placeholder`` is
    looked up per container on a back edge: when it yields a string the cycle is cut to that
    placeholder, and when it is ``None`` the edge raises ``ValueError('Circular reference
    detected')``. A container past ``max_depth`` becomes ``'<deeply nested>'``. ``convert`` maps
    a child before it is classified, which is what carries host-object wrappers both ways.
    """
    nodes: dict[int, _Node] = {}
    order: list[_Node] = []
    open_ids: set[int] = set()
    keepalive: list[Any] = [root]
    root_node = _Node(root, 0)
    nodes[id(root)] = root_node
    open_ids.add(id(root))
    stack: list[tuple[Any, _Node, list[tuple[int, Any]], int]] = [
        (root, root_node, _children(root), 0)
    ]
    while stack:
        source, node, children, index = stack.pop()
        if index >= len(children):
            open_ids.discard(id(source))
            order.append(node)
            continue
        stack.append((source, node, children, index + 1))
        kind, child = children[index]
        if convert is not None:
            child = convert(child)
        if not isinstance(child, _CONTAINERS):
            if refuse is not None:
                refuse(child)
            node.refs.append((kind, child))
            continue
        if max_depth is not None and node.depth + 1 >= max_depth:
            node.refs.append((kind, DEEPLY_NESTED))
            continue
        known = nodes.get(id(child))
        if known is not None:
            if id(child) in open_ids:
                if placeholder is None:
                    raise ValueError("Circular reference detected")
                node.refs.append((kind, placeholder(child)))
            else:
                node.refs.append((kind, known))
            continue
        child_node = _Node(child, node.depth + 1)
        nodes[id(child)] = child_node
        open_ids.add(id(child))
        keepalive.append(child)
        node.refs.append((kind, child_node))
        stack.append((child, child_node, _children(child), 0))
    return order


def _value(child: Any) -> Any:
    return child.built if isinstance(child, _Node) else child


def _finish(source: Any, built: list[Any]) -> Any:
    if isinstance(source, tuple):
        return tuple(built)
    if isinstance(source, frozenset):
        return frozenset(built)
    return built


def _materialise(order: list[_Node]) -> Any:
    """Build each node's copy from its children, which ``order`` has already built."""
    result: Any = None
    for node in order:
        source = node.source
        values = [_value(child) for _, child in node.refs]
        if isinstance(source, dict):
            result = {}
            for index in range(0, len(values), 2):
                key = values[index]
                try:
                    result[key] = values[index + 1]
                except TypeError:
                    raise _unhashable(key) from None
        elif isinstance(source, set):
            result = set()
            for value in values:
                try:
                    result.add(value)
                except TypeError:
                    raise _unhashable(value) from None
        else:
            result = _finish(source, values)
        node.built = result
    return result


def _unhashable(value: object) -> TypeError:
    return TypeError(f"unhashable type: {type(value).__name__!r}")


# -- host -> sandbox ---------------------------------------------------------------------


def _qualname(value: object) -> str:
    cls = type(value)
    module = getattr(cls, "__module__", "builtins")
    name = getattr(cls, "__qualname__", getattr(cls, "__name__", "object"))
    return f"{module}.{name}"


def _unconvertible(value: object) -> TypeError:
    return TypeError(
        f"Cannot convert {_qualname(value)} to Monty value — "
        "wrap class instances in pydantic_monty.ClassInstance(...)"
    )


def _refuse_leaf(value: object) -> None:
    if value is None or value is NotImplemented or value is Ellipsis:
        return
    if isinstance(value, _SCALARS):
        return
    from pymonty.rt.hostobjects import ClassInstance, ClassType, HostInstance

    if isinstance(value, ClassInstance | ClassType | HostInstance):
        return
    raise _unconvertible(value)


def import_result(value: object, store: Any = None) -> Any:
    """The sandbox copy of one host-function result.

    Raises ``TypeError`` for a value Monty cannot represent and ``ValueError`` for a cycle; the
    caller turns either into an exception the snippet can catch. ``store`` is the session's
    host-object table, which turns a ``ClassInstance``/``ClassType`` wrapper into a sandbox value.
    """
    from pymonty.rt.hostobjects import ClassInstance, ClassType, HostInstance

    if isinstance(value, ClassInstance):
        if store is None:
            raise _unconvertible(value.value)
        return store.import_instance(value)
    if isinstance(value, ClassType):
        if store is None:
            raise _unconvertible(value.cls)
        return store.class_state(value.cls, value).native
    if isinstance(value, HostInstance) or not isinstance(value, _CONTAINERS):
        _refuse_leaf(value)
        return value
    order = _collect(value, refuse=_refuse_leaf, convert=_leaf_conversion(store))
    return _materialise(order)


def import_lookup_value(value: object, store: Any = None) -> Any:
    """The sandbox binding of a non-callable ``external_lookup`` entry.

    A lookup value the sandbox cannot model fails host-side (``MontyConversionError``), because
    the host supplied it rather than a snippet computing it.
    """
    from pymonty.errors import MontyConversionError

    try:
        return import_result(value, store)
    except TypeError as exc:
        raise MontyConversionError(str(exc)) from None


# -- sandbox -> host ---------------------------------------------------------------------


def export_arguments(
    args: tuple[Any, ...], kwargs: dict[str, Any], store: Any = None
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    """Copy one call's arguments out for the host, sharing objects the snippet shared.

    The host gets its own containers, so mutating a received list cannot change what the snippet
    sees; repeated references across arguments share one copy, as the reference's wire format
    does.
    """
    message = [list(args), [dict(kwargs)]]
    order = _collect(
        message, max_depth=MAX_EXPORT_DEPTH, placeholder=_placeholder, convert=_export_leaf(store)
    )
    built = _materialise(order)
    if not isinstance(built, list):
        return tuple(args), dict(kwargs)
    return tuple(built[0]), dict(built[1][0])


def _placeholder(source: Any) -> str:
    for kind, text in _PLACEHOLDERS:
        if isinstance(source, kind):
            return text
    return _PLACEHOLDER


# -- exceptions ---------------------------------------------------------------------------

#: The reference's hierarchy walk (``monty-proto/src/python/exceptions.rs``): the first native
#: class a host exception matches names the sandbox class it arrives as.
_HIERARCHY: tuple[tuple[type[BaseException], str], ...] = (
    (TypeError, "TypeError"),
    (UnicodeDecodeError, "UnicodeDecodeError"),
    (UnicodeEncodeError, "UnicodeEncodeError"),
    (ValueError, "ValueError"),
    (AssertionError, "AssertionError"),
    (SyntaxError, "SyntaxError"),
    (KeyError, "KeyError"),
    (IndexError, "IndexError"),
    (LookupError, "LookupError"),
    (ZeroDivisionError, "ZeroDivisionError"),
    (OverflowError, "OverflowError"),
    (ArithmeticError, "ArithmeticError"),
    (NotImplementedError, "NotImplementedError"),
    (RecursionError, "RecursionError"),
    (RuntimeError, "RuntimeError"),
    (AttributeError, "AttributeError"),
    (UnboundLocalError, "UnboundLocalError"),
    (NameError, "NameError"),
    (FileNotFoundError, "FileNotFoundError"),
    (FileExistsError, "FileExistsError"),
    (IsADirectoryError, "IsADirectoryError"),
    (NotADirectoryError, "NotADirectoryError"),
    (PermissionError, "PermissionError"),
    (TimeoutError, "TimeoutError"),
    (BlockingIOError, "BlockingIOError"),
    (OSError, "OSError"),
    (ModuleNotFoundError, "ModuleNotFoundError"),
    (ImportError, "ImportError"),
    (MemoryError, "MemoryError"),
    (StopIteration, "StopIteration"),
)


def exception_name(exc: BaseException) -> str:
    """The sandbox class a host exception arrives as.

    Monty keeps a module's own exception name (``statistics.StatisticsError``) when the port has
    registered that class, and otherwise maps by hierarchy: an exception class the host defined,
    ``class MyError(Exception)``, arrives as plain ``Exception``, because only Monty's fixed
    class set crosses.
    """
    from pymonty.rt.exceptions import EXCEPTION_CLASSES, name_of

    named = name_of(exc)
    if named in EXCEPTION_CLASSES or _is_module_exception(exc):
        return named
    for native, sandbox_name in _HIERARCHY:
        if isinstance(exc, native):
            return sandbox_name
    if isinstance(exc, Exception):
        return "Exception"
    if isinstance(exc, SystemExit):
        return "SystemExit"
    if isinstance(exc, KeyboardInterrupt):
        return "KeyboardInterrupt"
    return "BaseException"


def _is_module_exception(exc: BaseException) -> bool:
    """Whether the port registered this host class under a sandbox name of its own."""
    from pymonty.rt.exceptions import _NAMED_CLASSES

    return type(exc) in _NAMED_CLASSES


def exception_message(exc: BaseException) -> str | None:
    """The single message string Monty's exceptions can carry.

    A lone ``str`` argument is taken as-is, so a host ``KeyError('k')`` reads ``'k'`` rather than
    CPython's quoting of the key; anything else falls back to ``str(exc)``.
    """
    args = getattr(exc, "args", ())
    if len(args) == 1 and isinstance(args[0], str):
        return args[0]
    text = str(exc)
    return text or None


def sandbox_exception(exc: BaseException) -> BaseException:
    """A native instance of the sandbox class a host exception maps to."""
    from pymonty.rt.exceptions import native_exception

    return native_exception(exception_name(exc), exception_message(exc))
