"""The sandbox namespace: the builtins an LLM-written snippet may assume.

Functions that merely forward to the host (``len``, ``sorted``, ``abs``, ...) are the host's own,
so their results and error messages match CPython. The wrappers here exist only where the sandbox
needs to own the behaviour: class machinery (``type``, ``super``, ``isinstance``), printing through
the session's sink, and the handful of builtins whose arguments may be sandbox values with dunders
to dispatch.
Divergences from *Monty* (all in CPython's direction): ``enumerate``, ``zip`` and ``reversed`` are
lazy here where Monty makes them eager, and ``eval``/``exec`` are absent rather than source-text
interpreters.
"""

from __future__ import annotations

import builtins as _host_builtins
from typing import Any

from pymonty.rt.classes import (
    BoundMethod,
    NativeClass,
    NativeFunction,
    SandboxClass,
    SandboxFunction,
    SandboxInstance,
)
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.generators import SandboxGenerator

#: ``type(obj.method)`` reports ``function``, as Monty documents (there is no ``method`` type).
_FUNCTION_TYPE = NativeClass("function", SandboxFunction)


#: A generator is its own type for ``type(g).__name__``, as in CPython.
_GENERATOR_TYPE = NativeClass("generator", SandboxGenerator)


def make_builtins(interp: Any) -> dict[str, Any]:
    builtins: dict[str, Any] = {}

    # -- types
    builtins["object"] = interp.object_class
    for name, cls in (
        ("int", int),
        ("float", float),
        ("complex", complex),
        ("str", str),
        ("bytes", bytes),
        ("bytearray", bytearray),
        ("list", list),
        ("tuple", tuple),
        ("dict", dict),
        ("set", set),
        ("frozenset", frozenset),
        ("range", range),
        ("slice", slice),
        ("property", property),
        ("classmethod", classmethod),
        ("staticmethod", staticmethod),
        ("memoryview", memoryview),
    ):
        builtins[name] = NativeClass(name, cls)
    builtins["bool"] = NativeClass("bool", bool)

    # -- exceptions
    for name, cls in EXCEPTION_CLASSES.items():
        builtins.setdefault(name, cls)

    # -- constants
    builtins["NotImplemented"] = NotImplemented
    builtins["Ellipsis"] = Ellipsis
    builtins["__debug__"] = True

    # -- introspection and class machinery
    builtins["type"] = NativeFunction("type", _type(interp))
    builtins["super"] = NativeFunction("super", _super(interp))
    builtins["isinstance"] = NativeFunction("isinstance", _isinstance(interp))
    builtins["issubclass"] = NativeFunction("issubclass", _issubclass(interp))
    builtins["getattr"] = NativeFunction("getattr", _getattr(interp))
    builtins["setattr"] = NativeFunction("setattr", _setattr(interp))
    builtins["hasattr"] = NativeFunction("hasattr", _hasattr(interp))
    builtins["delattr"] = NativeFunction("delattr", _delattr(interp))
    builtins["callable"] = NativeFunction("callable", _callable(interp))
    builtins["repr"] = NativeFunction("repr", interp.repr_value)
    builtins["hash"] = NativeFunction("hash", _hash(interp))
    builtins["id"] = NativeFunction("id", id)
    builtins["len"] = NativeFunction("len", _len(interp))
    builtins["iter"] = NativeFunction("iter", _iter(interp))
    builtins["next"] = NativeFunction("next", _next(interp))
    builtins["format"] = NativeFunction("format", _format(interp))
    builtins["var"] = NativeFunction("var", _getattr(interp))
    builtins["vars"] = NativeFunction("vars", _vars(interp))
    builtins["locals"] = NativeFunction("locals", _locals(interp))
    builtins["ascii"] = NativeFunction("ascii", _ascii(interp))

    # -- output
    builtins["print"] = NativeFunction("print", _print(interp))

    # -- builtins whose arguments may be sandbox values
    builtins["sorted"] = NativeFunction("sorted", _sorted(interp))
    builtins["min"] = NativeFunction("min", _minmax(interp, "min"))
    builtins["max"] = NativeFunction("max", _minmax(interp, "max"))
    builtins["sum"] = NativeFunction("sum", _sum(interp))
    builtins["enumerate"] = NativeFunction("enumerate", _enumerate(interp))
    builtins["zip"] = NativeFunction("zip", _zip(interp))
    builtins["map"] = NativeFunction("map", _map(interp))
    builtins["filter"] = NativeFunction("filter", _filter(interp))
    builtins["reversed"] = NativeFunction("reversed", _reversed(interp))
    builtins["all"] = NativeFunction("all", _all(interp))
    builtins["any"] = NativeFunction("any", _any(interp))

    for name in ("abs", "divmod", "round", "pow", "chr", "ord", "bin", "oct", "hex"):
        builtins[name] = NativeFunction(name, getattr(_host_builtins, name))

    builtins["open"] = NativeFunction("open", _open())
    return builtins


