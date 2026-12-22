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

    def __getitem__(self, key: Any) -> Any:
        """``Cls[key]``: the class subscription hook, an implicit classmethod on the class."""
        return self.interp.getitem_class(self, key)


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
        try:
            return self._interp.getattr(self, name)
        except MontyExit as exc:
            # Host code that probes an attribute -- ``dict(obj)`` asking for ``keys`` -- has to
            # see a real ``AttributeError`` to fall back to the iterable path.
            if isinstance(exc.value, AttributeError):
                raise AttributeError(str(exc.value)) from None
            raise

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
        bound = self._interp.bind_descriptor(method, self, self.cls)
        return self._interp.call(bound, (), {}, None)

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
        is_async: bool = False,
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
        self.is_async = is_async

    @property
    def __name__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        # CPython names a lambda by its variable, so the type word stays ``function``.
        return f"<function {self.qualname} at {hex(id(self))}>"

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

    __slots__ = (
        "__weakref__",
        "doc",
        "func",
        "module",
        "name",
        "no_receiver",
        "qualname_override",
    )

    #: The name ``type()`` and the attribute errors report for this callable. A host function
    #: handed in through ``external_lookup`` is a plain ``function`` to a snippet, while the
    #: port's own builtins answer ``builtin_function_or_method``; a subclass settles it.
    type_display = "builtin_function_or_method"

    def __init__(
        self,
        name: str,
        func: Any,
        doc: str | None = None,
        no_receiver: bool = False,
        qualname: str | None = None,
    ) -> None:
        self.name = name
        self.func = func
        self.doc = doc
        # A class member with this flag never receives the instance, as CPython's METH_NOARGS
        # builtins do.
        self.no_receiver = no_receiver
        #: The spelling ``__qualname__`` answers when it differs from ``__name__``.
        self.qualname_override = qualname
        #: The module that owns this function, filled in when a module is assembled.
        self.module: str | None = None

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

    __slots__ = ("__weakref__", "cls", "display", "extra", "heap", "interp", "invoke", "name")

    def __init__(
        self,
        name: str,
        cls: type,
        display: str | None = None,
        interp: Any = None,
        invoke: Any = None,
        extra: dict[str, Any] | None = None,
        heap: bool = False,
    ) -> None:
        self.name = name
        self.cls = cls
        self.display = display
        self.interp = interp
        #: CPython's ``tp_name`` carries the module for a static type and the bare qualname for
        #: a type written in Python, which is the name every error message and ``repr`` uses.
        self.heap = heap
        #: What calling the type runs, when the port builds the value itself (``bool``).
        self.invoke = invoke
        #: Members the port supplies ahead of the host type's own (``bytes.fromhex``, which only
        #: takes a bytes-like argument from Python 3.14 on).
        self.extra: dict[str, Any] = extra or {}

    def qualified(self) -> str:
        return self.display or self.name

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """A type object is callable from host code too, e.g. as a ``sort(key=...)`` hook."""
        interp = self.interp
        if interp is None:
            # A builtin type is registered without a session; host code runs inside one.
            from pymonty.rt.interpreter import _CURRENT

            interp = getattr(_CURRENT, "interp", None)
        if interp is None:
            raise TypeError(f"'{self.name}' is not callable")
        return interp.call(self, args, kwargs, None)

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


class TypeObject(NativeFunction):
    """``type`` itself: a builtin function that is also the metaclass of every class.

    A snippet reads a type-object surface off it (``type.__name__``, ``type.__mro__`` and the
    unbound ``type.mro(cls)``), joins it to unions and subscriptions (``type | int``), and calls
    it for both the 1- and 3-argument forms, so it has to be a callable that a snippet sees as a
    class with ``type`` as its own class.
    """

    __slots__ = ("cls", "interp")

    def __init__(self, name: str, func: Any, cls: type, interp: Any = None) -> None:
        NativeFunction.__init__(self, name, func)
        self.cls = cls
        self.interp = interp

    def display_repr(self) -> str:
        return "<class 'type'>"

    def __getitem__(self, key: Any) -> Any:
        from pymonty.rt.typing_rt import subscript_type

        return subscript_type(self.interp, self, key)


