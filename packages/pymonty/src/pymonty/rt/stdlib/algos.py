"""Container and iterator modules: ``itertools``, ``functools``, ``collections``, ``heapq``,
``bisect``, ``copy`` and ``operator``.

The reference keeps these modules on the sandbox side of the boundary, so nothing a snippet
reaches through them may be a host module's class or method: the containers below are this port's
own classes, and the functions follow ``reff/docs/limitations/{collections,functools,bisect}.md``
and the ``heapq``/``operator`` sections of ``modules.md``, which is where they differ from
CPython.
``itertools`` is the one place still delegated to the host module (see the seam report): its
adaptors are opaque values whose values, ``repr`` and errors already match.
"""

from __future__ import annotations

import itertools as _host_itertools
import keyword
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
from pymonty.rt.stdlib._facade import SandboxModule, fn, klass, module

_I64_MAX = 2**63 - 1
_I64_MIN = -(2**63)
_U64_MAX = 2**64 - 1


def _error(name: str, message: str) -> MontyExit:
    return MontyExit(EXCEPTION_CLASSES[name](message))


class _MontyType(type):
    """A class this port builds per interpreter: qualified-free ``repr``, no class subscripting."""

    def __repr__(cls) -> str:
        return f"<class '{cls.__name__}'>"

    def __getitem__(cls, item: Any) -> Any:
        del item
        raise _error("TypeError", f"type '{cls.__name__}' is not subscriptable")


def _named(name: str, func: Any) -> Any:
    """Give a closure the name its argument errors report, as the reference's functions have."""
    func.__name__ = name
    func.__qualname__ = name
    return func


def _via_interp(interp: Any, func: Any) -> Any:
    """Adapt a sandbox callable into a host callable the host implementation can invoke."""
    return lambda *args, **kwargs: interp.call(func, args, kwargs, None)


def _is_sandbox_callable(value: Any) -> bool:
    return isinstance(
        value, SandboxFunction | SandboxClass | SandboxInstance | NativeClass | NativeFunction
    )


def _step(interp: Any, iterator: Any) -> tuple[bool, Any]:
    """One ``next()`` over anything the sandbox can iterate, exhaustion included."""
    try:
        if isinstance(iterator, SandboxInstance):
            found, _method = iterator.cls.lookup("__next__")
            if not found:
                raise _error(
                    "TypeError", f"'{interp.type_name(iterator)}' object is not an iterator"
                )
            return True, interp.call_dunder(iterator, "__next__", ())
        return True, next(iterator)
    except MontyExit as exc:
        if isinstance(exc.value, StopIteration):
            return False, None
        raise
    except StopIteration:
        return False, None


def _call(interp: Any, next_callable: Any) -> tuple[bool, Any]:
    try:
        return True, interp.call(next_callable, (), {}, None)
    except MontyExit as exc:
        if isinstance(exc.value, StopIteration):
            return False, None
        raise
    except StopIteration:
        return False, None


def _iter_once(interp: Any, value: Any) -> Any:
    """``iter(value)`` as the sandbox's own builtin would run it: one ``__iter__`` call."""
    if isinstance(value, SandboxInstance):
        found, _method = value.cls.lookup("__iter__")
        if found:
            return interp.call_dunder(value, "__iter__", ())
    return interp.iterate(value)


def _bound_self(next_callable: Any, fallback: Any) -> Any:
    """The object ``yield from next.__self__`` would delegate to."""
    if isinstance(next_callable, BoundMethod):
        return next_callable.self_obj
    return getattr(next_callable, "__self__", fallback)


# -- itertools -----------------------------------------------------------------------------------


def build_itertools(interp: Any) -> SandboxModule:
    names = [name for name in dir(_host_itertools) if not name.startswith("__")]
    attrs = {name: getattr(_host_itertools, name) for name in names}
    for name in ("accumulate", "dropwhile", "filterfalse", "groupby", "starmap", "takewhile"):
        attrs[name] = fn(name, _callback_wrapper(interp, getattr(_host_itertools, name), name))
    for name, value in list(attrs.items()):
        if callable(value) and not isinstance(value, type):
            attrs[name] = fn(name, value)
    attrs["__name__"] = "itertools"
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

    return _named(name, wrapper)


# -- functools -----------------------------------------------------------------------------------


class _Partial:
    """``functools.partial`` over a sandbox callable, without a ``__dict__``."""

    __slots__ = ("_args", "_func", "_interp", "_keywords")

    def __init__(self, interp: Any, func: Any, args: tuple[Any, ...], keywords: Any) -> None:
        self._interp = interp
        self._func = func
        self._args = args
        self._keywords = dict(keywords or {})

    @property
    def func(self) -> Any:
        return self._func

    @property
    def args(self) -> tuple[Any, ...]:
        return tuple(arg for arg in self._args)

    @property
    def keywords(self) -> dict[str, Any]:
        return dict(self._keywords)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        merged = {**self._keywords, **kwargs}
        return self._interp.call(self._func, (*self._args, *args), merged, None)

    def __repr__(self) -> str:
        parts = [self._interp.repr_value(self._func)]
        parts.extend(self._interp.repr_value(arg) for arg in self._args)
        parts.extend(
            f"{key}={self._interp.repr_value(value)}" for key, value in self._keywords.items()
        )
        return f"functools.partial({', '.join(parts)})"


class _CacheInfo:
    """``functools.lru_cache``'s statistics record; Monty exposes no ``_CacheInfo`` class."""

    __slots__ = ("currsize", "hits", "maxsize", "misses")

    def __init__(self, hits: int, misses: int, maxsize: Any, currsize: int) -> None:
        self.hits = hits
        self.misses = misses
        self.maxsize = maxsize
        self.currsize = currsize

    def __repr__(self) -> str:
        return (
            f"CacheInfo(hits={self.hits}, misses={self.misses}, "
            f"maxsize={self.maxsize}, currsize={self.currsize})"
        )

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _CacheInfo) and (
            self.hits,
            self.misses,
            self.maxsize,
            self.currsize,
        ) == (other.hits, other.misses, other.maxsize, other.currsize)

    def __hash__(self) -> int:
        return hash((self.hits, self.misses, self.maxsize, self.currsize))


class _Cached:
    """``functools.cache`` / ``functools.lru_cache`` over a sandbox callable."""

    __slots__ = ("_cache", "_func", "_hits", "_interp", "_maxsize", "_misses", "_typed")

    def __init__(self, interp: Any, func: Any, maxsize: Any, typed: bool = False) -> None:
        self._interp = interp
        self._func = func
        self._maxsize = maxsize
        self._typed = typed
        self._cache: dict[Any, Any] = {}
        self._hits = 0
        self._misses = 0

    @property
    def __wrapped__(self) -> Any:
        return self._func

    def _key(self, args: tuple[Any, ...], kwargs: Any) -> Any:
        if not self._typed:
            return (args, tuple(sorted(kwargs.items())))
        marked = tuple((arg, type(arg)) for arg in args)
        extra = tuple((key, value, type(value)) for key, value in sorted(kwargs.items()))
        return (marked, extra)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        key = self._key(args, kwargs)
        try:
            if key in self._cache:
                self._hits += 1
                value = self._cache.pop(key)
                self._cache[key] = value
                return value
        except MontyExit:
            raise
        except TypeError:
            raise _error(
                "TypeError", "unhashable type: cannot cache a call with unhashable arguments"
            ) from None
        self._misses += 1
        value = self._interp.call(self._func, args, kwargs, None)
        if self._maxsize is None or self._maxsize > 0:
            if self._maxsize is not None and len(self._cache) >= self._maxsize:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = value
        return value

    def cache_clear(self) -> None:
        self._cache.clear()
        self._hits = 0
        self._misses = 0

    def cache_info(self) -> _CacheInfo:
        return _CacheInfo(self._hits, self._misses, self._maxsize, len(self._cache))

    def cache_parameters(self) -> dict[str, Any]:
        return {"maxsize": self._maxsize, "typed": self._typed}

    def __repr__(self) -> str:
        name = getattr(self._func, "name", None) or getattr(self._func, "__name__", "<callable>")
        return f"<functools cache wrapping {name}>"


