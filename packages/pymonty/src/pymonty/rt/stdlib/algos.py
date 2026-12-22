"""Container and iterator modules: ``itertools``, ``functools``, ``collections``, ``heapq``,
``bisect``, ``copy`` and ``operator``.

These are the modules a callback, a key function or an operator reaches back into the sandbox from,
so the entries that take a callable are wrapped to dispatch through the interpreter. Everything
else is the host's own implementation over sandbox values, which are ordinary Python values.
"""

from __future__ import annotations

import bisect
import collections
import contextlib
import copy as _host_copy
import heapq
import itertools
import operator
from typing import Any

from pymonty.rt.classes import SandboxClass, SandboxInstance
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.stdlib._facade import SandboxModule, expose, fn, klass, module


def _via_interp(interp: Any, func: Any) -> Any:
    """Adapt a sandbox callable into a host callable the host implementation can invoke."""
    return lambda *args, **kwargs: interp.call(func, args, kwargs, None)


def _is_sandbox_callable(value: Any) -> bool:
    from pymonty.rt.classes import NativeClass, NativeFunction, SandboxFunction

    return isinstance(
        value, SandboxFunction | SandboxClass | SandboxInstance | NativeClass | NativeFunction
    )


# -- itertools -----------------------------------------------------------------------------------


def build_itertools(interp: Any) -> SandboxModule:
    names = [name for name in dir(itertools) if not name.startswith("__")]
    attrs = {name: getattr(itertools, name) for name in names}
    for name in ("accumulate", "dropwhile", "filterfalse", "groupby", "starmap", "takewhile"):
        attrs[name] = fn(name, _callback_wrapper(interp, getattr(itertools, name), name))
    for name, value in list(attrs.items()):
        if callable(value) and not isinstance(value, type):
            attrs[name] = fn(name, value)
    return module("itertools", attrs)


def _callback_wrapper(interp: Any, host: Any, name: str) -> Any:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        for key in ("func", "key", "predicate"):
            if key in kwargs and kwargs[key] is not None:
                kwargs[key] = _via_interp(interp, kwargs[key])
        if args:
            first = list(args)
            for index, value in enumerate(first):
                if _is_sandbox_callable(value):
                    first[index] = _via_interp(interp, value)
            args = tuple(first)
        return host(*args, **kwargs)

    return wrapper


# -- functools -----------------------------------------------------------------------------------


class _Partial:
    """``functools.partial`` over a sandbox callable."""

    __slots__ = ("args", "func", "interp", "keywords")

    def __init__(self, interp: Any, func: Any, args: tuple[Any, ...], keywords: Any) -> None:
        self.interp = interp
        self.func = func
        self.args = args
        self.keywords = dict(keywords or {})

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        merged = {**self.keywords, **kwargs}
        return self.interp.call(self.func, (*self.args, *args), merged, None)

    def __repr__(self) -> str:
        name = getattr(self.func, "name", None) or type(self.func).__name__
        parts = [repr(arg) for arg in self.args]
        parts.extend(f"{key}={value!r}" for key, value in self.keywords.items())
        return (
            f"functools.partial({name}, {', '.join(parts)})"
            if parts
            else (f"functools.partial({name})")
        )


class _Cached:
    """``functools.cache`` / ``functools.lru_cache`` over a sandbox callable."""

    __slots__ = ("cache", "func", "hits", "interp", "maxsize", "misses")

    def __init__(self, interp: Any, func: Any, maxsize: Any) -> None:
        self.interp = interp
        self.func = func
        self.maxsize = maxsize
        self.cache: dict[Any, Any] = {}
        self.hits = 0
        self.misses = 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        key = (args, tuple(sorted(kwargs.items())))
        try:
            if key in self.cache:
                self.hits += 1
                return self.cache[key]
        except TypeError:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    "unhashable type: cannot cache a call with unhashable arguments"
                )
            ) from None
        self.misses += 1
        value = self.interp.call(self.func, args, kwargs, None)
        if self.maxsize is None or len(self.cache) < self.maxsize:
            self.cache[key] = value
        return value

    def cache_clear(self) -> None:
        self.cache.clear()
        self.hits = 0
        self.misses = 0

    def cache_info(self) -> dict[str, Any]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "maxsize": self.maxsize,
            "currsize": len(self.cache),
        }

    def __repr__(self) -> str:
        name = getattr(self.func, "name", None) or "<callable>"
        return f"<functools cache wrapping {name}>"