def sandbox_type_value(interp: Any, cls: type) -> Any:
    """The object a snippet knows for a host type: its wrapper, ``object`` or ``type``."""
    if cls is object:
        return interp.object_class
    if cls is type:
        return interp.builtins.get("type", cls)
    return interp.native_classes.get(cls, cls)


def _hidden(interp: Any, cls: type) -> bool:
    """A host class a snippet never sees in a class tree: the port's own implementation only.

    A type the sandbox has a wrapper for stays visible, so ``datetime`` keeps ``date`` as its
    base even though both are written as host classes, and an exception class is the value a
    module hands out, so ``decimal.DecimalException`` stays in the tree.
    """
    if cls in interp.native_classes or issubclass(cls, BaseException):
        return False
    return getattr(cls, "__module__", "").startswith("pymonty")


def native_mro(interp: Any, cls: type) -> list[Any]:
    return [
        sandbox_type_value(interp, klass) for klass in cls.__mro__ if not _hidden(interp, klass)
    ]


def native_bases(interp: Any, cls: type) -> tuple[Any, ...]:
    visible: list[Any] = []
    for base in cls.__bases__:
        if _hidden(interp, base):
            visible.extend(native_bases(interp, base))
        else:
            visible.append(sandbox_type_value(interp, base))
    return tuple(visible)


def mro_of(interp: Any, cls: Any) -> list[Any]:
    """``cls.mro()`` for a sandbox class, a native wrapper or a bare host type."""
    if isinstance(cls, SandboxClass):
        return list(cls.mro)
    if isinstance(cls, (NativeClass, TypeObject)):
        return native_mro(interp, cls.cls)
    return native_mro(interp, cls)


def bases_of(interp: Any, cls: Any) -> tuple[Any, ...]:
    if isinstance(cls, SandboxClass):
        return tuple(cls.bases)
    if isinstance(cls, (NativeClass, TypeObject)):
        return native_bases(interp, cls.cls)
    return native_bases(interp, cls)


def bare_type_name(cls: Any) -> str:
    """``__name__``: what a bound ``mro()`` refusal spells before its parentheses."""
    if isinstance(cls, SandboxClass):
        return cls.bare_name()
    if isinstance(cls, NativeClass):
        return cls.name
    if isinstance(cls, TypeObject):
        return cls.name
    return getattr(cls, "__name__", str(cls))


#: The qualified spelling a stdlib class reports, for a message that only holds the host type.
_TYPE_DISPLAYS: dict[type, str] = {}


def register_type_display(cls: type, display: str) -> None:
    """Record the name ``repr()`` gives a stdlib host class, e.g. ``datetime.date``."""
    _TYPE_DISPLAYS[cls] = display


def type_display(cls: Any) -> str:
    """CPython's ``tp_name`` for a class: bare under ``builtins``, dotted for a module's type."""
    if isinstance(cls, SandboxClass):
        return cls.bare_name()
    if isinstance(cls, NativeClass):
        return cls.qualified()
    if isinstance(cls, TypeObject):
        return cls.name
    if isinstance(cls, type) and cls in _TYPE_DISPLAYS:
        return _TYPE_DISPLAYS[cls]
    module = getattr(cls, "__module__", "") or ""
    qualname = getattr(cls, "__qualname__", "") or bare_type_name(cls)
    if module in ("", "builtins") or module.startswith("pymonty"):
        return qualname
    return f"{module}.{qualname}"


def type_attribute_error(cls: Any, name: str) -> MontyExit:
    """A missing type-object attribute names the class, never the metaclass."""
    return MontyExit(
        EXCEPTION_CLASSES["AttributeError"](
            f"type object '{type_display(cls)}' has no attribute '{name}'"
        )
    )


def bound_mro(interp: Any, cls: Any) -> NativeFunction:
    """``Cls.mro()``: CPython's no-argument form, named for the class it was read off."""

    def mro(*args: Any) -> list[Any]:
        if args:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{bare_type_name(cls)}.mro() takes no arguments ({len(args)} given)"
                )
            )
        return mro_of(interp, cls)

    return NativeFunction("mro", mro)