def _type(interp: Any) -> Any:
    def type_(value: Any, bases: Any = None, namespace: Any = None) -> Any:
        if bases is None and namespace is None:
            if isinstance(value, SandboxInstance):
                return value.cls
            if isinstance(value, SandboxClass):
                return value
            if isinstance(value, NativeClass):
                return value
            if isinstance(value, BoundMethod | SandboxFunction):
                return _FUNCTION_TYPE
            if isinstance(value, SandboxGenerator):
                return _GENERATOR_TYPE
            return interp.native_classes.get(type(value), type(value))
        if not isinstance(value, str):
            raise TypeError("type() argument 1 must be str")
        if not isinstance(namespace, dict):
            raise TypeError("type() argument 3 must be dict")
        if not all(isinstance(key, str) for key in namespace):
            raise TypeError("type() argument 3 must have string keys")
        base_list = tuple(bases)
        cls_name = value
        cls = SandboxClass(cls_name, cls_name, base_list, dict(namespace), interp)
        return cls

    return type_


def _super(interp: Any) -> Any:
    def super_(*args: Any) -> Any:
        frame = interp.current_frame
        return interp.instantiate_super(args, frame)

    return super_


def _isinstance(interp: Any) -> Any:
    def isinstance_(obj: Any, cls: Any) -> bool:
        return interp.isinstance_(obj, cls)

    return isinstance_


def _issubclass(interp: Any) -> Any:
    def issubclass_(sub: Any, cls: Any) -> bool:
        return interp.issubclass_(sub, cls)

    return issubclass_


def _getattr(interp: Any) -> Any:
    def getattr_(obj: Any, name: Any, *default: Any) -> Any:
        if not isinstance(name, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"attribute name must be string, not {interp.type_name(name)!r}"
                )
            )
        try:
            return interp.getattr(obj, name)
        except MontyExit as exc:
            if default:
                return default[0]
            raise exc from None

    return getattr_


def _setattr(interp: Any) -> Any:
    def setattr_(obj: Any, name: Any, value: Any) -> None:
        if not isinstance(name, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"attribute name must be string, not {interp.type_name(name)!r}"
                )
            )
        interp.setattr(obj, name, value)

    return setattr_


def _hasattr(interp: Any) -> Any:
    def hasattr_(obj: Any, name: Any) -> bool:
        try:
            interp.getattr(obj, name)
        except MontyExit as exc:
            if isinstance(exc.value, AttributeError):
                return False
            raise
        return True

    return hasattr_


def _delattr(interp: Any) -> Any:
    def delattr_(obj: Any, name: Any) -> None:
        interp.delattr(obj, name)

    return delattr_


def _callable(interp: Any) -> Any:
    def callable_(value: Any) -> bool:
        if isinstance(value, SandboxFunction | SandboxClass | NativeFunction | NativeClass | type):
            return True
        if isinstance(value, SandboxInstance):
            found, _ = value.cls.lookup("__call__")
            return found
        return callable(value)

    return callable_