def build_functools(interp: Any) -> SandboxModule:
    attrs = {
        "reduce": fn("reduce", _reduce(interp)),
        "partial": klass(interp, "partial", _partial_class(interp)),
        "cache": fn("cache", _cache(interp)),
        "lru_cache": fn("lru_cache", _lru_cache(interp)),
        "wraps": fn("wraps", _wraps(interp)),
        "cmp_to_key": fn("cmp_to_key", _cmp_to_key(interp)),
        "__name__": "functools",
    }
    return module("functools", attrs)


def _reduce(interp: Any) -> Any:
    def reduce_(function: Any, iterable: Any, initial: Any = _MISSING) -> Any:
        iterator = _iter_once(interp, iterable)
        if initial is _MISSING:
            found, accumulator = _step(interp, iterator)
            if not found:
                raise _error("TypeError", "reduce() of empty iterable with no initial value")
        else:
            accumulator = initial
        while True:
            found, item = _step(interp, iterator)
            if not found:
                return accumulator
            accumulator = interp.call(function, (accumulator, item), {}, None)

    return reduce_


_MISSING = object()


def _partial_class(interp: Any) -> type:
    class partial(_Partial, metaclass=_MontyType):  # noqa: N801 - the sandbox name
        def __init__(self, func: Any, /, *args: Any, **keywords: Any) -> None:
            _Partial.__init__(self, interp, func, args, keywords)

    return partial


def _cache(interp: Any) -> Any:
    def cache_(func: Any) -> Any:
        return _Cached(interp, func, None)

    return cache_


def _lru_cache(interp: Any) -> Any:
    def lru_cache_(maxsize: Any = 128, typed: bool = False) -> Any:
        if _is_sandbox_callable(maxsize) or callable(maxsize):
            return _Cached(interp, maxsize, 128, bool(typed))
        limit = _cache_size(maxsize)
        if limit is not None and limit < 0:
            limit = 0

        def decorate(func: Any) -> Any:
            return _Cached(interp, func, limit, bool(typed))

        return decorate

    return lru_cache_


def _cache_size(maxsize: Any) -> int | None:
    if maxsize is None:
        return None
    if not isinstance(maxsize, int):
        raise _error(
            "TypeError",
            f"Expected first argument to be an integer, a callable, or None, not {type(maxsize)}",
        )
    if not _I64_MIN <= maxsize <= _I64_MAX:
        raise _error("TypeError", "maxsize must be a 64-bit integer")
    return int(maxsize)


def _cmp_to_key(interp: Any) -> Any:
    def cmp_to_key_(comparator: Any) -> Any:
        def key(obj: Any) -> _CmpKey:
            return _CmpKey(interp, comparator, obj)

        return key

    return cmp_to_key_


class _CmpKey:
    """``functools.cmp_to_key``: a key that orders through a sandbox comparator."""

    __slots__ = ("comparator", "interp", "obj")

    def __init__(self, interp: Any, comparator: Any, obj: Any) -> None:
        self.interp = interp
        self.comparator = comparator
        self.obj = obj

    def _compare(self, other: _CmpKey) -> Any:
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
        return isinstance(other, _CmpKey) and bool(self._compare(other) == 0)

    def __hash__(self) -> int:
        return hash(self.obj)


def _wraps(interp: Any) -> Any:
    """``@functools.wraps(wrapped)``: copy the metadata a sandbox function exposes."""

    def wraps_(wrapped: Any) -> Any:
        def decorator(wrapper: Any) -> Any:
            for name in ("__name__", "__qualname__", "__doc__", "__module__"):
                try:
                    value = interp.getattr(wrapped, name)
                except MontyExit:
                    continue
                try:
                    interp.setattr(wrapper, name, value)
                except MontyExit:
                    continue
            return wrapper

        return decorator

    return wraps_


# -- collections ---------------------------------------------------------------------------------


class _DequeIterator:
    """A deque iterator that notices the deque being mutated under it, as CPython's does."""

    __slots__ = ("deque", "index", "version")

    def __init__(self, deque: _Deque) -> None:
        self.deque = deque
        self.index = 0
        self.version = deque._version

    def __iter__(self) -> _DequeIterator:
        return self

    def __next__(self) -> Any:
        deque = self.deque
        if deque._version != self.version:
            raise RuntimeError("deque mutated during iteration")
        if self.index >= len(deque._items):
            raise StopIteration
        value = deque._items[self.index]
        self.index += 1
        return value


class _Deque:
    """``collections.deque``: a list buffer with CPython's surface and Monty's repeat limits."""

    __slots__ = ("__weakref__", "_interp", "_items", "_maxlen", "_version")

    def __init__(self, interp: Any, iterable: Any = (), maxlen: Any = None) -> None:
        self._interp = interp
        self._items: list[Any] = []
        self._maxlen = _deque_maxlen(maxlen)
        self._version = 0
        if iterable is not None:
            self.extend(iterable)

    def _touch(self) -> None:
        self._version += 1

    @property
    def maxlen(self) -> int | None:
        return self._maxlen

    def append(self, item: Any) -> None:
        self._touch()
        if self._maxlen == 0:
            return
        if self._maxlen is not None and len(self._items) == self._maxlen:
            del self._items[0]
        self._items.append(item)

    def appendleft(self, item: Any) -> None:
        self._touch()
        if self._maxlen == 0:
            return
        if self._maxlen is not None and len(self._items) == self._maxlen:
            self._items.pop()
        self._items.insert(0, item)

    def extend(self, iterable: Any) -> None:
        iterator = _iter_once(self._interp, iterable)
        while True:
            found, item = _step(self._interp, iterator)
            if not found:
                return
            self.append(item)

    def extendleft(self, iterable: Any) -> None:
        iterator = _iter_once(self._interp, iterable)
        while True:
            found, item = _step(self._interp, iterator)
            if not found:
                return
            self.appendleft(item)

    def pop(self) -> Any:
        if not self._items:
            raise IndexError("pop from an empty deque")
        self._touch()
        return self._items.pop()

    def popleft(self) -> Any:
        if not self._items:
            raise IndexError("pop from an empty deque")
        self._touch()
        return self._items.pop(0)

    def clear(self) -> None:
        self._touch()
        self._items.clear()

    def copy(self) -> _Deque:
        return type(self)(list(self._items), self._maxlen)

    def count(self, value: Any) -> int:
        return self._items.count(value)

    def index(self, value: Any, start: Any = 0, stop: Any = None) -> int:
        try:
            if stop is None:
                return self._items.index(value, start)
            return self._items.index(value, start, stop)
        except ValueError:
            raise _error(
                "ValueError", f"{self._interp.repr_value(value)} is not in deque"
            ) from None

    def insert(self, index: Any, item: Any) -> None:
        if self._maxlen == 0:
            self._touch()
            return
        self._touch()
        size = len(self._items)
        position = int(index) if isinstance(index, int) else size
        if position < 0:
            position = max(position + size, 0)
        elif position > size:
            position = size
        if self._maxlen is not None and size >= self._maxlen:
            self._items.pop()
        self._items.insert(position, item)

    def remove(self, value: Any) -> None:
        try:
            self._items.remove(value)
        except ValueError:
            raise _error("ValueError", "deque.remove(x): x not in deque") from None
        self._touch()

    def reverse(self) -> None:
        self._touch()
        self._items.reverse()

    def rotate(self, n: Any = 1) -> None:
        if not self._items:
            return
        self._touch()
        steps = int(n) % len(self._items) if isinstance(n, int) else 0
        if steps:
            self._items[:] = self._items[-steps:] + self._items[:-steps]

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Any:
        return _DequeIterator(self)

    def __reversed__(self) -> Any:
        return iter(list(reversed(self._items)))

    def __contains__(self, value: Any) -> bool:
        return value in self._items

    def __getitem__(self, index: Any) -> Any:
        if isinstance(index, slice):
            return type(self)(self._items[index], self._maxlen)
        return self._items[index]

    def __setitem__(self, index: Any, value: Any) -> None:
        if isinstance(index, slice):
            raise _error("TypeError", "sequence index must be integer, not 'slice'")
        self._touch()
        self._items[index] = value

    def __delitem__(self, index: Any) -> None:
        if isinstance(index, slice):
            raise _error("TypeError", "sequence index must be integer, not 'slice'")
        self._touch()
        del self._items[index]

    def __add__(self, other: Any) -> Any:
        if not isinstance(other, _Deque):
            return NotImplemented
        return type(self)(list(self._items) + list(other._items), self._maxlen)

    def __iadd__(self, other: Any) -> Any:
        self.extend(other)
        return self

    def __mul__(self, count: Any) -> Any:
        if not isinstance(count, int):
            raise _error(
                "TypeError",
                "unsupported operand type(s) for *: "
                f"'{self._interp.type_name(self)}' and '{self._interp.type_name(count)}'",
            )
        if count < 0:
            return type(self)((), self._maxlen)
        if count > _U64_MAX:
            raise _error("OverflowError", "cannot fit 'int' into an index-sized integer")
        size = len(self._items)
        if not size or self._maxlen == 0:
            return type(self)((), self._maxlen)
        if self._maxlen is None:
            return type(self)(list(self._items) * count, None)
        total = size * count
        if total <= self._maxlen:
            return type(self)(list(self._items) * count, self._maxlen)
        start = total - self._maxlen
        items = [self._items[(start + offset) % size] for offset in range(self._maxlen)]
        return type(self)(items, self._maxlen)

    def __rmul__(self, count: Any) -> Any:
        return self.__mul__(count)

    def __imul__(self, count: Any) -> Any:
        repeated = self.__mul__(count)
        self._items = repeated._items
        self._touch()
        return self

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _Deque):
            return NotImplemented
        return self._items == other._items

    def __ne__(self, other: object) -> bool:
        if not isinstance(other, _Deque):
            return NotImplemented
        return self._items != other._items

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        items = ", ".join(self._interp.repr_value(item) for item in self._items)
        if self._maxlen is None:
            return f"deque([{items}])"
        return f"deque([{items}], maxlen={self._maxlen})"