def unbound_mro(interp: Any) -> NativeFunction:
    """``type.mro(cls)``: the unbound descriptor and its refusals, in CPython's order."""

    def mro(*args: Any, **kwargs: Any) -> list[Any]:
        if not args:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("unbound method type.mro() needs an argument")
            )
        if not isinstance(args[0], SandboxClass | NativeClass | TypeObject | type):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    "descriptor 'mro' for 'type' objects doesn't apply to a "
                    f"'{interp.type_name(args[0])}' object"
                )
            )
        if kwargs:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("type.mro() takes no keyword arguments")
            )
        if len(args) > 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"mro() takes exactly one argument ({len(args)} given)"
                )
            )
        return mro_of(interp, args[0])

    return NativeFunction("mro", mro)


def type_object_member(interp: Any, cls: Any, name: str) -> tuple[bool, Any]:
    """The members every type object answers itself: ``mro``, ``__mro__`` and ``__bases__``."""
    if name == "mro":
        if cls is interp.builtins.get("type"):
            return True, unbound_mro(interp)
        return True, bound_mro(interp, cls)
    if name == "__mro__":
        return True, tuple(mro_of(interp, cls))
    if name in ("__bases__", "__base__"):
        bases = bases_of(interp, cls)
        return True, bases if name == "__bases__" else (bases[0] if bases else None)
    return False, None


class SuperProxy(SandboxInstance):
    """The object ``super()`` returns: an instance of ``super`` that reads along the MRO.

    CPython's proxy is an instance of the ``super`` type, so ``type(proxy) is super``,
    ``isinstance(proxy, super)`` and ``proxy.__class__`` all come from the ordinary instance
    path. Its own attributes (``__thisclass__``, ``__self__``, ``__self_class__``) are properties
    of that type reading the slots below, and every other read falls to the type's
    ``__getattr__``, which asks :meth:`~pymonty.rt.interpreter.Interpreter.getattr_super` for the
    receiver's MRO.

    An unbound proxy (``super(Foo)``) has no receiver: its MRO search is empty, so only those
    three attributes answer, as CPython's does.
    """

    __slots__ = ("interp", "obj", "objtype", "owner")

    def __init__(
        self, owner: SandboxClass, obj: Any, objtype: SandboxClass | _UnboundMro, interp: Any
    ) -> None:
        # Instance attributes route through the interpreter, so the proxy's own fields are
        # written directly: ``interp`` is not reachable until ``cls`` is set.
        object.__setattr__(self, "owner", owner)
        object.__setattr__(self, "obj", obj)
        object.__setattr__(self, "objtype", objtype)
        object.__setattr__(self, "interp", interp)
        SandboxInstance.__init__(self, interp.builtins["super"])

    def __setattr__(self, name: str, value: Any) -> None:
        # The proxy's own fields are slots; ``copy.deepcopy`` rebuilds a proxy by writing them.
        if name in ("attrs", "cls", "interp", "obj", "objtype", "owner"):
            object.__setattr__(self, name, value)
            return
        SandboxInstance.__setattr__(self, name, value)

    def __repr__(self) -> str:
        return super_repr(self)


def super_repr(proxy: SuperProxy) -> str:
    owner = bare_type_name(proxy.owner)
    if not isinstance(proxy.objtype, _UnboundMro):
        return f"<super: <class {owner!r}>, <{bare_type_name(proxy.objtype)} object>>"
    # An unbound proxy has no receiver, which CPython spells ``NULL``.
    return f"<super: <class {owner!r}>, NULL>"


class _UnboundMro:
    """The MRO an unbound ``super(cls)`` searches: none, as CPython's does."""

    __slots__ = ()
    mro: tuple[()] = ()