class _CmpKey:
    """``functools.cmp_to_key``: a key that orders through a sandbox comparator."""

    __slots__ = ("comparator", "interp", "obj")

    def __init__(self, interp: Any, comparator: Any, obj: Any) -> None:
        self.interp = interp
        self.comparator = comparator
        self.obj = obj

    def _compare(self, other: _CmpKey) -> int:
        return self.interp.call(self.comparator, (self.obj, other.obj), {}, None)

    def __lt__(self, other: _CmpKey) -> bool:
        return self._compare(other) < 0

    def __le__(self, other: _CmpKey) -> bool:
        return self._compare(other) <= 0

    def __gt__(self, other: _CmpKey) -> bool:
        return self._compare(other) > 0

    def __ge__(self, other: _CmpKey) -> bool:
        return self._compare(other) >= 0

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _CmpKey) and self._compare(other) == 0

    def __hash__(self) -> int:
        return hash(self.obj)


def build_functools(interp: Any) -> SandboxModule:
    interp.native_classes.setdefault(_Partial, klass(interp, "partial", _Partial))
    attrs = {
        "reduce": fn("reduce", _reduce(interp)),
        "partial": fn("partial", _partial(interp)),
        "cache": fn("cache", _cache(interp)),
        "lru_cache": fn("lru_cache", _lru_cache(interp)),
        "cmp_to_key": fn("cmp_to_key", _cmp_to_key(interp)),
        "wraps": fn("wraps", _wraps(interp)),
        "total_ordering": fn("total_ordering", lambda cls: cls),
    }
    return module("functools", attrs)


def _reduce(interp: Any) -> Any:
    def reduce_(function: Any, iterable: Any, initial: Any = _MISSING) -> Any:
        items = list(interp.iterate(iterable))
        if initial is _MISSING:
            if not items:
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        "reduce() of empty iterable with no initial value"
                    )
                )
            accumulator = items[0]
            rest = items[1:]
        else:
            accumulator = initial
            rest = items
        for item in rest:
            accumulator = interp.call(function, (accumulator, item), {}, None)
        return accumulator

    return reduce_


_MISSING = object()


def _partial(interp: Any) -> Any:
    def partial_(func: Any, *args: Any, **kwargs: Any) -> _Partial:
        return _Partial(interp, func, args, kwargs)

    return partial_


def _cache(interp: Any) -> Any:
    def cache_(func: Any) -> Any:
        return _Cached(interp, func, None)

    return cache_


def _lru_cache(interp: Any) -> Any:
    def lru_cache_(maxsize: Any = 128) -> Any:
        if callable(maxsize) and not isinstance(maxsize, int):
            return _Cached(interp, maxsize, 128)
        limit = None if maxsize is None else maxsize
        return lambda func: _Cached(interp, func, limit)

    return lru_cache_


def _cmp_to_key(interp: Any) -> Any:
    def cmp_to_key_(comparator: Any) -> Any:
        def key(obj: Any) -> _CmpKey:
            return _CmpKey(interp, comparator, obj)

        return key

    return cmp_to_key_


def _wraps(interp: Any) -> Any:
    """``@functools.wraps(wrapped)``: copy the metadata a sandbox function exposes."""

    def wraps_(wrapped: Any) -> Any:
        def decorator(wrapper: Any) -> Any:
            for name in ("__name__", "__qualname__", "__doc__", "__module__"):
                try:
                    value = interp.getattr(wrapped, name)
                except MontyExit:
                    continue
                with contextlib.suppress(MontyExit):
                    interp.setattr(wrapper, name, value)
            return wrapper

        return decorator

    return wraps_


# -- collections ---------------------------------------------------------------------------------


