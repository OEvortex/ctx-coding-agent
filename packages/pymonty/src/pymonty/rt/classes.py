"""The sandbox value model: classes, instances, functions, bound methods and ``super``.

Primitive values are host objects (an ``int`` is an ``int``); what needs modelling is everything
the snippet can *define*. A sandbox class is a :class:`SandboxClass` holding the class-body
namespace and a C3 MRO; its instances keep their attributes in a plain dict and delegate every
dunder back to the interpreter, so behaviour is identical whether the operation came from an
expression, a builtin or host code calling into a value (``sorted()``, ``str.format``, ``repr`` of
a container, ...).
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit


def _native_protocol(method: Any) -> Any:
    """Let a sandbox exception surface as its native value when host code drives a protocol.

    Host consumers (``list()``, ``len()``, ``sorted()``, ``str.format``) drive these dunders
    directly, and they can only see Python exceptions: a sandbox ``ValueError`` reaches them as
    ``ValueError``, exactly as it would from a CPython object.
    """

    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return method(self, *args, **kwargs)
        except MontyExit as exc:
            raise exc.value from None

    wrapper.__name__ = method.__name__
    return wrapper


class SandboxClass:
    """A class defined by sandbox code."""

    __slots__ = (
        "__weakref__",
        "bases",
        "dataclass_fields",
        "dataclass_params",
        "interp",
        "is_dataclass",
        "mro",
        "name",
        "namespace",
        "qualname",
    )

    def __init__(
        self,
        name: str,
        qualname: str,
        bases: tuple[Any, ...],
        namespace: dict[str, Any],
        interp: Any,
    ) -> None:
        self.name = name
        self.qualname = qualname
        self.bases = bases
        self.namespace = namespace
        self.interp = interp
        self.mro = (self, *_linearise(name, bases))
        self.is_dataclass = False
        self.dataclass_params: dict[str, Any] = {}
        self.dataclass_fields: list[Any] = []

    def bare_name(self) -> str:
        """``__name__``: the class's own name, without the module a display name carries.

        A class may be registered under a qualified name (``_csv.Dialect``) so its ``repr`` and
        its error messages match CPython's C types, while ``Dialect.__name__`` still reads bare.
        """
        return self.name.rsplit(".", 1)[-1]

    def lookup(self, name: str) -> tuple[bool, Any]:
        """Find ``name`` in this class's MRO: ``(found, value)``."""
        for klass in self.mro:
            namespace = klass.namespace
            if name in namespace:
                return True, namespace[name]
        return False, None

    def attr(self, name: str) -> Any:
        value = self.lookup(name)
        if value[0]:
            return value[1]
        raise AttributeError(name)

    def __repr__(self) -> str:
        return f"<class '{self.name}'>"

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.interp.instantiate(self, args, kwargs)

    def __or__(self, other: Any) -> Any:
        from pymonty.rt.typing_rt import union_or

        return union_or(self, other)

    def __ror__(self, other: Any) -> Any:
        from pymonty.rt.typing_rt import union_or

        return union_or(self, other, reflected=True)