class _SuperInit:
    """``super.__init__``: the no-op construction member that ``__new__`` has already satisfied.

    ``__new__`` builds the proxy, so ``instantiate`` then calls this member with the constructor's
    own arguments and there is nothing left to do. Reading ``super().__init__`` on a proxy means
    the receiver's MRO method instead, which :meth:`Interpreter.getattr` routes to
    :meth:`Interpreter.getattr_super`.
    """

    __slots__ = ()

    def __call__(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs


def make_super_type(interp: Any) -> SandboxClass:
    """``super`` as a type object: its ``__new__`` builds a proxy, which is an instance of it.

    ``super`` is a real type in CPython, so ``type(super()) is super``, ``isinstance(super(),
    super)`` and ``repr(super)`` all have to see a class rather than a function.
    """

    def new(cls: Any, *args: Any, **kwargs: Any) -> Any:
        del cls
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("super() takes no keyword arguments"))
        return build_super(interp, args)

    def getattr_(proxy: Any, name: str) -> Any:
        return interp.getattr_super(proxy, name)

    def repr_(proxy: Any) -> str:
        return super_repr(proxy)

    return SandboxClass(
        "super",
        "super",
        (interp.object_class,),
        {
            "__getattr__": NativeFunction("__getattr__", getattr_),
            "__init__": _SuperInit(),
            "__new__": NativeFunction("__new__", new),
            "__repr__": NativeFunction("__repr__", repr_),
            # Properties, not instance attributes: a deep copy rebuilds the slots, and the
            # three reads must follow the copied receiver rather than a stale snapshot.
            "__self__": property(lambda proxy: proxy.obj),
            "__self_class__": property(lambda proxy: None if proxy.obj is None else proxy.objtype),
            "__thisclass__": property(lambda proxy: proxy.owner),
        },
        interp,
    )


def build_super(interp: Any, args: tuple[Any, ...]) -> SuperProxy:
    """``super()``, ``super(type)`` and ``super(type, obj)``, with CPython's argument rules."""
    if len(args) > 2:
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"super() expected at most 2 arguments, got {len(args)}"
            )
        )
    if args:
        owner: Any = args[0]
        receiver: Any = args[1] if len(args) == 2 else None
    else:
        owner, receiver = _implicit_super_arguments(interp)
    if not _is_type_object(owner):
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"super() argument 1 must be a type, not {interp.type_name(owner)}"
            )
        )
    if receiver is None:
        return SuperProxy(owner, None, _UnboundMro(), interp)
    objtype = _receiver_type(receiver)
    if objtype is None or not _subclass_of(objtype, owner):
        # CPython checks the receiver against the class the proxy starts from.
        kind = "type" if _is_type_object(receiver) else "instance of"
        named = bare_type_name(receiver) if kind == "type" else interp.type_name(receiver)
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"super(type, obj): obj ({kind} {named}) is not an instance "
                f"or subtype of type ({bare_type_name(owner)})."
            )
        )
    return SuperProxy(owner, receiver, objtype, interp)


def _is_type_object(value: Any) -> bool:
    """What ``super`` accepts first: a sandbox class, a native type or the ``type`` builtin."""
    return isinstance(value, SandboxClass | NativeClass | TypeObject | type)


def _receiver_type(receiver: Any) -> Any:
    """The type ``super`` walks for a receiver: the class itself, or a value's own type."""
    if isinstance(receiver, SandboxClass | NativeClass | TypeObject):
        return receiver
    if isinstance(receiver, SandboxInstance):
        return receiver.cls
    return type(receiver)


def _host_type(cls: Any) -> type:
    if isinstance(cls, NativeClass | TypeObject):
        return cls.cls
    return cls


def _subclass_of(cls: Any, owner: Any) -> bool:
    if isinstance(cls, SandboxClass) and isinstance(owner, SandboxClass):
        return any(klass is owner for klass in cls.mro)
    try:
        return issubclass(_host_type(cls), _host_type(owner))
    except TypeError:
        return False