def _ascii(interp: Any) -> Any:
    """``ascii()``: the repr of the value with non-ASCII characters backslash-escaped."""

    def ascii_(value: Any) -> str:
        return interp.repr_value(value).encode("ascii", "backslashreplace").decode("ascii")

    return ascii_


def _len(interp: Any) -> Any:
    def len_(*args: Any) -> int:
        if len(args) != 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"len() takes exactly one argument ({len(args)} given)"
                )
            )
        return interp.length(args[0])

    return len_


def _hash(interp: Any) -> Any:
    def hash_(value: Any) -> int:
        if isinstance(value, SandboxInstance):
            return interp.hash_of(value)
        if isinstance(value, SandboxClass | SandboxFunction):
            return id(value)
        return hash(value)

    return hash_


def _iter(interp: Any) -> Any:
    def iter_(value: Any, sentinel: Any = None) -> Any:
        del sentinel
        return interp.iterate(value)

    return iter_


def _next(interp: Any) -> Any:
    def next_(iterator: Any, *default: Any) -> Any:
        target = _unwrap(iterator)
        try:
            return next(target)
        except StopIteration as stop:
            if default:
                return default[0]
            raise MontyExit(stop) from None
        except MontyExit as exc:
            if isinstance(exc.value, StopIteration):
                if default:
                    return default[0]
                raise
            raise

    return next_


def _unwrap(iterator: Any) -> Any:
    if isinstance(iterator, _HostIterator):
        return iterator.iterator
    return iterator


def _format(interp: Any) -> Any:
    def format_(value: Any, spec: Any = "") -> str:
        return interp.format_value(value, spec)

    return format_


def _vars(interp: Any) -> Any:
    def vars_(obj: Any) -> Any:
        if isinstance(obj, SandboxInstance):
            return obj.attrs
        if isinstance(obj, SandboxClass):
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"type object '{obj.name}' has no attribute '__dict__'"
                )
            )
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"]("vars() argument must have __dict__ attribute")
        )

    return vars_


def _locals(interp: Any) -> Any:
    def locals_() -> Any:
        frame = interp.current_frame
        if frame is None:
            return {}
        return dict(frame.locals)

    return locals_


def _print(interp: Any) -> Any:
    def print_(
        *args: Any, sep: Any = " ", end: Any = "\n", file: Any = None, flush: Any = True
    ) -> None:
        del flush
        if file is not None:
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    "print(file=...) needs mounts and files, added in phase P2"
                )
            )
        text = str(sep).join(interp.str_value(value) for value in args) + str(end)
        interp.sink._write("stdout", text)

    return print_


def _sorted(interp: Any) -> Any:
    def sorted_(iterable: Any, *, key: Any = None, reverse: bool = False) -> list[Any]:
        items = interp.to_list(iterable)
        if key is None:
            return _sort(interp, items, reverse)
        keyed = [(interp.call(key, (item,), {}, None), item) for item in items]
        keyed.sort(key=_First(interp), reverse=reverse)
        return [item for _, item in keyed]

    return sorted_


class _First:
    """Sort by the leading element of a ``(key, value)`` pair, through sandbox comparisons."""

    __slots__ = ("interp",)

    def __init__(self, interp: Any) -> None:
        self.interp = interp

    def __call__(self, pair: Any) -> Any:
        return _SortKey(self.interp, pair[0])


class _SortKey:
    __slots__ = ("interp", "value")

    def __init__(self, interp: Any, value: Any) -> None:
        self.interp = interp
        self.value = value

    def __lt__(self, other: _SortKey) -> bool:
        from pymonty.rt.ops import compare

        return compare(self.interp, "Lt", self.value, other.value)


def _sort(interp: Any, items: list[Any], reverse: bool) -> list[Any]:
    keys = [_SortKey(interp, item) for item in items]
    keys.sort(reverse=reverse)
    return [key.value for key in keys]