def build_collections(interp: Any) -> SandboxModule:
    return module(
        "collections",
        {
            "deque": klass(interp, "deque", collections.deque),
            "defaultdict": fn("defaultdict", _defaultdict(interp)),
            "namedtuple": fn("namedtuple", _namedtuple(interp)),
            "Counter": klass(interp, "Counter", collections.Counter),
        },
    )


def _defaultdict(interp: Any) -> Any:
    from pymonty.rt.classes import NativeClass, NativeFunction

    def factory_of(factory: Any) -> Any:
        if factory is None or isinstance(factory, type):
            return factory
        if isinstance(factory, NativeClass):
            return factory.cls
        if isinstance(factory, NativeFunction):
            return factory.func
        if _is_sandbox_callable(factory):
            return _via_interp(interp, factory)
        return factory

    def defaultdict_(factory: Any = None, *args: Any, **kwargs: Any) -> Any:
        return collections.defaultdict(factory_of(factory), *args, **kwargs)

    return defaultdict_


def _namedtuple(interp: Any) -> Any:
    del interp

    def namedtuple_(typename: str, field_names: Any, *args: Any, **kwargs: Any) -> Any:
        return collections.namedtuple(typename, field_names, *args, **kwargs)

    return namedtuple_


# -- heapq / bisect ------------------------------------------------------------------------------


def build_heapq(interp: Any) -> SandboxModule:
    names = [
        "heapify",
        "heappush",
        "heappop",
        "heappushpop",
        "heapreplace",
        "nlargest",
        "nsmallest",
        "merge",
    ]
    attrs = expose(interp, heapq, names)
    attrs["merge"] = fn("merge", _merge(interp))
    return module("heapq", attrs)


def _merge(interp: Any) -> Any:
    def merge_(*iterables: Any, key: Any = None, reverse: bool = False) -> Any:
        adapt = _via_interp(interp, key) if key is not None else None
        return heapq.merge(*iterables, key=adapt, reverse=reverse)

    return merge_


def build_bisect(interp: Any) -> SandboxModule:
    return module(
        "bisect",
        expose(
            interp,
            bisect,
            ["bisect_left", "bisect_right", "insort_left", "insort_right", "bisect", "insort"],
        ),
    )


# -- copy ----------------------------------------------------------------------------------------


def build_copy(interp: Any) -> SandboxModule:
    return module(
        "copy",
        {
            "copy": fn("copy", _copy(interp)),
            "deepcopy": fn("deepcopy", _deepcopy(interp)),
            "Error": _host_copy.Error,
        },
    )


def _copy(interp: Any) -> Any:
    def copy_(value: Any) -> Any:
        if isinstance(value, SandboxInstance):
            from pymonty.rt.classes import SandboxInstance as Instance

            return Instance(value.cls, dict(value.attrs))
        if isinstance(value, list):
            return list(value)
        if isinstance(value, dict):
            return dict(value)
        if isinstance(value, set):
            return set(value)
        if isinstance(value, SandboxClass):
            return value
        return _host_copy.copy(value)

    return copy_


def _deepcopy(interp: Any) -> Any:
    def deepcopy_(value: Any, memo: Any = None) -> Any:
        return _deep(interp, value, {} if memo is None else memo)

    return deepcopy_


def _deep(interp: Any, value: Any, memo: dict[int, Any]) -> Any:
    if isinstance(value, SandboxClass):
        return value
    if isinstance(value, SandboxInstance):
        existing = memo.get(id(value))
        if existing is not None:
            return existing
        from pymonty.rt.classes import SandboxInstance as Instance

        clone = Instance(value.cls, {})
        memo[id(value)] = clone
        for name, item in value.attrs.items():
            clone.attrs[name] = _deep(interp, item, memo)
        return clone
    if isinstance(value, list):
        return [_deep(interp, item, memo) for item in value]
    if isinstance(value, tuple):
        return tuple(_deep(interp, item, memo) for item in value)
    if isinstance(value, dict):
        return {_deep(interp, key, memo): _deep(interp, item, memo) for key, item in value.items()}
    if isinstance(value, set):
        return {_deep(interp, item, memo) for item in value}
    if isinstance(value, frozenset):
        return frozenset(_deep(interp, item, memo) for item in value)
    return _host_copy.deepcopy(value, memo)