def _implicit_super_arguments(interp: Any) -> tuple[Any, Any]:
    """The zero-argument form: the receiver from the current frame, the class from its method.

    CPython reads the first positional argument of the *running* function and the ``__class__``
    cell of the class body it was defined in. Monty reaches the same two values through the
    frame chain, so a nested function's ``super()`` finds the class of the method above it while
    still binding to the nested function's own first argument, and a rebound ``self`` is what
    the lookup sees.
    """
    frame = interp.current_frame
    if frame is None:
        raise MontyExit(EXCEPTION_CLASSES["RuntimeError"]("super(): no arguments"))
    receiver = _first_positional(frame)
    if receiver is _NO_ARGUMENT:
        raise MontyExit(EXCEPTION_CLASSES["RuntimeError"]("super(): no arguments"))
    if receiver is _DELETED_ARGUMENT:
        raise MontyExit(EXCEPTION_CLASSES["RuntimeError"]("super(): arg[0] deleted"))
    if "__class__" in _scope_locals(frame):
        # A function that binds ``__class__`` itself leaves the class body's cell behind.
        raise MontyExit(EXCEPTION_CLASSES["RuntimeError"]("super(): __class__ cell not found"))
    owner = _class_cell(frame)
    if owner is _EMPTY_CELL:
        raise MontyExit(EXCEPTION_CLASSES["RuntimeError"]("super(): empty __class__ cell"))
    if owner is None:
        raise MontyExit(EXCEPTION_CLASSES["RuntimeError"]("super(): __class__ cell not found"))
    if not _is_type_object(owner):
        raise MontyExit(
            EXCEPTION_CLASSES["RuntimeError"](
                f"super(): __class__ is not a type ({interp.type_name(owner)})"
            )
        )
    return owner, receiver


_NO_ARGUMENT = object()
_DELETED_ARGUMENT = object()
_EMPTY_CELL = object()


def _first_positional(frame: Any) -> Any:
    """The current value of the running function's first positional parameter.

    ``*args`` is not one: CPython's ``super()`` reads the first positional *parameter*, so a
    function declared with only varargs has no receiver at all.
    """
    node = getattr(frame.scope, "node", None)
    args = node.get("args") if node is not None else None
    if not args:
        return _NO_ARGUMENT
    names = [param["arg"] for field in ("posonlyargs", "args") for param in args.get(field) or ()]
    if not names:
        return _NO_ARGUMENT
    return frame.locals.get(names[0], _DELETED_ARGUMENT)


def _scope_locals(frame: Any) -> frozenset[str]:
    scope = getattr(frame, "scope", None)
    return scope.locals if scope is not None else frozenset()


def _class_cell(frame: Any) -> Any:
    """The class ``super()`` starts from: the body's, or a closure's own ``__class__`` value."""
    current = frame
    while current is not None:
        if current.owner_class is not None:
            return current.owner_class
        if "__class__" in _scope_locals(current):
            return current.locals.get("__class__", _EMPTY_CELL)
        current = current.parent
    return None


def _enclosing_class(frame: Any) -> Any:
    """The nearest frame defined in a class body's scope: CPython's ``__class__`` cell."""
    current = frame
    while current is not None:
        if current.owner_class is not None:
            return current.owner_class
        current = current.parent
    return None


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
    mros: list[list[Any]] = []
    mros_seen: list[Any] = []
    for base in bases:
        if not isinstance(base, SandboxClass):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"Monty does not support subclassing {base!r}: classes can only inherit from "
                    "classes defined in Python, object and type"
                )
            )
        if any(base is earlier for earlier in mros_seen):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"duplicate base class {base.bare_name()}")
            )
        mros_seen.append(base)
        mros.append(list(base.mro))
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
            # CPython names the heads it could not order, which is the bases left in conflict.
            blocked = ", ".join(klass.bare_name() for klass in _unique(candidates))
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"Cannot create a consistent method resolution order (MRO) for bases {blocked}"
                )
            )
        result.append(candidate)
        for seq in sequence:
            if seq and seq[0] is candidate:
                seq.pop(0)
    return tuple(result)


def _unique(classes: list[Any]) -> list[Any]:
    seen: list[Any] = []
    for klass in classes:
        if not any(klass is other for other in seen):
            seen.append(klass)
    return seen


class ObjectClass(SandboxClass):
    """The ``object`` class every sandbox class descends from."""

    def __init__(self) -> None:
        super().__init__("object", "object", (), {}, None)
        self.mro = (self,)
        self.namespace["__module__"] = "builtins"


def make_object_class() -> ObjectClass:
    return ObjectClass()