def _minmax(interp: Any, which: str) -> Any:
    def minmax_(*args: Any, key: Any = None, default: Any = _MISSING) -> Any:
        items = interp.to_list(args[0]) if len(args) == 1 else list(args)
        if not items:
            if default is not _MISSING:
                return default
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"](f"{which}() iterable argument is empty")
            )
        chosen = items[0]
        chosen_key = chosen if key is None else interp.call(key, (chosen,), {}, None)
        from pymonty.rt.ops import compare

        for item in items[1:]:
            item_key = item if key is None else interp.call(key, (item,), {}, None)
            if compare(interp, "Lt" if which == "min" else "Gt", item_key, chosen_key):
                chosen = item
                chosen_key = item_key
        return chosen

    return minmax_


_MISSING = object()


def _sum(interp: Any) -> Any:
    def sum_(iterable: Any, start: Any = 0) -> Any:
        from pymonty.rt.ops import binop

        total = start
        for item in interp.iterate(iterable):
            total = binop(interp, "Add", total, item)
        return total

    return sum_


def _enumerate(interp: Any) -> Any:
    def enumerate_(iterable: Any, start: int = 0) -> Any:
        iterator = interp.iterate(iterable)
        index = start
        while True:
            ok, value = interp.next_item(iterator)
            if not ok:
                return
            yield (index, value)
            index += 1

    return enumerate_


def _zip(interp: Any) -> Any:
    def zip_(*iterables: Any) -> Any:
        iterators = [interp.iterate(item) for item in iterables]
        if not iterators:
            return
        while True:
            row = []
            for iterator in iterators:
                ok, value = interp.next_item(iterator)
                if not ok:
                    return
                row.append(value)
            yield tuple(row)

    return zip_


def _map(interp: Any) -> Any:
    def map_(func: Any, *iterables: Any) -> Any:
        if not iterables:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("map() must have at least two arguments.")
            )
        iterators = [interp.iterate(item) for item in iterables]
        while True:
            row = []
            for iterator in iterators:
                ok, value = interp.next_item(iterator)
                if not ok:
                    return
                row.append(value)
            yield interp.call(func, tuple(row), {}, None)

    return map_


def _filter(interp: Any) -> Any:
    def filter_(func: Any, iterable: Any) -> Any:
        for item in interp.iterate(iterable):
            keep = (
                interp.truth(item)
                if func is None
                else interp.truth(interp.call(func, (item,), {}, None))
            )
            if keep:
                yield item

    return filter_


def _reversed(interp: Any) -> Any:
    def reversed_(value: Any) -> Any:
        if isinstance(value, SandboxInstance):
            found, _ = value.cls.lookup("__reversed__")
            if found:
                return interp.call_dunder(value, "__reversed__", ())
            found_len, _ = value.cls.lookup("__len__")
            found_item, _ = value.cls.lookup("__getitem__")
            if found_len and found_item:
                length = interp.length(value)
                return (
                    interp.call_dunder(value, "__getitem__", (index,))
                    for index in range(length - 1, -1, -1)
                )
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"'{interp.type_name(value)}' object is not reversible"
                )
            )
        try:
            return reversed(value)
        except TypeError as exc:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"](str(exc))) from None

    return reversed_


def _all(interp: Any) -> Any:
    def all_(iterable: Any) -> bool:
        return all(interp.truth(item) for item in interp.iterate(iterable))

    return all_


def _any(interp: Any) -> Any:
    def any_(iterable: Any) -> bool:
        return any(interp.truth(item) for item in interp.iterate(iterable))

    return any_


def _open() -> Any:
    def open_(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise MontyExit(
            EXCEPTION_CLASSES["NotImplementedError"](
                "open() needs virtual mounts, which arrive in phase P2 (the standard library) "
                "and P3 (sandbox boundaries)"
            )
        )

    return open_


class _HostIterator:
    """A real Python iterator over a sandbox iterator, so ``for`` and ``next()`` agree."""

    __slots__ = ("interp", "iterator")

    def __init__(self, interp: Any, iterator: Any) -> None:
        self.interp = interp
        self.iterator = iterator

    def __iter__(self) -> _HostIterator:
        return self

    def __next__(self) -> Any:
        ok, value = self.interp.next_item(self.iterator)
        if not ok:
            raise StopIteration
        return value