# -- operator ------------------------------------------------------------------------------------


def build_operator(interp: Any) -> SandboxModule:
    names = [
        "abs",
        "add",
        "and_",
        "attrgetter",
        "call",
        "concat",
        "contains",
        "countOf",
        "delitem",
        "eq",
        "floordiv",
        "ge",
        "getitem",
        "gt",
        "iadd",
        "iand",
        "iconcat",
        "ifloordiv",
        "ilshift",
        "imatmul",
        "imod",
        "imul",
        "index",
        "indexOf",
        "inv",
        "invert",
        "ior",
        "ipow",
        "irshift",
        "is_",
        "is_not",
        "isub",
        "itemgetter",
        "itruediv",
        "ixor",
        "le",
        "length_hint",
        "lshift",
        "lt",
        "matmul",
        "methodcaller",
        "mod",
        "mul",
        "ne",
        "neg",
        "not_",
        "or_",
        "pos",
        "pow",
        "rshift",
        "setitem",
        "sub",
        "truediv",
        "truth",
        "xor",
    ]
    attrs = expose(interp, operator, names)
    attrs["attrgetter"] = fn("attrgetter", _attrgetter(interp))
    attrs["itemgetter"] = fn("itemgetter", _itemgetter(interp))
    attrs["methodcaller"] = fn("methodcaller", _methodcaller(interp))
    return module("operator", attrs)


class _AttrGetter:
    """``operator.attrgetter``: sandbox attribute access, so a class body is consulted."""

    __slots__ = ("interp", "names")

    def __init__(self, interp: Any, names: tuple[str, ...]) -> None:
        self.interp = interp
        self.names = names

    def __call__(self, obj: Any) -> Any:
        values = [_get_path(self.interp, obj, name) for name in self.names]
        return values[0] if len(values) == 1 else tuple(values)

    def __repr__(self) -> str:
        return f"operator.attrgetter({', '.join(repr(name) for name in self.names)})"


class _ItemGetter:
    """``operator.itemgetter``: sandbox subscripts, so a ``__getitem__`` on the object is used."""

    __slots__ = ("interp", "items")

    def __init__(self, interp: Any, items: tuple[Any, ...]) -> None:
        self.interp = interp
        self.items = items

    def __call__(self, obj: Any) -> Any:
        from pymonty.rt.ops import getitem

        values = [getitem(self.interp, obj, item) for item in self.items]
        return values[0] if len(values) == 1 else tuple(values)

    def __repr__(self) -> str:
        return f"operator.itemgetter({', '.join(repr(item) for item in self.items)})"


class _MethodCaller:
    """``operator.methodcaller``: the method is fetched and called inside the sandbox."""

    __slots__ = ("args", "interp", "kwargs", "name")

    def __init__(self, interp: Any, name: str, args: tuple[Any, ...], kwargs: Any) -> None:
        self.interp = interp
        self.name = name
        self.args = args
        self.kwargs = kwargs

    def __call__(self, obj: Any) -> Any:
        return self.interp.call(self.interp.getattr(obj, self.name), self.args, self.kwargs, None)

    def __repr__(self) -> str:
        parts = [repr(arg) for arg in self.args]
        parts.extend(f"{key}={value!r}" for key, value in self.kwargs.items())
        return f"operator.methodcaller({', '.join([repr(self.name), *parts])})"


def _attrgetter(interp: Any) -> Any:
    def attrgetter_(*names: str) -> Any:
        return _AttrGetter(interp, names)

    return attrgetter_


def _get_path(interp: Any, obj: Any, dotted: str) -> Any:
    from pymonty.rt.ops import getitem

    value = obj
    for part in dotted.split("."):
        if part.isdigit():
            value = getitem(interp, value, int(part))
        else:
            value = interp.getattr(value, part)
    return value


def _itemgetter(interp: Any) -> Any:
    def itemgetter_(*items: Any) -> Any:
        return _ItemGetter(interp, items)

    return itemgetter_


def _methodcaller(interp: Any) -> Any:
    def methodcaller_(name: str, *args: Any, **kwargs: Any) -> Any:
        return _MethodCaller(interp, name, args, kwargs)

    return methodcaller_