class SandboxInstance:
    """An instance of a sandbox class; holds ``__dict__``-style attributes."""

    __slots__ = ("__weakref__", "attrs", "cls")

    def __init__(self, cls: SandboxClass, attrs: dict[str, Any] | None = None) -> None:
        self.cls = cls
        self.attrs = attrs if attrs is not None else {}

    @property
    def _interp(self) -> Any:
        return self.cls.interp

    def __getattr__(self, name: str) -> Any:
        if name in ("cls", "attrs") or (name.startswith("__") and name.endswith("__")):
            raise AttributeError(name)
        return self._interp.getattr(self, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("cls", "attrs"):
            object.__setattr__(self, name, value)
            return
        self._interp.setattr(self, name, value)

    def __delattr__(self, name: str) -> None:
        self._interp.delattr(self, name)

    @_native_protocol
    def __repr__(self) -> str:
        return self._interp.repr_value(self)

    @_native_protocol
    def __str__(self) -> str:
        return self._interp.str_value(self)

    @_native_protocol
    def __format__(self, spec: str) -> str:
        return self._interp.format_value(self, spec)

    @_native_protocol
    def __bool__(self) -> bool:
        return self._interp.truth(self)

    @_native_protocol
    def __len__(self) -> int:
        return self._interp.length(self)

    @_native_protocol
    def __iter__(self) -> Any:
        return self._interp.host_iterator(self)

    @_native_protocol
    def __next__(self) -> Any:
        found, method = self.cls.lookup("__next__")
        if not found:
            raise TypeError(f"'{self.cls.name}' object is not an iterator")
        return self._interp.call(method, (self,), {}, None)

    @_native_protocol
    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._interp.call(self, args, kwargs, None)

    @_native_protocol
    def __getitem__(self, key: Any) -> Any:
        found, method = self.cls.lookup("__getitem__")
        if not found:
            raise TypeError(f"'{self.cls.name}' object is not subscriptable")
        return self._interp.call(method, (self, key), {}, None)

    @_native_protocol
    def __setitem__(self, key: Any, value: Any) -> None:
        found, method = self.cls.lookup("__setitem__")
        if not found:
            raise TypeError(f"'{self.cls.name}' object does not support item assignment")
        self._interp.call(method, (self, key, value), {}, None)

    @_native_protocol
    def __eq__(self, other: object) -> bool:
        return self._interp.rich_eq(self, other)

    @_native_protocol
    def __ne__(self, other: object) -> bool:
        return self._interp.rich_ne(self, other)

    @_native_protocol
    def __lt__(self, other: object) -> bool:
        return self._interp.rich_order(self, other, "__lt__")

    @_native_protocol
    def __le__(self, other: object) -> bool:
        return self._interp.rich_order(self, other, "__le__")

    @_native_protocol
    def __gt__(self, other: object) -> bool:
        return self._interp.rich_order(self, other, "__gt__")

    @_native_protocol
    def __ge__(self, other: object) -> bool:
        return self._interp.rich_order(self, other, "__ge__")

    @_native_protocol
    def __hash__(self) -> int:
        return self._interp.hash_of(self)

    @_native_protocol
    def __int__(self) -> int:
        return self._interp.int_of(self)

    @_native_protocol
    def __float__(self) -> float:
        return self._interp.float_of(self)

    @_native_protocol
    def __index__(self) -> int:
        return self._interp.index_of(self)

    @_native_protocol
    def __abs__(self) -> Any:
        return self._interp.dunder_or_error(self, "__abs__", ())

    @_native_protocol
    def __round__(self, ndigits: Any = None) -> Any:
        return self._interp.dunder_or_error(
            self, "__round__", () if ndigits is None else (ndigits,)
        )


class SandboxFunction:
    """A function (or lambda) defined by sandbox code, with its closure and defaults."""

    __slots__ = (
        "__weakref__",
        "annotations",
        "attrs",
        "defaults",
        "doc",
        "globals",
        "interp",
        "is_async",
        "is_generator",
        "is_lambda",
        "kwdefaults",
        "name",
        "node",
        "owner_class",
        "parent_frame",
        "qualname",
        "scope",
    )

    def __init__(
        self,
        name: str,
        qualname: str,
        node: Any,
        scope: Any,
        parent_frame: Any,
        interp: Any,
        *,
        is_lambda: bool = False,
        is_generator: bool = False,
    ) -> None:
        self.name = name
        self.qualname = qualname
        self.node = node
        self.scope = scope
        self.parent_frame = parent_frame
        self.interp = interp
        self.defaults: tuple[Any, ...] = ()
        self.kwdefaults: dict[str, Any] = {}
        self.annotations: Any = {}
        self.owner_class: Any = None
        self.attrs: dict[str, Any] = {}
        self.doc: str | None = None
        self.is_lambda = is_lambda
        self.is_generator = is_generator
        self.is_async = False

    @property
    def __name__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        kind = "lambda" if self.is_lambda else "function"
        return f"<{kind} {self.qualname} at {hex(id(self))}>"

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.interp.call(self, args, kwargs, None)


class BoundMethod:
    """A sandbox function bound to its receiver (or to the class, for ``classmethod``)."""

    __slots__ = ("__weakref__", "func", "interp", "self_obj")

    def __init__(self, func: Any, self_obj: Any, interp: Any) -> None:
        self.func = func
        self.self_obj = self_obj
        self.interp = interp

    @property
    def __name__(self) -> str:
        return getattr(self.func, "__name__", "<method>")

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.interp.call(self, args, kwargs, None)

    def __repr__(self) -> str:
        return f"<bound method {getattr(self.func, 'qualname', '<method>')}>"


class NativeFunction:
    """A host callable exposed to the sandbox under a Monty-visible name."""

    __slots__ = ("__weakref__", "doc", "func", "name")

    def __init__(self, name: str, func: Any, doc: str | None = None) -> None:
        self.name = name
        self.func = func
        self.doc = doc

    def display_repr(self) -> str:
        """How ``repr()`` spells this callable; module functions override it."""
        return f"<built-in function {self.name}>"

    @property
    def __name__(self) -> str:
        return self.name

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.func(*args, **kwargs)

    def __repr__(self) -> str:
        return self.display_repr()


class BoundNativeCall:
    """A module function taken off an instance, so ``self`` is passed as the first argument."""

    __slots__ = ("func", "self_obj")

    def __init__(self, func: Any, self_obj: Any) -> None:
        self.func = func
        self.self_obj = self_obj

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self.func(self.self_obj, *args, **kwargs)


class ModuleFunction(NativeFunction):
    """A reimplemented module's function; CPython's pure-Python modules repr these as functions."""

    __slots__ = ()

    def display_repr(self) -> str:
        return f"<function {self.name} at {hex(id(self))}>"


class NativeClass:
    """A host type exposed to the sandbox, with a Monty-shaped ``repr``.

    ``name`` is the bare name ``__name__`` reports; ``display`` is the qualified spelling CPython
    gives the type (``collections.deque``, ``_io.StringIO``), which ``repr(type(x))`` and the
    type-naming error messages use. A module's builder fills ``display`` in.
    """

    __slots__ = ("__weakref__", "cls", "display", "interp", "name")

    def __init__(
        self, name: str, cls: type, display: str | None = None, interp: Any = None
    ) -> None:
        self.name = name
        self.cls = cls
        self.display = display
        self.interp = interp

    def qualified(self) -> str:
        return self.display or self.name

    def __repr__(self) -> str:
        return f"<class '{self.qualified()}'>"

    @property
    def __name__(self) -> str:
        return self.name

    def __getitem__(self, key: Any, /) -> Any:
        # ``list[int]`` and friends build a ``types.GenericAlias``; the reference parameterizes
        # only the types ``typing.md`` lists and refuses the rest with CPython's message.
        from pymonty.rt.typing_rt import subscript_type

        return subscript_type(self.interp, self, key)

    def __or__(self, other: Any) -> Any:
        from pymonty.rt.typing_rt import union_or

        return union_or(self, other)

    def __ror__(self, other: Any) -> Any:
        from pymonty.rt.typing_rt import union_or

        return union_or(self, other, reflected=True)


class SuperProxy:
    """The object ``super()`` returns: attribute lookup continues along the MRO after ``owner``."""

    __slots__ = ("__weakref__", "interp", "obj", "objtype", "owner")

    def __init__(self, owner: SandboxClass, obj: Any, objtype: SandboxClass, interp: Any) -> None:
        self.owner = owner
        self.obj = obj
        self.objtype = objtype
        self.interp = interp

    def __repr__(self) -> str:
        return f"<super: <class {self.owner.name!r}>, <{self.objtype.name} object>>"


class Field:
    """The marker ``dataclasses.field()`` returns; the decorator turns it into a default."""

    __slots__ = ("default", "default_factory", "has_default")

    def __init__(
        self, default: Any = None, default_factory: Any = None, has_default: bool = False
    ) -> None:
        self.default = default
        self.default_factory = default_factory
        self.has_default = has_default

    def __repr__(self) -> str:
        return "<dataclasses.field>"

    def __call__(self) -> Any:  # pragma: no cover - defensive: a Field is not callable in CPython
        raise TypeError("'Field' object is not callable")


def _linearise(name: str, bases: tuple[Any, ...]) -> tuple[Any, ...]:
    """CPython's C3 linearisation over sandbox classes."""
    mros = []
    for base in bases:
        if isinstance(base, SandboxClass):
            mros.append(list(base.mro))
        else:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"Monty does not support subclassing {base!r}: classes can only inherit from "
                    "classes defined in Python, object and type"
                )
            )
    sequence = [list(bases), *mros]
    result: list[Any] = []
    while True:
        candidates = [seq[0] for seq in sequence if seq]
        if not candidates:
            break
        for candidate in candidates:
            if not any(candidate in seq[1:] for seq in sequence):
                break
        else:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"Cannot create a consistent method resolution order (MRO) for bases {name}"
                )
            )
        result.append(candidate)
        for seq in sequence:
            if seq and seq[0] is candidate:
                seq.pop(0)
    return tuple(result)


class ObjectClass(SandboxClass):
    """The ``object`` class every sandbox class descends from."""

    def __init__(self) -> None:
        super().__init__("object", "object", (), {}, None)
        self.mro = (self,)


def make_object_class() -> ObjectClass:
    return ObjectClass()