def _deque_maxlen(value: Any) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int):
        raise _error("TypeError", "an integer is required")
    if value < 0:
        raise _error("ValueError", "maxlen must be non-negative")
    return int(value)


class _DefaultDict(dict):
    """``collections.defaultdict``: a dict whose missing keys run the factory."""

    __slots__ = ("default_factory", "interp")

    def __init__(
        self, interp: Any, default_factory: Any = None, *args: Any, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self.interp = interp
        self.default_factory = default_factory

    def __missing__(self, key: Any) -> Any:
        if self.default_factory is None:
            raise KeyError(key)
        value = self.interp.call(self.default_factory, (), {}, None)
        self[key] = value
        return value

    def __repr__(self) -> str:
        factory = (
            "None"
            if self.default_factory is None
            else self.interp.repr_value(self.default_factory)
        )
        return f"defaultdict({factory}, {dict.__repr__(self)})"

    def _blank(self) -> _DefaultDict:
        clone = dict.__new__(type(self))
        clone.interp = self.interp
        clone.default_factory = self.default_factory
        return clone

    def copy(self) -> _DefaultDict:
        clone = self._blank()
        dict.update(clone, self)
        return clone


class _Counter(dict):
    """``collections.Counter``: multiset counting, with Monty's list-returning ``elements``."""

    __slots__ = ("interp",)

    def __init__(self, interp: Any, iterable: Any = None, /, **kwds: Any) -> None:
        super().__init__()
        self.interp = interp
        self.update(iterable, **kwds)

    def __missing__(self, key: Any) -> int:
        return 0

    def _each(self, iterable: Any) -> Any:
        return self.interp.iterate(iterable)

    def _unhashable(self, element: Any) -> MontyExit:
        name = self.interp.type_name(element)
        return _error(
            "TypeError", f"cannot use '{name}' as a dict key (unhashable type: '{name}')"
        )

    def update(self, iterable: Any = None, /, **kwds: Any) -> None:
        if iterable is not None:
            if isinstance(iterable, dict):
                for element, count in list(iterable.items()):
                    try:
                        self[element] = self.get(element, 0) + count
                    except TypeError:
                        raise self._unhashable(element) from None
            else:
                iterator = self._each(iterable)
                while True:
                    found, element = _step(self.interp, iterator)
                    if not found:
                        break
                    try:
                        self[element] = self.get(element, 0) + 1
                    except TypeError:
                        raise self._unhashable(element) from None
        if kwds:
            self.update(kwds)

    def subtract(self, iterable: Any = None, /, **kwds: Any) -> None:
        if iterable is not None:
            if isinstance(iterable, dict):
                for element, count in list(iterable.items()):
                    self[element] = self.get(element, 0) - count
            else:
                iterator = self._each(iterable)
                while True:
                    found, element = _step(self.interp, iterator)
                    if not found:
                        break
                    self[element] = self.get(element, 0) - 1
        if kwds:
            self.subtract(kwds)

    def elements(self) -> list[Any]:
        out: list[Any] = []
        for element, count in list(self.items()):
            out.extend([element] * int(count))
        return out

    def total(self) -> int:
        return sum(self.values())

    def most_common(self, n: Any = None) -> list[Any]:
        if n is None:
            return sorted(
                ((element, count) for element, count in self.items()),
                key=lambda item: item[1],
                reverse=True,
            )
        result = sorted(
            ((element, count) for element, count in self.items()),
            key=lambda item: item[1],
            reverse=True,
        )
        if not isinstance(n, int):
            raise _error(
                "TypeError",
                f"'{self.interp.type_name(n)}' object cannot be interpreted as an integer",
            )
        return result[: int(n)]

    def _blank(self) -> _Counter:
        clone = dict.__new__(type(self))
        clone.interp = self.interp
        return clone

    def copy(self) -> _Counter:
        clone = self._blank()
        dict.update(clone, self)
        return clone

    def __delitem__(self, key: Any) -> None:
        if key not in self:
            raise KeyError(key)
        dict.__delitem__(self, key)

    def __getitem__(self, key: Any) -> int:
        return dict.get(self, key, 0)

    def __repr__(self) -> str:
        return f"Counter({dict.__repr__(self)})"

    def __add__(self, other: Any) -> _Counter:
        if not isinstance(other, _Counter):
            return NotImplemented
        result = self._blank()
        for element in set(self) | set(other):
            count = dict.get(self, element, 0) + dict.get(other, element, 0)
            if count > 0:
                result[element] = count
        return result

    def __sub__(self, other: Any) -> _Counter:
        if not isinstance(other, _Counter):
            return NotImplemented
        result = self._blank()
        for element in set(self):
            count = dict.get(self, element, 0) - dict.get(other, element, 0)
            if count > 0:
                result[element] = count
        return result

    def __or__(self, other: Any) -> _Counter:
        if not isinstance(other, _Counter):
            return NotImplemented
        result = self._blank()
        for element in set(self) | set(other):
            count = max(dict.get(self, element, 0), dict.get(other, element, 0))
            if count > 0:
                result[element] = count
        return result

    def __and__(self, other: Any) -> _Counter:
        if not isinstance(other, _Counter):
            return NotImplemented
        result = self._blank()
        for element in set(self) & set(other):
            count = min(dict.get(self, element, 0), dict.get(other, element, 0))
            if count > 0:
                result[element] = count
        return result

    def __pos__(self) -> _Counter:
        result = self._blank()
        for element, count in self.items():
            if count > 0:
                result[element] = count
        return result

    def __neg__(self) -> _Counter:
        result = self._blank()
        for element, count in self.items():
            if count < 0:
                result[element] = -count
        return result

    def __iadd__(self, other: Any) -> _Counter:
        for element, count in other.items():
            self[element] = dict.get(self, element, 0) + count
        return self

    def __isub__(self, other: Any) -> _Counter:
        for element, count in other.items():
            self[element] = dict.get(self, element, 0) - count
        return self

    def __ior__(self, other: Any) -> _Counter:
        for element, count in other.items():
            self[element] = max(dict.get(self, element, 0), count)
        return self

    def __iand__(self, other: Any) -> _Counter:
        for element, count in list(self.items()):
            self[element] = min(count, dict.get(other, element, 0))
        return self


def build_collections(interp: Any) -> SandboxModule:
    class deque(_Deque, metaclass=_MontyType):  # noqa: N801 - the sandbox name
        def __init__(self, iterable: Any = (), maxlen: Any = None) -> None:
            _Deque.__init__(self, interp, iterable, maxlen)

    class defaultdict(_DefaultDict, metaclass=_MontyType):  # noqa: N801 - the sandbox name
        def __init__(self, default_factory: Any = None, *args: Any, **kwargs: Any) -> None:
            _DefaultDict.__init__(self, interp, default_factory, *args, **kwargs)

    class Counter(_Counter, metaclass=_MontyType):
        def __init__(self, iterable: Any = None, /, **kwds: Any) -> None:
            _Counter.__init__(self, interp, iterable, **kwds)

    return module(
        "collections",
        {
            "deque": klass(interp, "deque", deque),
            "defaultdict": klass(interp, "defaultdict", defaultdict),
            "namedtuple": fn("namedtuple", _namedtuple(interp)),
            "Counter": klass(interp, "Counter", Counter),
            "__name__": "collections",
        },
    )


def _namedtuple(interp: Any) -> Any:
    del interp

    def namedtuple_(
        typename: Any,
        field_names: Any,
        *,
        rename: bool = False,
        defaults: Any = None,
        module: Any = None,
    ) -> Any:
        names = _field_names(typename, field_names, rename)
        return _namedtuple_class(typename, names, defaults)

    return namedtuple_


def _field_names(typename: Any, field_names: Any, rename: bool) -> tuple[str, ...]:
    if not isinstance(typename, str) or not typename.isidentifier():
        raise _error(
            "TypeError", f"Type names and field names must be valid identifiers: {typename!r}"
        )
    if isinstance(field_names, str):
        field_names = field_names.replace(",", " ").split()
    names = [str(name) for name in field_names]
    if not names:
        raise _error("ValueError", f"Type names and field names cannot be empty: {typename!r}")
    for name in names:
        if not name.isidentifier():
            raise _error(
                "ValueError", f"Type names and field names must be valid identifiers: {name!r}"
            )
        if keyword.iskeyword(name) and not rename:
            raise _error("ValueError", f"Type names and field names cannot be a keyword: {name!r}")
        if name.startswith("_"):
            raise _error("ValueError", f"Field names cannot start with an underscore: {name!r}")
    seen: set[str] = set()
    result: list[str] = []
    for index, name in enumerate(names):
        if (name in seen or keyword.iskeyword(name)) and rename:
            name = f"_{index}"
        if name in seen:
            raise _error("ValueError", f"Encountered duplicate field name: {name!r}")
        seen.add(name)
        result.append(name)
    return tuple(result)


def _field_accessor(index: int) -> Any:
    def getter(self: Any) -> Any:
        return tuple.__getitem__(self, index)

    return property(getter)


def _namedtuple_class(typename: str, fields: tuple[str, ...], defaults: Any) -> Any:
    def tuple_new(cls: Any, values: tuple[Any, ...]) -> Any:
        return tuple.__new__(cls, values)

    arguments = ", ".join(fields)
    namespace: dict[str, Any] = {
        "__slots__": (),
        "_tuple_new": tuple_new,
        "__module__": "__main__",
        "_fields": fields,
        "_field_defaults": {},
    }
    body = f"def __new__(_cls, {arguments}):\n    return _tuple_new(_cls, ({arguments}))"
    exec(body, namespace)
    namespace["__new__"].__qualname__ = f"{typename}.__new__"
    if defaults is not None:
        namespace["__new__"].__defaults__ = tuple(defaults)
        namespace["_field_defaults"] = dict(zip(fields[-len(defaults) :], defaults, strict=True))

    def asdict(self: Any) -> dict[str, Any]:
        return dict(zip(fields, tuple(self), strict=True))

    def replace(self: Any, **kwds: Any) -> Any:
        result = self._make(list(map(kwds.pop, fields, tuple(self))))
        if kwds:
            raise _error("ValueError", f"Got unexpected field names: {list(kwds)!r}")
        return result

    def make(cls: Any, iterable: Any) -> Any:
        return cls(*iterable)

    def repr_(self: Any) -> str:
        values = [f"{name}={value!r}" for name, value in zip(fields, tuple(self), strict=True)]
        return f"{typename}({', '.join(values)})"

    for index, name in enumerate(fields):
        namespace[name] = _field_accessor(index)
    namespace["_asdict"] = asdict
    namespace["_replace"] = replace
    namespace["_make"] = classmethod(make)
    namespace["__repr__"] = repr_
    namespace["__match_args__"] = fields
    return _MontyType(typename, (tuple,), namespace)


# -- heapq ---------------------------------------------------------------------------------------


def build_heapq(interp: Any) -> SandboxModule:
    def length(heap: Any) -> int:
        return interp.length(heap)

    def get(heap: Any, index: Any) -> Any:
        from pymonty.rt.ops import getitem

        return getitem(interp, heap, index)

    def put(heap: Any, index: Any, value: Any) -> None:
        from pymonty.rt.ops import setitem

        setitem(interp, heap, index, value)

    def less(first: Any, second: Any) -> bool:
        from pymonty.rt.ops import compare

        return compare(interp, "Lt", first, second)

    def siftdown(heap: Any, startpos: int, pos: int) -> None:
        newitem = get(heap, pos)
        while pos > startpos:
            parentpos = (pos - 1) >> 1
            parent = get(heap, parentpos)
            if less(newitem, parent):
                put(heap, pos, parent)
                pos = parentpos
                continue
            break
        put(heap, pos, newitem)

    def siftup(heap: Any, pos: int) -> None:
        endpos = length(heap)
        startpos = pos
        newitem = get(heap, pos)
        childpos = 2 * pos + 1
        while childpos < endpos:
            rightpos = childpos + 1
            if rightpos < endpos and not less(get(heap, childpos), get(heap, rightpos)):
                childpos = rightpos
            put(heap, pos, get(heap, childpos))
            pos = childpos
            childpos = 2 * pos + 1
        put(heap, pos, newitem)
        siftdown(heap, startpos, pos)

    def siftdown_max(heap: Any, startpos: int, pos: int) -> None:
        newitem = get(heap, pos)
        while pos > startpos:
            parentpos = (pos - 1) >> 1
            parent = get(heap, parentpos)
            if less(parent, newitem):
                put(heap, pos, parent)
                pos = parentpos
                continue
            break
        put(heap, pos, newitem)

    def siftup_max(heap: Any, pos: int) -> None:
        endpos = length(heap)
        startpos = pos
        newitem = get(heap, pos)
        childpos = 2 * pos + 1
        while childpos < endpos:
            rightpos = childpos + 1
            if rightpos < endpos and not less(get(heap, rightpos), get(heap, childpos)):
                childpos = rightpos
            put(heap, pos, get(heap, childpos))
            pos = childpos
            childpos = 2 * pos + 1
        put(heap, pos, newitem)
        siftdown_max(heap, startpos, pos)

    def heapify(heap: Any) -> None:
        for index in range(length(heap) // 2 - 1, -1, -1):
            siftup(heap, index)

    def heapify_max(heap: Any) -> None:
        for index in range(length(heap) // 2 - 1, -1, -1):
            siftup_max(heap, index)

    def heappush(heap: Any, item: Any) -> None:
        interp.call(interp.getattr(heap, "append"), (item,), {}, None)
        siftdown(heap, 0, length(heap) - 1)

    def heappush_max(heap: Any, item: Any) -> None:
        interp.call(interp.getattr(heap, "append"), (item,), {}, None)
        siftdown_max(heap, 0, length(heap) - 1)

    def heappop(heap: Any) -> Any:
        lastelt = interp.call(interp.getattr(heap, "pop"), (), {}, None)
        if length(heap):
            returnitem = get(heap, 0)
            put(heap, 0, lastelt)
            siftup(heap, 0)
            return returnitem
        return lastelt

    def heappop_max(heap: Any) -> Any:
        lastelt = interp.call(interp.getattr(heap, "pop"), (), {}, None)
        if length(heap):
            returnitem = get(heap, 0)
            put(heap, 0, lastelt)
            siftup_max(heap, 0)
            return returnitem
        return lastelt

    def heapreplace(heap: Any, item: Any) -> Any:
        returnitem = get(heap, 0)
        put(heap, 0, item)
        siftup(heap, 0)
        return returnitem

    def heapreplace_max(heap: Any, item: Any) -> Any:
        returnitem = get(heap, 0)
        put(heap, 0, item)
        siftup_max(heap, 0)
        return returnitem

    def heappushpop(heap: Any, item: Any) -> Any:
        if length(heap) and less(get(heap, 0), item):
            item, replacement = get(heap, 0), item
            put(heap, 0, replacement)
            siftup(heap, 0)
        return item

    def heappushpop_max(heap: Any, item: Any) -> Any:
        if length(heap) and less(item, get(heap, 0)):
            item, replacement = get(heap, 0), item
            put(heap, 0, replacement)
            siftup_max(heap, 0)
        return item

    def sorted_values(iterable: Any, key: Any, reverse: bool) -> list[Any]:
        values = interp.to_list(iterable)
        if key is None:
            decorated = [(_SortKey(interp, value), value) for value in values]
            decorated.sort(reverse=reverse)
            return [value for _key, value in decorated]
        keyed = [(interp.call(key, (value,), {}, None), value) for value in values]
        keyed.sort(key=lambda pair: _SortKey(interp, pair[0]), reverse=reverse)
        return [value for _key, value in keyed]

    def extreme(iterable: Any, key: Any, greater: bool) -> tuple[bool, Any]:
        iterator = _iter_once(interp, iterable)
        from pymonty.rt.ops import compare

        found = False
        best = None
        best_key = None
        while True:
            ok, item = _step(interp, iterator)
            if not ok:
                return found, best
            item_key = item if key is None else interp.call(key, (item,), {}, None)
            if not found or compare(interp, "Gt" if greater else "Lt", item_key, best_key):
                found, best, best_key = True, item, item_key

    def size_or_none(iterable: Any) -> int | None:
        try:
            return interp.length(iterable)
        except MontyExit as exc:
            if isinstance(exc.value, TypeError | AttributeError):
                return None
            raise

    def count_of(n: Any) -> int:
        if isinstance(n, bool):
            return int(n)
        if not isinstance(n, int):
            raise _error(
                "TypeError", f"'{interp.type_name(n)}' object cannot be interpreted as an integer"
            )
        return int(n)

    def nsmallest(n: Any, iterable: Any, key: Any = None) -> Any:
        count = count_of(n)
        if count == 1:
            found, best = extreme(iterable, key, greater=False)
            return [best] if found else []
        size = size_or_none(iterable)
        if size is not None and count >= size:
            return sorted_values(iterable, key, reverse=False)
        from pymonty.rt.ops import compare

        iterator = _iter_once(interp, iterable)
        result: list[Any] = []
        for index in range(count):
            ok, item = _step(interp, iterator)
            if not ok:
                break
            if key is None:
                result.append((item, index))
            else:
                result.append((interp.call(key, (item,), {}, None), index, item))
        if not result:
            return []
        if key is None:
            heapify_max(result)
            top = get(result, 0)[0]
            order = count
            while True:
                ok, item = _step(interp, iterator)
                if not ok:
                    break
                if compare(interp, "Lt", item, top):
                    heapreplace_max(result, (item, order))
                    top = get(result, 0)[0]
                    order += 1
            result.sort()
            return [item for item, _index in result]
        heapify_max(result)
        top = get(result, 0)[0]
        order = count
        while True:
            ok, item = _step(interp, iterator)
            if not ok:
                break
            item_key = interp.call(key, (item,), {}, None)
            if compare(interp, "Lt", item_key, top):
                heapreplace_max(result, (item_key, order, item))
                top = get(result, 0)[0]
                order += 1
        result.sort()
        return [item for _key, _index, item in result]

    def nlargest(n: Any, iterable: Any, key: Any = None) -> Any:
        count = count_of(n)
        if count == 1:
            found, best = extreme(iterable, key, greater=True)
            return [best] if found else []
        size = size_or_none(iterable)
        if size is not None and count >= size:
            return sorted_values(iterable, key, reverse=True)
        from pymonty.rt.ops import compare

        iterator = _iter_once(interp, iterable)
        result: list[Any] = []
        for index in range(count):
            ok, item = _step(interp, iterator)
            if not ok:
                break
            if key is None:
                result.append((item, -index))
            else:
                result.append((interp.call(key, (item,), {}, None), -index, item))
        if not result:
            return []
        if key is None:
            heapify(result)
            top = get(result, 0)[0]
            order = -count
            while True:
                ok, item = _step(interp, iterator)
                if not ok:
                    break
                if compare(interp, "Gt", item, top):
                    heapreplace(result, (item, order))
                    top = get(result, 0)[0]
                    order -= 1
            result.sort(reverse=True)
            return [item for item, _index in result]
        heapify(result)
        top = get(result, 0)[0]
        order = -count
        while True:
            ok, item = _step(interp, iterator)
            if not ok:
                break
            item_key = interp.call(key, (item,), {}, None)
            if compare(interp, "Gt", item_key, top):
                heapreplace(result, (item_key, order, item))
                top = get(result, 0)[0]
                order -= 1
        result.sort(reverse=True)
        return [item for _key, _index, item in result]

    def merge(*iterables: Any, key: Any = None, reverse: bool = False) -> Any:
        if reverse:
            heapify_, heappop_, heapreplace_ = heapify_max, heappop_max, heapreplace_max
            direction = -1
        else:
            heapify_, heappop_, heapreplace_ = heapify, heappop, heapreplace
            direction = 1
        entries: list[Any] = []
        for order, source in enumerate(iterables):
            iterator = _iter_once(interp, source)
            next_callable = interp.getattr(iterator, "__next__")
            found, value = _call(interp, next_callable)
            if not found:
                continue
            if key is None:
                entries.append([value, order * direction, next_callable, iterator])
            else:
                entries.append(
                    [
                        interp.call(key, (value,), {}, None),
                        order * direction,
                        value,
                        next_callable,
                        iterator,
                    ]
                )
        heapify_(entries)
        while len(entries) > 1:
            while True:
                entry = get(entries, 0)
                value = entry[0] if key is None else entry[2]
                next_callable = entry[2] if key is None else entry[3]
                iterator = entry[3] if key is None else entry[4]
                yield value
                found, item = _call(interp, next_callable)
                if not found:
                    heappop_(entries)
                    break
                if key is None:
                    put(entry, 0, item)
                else:
                    put(entry, 0, interp.call(key, (item,), {}, None))
                    put(entry, 2, item)
                heapreplace_(entries, entry)
        if entries:
            entry = get(entries, 0)
            value = entry[0] if key is None else entry[2]
            next_callable = entry[2] if key is None else entry[3]
            iterator = entry[3] if key is None else entry[4]
            yield value
            while True:
                found, item = _step(interp, _bound_self(next_callable, iterator))
                if not found:
                    break
                yield item

    about = (
        "Heap queues\n\n[explanation by François Pinard]\n\nHeaps are arrays for which a[k] <= "
        "a[2*k+1] and a[k] <= a[2*k+2] for all k, counting elements from 0."
    )
    attrs = {
        "heappush": fn("heappush", _named("heappush", heappush)),
        "heappop": fn("heappop", _named("heappop", heappop)),
        "heapify": fn("heapify", _named("heapify", heapify)),
        "heapreplace": fn("heapreplace", _named("heapreplace", heapreplace)),
        "heappushpop": fn("heappushpop", _named("heappushpop", heappushpop)),
        "heappush_max": fn("heappush_max", _named("heappush_max", heappush_max)),
        "heappop_max": fn("heappop_max", _named("heappop_max", heappop_max)),
        "heapify_max": fn("heapify_max", _named("heapify_max", heapify_max)),
        "heapreplace_max": fn("heapreplace_max", _named("heapreplace_max", heapreplace_max)),
        "heappushpop_max": fn("heappushpop_max", _named("heappushpop_max", heappushpop_max)),
        "nlargest": fn("nlargest", _named("nlargest", nlargest)),
        "nsmallest": fn("nsmallest", _named("nsmallest", nsmallest)),
        "merge": fn("merge", _named("merge", merge)),
        "_siftdown": fn("_siftdown", _named("siftdown", siftdown)),
        "_siftup": fn("_siftup", _named("siftup", siftup)),
        "_siftdown_max": fn("_siftdown_max", _named("siftdown_max", siftdown_max)),
        "_siftup_max": fn("_siftup_max", _named("siftup_max", siftup_max)),
        "_heappop_max": fn("_heappop_max", heappop_max),
        "_heapreplace_max": fn("_heapreplace_max", heapreplace_max),
        "_heappush_max": fn("_heappush_max", heappush_max),
        "_heappushpop_max": fn("_heappushpop_max", heappushpop_max),
        "_heapify_max": fn("_heapify_max", heapify_max),
        "__about__": about,
        "__all__": [
            "heappush",
            "heappop",
            "heapify",
            "heapreplace",
            "heappushpop",
            "heappush_max",
            "heappop_max",
            "heapify_max",
            "heapreplace_max",
            "heappushpop_max",
            "nlargest",
            "nsmallest",
            "merge",
        ],
        "__name__": "heapq",
    }
    return module("heapq", attrs)


class _SortKey:
    """A sort key ordering sandbox values through the interpreter's comparison."""

    __slots__ = ("interp", "value")

    def __init__(self, interp: Any, value: Any) -> None:
        self.interp = interp
        self.value = value

    def __lt__(self, other: _SortKey) -> bool:
        from pymonty.rt.ops import compare

        return compare(self.interp, "Lt", self.value, other.value)


# -- bisect --------------------------------------------------------------------------------------


def build_bisect(interp: Any) -> SandboxModule:
    functions: dict[str, Any] = {}
    for name, left, insert in (
        ("bisect_left", True, False),
        ("bisect_right", False, False),
        ("insort_left", True, True),
        ("insort_right", False, True),
    ):
        functions[name] = fn(name, _bisect_function(interp, name, left=left, insert=insert))
    attrs: dict[str, Any] = dict(functions)
    attrs["bisect"] = functions["bisect_right"]
    attrs["insort"] = functions["insort_right"]
    attrs["__name__"] = "bisect"
    return module("bisect", attrs)


def _bisect_function(interp: Any, name: str, *, left: bool, insert: bool) -> Any:
    def search(a: Any, x: Any, lo: Any = 0, hi: Any = None, *, key: Any = None) -> Any:
        low = _lo_bound(interp, lo)
        high = _hi_bound(interp, hi)
        item = x
        if insert and key is not None:
            item = interp.call(key, (x,), {}, None)
        index = _bisect(interp, a, item, low, high, key, left)
        if not insert:
            return index
        method = interp.getattr(a, "insert")
        interp.call(method, (index, x), {}, None)
        return None

    return _named(name, search)


def _bisect(interp: Any, a: Any, x: Any, lo: int, hi: int, key: Any, left: bool) -> int:
    from pymonty.rt.ops import compare, getitem

    if hi == -1:
        hi = _index_width(interp, a)
    complaint = _not_a_sequence(interp, a)
    if complaint is not None:
        raise _error("TypeError", complaint)
    while lo < hi:
        mid = lo + (hi - lo) // 2
        item = getitem(interp, a, mid)
        if key is not None:
            item = interp.call(key, (item,), {}, None)
        go_right = compare(interp, "Lt", item, x) if left else not compare(interp, "Lt", x, item)
        if go_right:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _index_width(interp: Any, value: Any) -> int:
    length = interp.length(value)
    if not _I64_MIN <= length <= _I64_MAX:
        raise _error("OverflowError", "Python int too large to convert to C ssize_t")
    return length


def _not_a_sequence(interp: Any, value: Any) -> str | None:
    """Monty's container classification for a search: only native containers are sequences."""
    if isinstance(value, SandboxInstance):
        return f"'{interp.type_name(value)}' object does not support indexing"
    if isinstance(value, _Counter):
        return None
    if isinstance(value, dict):
        name = (
            "collections.defaultdict"
            if isinstance(value, _DefaultDict)
            else interp.type_name(value)
        )
        return f"{name} is not a sequence"
    if isinstance(value, (list, tuple, str, bytes, bytearray, range)):
        return None
    if hasattr(type(value), "__getitem__"):
        return None
    return f"'{interp.type_name(value)}' object does not support indexing"


def _as_index(interp: Any, value: Any) -> int | None:
    """``__index__``, or ``None`` when the value has no such conversion."""
    if isinstance(value, int):
        return int(value)
    if isinstance(value, SandboxInstance):
        found, _method = value.cls.lookup("__index__")
        if not found:
            return None
        result = interp.call_dunder(value, "__index__", ())
        if not isinstance(result, int):
            raise _error(
                "TypeError",
                f"{value.cls.name}.__index__() must return an int, not {interp.type_name(result)}",
            )
        return int(result)
    method = getattr(type(value), "__index__", None)
    if method is None:
        return None
    result = method(value)
    if not isinstance(result, int):
        raise _error(
            "TypeError",
            f"{interp.type_name(value)}.__index__() must return an int, "
            f"not {interp.type_name(result)}",
        )
    return int(result)


def _lo_bound(interp: Any, value: Any) -> int:
    index = _as_index(interp, value)
    if index is None:
        raise _error(
            "TypeError", f"'{interp.type_name(value)}' object cannot be interpreted as an integer"
        )
    if not _I64_MIN <= index <= _I64_MAX:
        raise _error("OverflowError", "Python int too large to convert to C ssize_t")
    if index < 0:
        raise _error("ValueError", "lo cannot be negative")
    return index


def _hi_bound(interp: Any, value: Any) -> int:
    if value is None:
        return -1
    index = _as_index(interp, value)
    if index is None:
        raise _error(
            "TypeError", f"argument should be integer or None, not '{interp.type_name(value)}'"
        )
    if not _I64_MIN <= index <= _I64_MAX:
        raise _error(
            "OverflowError", f"cannot fit '{interp.type_name(value)}' into an index-sized integer"
        )
    return index


# -- copy ----------------------------------------------------------------------------------------


def build_copy(interp: Any) -> SandboxModule:
    return module(
        "copy", {"copy": fn("copy", _copy(interp)), "deepcopy": fn("deepcopy", _deepcopy(interp))}
    )


def _copy(interp: Any) -> Any:
    def copy_(value: Any) -> Any:
        copied = _copy_hook(interp, value, "__copy__")
        if copied is not _NO_HOOK:
            return copied
        if isinstance(value, SandboxInstance):
            return SandboxInstance(value.cls, dict(value.attrs))
        if isinstance(value, _Deque):
            return value.copy()
        if isinstance(value, _Counter | _DefaultDict):
            return value.copy()
        if isinstance(value, tuple) and hasattr(type(value), "_fields"):
            return type(value)(*value)
        if isinstance(value, list):
            return list(value)
        if isinstance(value, dict):
            return dict(value)
        if isinstance(value, set):
            return set(value)
        if isinstance(value, SandboxClass | type | NativeClass | NativeFunction):
            return value
        return _copy_shallow(interp, value)

    return copy_


_NO_HOOK = object()


def _copy_hook(interp: Any, value: Any, name: str, args: tuple[Any, ...] = ()) -> Any:
    if not isinstance(value, SandboxInstance):
        return _NO_HOOK
    found, method = value.cls.lookup(name)
    if not found or method is None:
        return _NO_HOOK
    return interp.call(method, (value, *args), {}, None)


def _copy_shallow(interp: Any, value: Any) -> Any:
    if isinstance(value, (tuple, frozenset, str, bytes, int, float, complex, bool, range)):
        return value
    if value is None:
        return None
    if _cannot_copy(interp, value):
        raise _error("TypeError", f"cannot pickle '{interp.type_name(value)}' object")
    return _structural_copy(interp, value, {})


def _cannot_copy(interp: Any, value: Any) -> bool:
    del interp
    if isinstance(value, SandboxGenerator):
        return True
    if isinstance(
        value, NativeFunction | SandboxFunction | BoundMethod | NativeClass | SandboxClass
    ):
        return False
    if isinstance(value, type):
        return False
    return hasattr(type(value), "__next__")


def _deepcopy(interp: Any) -> Any:
    def deepcopy_(value: Any, memo: Any = None) -> Any:
        if memo is None:
            memo = {}
        if not isinstance(memo, dict):
            raise _error(
                "TypeError",
                f"deepcopy() memo must be a dict or None, not {interp.type_name(memo)}",
            )
        return _deep(interp, value, memo)

    return deepcopy_


def _deep(interp: Any, value: Any, memo: dict[Any, Any]) -> Any:
    existing = memo.get(id(value), _NO_HOOK)
    if existing is not _NO_HOOK:
        return existing
    copied = _copy_hook(interp, value, "__deepcopy__", (memo,))
    if copied is not _NO_HOOK:
        return copied
    if isinstance(value, (str, bytes, int, float, complex, bool, range, frozenset)):
        return value
    if value is None:
        return None
    if isinstance(value, SandboxInstance):
        clone = SandboxInstance(value.cls, {})
        memo[id(value)] = clone
        for name, item in value.attrs.items():
            clone.attrs[name] = _deep(interp, item, memo)
        return clone
    if isinstance(value, _Deque):
        clone = value.copy()
        memo[id(value)] = clone
        clone._items = [_deep(interp, item, memo) for item in value._items]
        return clone
    if isinstance(value, _Counter | _DefaultDict):
        clone = value.copy()
        memo[id(value)] = clone
        return _refill(interp, value, clone, memo)
    if isinstance(value, list):
        clone = []
        memo[id(value)] = clone
        clone.extend(_deep(interp, item, memo) for item in value)
        return clone
    if isinstance(value, tuple):
        items = [_deep(interp, item, memo) for item in value]
        made = tuple(items)
        memo[id(value)] = made
        return made
    if isinstance(value, dict):
        clone = {}
        memo[id(value)] = clone
        for key, item in value.items():
            clone[_deep(interp, key, memo)] = _deep(interp, item, memo)
        return clone
    if isinstance(value, set):
        clone = set()
        memo[id(value)] = clone
        for item in value:
            clone.add(_deep(interp, item, memo))
        return clone
    if _cannot_copy(interp, value):
        raise _error("TypeError", f"cannot pickle '{interp.type_name(value)}' object")
    return _structural_copy(interp, value, memo)


def _refill(interp: Any, value: Any, clone: Any, memo: dict[Any, Any]) -> Any:
    for key, item in dict.items(value):
        dict.__setitem__(clone, _deep(interp, key, memo), _deep(interp, item, memo))
    return clone


def _structural_copy(interp: Any, value: Any, memo: dict[Any, Any]) -> Any:
    cls = type(value)
    if isinstance(value, _Counter | _DefaultDict | _Deque):
        return value.copy()
    if not hasattr(value, "__dict__"):
        return value
    clone = object.__new__(cls)
    memo[id(value)] = clone
    for name, item in vars(value).items():
        setattr(clone, name, item)
    return clone


# -- operator ------------------------------------------------------------------------------------


def build_operator(interp: Any) -> SandboxModule:
    attrs: dict[str, Any] = {
        "abs": fn("abs", _op_abs(interp)),
        "add": fn("add", _op_binary(interp, "Add", "add")),
        "and_": fn("and_", _op_binary(interp, "BitAnd", "and_")),
        "attrgetter": fn("attrgetter", _attrgetter(interp)),
        "call": fn("call", _op_call(interp)),
        "concat": fn("concat", _op_concat(interp, "concat")),
        "contains": fn("contains", _op_contains(interp)),
        "countOf": fn("countOf", _op_count_of(interp)),
        "delitem": fn("delitem", _op_delitem(interp)),
        "eq": fn("eq", _op_compare(interp, "Eq", "eq")),
        "floordiv": fn("floordiv", _op_binary(interp, "FloorDiv", "floordiv")),
        "ge": fn("ge", _op_compare(interp, "GtE", "ge")),
        "getitem": fn("getitem", _op_getitem(interp)),
        "gt": fn("gt", _op_compare(interp, "Gt", "gt")),
        "iadd": fn("iadd", _op_binary(interp, "Add", "iadd")),
        "iand": fn("iand", _op_binary(interp, "BitAnd", "iand")),
        "iconcat": fn("iconcat", _op_concat(interp, "iconcat")),
        "ifloordiv": fn("ifloordiv", _op_binary(interp, "FloorDiv", "ifloordiv")),
        "ilshift": fn("ilshift", _op_binary(interp, "LShift", "ilshift")),
        "imatmul": fn("imatmul", _op_binary(interp, "MatMult", "imatmul")),
        "imod": fn("imod", _op_binary(interp, "Mod", "imod")),
        "imul": fn("imul", _op_binary(interp, "Mult", "imul")),
        "index": fn("index", _op_index(interp)),
        "indexOf": fn("indexOf", _op_index_of(interp)),
        "ior": fn("ior", _op_binary(interp, "BitOr", "ior")),
        "ipow": fn("ipow", _op_binary(interp, "Pow", "ipow")),
        "irshift": fn("irshift", _op_binary(interp, "RShift", "irshift")),
        "is_": fn("is_", _op_is),
        "is_none": fn("is_none", _op_is_none),
        "is_not": fn("is_not", _op_is_not),
        "is_not_none": fn("is_not_none", _op_is_not_none),
        "isub": fn("isub", _op_binary(interp, "Sub", "isub")),
        "itemgetter": fn("itemgetter", _itemgetter(interp)),
        "itruediv": fn("itruediv", _op_binary(interp, "Div", "itruediv")),
        "ixor": fn("ixor", _op_binary(interp, "BitXor", "ixor")),
        "le": fn("le", _op_compare(interp, "LtE", "le")),
        "length_hint": fn("length_hint", _op_length_hint(interp)),
        "lshift": fn("lshift", _op_binary(interp, "LShift", "lshift")),
        "lt": fn("lt", _op_compare(interp, "Lt", "lt")),
        "matmul": fn("matmul", _op_binary(interp, "MatMult", "matmul")),
        "methodcaller": fn("methodcaller", _methodcaller(interp)),
        "mod": fn("mod", _op_binary(interp, "Mod", "mod")),
        "mul": fn("mul", _op_binary(interp, "Mult", "mul")),
        "ne": fn("ne", _op_compare(interp, "NotEq", "ne")),
        "neg": fn("neg", _op_unary(interp, "USub", "neg")),
        "not_": fn("not_", _op_not(interp)),
        "or_": fn("or_", _op_binary(interp, "BitOr", "or_")),
        "pos": fn("pos", _op_unary(interp, "UAdd", "pos")),
        "pow": fn("pow", _op_binary(interp, "Pow", "pow")),
        "rshift": fn("rshift", _op_binary(interp, "RShift", "rshift")),
        "setitem": fn("setitem", _op_setitem(interp)),
        "sub": fn("sub", _op_binary(interp, "Sub", "sub")),
        "truediv": fn("truediv", _op_binary(interp, "Div", "truediv")),
        "truth": fn("truth", _op_truth(interp)),
        "xor": fn("xor", _op_binary(interp, "BitXor", "xor")),
        "inv": fn("inv", _op_unary(interp, "Invert", "inv")),
    }
    attrs["invert"] = attrs["inv"]
    for alias, name in (
        ("__lt__", "lt"),
        ("__le__", "le"),
        ("__eq__", "eq"),
        ("__ne__", "ne"),
        ("__ge__", "ge"),
        ("__gt__", "gt"),
        ("__not__", "not_"),
        ("__abs__", "abs"),
        ("__add__", "add"),
        ("__and__", "and_"),
        ("__call__", "call"),
        ("__floordiv__", "floordiv"),
        ("__index__", "index"),
        ("__inv__", "inv"),
        ("__invert__", "invert"),
        ("__lshift__", "lshift"),
        ("__mod__", "mod"),
        ("__mul__", "mul"),
        ("__matmul__", "matmul"),
        ("__neg__", "neg"),
        ("__or__", "or_"),
        ("__pos__", "pos"),
        ("__pow__", "pow"),
        ("__rshift__", "rshift"),
        ("__sub__", "sub"),
        ("__truediv__", "truediv"),
        ("__xor__", "xor"),
        ("__concat__", "concat"),
        ("__contains__", "contains"),
        ("__delitem__", "delitem"),
        ("__getitem__", "getitem"),
        ("__setitem__", "setitem"),
        ("__iadd__", "iadd"),
        ("__iand__", "iand"),
        ("__iconcat__", "iconcat"),
        ("__ifloordiv__", "ifloordiv"),
        ("__ilshift__", "ilshift"),
        ("__imod__", "imod"),
        ("__imul__", "imul"),
        ("__imatmul__", "imatmul"),
        ("__ior__", "ior"),
        ("__ipow__", "ipow"),
        ("__irshift__", "irshift"),
        ("__isub__", "isub"),
        ("__itruediv__", "itruediv"),
        ("__ixor__", "ixor"),
    ):
        attrs[alias] = attrs[name]
    attrs["__all__"] = [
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
        "is_none",
        "is_not",
        "is_not_none",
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
    attrs["__name__"] = "operator"
    return module("operator", attrs)


def _op_binary(interp: Any, op: str, name: str) -> Any:
    from pymonty.rt.ops import binop

    def binary(a: Any, b: Any) -> Any:
        result = binop(interp, op, a, b)
        return result

    return _named(name, binary)


def _op_compare(interp: Any, op: str, name: str) -> Any:
    from pymonty.rt.ops import compare

    def comparison(a: Any, b: Any) -> Any:
        return compare(interp, op, a, b)

    return _named(name, comparison)


def _op_unary(interp: Any, op: str, name: str) -> Any:
    from pymonty.rt.ops import unary

    def unary_(a: Any) -> Any:
        return unary(interp, op, a)

    return _named(name, unary_)


def _op_not(interp: Any) -> Any:
    from pymonty.rt.ops import truth

    def not_(a: Any) -> bool:
        return not truth(interp, a)

    return not_


def _op_truth(interp: Any) -> Any:
    from pymonty.rt.ops import truth

    def truth_(a: Any) -> bool:
        return bool(truth(interp, a))

    return truth_


def _op_abs(interp: Any) -> Any:
    def abs_(a: Any) -> Any:
        return _absolute(interp, a)

    return abs_


def _absolute(interp: Any, value: Any) -> Any:
    if isinstance(value, SandboxInstance):
        return interp.dunder_or_error(value, "__abs__", ())
    return abs(value)


def _op_concat(interp: Any, name: str) -> Any:
    from pymonty.rt.ops import binop

    def concat(a: Any, b: Any) -> Any:
        if not (isinstance(a, (str, bytes, list, tuple)) or _indexable(a)):
            raise _error("TypeError", f"'{interp.type_name(a)}' object can't be concatenated")
        return binop(interp, "Add", a, b)

    return _named(name, concat)


def _indexable(value: Any) -> bool:
    if isinstance(value, SandboxInstance):
        return value.cls.lookup("__getitem__")[0]
    if isinstance(value, _Deque | _Counter | _DefaultDict):
        return False
    return hasattr(type(value), "__getitem__")


def _op_contains(interp: Any) -> Any:
    from pymonty.rt.ops import contains

    def contains_(a: Any, b: Any) -> bool:
        return contains(interp, b, a)

    return contains_


def _op_count_of(interp: Any) -> Any:
    from pymonty.rt.ops import compare

    def countOf(a: Any, b: Any) -> int:
        count = 0
        iterator = _iter_once(interp, a)
        while True:
            found, item = _step(interp, iterator)
            if not found:
                return count
            if item is b or compare(interp, "Eq", item, b):
                count += 1

    return countOf


def _op_index_of(interp: Any) -> Any:
    from pymonty.rt.ops import compare

    def indexOf(a: Any, b: Any) -> int:
        index = 0
        iterator = _iter_once(interp, a)
        while True:
            found, item = _step(interp, iterator)
            if not found:
                raise _error("ValueError", "sequence.index(x): x not in sequence")
            if item is b or compare(interp, "Eq", item, b):
                return index
            index += 1

    return indexOf


def _op_getitem(interp: Any) -> Any:
    from pymonty.rt.ops import getitem

    def getitem_(a: Any, b: Any) -> Any:
        return getitem(interp, a, b)

    return getitem_


def _op_setitem(interp: Any) -> Any:
    from pymonty.rt.ops import setitem

    def setitem_(a: Any, b: Any, c: Any) -> None:
        setitem(interp, a, b, c)

    return setitem_


def _op_delitem(interp: Any) -> Any:
    from pymonty.rt.ops import delitem

    def delitem_(a: Any, b: Any) -> None:
        delitem(interp, a, b)

    return delitem_


def _op_call(interp: Any) -> Any:
    def call(obj: Any, /, *args: Any, **kwargs: Any) -> Any:
        return interp.call(obj, args, kwargs, None)

    return call


def _op_index(interp: Any) -> Any:
    def index(a: Any) -> int:
        if isinstance(a, int):
            return int(a)
        method = interp.getattr(a, "__index__")
        result = interp.call(method, (), {}, None)
        if not isinstance(result, int):
            raise _error(
                "TypeError",
                f"{interp.type_name(a)}.__index__() must return an int, "
                f"not {interp.type_name(result)}",
            )
        return int(result)

    return index


def _op_length_hint(interp: Any) -> Any:
    def length_hint(obj: Any, default: Any = 0) -> int:
        if not isinstance(default, int):
            raise _error(
                "TypeError",
                f"'{interp.type_name(default)}' object cannot be interpreted as an integer",
            )
        if isinstance(obj, SandboxInstance):
            if obj.cls.lookup("__len__")[0]:
                return int(interp.call_dunder(obj, "__len__", ()))
            if obj.cls.lookup("__length_hint__")[0]:
                value = interp.call_dunder(obj, "__length_hint__", ())
                if not isinstance(value, int):
                    raise _error(
                        "TypeError",
                        f"__length_hint__ must be integer, not {interp.type_name(value)}",
                    )
                if value < 0:
                    raise _error("ValueError", "__length_hint__() should return >= 0")
                return int(value)
            return int(default)
        try:
            return len(obj)
        except TypeError:
            return int(default)

    return length_hint


def _op_is(a: Any, b: Any) -> bool:
    return a is b


def _op_is_not(a: Any, b: Any) -> bool:
    return a is not b


def _op_is_none(a: Any) -> bool:
    return a is None


def _op_is_not_none(a: Any) -> bool:
    return a is not None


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
    def attrgetter_(attr: Any, /, *attrs: Any) -> Any:
        names = (attr, *attrs)
        for name in names:
            if not isinstance(name, str):
                raise _error("TypeError", "attribute name must be a string")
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
    def itemgetter_(item: Any, /, *items: Any) -> Any:
        return _ItemGetter(interp, (item, *items))

    return itemgetter_


def _methodcaller(interp: Any) -> Any:
    def methodcaller_(name: Any, /, *args: Any, **kwargs: Any) -> Any:
        if not isinstance(name, str):
            raise _error("TypeError", "method name must be a string")
        return _MethodCaller(interp, name, args, kwargs)

    return methodcaller_
