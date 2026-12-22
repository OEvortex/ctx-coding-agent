"""The sandbox namespace: the builtins an LLM-written snippet may assume.

Functions that merely forward to the host (``len``, ``sorted``, ``abs``, ...) are the host's own,
so their results and error messages match CPython. The wrappers here exist only where the sandbox
needs to own the behaviour: class machinery (``type``, ``super``, ``isinstance``), printing through
the session's sink, and the handful of builtins whose arguments may be sandbox values with dunders
to dispatch.
``enumerate``, ``zip`` and ``reversed`` are eager and return lists, as Monty documents in
``builtins.md``. Arity and argument-type messages are CPython's own wording, because the reference
Monty's ``Error::TypeError`` text is what a model most often sees.
"""

from __future__ import annotations

import builtins as _host_builtins
from types import BuiltinMethodType, MethodType, MethodWrapperType
from typing import Any

from sandbox.rt.classes import (
    BoundMethod,
    NativeClass,
    NativeFunction,
    SandboxClass,
    SandboxFunction,
    SandboxInstance,
    SuperProxy,
    TypeObject,
    make_super_type,
)
from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from sandbox.rt.externals import HostFunction
from sandbox.rt.generators import SandboxGenerator
from sandbox.rt.ops import _NOT_IMPLEMENTED as _NOT_IMPLEMENTED_DUNDER

#: ``type(obj.method)`` reports ``function``, as Monty documents (there is no ``method`` type).
_FUNCTION_TYPE = NativeClass("function", SandboxFunction)


class _GeneratorProtocol:
    """The members the ``generator`` type object answers, for either generator this port builds.

    A generator function returns a ``SandboxGenerator`` and a generator expression a
    ``_GeneratedExpression``; both are one type to a snippet, so a member read off the type
    dispatches back to the value's own method.
    """

    __slots__ = ()

    def __iter__(self) -> Any:
        return self

    def __next__(self) -> Any:
        return type(self).__next__(self)


#: A generator is its own type for ``type(g).__name__``, as in CPython.
_GENERATOR_TYPE = NativeClass("generator", _GeneratorProtocol)

#: ``type(len)`` is ``builtin_function_or_method`` in CPython, whatever host class wraps it.
_BUILTIN_FUNCTION_TYPE = NativeClass("builtin_function_or_method", NativeFunction)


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
    builtins["bool"] = NativeClass("bool", bool, invoke=_bool(interp))
    builtins["bytes"] = NativeClass(
        "bytes", bytes, extra={"fromhex": NativeFunction("fromhex", _bytes_fromhex())}
    )

    # -- exceptions
    for name, cls in EXCEPTION_CLASSES.items():
        builtins.setdefault(name, cls)

    # -- constants
    builtins["NotImplemented"] = NotImplemented
    builtins["Ellipsis"] = Ellipsis
    builtins["__debug__"] = True

    # -- introspection and class machinery
    builtins["type"] = TypeObject("type", _type(interp), type, interp)
    builtins["super"] = make_super_type(interp)
    builtins["isinstance"] = NativeFunction("isinstance", _isinstance(interp))
    builtins["issubclass"] = NativeFunction("issubclass", _issubclass(interp))
    builtins["getattr"] = NativeFunction("getattr", _getattr(interp))
    builtins["setattr"] = NativeFunction("setattr", _setattr(interp))
    builtins["hasattr"] = NativeFunction("hasattr", _hasattr(interp))
    builtins["delattr"] = NativeFunction("delattr", _delattr(interp))
    builtins["callable"] = NativeFunction("callable", _callable(interp))
    builtins["repr"] = NativeFunction("repr", _repr(interp))
    builtins["hash"] = NativeFunction("hash", _hash(interp))
    builtins["id"] = NativeFunction("id", id)
    builtins["len"] = NativeFunction("len", _len(interp))
    builtins["iter"] = NativeFunction("iter", _iter(interp))
    builtins["next"] = NativeFunction("next", _next(interp))
    builtins["format"] = NativeFunction("format", _format(interp))
    builtins["locals"] = NativeFunction("locals", _locals(interp), no_receiver=True)
    builtins["eval"] = NativeFunction("eval", _eval_exec(interp, "eval"))
    builtins["exec"] = NativeFunction("exec", _eval_exec(interp, "exec"))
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
    builtins["map"] = _iterator_type(interp, "map", _map_argument())
    builtins["filter"] = _iterator_type(interp, "filter", _filter_argument())
    builtins["reversed"] = NativeFunction("reversed", _reversed(interp))
    builtins["all"] = NativeFunction("all", _all(interp))
    builtins["any"] = NativeFunction("any", _any(interp))

    builtins["divmod"] = NativeFunction("divmod", _divmod(interp))
    builtins["pow"] = NativeFunction("pow", _pow(interp))
    for name in ("abs", "chr", "ord", "bin", "oct", "hex"):
        builtins[name] = NativeFunction(name, getattr(_host_builtins, name))
    builtins["round"] = NativeFunction("round", _round())

    builtins["open"] = NativeFunction("open", _open(interp))
    return builtins


def _iterator_type(interp: Any, name: str, binding: Any) -> SandboxClass:
    """``map`` and ``filter`` as type objects whose ``__new__`` builds the lazy iterator.

    Both are types in CPython (``type(map(f, xs)) is map``), so the name has to hold a class
    rather than a function. Building in ``__new__`` keeps construction in one place: the
    iterator is not a ``SandboxInstance``, so ``instantiate`` returns it as it stands.
    """

    def new(cls: Any, *args: Any, **kwargs: Any) -> Any:
        del cls
        return binding(interp, args, kwargs)

    def iterate(iterator: Any) -> Any:
        return iterator

    def advance(iterator: Any) -> Any:
        try:
            return next(_unwrap(iterator))
        except StopIteration as stop:
            raise MontyExit(stop) from None

    return SandboxClass(
        name,
        name,
        (interp.object_class,),
        {
            "__module__": "builtins",
            "__new__": NativeFunction("__new__", new),
            # The iterator members read off the type itself: ``map.__iter__(instance)``.
            "__iter__": NativeFunction("__iter__", iterate),
            "__next__": NativeFunction("__next__", advance),
        },
        interp,
    )


def _is_sandbox(interp: Any, value: Any) -> bool:
    from sandbox.rt.ops import _is_instance

    return _is_instance(interp, value)


def _divmod(interp: Any) -> Any:
    """``divmod``: dispatch ``__divmod__``/``__rdivmod__`` the way CPython does."""

    def divmod_(*args: Any) -> Any:
        if len(args) != 2:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"divmod expected 2 arguments, got {len(args)}")
            )
        left, right = args
        if _is_sandbox(interp, left):
            result = interp.call_dunder(left, "__divmod__", (right,))
            if result is not _NOT_IMPLEMENTED_DUNDER:
                return result
        if _is_sandbox(interp, right):
            result = interp.call_dunder(right, "__rdivmod__", (left,))
            if result is not _NOT_IMPLEMENTED_DUNDER:
                return result
        try:
            return divmod(left, right)
        except MontyExit:
            raise
        except Exception as exc:
            raise interp.fail(exc) from None

    return divmod_


def _pow(interp: Any) -> Any:
    """``pow``: two arguments dispatch ``__pow__``; three pass the modulus to the same dunder.

    The modular form is integer-only, and its refusals come in CPython's order: a float anywhere
    rejects the modulus, any other non-integer is an unsupported operand, and only then is a zero
    modulus a ``ValueError``.
    """

    def pow_(*args: Any, **kwargs: Any) -> Any:
        if kwargs:
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    "pow() does not yet support keyword arguments"
                )
            )
        if len(args) > 3:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"pow() takes at most 3 arguments ({len(args)} given)"
                )
            )
        if len(args) < 2:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"pow() missing required argument '{'base' if not args else 'exp'}' "
                    f"(pos {1 if not args else 2})"
                )
            )
        base, exponent = args[0], args[1]
        if len(args) == 2 or args[2] is None:
            from sandbox.rt.ops import binop

            return binop(interp, "Pow", base, exponent)
        modulus = args[2]
        from sandbox.rt.ops import NOT_IMPLEMENTED, ternary_pow

        result = ternary_pow(interp, base, exponent, modulus)
        if result is not NOT_IMPLEMENTED:
            return result
        for value in (base, exponent, modulus):
            if isinstance(value, float):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        "pow() 3rd argument not allowed unless all arguments are integers"
                    )
                )
        if not all(isinstance(value, int) for value in (base, exponent, modulus)):
            names = ", ".join(repr(interp.type_name(value)) for value in (base, exponent, modulus))
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"unsupported operand type(s) for ** or pow(): {names}"
                )
            )
        if modulus == 0:
            raise MontyExit(EXCEPTION_CLASSES["ValueError"]("pow() 3rd argument cannot be 0"))
        try:
            return _host_builtins.pow(base, exponent, modulus)
        except MontyExit:
            raise
        except Exception as exc:
            raise interp.fail(exc) from None

    return pow_


def _round() -> Any:
    """``round``, clamped so an enormous negative ``ndigits`` cannot materialise a huge power.

    builtins.md documents the clamp: ``round(5, -(10**30))`` is ``0`` at once, where CPython tries
    to build ``10**(10**30)`` and dies.
    """

    def round_(number: Any = _MISSING, ndigits: Any = _MISSING) -> Any:
        big_ndigits = (
            isinstance(number, int)
            and not isinstance(number, bool)
            and isinstance(ndigits, int)
            and ndigits < 0
            and -ndigits > number.bit_length() + 1
        )
        if big_ndigits:
            return 0
        if ndigits is _MISSING:
            return _host_builtins.round(number)
        return _host_builtins.round(number, ndigits)

    return round_


def _repr(interp: Any) -> Any:
    def repr_(value: Any = _MISSING) -> str:
        if value is _MISSING:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("repr() takes exactly one argument (0 given)")
            )
        return interp.repr_value(value)

    return repr_


def _type(interp: Any) -> Any:
    """``type(x)`` and ``type(name, bases, namespace)`` with CPython's call order and wording."""

    def type_(*args: Any, **kwargs: Any) -> Any:
        if len(args) != 3:
            if kwargs:
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"]("type() takes no keyword arguments")
                )
            if len(args) != 1:
                raise MontyExit(EXCEPTION_CLASSES["TypeError"]("type() takes 1 or 3 arguments"))
            return _type_of(interp, args[0])
        name, bases, namespace = args
        # CPython validates name, then bases, then the namespace, in argument order.
        if not isinstance(name, str):
            _reject_argument(interp, 1, "str", name)
        if not isinstance(bases, tuple):
            _reject_argument(interp, 2, "tuple", bases)
        if not isinstance(namespace, dict):
            _reject_argument(interp, 3, "dict or frozendict", namespace)
        for key in namespace:
            if not isinstance(key, str):
                # CPython warns and keeps the key; there is no warnings machinery here.
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"non-string key ({_argument_type(interp, key)}) in the namespace of "
                        f"class {name!r}"
                    )
                )
        cls = SandboxClass(name, name, tuple(bases), dict(namespace), interp)
        # ``type(...)`` notifies a new class's descriptors and runs its nearest
        # ``__init_subclass__``, keywords included, exactly as a class statement does.
        interp.set_class_hooks(cls, dict(kwargs))
        return cls

    return type_


def _type_of(interp: Any, value: Any) -> Any:
    """The 1-arg form: the class object a value belongs to."""
    own = _own_type(interp, value)
    if own is not None:
        return own
    if isinstance(value, SandboxInstance):
        return value.cls
    if isinstance(value, SandboxClass | NativeClass) or value is interp.builtins.get("type"):
        # ``type(SomeClass)`` is the metaclass, which a snippet knows only as ``type``.
        return interp.builtins["type"]
    if isinstance(value, BoundMethod | SandboxFunction):
        return _FUNCTION_TYPE
    if isinstance(value, HostFunction):
        # A host function is a plain function to a snippet, as the reference's own functions are.
        return _FUNCTION_TYPE
    if isinstance(value, NativeFunction):
        return _BUILTIN_FUNCTION_TYPE
    if isinstance(value, SandboxGenerator):
        return _GENERATOR_TYPE
    if isinstance(value, MethodType | BuiltinMethodType | MethodWrapperType):
        # A host C function and a bound C method are one type in CPython:
        # ``types.BuiltinMethodType is type([].append)``.
        return _BUILTIN_FUNCTION_TYPE
    return interp.native_classes.get(type(value), type(value))


def _own_type(interp: Any, value: Any) -> Any:
    """The type object of a value this port owns but models outside the ordinary class path."""
    for host_type, name in _OWN_TYPES:
        if isinstance(value, host_type):
            return interp.builtins[name]
    return None


def _reject_argument(interp: Any, position: int, wanted: str, value: Any) -> None:
    raise MontyExit(
        EXCEPTION_CLASSES["TypeError"](
            f"type.__new__() argument {position} must be {wanted}, "
            f"not {_argument_type(interp, value)}"
        )
    )


def _argument_type(interp: Any, value: Any) -> str:
    """How ``type.__new__`` names a rejected argument: CPython spells ``None`` as ``None``."""
    return "None" if value is None else interp.type_name(value)


def _is_class_object(interp: Any, value: Any) -> bool:
    return (
        isinstance(value, SandboxClass | NativeClass | type)
        or value is interp.builtins.get("type")
        or value is interp.builtins.get("super")
    )


def _isinstance(interp: Any) -> Any:
    def isinstance_(obj: Any, cls: Any = _MISSING, *extra: Any) -> bool:
        if cls is _MISSING:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"isinstance expected 2 arguments, got {1 + len(extra)}"
                )
            )
        if extra:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"isinstance expected 2 arguments, got {2 + len(extra)}"
                )
            )
        return _instance_of(interp, obj, cls)

    return isinstance_


def _instance_of(interp: Any, obj: Any, cls: Any) -> bool:
    """One ``isinstance`` check, with ``object`` and the type objects this port owns."""
    if isinstance(cls, tuple):
        # A tuple short-circuits, so an invalid later element is never reached, as in CPython.
        return any(_instance_of(interp, obj, item) for item in cls)
    if cls is interp.object_class:
        return True
    if cls is interp.builtins.get("type"):
        # Every class object is an instance of ``type``, the metaclass of ordinary classes.
        return _is_class_object(interp, obj)
    for host_type, name in _OWN_TYPES:
        if cls is interp.builtins.get(name):
            return isinstance(obj, host_type)
    return interp.isinstance_(obj, cls)


def _issubclass(interp: Any) -> Any:
    def issubclass_(sub: Any, cls: Any = _MISSING) -> bool:
        if cls is _MISSING:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("issubclass expected 2 arguments, got 1")
            )
        if isinstance(cls, tuple) and not cls:
            # CPython answers the empty tuple False before it looks at the first argument.
            return False
        if not _is_class_object(interp, sub):
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("issubclass() arg 1 must be a class"))
        return _subclass_of_any(interp, sub, cls)

    return issubclass_


def _subclass_of_any(interp: Any, sub: Any, cls: Any) -> bool:
    """One ``issubclass`` check, over a tuple or union second argument, validated as reached."""
    from sandbox.rt.typing_rt import _GenericAlias, union_members

    if isinstance(cls, tuple):
        return any(_subclass_of_any(interp, sub, item) for item in cls)
    members = union_members(cls)
    if members is not None:
        return any(_subclass_of_any(interp, sub, member) for member in members)
    if isinstance(cls, _GenericAlias):
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                "issubclass() argument 2 cannot be a parameterized generic"
            )
        )
    if not _is_class_object(interp, cls):
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                "issubclass() arg 2 must be a class, a tuple of classes, or a union"
            )
        )
    if cls is interp.object_class:
        return True
    type_object = interp.builtins.get("type")
    if sub is type_object or cls is type_object:
        # ``type`` is the metaclass of every class object, and a class object is not a
        # subclass of it: only ``type`` itself is, plus ``object`` above.
        return sub is type_object and cls is type_object
    return interp.issubclass_(sub, cls)


def _getattr(interp: Any) -> Any:
    def getattr_(*args: Any, **kwargs: Any) -> Any:
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("getattr() takes no keyword arguments"))
        if len(args) < 2:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"getattr expected at least 2 arguments, got {len(args)}"
                )
            )
        if len(args) > 3:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"getattr expected at most 3 arguments, got {len(args)}"
                )
            )
        obj, name, *default = args
        if not isinstance(name, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"attribute name must be string, not {interp.type_name(name)!r}"
                )
            )
        try:
            return interp.getattr(obj, name)
        except MontyExit as exc:
            # The default stands in for an attribute that is not there, nothing else: a property
            # of a host object that raises keeps raising, as it does in CPython.
            if default and isinstance(exc.value, AttributeError):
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
    def hasattr_(*args: Any, **kwargs: Any) -> bool:
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("hasattr() takes no keyword arguments"))
        if len(args) != 2:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"hasattr expected 2 arguments, got {len(args)}")
            )
        obj, name = args
        if not isinstance(name, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"attribute name must be string, not {interp.type_name(name)!r}"
                )
            )
        try:
            interp.getattr(obj, name)
        except MontyExit as exc:
            if isinstance(exc.value, AttributeError):
                return False
            raise
        return True

    return hasattr_


def _delattr(interp: Any) -> Any:
    def delattr_(*args: Any, **kwargs: Any) -> None:
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("delattr() takes no keyword arguments"))
        if len(args) != 2:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"delattr expected 2 arguments, got {len(args)}")
            )
        obj, name = args
        if not isinstance(name, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"attribute name must be string, not {interp.type_name(name)!r}"
                )
            )
        if isinstance(obj, SandboxClass) and name not in obj.namespace:
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"type object '{obj.bare_name()}' has no attribute '{name}'"
                )
            )
        interp.delattr(obj, name)

    return delattr_


def _callable(interp: Any) -> Any:
    def callable_(*args: Any, **kwargs: Any) -> bool:
        if kwargs:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("callable() takes no keyword arguments")
            )
        if len(args) != 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"callable() takes exactly one argument ({len(args)} given)"
                )
            )
        value = args[0]
        if isinstance(value, SandboxFunction | SandboxClass | NativeFunction | NativeClass | type):
            return True
        if isinstance(value, SandboxInstance):
            found, _ = value.cls.lookup("__call__")
            return found
        return callable(value)

    return callable_


def _ascii(interp: Any) -> Any:
    """``ascii()``: the repr of the value with non-ASCII characters backslash-escaped."""

    def ascii_(*args: Any, **kwargs: Any) -> str:
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("ascii() takes no keyword arguments"))
        if len(args) != 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"ascii() takes exactly one argument ({len(args)} given)"
                )
            )
        return interp.repr_value(args[0]).encode("ascii", "backslashreplace").decode("ascii")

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
        try:
            return hash(value)
        except TypeError as exc:
            # The host names its own class ("deque"); a sandbox type is named as CPython's C
            # types are, with its module ("collections.deque").
            name = interp.type_name(value)
            if isinstance(exc, TypeError) and "unhashable type" not in str(exc):
                raise
            raise MontyExit(EXCEPTION_CLASSES["TypeError"](f"unhashable type: {name!r}")) from None

    return hash_


_NO_ITER_ARGUMENT = object()


def _bytes_fromhex() -> Any:
    """``bytes.fromhex`` over a ``str`` or any bytes-like value, whatever the host's own does."""

    def fromhex(value: Any) -> bytes:
        if isinstance(value, str):
            text = value
        elif isinstance(value, bytes | bytearray | memoryview):
            try:
                text = bytes(value).decode("ascii")
            except UnicodeDecodeError:
                raise MontyExit(
                    EXCEPTION_CLASSES["ValueError"](
                        "non-hexadecimal number found in fromhex() arg at position 0"
                    )
                ) from None
        else:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"fromhex() argument must be str or bytes-like, not {type(value).__name__}"
                )
            )
        try:
            return bytes.fromhex(text)
        except ValueError as exc:
            raise MontyExit(EXCEPTION_CLASSES["ValueError"](str(exc))) from None

    return fromhex


def _iter(interp: Any) -> Any:
    def iter_(value: Any = _NO_ITER_ARGUMENT, *sentinel: Any, **kwargs: Any) -> Any:
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("iter() takes no keyword arguments"))
        if value is _NO_ITER_ARGUMENT:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("iter expected at least 1 argument, got 0")
            )
        if len(sentinel) > 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"iter expected at most 2 arguments, got {len(sentinel) + 1}"
                )
            )
        if sentinel:
            return _CallUntil(interp, value, sentinel[0])
        return interp.iterate(value)

    return iter_


class _CallUntil:
    """``iter(callable, sentinel)``: call until the sentinel comes back."""

    __slots__ = ("callable", "done", "interp", "sentinel")

    def __init__(self, interp: Any, callable_: Any, sentinel: Any) -> None:
        if not _is_callable_arg(interp, callable_):
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("iter(v, w): v must be callable"))
        self.interp = interp
        self.callable = callable_
        self.sentinel = sentinel
        self.done = False

    def __iter__(self) -> _CallUntil:
        return self

    def __next__(self) -> Any:
        if self.done:
            raise StopIteration
        from sandbox.rt.ops import compare_bool

        try:
            value = self.interp.call(self.callable, (), {}, None)
        except MontyExit as exc:
            # A ``StopIteration`` from the callable ends this step and leaves the iterator
            # stopped, as CPython's does.
            if isinstance(exc.value, StopIteration):
                self.done = True
                raise StopIteration(getattr(exc.value, "value", None)) from None
            raise
        # CPython tests identity first, then ``sentinel == value`` (the sentinel is the left
        # operand, so a reflective ``__eq__`` is what answers).
        if value is self.sentinel or compare_bool(self.interp, "Eq", self.sentinel, value):
            self.done = True
            raise StopIteration
        return value


def _is_callable_arg(interp: Any, value: Any) -> bool:
    from sandbox.rt.classes import SandboxClass, SandboxInstance

    if isinstance(value, SandboxInstance):
        return value.cls.lookup("__call__")[0]
    return isinstance(value, SandboxClass) or callable(value)


CALLABLE_ITERATOR_TYPE = NativeClass("callable_iterator", _CallUntil)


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
    def format_(value: Any = _MISSING, spec: Any = "") -> str:
        if value is _MISSING:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("format expected at least 1 argument, got 0")
            )
        return interp.format_value(value, spec)

    return format_


def _locals(interp: Any) -> Any:
    """``locals()``: a snapshot of the visible names, module dunders excluded (eval_exec.md)."""

    def locals_(*args: Any) -> Any:
        if args:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"locals() takes no arguments ({len(args)} given)")
            )
        frame = interp.current_frame
        if frame is None:
            return {}
        return {
            name: value
            for name, value in frame.locals.items()
            if not (name.startswith("__") and name.endswith("__"))
        }

    return locals_


def _eval_first_line(source: Any) -> Any:
    """``eval`` reads its first line whatever its indentation, as CPython's tokenizer does."""
    if isinstance(source, str):
        return source.lstrip(" \t")
    if isinstance(source, bytes | bytearray):
        return source.lstrip(b" \t")
    return source


def _mapping_like(interp: Any, value: Any) -> bool:
    """CPython's ``PyMapping_Check``: anything with ``__getitem__``, a list included."""
    if isinstance(value, SandboxInstance):
        return value.cls.lookup("__getitem__")[0]
    return hasattr(type(value), "__getitem__")


def _check_snippet_namespaces(interp: Any, mode: str, globals_: Any, locals_: Any) -> None:
    """``eval``/``exec`` name their bad ``globals``/``locals`` differently, each after its kind."""
    if globals_ is not None and not isinstance(globals_, dict):
        if mode == "exec":
            message = (
                f"exec() globals must be a dict or a frozendict, not {interp.type_name(globals_)}"
            )
        elif _mapping_like(interp, globals_):
            message = "globals must be a real dict or a frozendict; try eval(expr, {}, mapping)"
        else:
            message = "globals must be a dict or a frozendict"
        raise MontyExit(EXCEPTION_CLASSES["TypeError"](message))
    if locals_ is not None and not isinstance(locals_, dict):
        if mode == "exec":
            message = f"locals must be a mapping or None, not {interp.type_name(locals_)}"
        elif _mapping_like(interp, locals_):
            message = "locals must be a real dict or a frozendict; try eval(expr, {}, mapping)"
        else:
            message = "locals must be a mapping"
        raise MontyExit(EXCEPTION_CLASSES["TypeError"](message))


def _eval_exec(interp: Any, mode: str) -> Any:
    def eval_exec_(
        source: Any = _MISSING, globals_: Any = None, locals_: Any = None, *extra: Any, **kw: Any
    ) -> Any:
        if source is _MISSING:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{mode}() takes at least 1 positional argument (0 given)"
                )
            )
        if mode == "eval":
            name = "eval"
        else:
            name = "exec"
            closure = kw.pop("closure", None)
            if closure is not None:
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        "closure can only be used when source is a code object"
                    )
                )
        given = 1 + (globals_ is not None) + (locals_ is not None) + len(extra)
        if kw or given > 3:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{name}() takes at most 3 arguments ({max(given, 4)} given)"
                    if mode == "eval"
                    else f"exec() takes at most 3 positional arguments ({max(given, 4)} given)"
                )
            )
        _check_snippet_namespaces(interp, mode, globals_, locals_)
        if mode == "eval":
            source = _eval_first_line(source)
        return interp.run_snippet(source, mode, globals_, locals_)

    return eval_exec_


def _print(interp: Any) -> Any:
    def print_(
        *args: Any,
        sep: Any = " ",
        end: Any = "\n",
        file: Any = None,
        flush: Any = True,
        **extra: Any,
    ) -> None:
        del flush
        if extra:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"print() got an unexpected keyword argument '{next(iter(extra))}'"
                )
            )
        # CPython reports ``sep`` and ``end`` before it looks at ``file``.
        if sep is not None and not isinstance(sep, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"sep must be None or a string, not {interp.type_name(sep)}"
                )
            )
        if end is not None and not isinstance(end, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"end must be None or a string, not {interp.type_name(end)}"
                )
            )
        target = _print_target(interp, file)
        text = (" " if sep is None else sep).join(interp.str_value(value) for value in args)
        text += "" if end is None else end
        if target == "stdout" or target == "stderr":
            interp.sink._write(target, text)
        else:
            target.write(text)

    return print_


def _print_target(interp: Any, file: Any) -> Any:
    """Where ``print()`` writes: a stream name, or the in-memory stream itself.

    print.md: only ``None``, ``sys.stdout``, ``sys.stderr`` and an ``io`` buffer are accepted; a
    :class:`~io.BytesIO` takes the text and refuses it, as CPython's ``write`` does.
    """
    if file is None:
        return "stdout"
    from sandbox.rt.stdlib.builtin_mods import _BytesIO as _BinaryBuffer
    from sandbox.rt.stdlib.builtin_mods import _Stderr, _Stdout
    from sandbox.rt.stdlib.builtin_mods import _StringIO as _TextBuffer

    if isinstance(file, _Stderr):
        return "stderr"
    if isinstance(file, _Stdout):
        return "stdout"
    if isinstance(file, _TextBuffer | _BinaryBuffer):
        return file
    raise MontyExit(
        EXCEPTION_CLASSES["TypeError"](
            "print() 'file' argument must be sys.stdout, sys.stderr, io.StringIO or "
            f"io.BytesIO, not {interp.type_name(file)}"
        )
    )


def _sorted(interp: Any) -> Any:
    def sorted_(*args: Any, **kwargs: Any) -> list[Any]:
        key = kwargs.pop("key", None)
        reverse = kwargs.pop("reverse", False)
        if kwargs:
            # CPython's ``sorted`` hands its keywords to ``list.sort``, which names itself.
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"sort() got an unexpected keyword argument '{next(iter(kwargs))}'"
                )
            )
        if len(args) != 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"sorted expected 1 argument, got {len(args)}")
            )
        items = interp.to_list(args[0])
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
        from sandbox.rt.ops import compare_bool

        return compare_bool(self.interp, "Lt", self.value, other.value)


def _sort(interp: Any, items: list[Any], reverse: bool) -> list[Any]:
    keys = [_SortKey(interp, item) for item in items]
    keys.sort(reverse=reverse)
    return [key.value for key in keys]


def _minmax(interp: Any, which: str) -> Any:
    def minmax_(*args: Any, **kwargs: Any) -> Any:
        key = kwargs.pop("key", None)
        default = kwargs.pop("default", _MISSING)
        if kwargs:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{which}() got an unexpected keyword argument '{next(iter(kwargs))}'"
                )
            )
        if not args:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"{which} expected at least 1 argument, got 0")
            )
        if default is not _MISSING and len(args) > 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"Cannot specify a default for {which}() with multiple positional arguments"
                )
            )
        items = interp.to_list(args[0]) if len(args) == 1 else list(args)
        if not items:
            if default is not _MISSING:
                return default
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"](f"{which}() iterable argument is empty")
            )
        chosen = items[0]
        chosen_key = chosen if key is None else interp.call(key, (chosen,), {}, None)
        from sandbox.rt.ops import compare_bool

        for item in items[1:]:
            item_key = item if key is None else interp.call(key, (item,), {}, None)
            if compare_bool(interp, "Lt" if which == "min" else "Gt", item_key, chosen_key):
                chosen = item
                chosen_key = item_key
        return chosen

    return minmax_


_MISSING = object()


class _CompensatedSum:
    """CPython's ``CompensatedSum``: a Neumaier total, so ``sum([0.1] * 10) == 1.0``."""

    __slots__ = ("hi", "lo")

    def __init__(self, value: float) -> None:
        self.hi = value
        self.lo = 0.0

    def add(self, value: float) -> None:
        total = self.hi + value
        if abs(self.hi) >= abs(value):
            self.lo += (self.hi - total) + value
        else:
            self.lo += (value - total) + self.hi
        self.hi = total

    def value(self) -> float:
        # A zero or non-finite compensation is skipped, so ``-0.0`` keeps its sign and an
        # overflowed total does not turn into ``nan``.
        if self.lo != 0.0 and self.lo - self.lo == 0.0:
            return self.hi + self.lo
        return self.hi


class _Sum:
    """``sum()``'s phases, in CPython's order: int, compensated float, complex, then ``+``.

    The total stays exact while every item is an int, switches to a compensated float (or
    complex) total the moment one is not, and only falls back to plain ``+`` — which is what
    reaches a sandbox ``__add__`` or any other type — once an item fits no numeric path.
    """

    __slots__ = ("acc", "imag", "interp", "phase", "total")

    def __init__(self, interp: Any, start: Any) -> None:
        self.interp = interp
        self.total = start
        self.acc: _CompensatedSum | None = None
        self.imag: _CompensatedSum | None = None
        self.phase = "int" if isinstance(start, int) else ""
        if not self.phase:
            self._restart()

    def _restart(self) -> None:
        total = self.total
        if isinstance(total, float):
            self.phase, self.acc, self.imag = "float", _CompensatedSum(total), None
        elif isinstance(total, complex):
            self.phase = "complex"
            self.acc = _CompensatedSum(total.real)
            self.imag = _CompensatedSum(total.imag)
        else:
            self.phase, self.acc, self.imag = "plain", None, None

    def _store(self) -> None:
        if self.phase == "float" and self.acc is not None:
            self.total = self.acc.value()
        elif self.phase == "complex" and self.acc is not None and self.imag is not None:
            self.total = complex(self.acc.value(), self.imag.value())

    def add(self, item: Any) -> None:
        phase = self.phase
        if phase == "int" and isinstance(item, int):
            self.total += item
            return
        if phase == "float" and isinstance(item, (int, float)):
            assert self.acc is not None
            try:
                self.acc.add(float(item))
            except OverflowError:
                self._fall_back(item)
            return
        if phase == "complex" and isinstance(item, (int, float, complex)):
            assert self.acc is not None and self.imag is not None
            if isinstance(item, complex):
                self.acc.add(item.real)
                self.imag.add(item.imag)
            else:
                self.acc.add(float(item))
            return
        self._fall_back(item)

    def _fall_back(self, item: Any) -> None:
        from sandbox.rt.ops import binop

        self._store()
        self.total = binop(self.interp, "Add", self.total, item)
        self._restart()

    def finish(self) -> Any:
        self._store()
        return self.total


def _sum(interp: Any) -> Any:
    def sum_(*args: Any, **kwargs: Any) -> Any:
        start: Any = _MISSING
        if "start" in kwargs:
            start = kwargs.pop("start")
        if kwargs:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"sum() got an unexpected keyword argument '{next(iter(kwargs))}'"
                )
            )
        if not args:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    "sum() takes at least 1 positional argument (0 given)"
                )
            )
        given = len(args) + (0 if start is _MISSING else 1)
        if given > 2:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"sum() takes at most 2 arguments ({given} given)")
            )
        iterable = args[0]
        if start is _MISSING:
            start = args[1] if len(args) == 2 else 0
        if isinstance(start, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    "sum() can't sum strings [use ''.join(seq) instead]"
                )
            )
        if isinstance(start, bytes):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("sum() can't sum bytes [use b''.join(seq) instead]")
            )
        if isinstance(start, bytearray):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    "sum() can't sum bytearray [use b''.join(seq) instead]"
                )
            )
        running = _Sum(interp, start)
        for item in interp.iterate(iterable):
            running.add(item)
        return running.finish()

    return sum_


def _bool(interp: Any) -> Any:
    """``bool(x)``: the port's truth test, so ``NotImplemented`` refuses instead of warning."""

    def bool_(*args: Any, **kwargs: Any) -> bool:
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("bool() takes no keyword arguments"))
        if len(args) > 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"bool expected at most 1 argument, got {len(args)}"
                )
            )
        if not args:
            return False
        return interp.truth(args[0])

    return bool_


def _enumerate(interp: Any) -> Any:
    """``enumerate`` is eager in Monty (builtins.md): it returns a list, not an iterator."""

    def enumerate_(iterable: Any, start: Any = 0) -> Any:
        if not isinstance(start, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"'{interp.type_name(start)}' object cannot be interpreted as an integer"
                )
            )
        iterator = interp.iterate(iterable)
        out = []
        index = start
        while True:
            ok, value = interp.next_item(iterator)
            if not ok:
                return out
            out.append((index, value))
            index += 1

    return enumerate_


def _zip(interp: Any) -> Any:
    """``zip`` is eager in Monty (builtins.md) and stops at the shortest input."""

    def zip_(*iterables: Any, **kwargs: Any) -> Any:
        strict = bool(kwargs.pop("strict", False))
        if kwargs:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"zip() got an unexpected keyword argument '{next(iter(kwargs))}'"
                )
            )
        iterators = [interp.iterate(item) for item in iterables]
        out: list[Any] = []
        if not iterators:
            return out

        def tail(count: int) -> str:
            return "argument 1" if count == 1 else f"arguments 1-{count}"

        while True:
            row = []
            for index, iterator in enumerate(iterators):
                ok, value = interp.next_item(iterator)
                if not ok:
                    if not strict:
                        return out
                    if index:
                        raise MontyExit(
                            EXCEPTION_CLASSES["ValueError"](
                                f"zip() argument {index + 1} is shorter than {tail(index)}"
                            )
                        )
                    for later, rest in enumerate(iterators[1:], start=1):
                        found, _ = interp.next_item(rest)
                        if found:
                            raise MontyExit(
                                EXCEPTION_CLASSES["ValueError"](
                                    f"zip() argument {later + 1} is longer than {tail(later)}"
                                )
                            )
                    return out
                row.append(value)
            out.append(tuple(row))

    return zip_


def _callback(interp: Any, func: Any, args: tuple[Any, ...]) -> Any:
    """Run one map/filter callback: a ``StopIteration`` it raises ends the step, not the walk.

    Consumers reach these iterators through the host protocol (``list()``, ``next()``), which
    only understands a host ``StopIteration``, so the sandbox exception is unwrapped here.
    """
    try:
        return interp.call(func, args, {}, None)
    except MontyExit as exc:
        if isinstance(exc.value, StopIteration):
            raise StopIteration from None
        raise


class _MapIterator:
    """``map()``'s lazy iterator: every source advances only when a row is asked for.

    A row pulls one item from each source in order, so the sources a later row never reaches
    keep their items (``map(pow, left, right)`` with a short ``right`` leaves the rest of
    ``left``), and a callback error of ``StopIteration`` ends only the current step.
    """

    __slots__ = ("func", "interp", "iterators", "strict")

    def __init__(self, interp: Any, func: Any, iterables: tuple[Any, ...], strict: bool) -> None:
        self.interp = interp
        self.func = func
        self.iterators = [interp.iterate(item) for item in iterables]
        self.strict = strict

    def __iter__(self) -> _MapIterator:
        return self

    def __next__(self) -> Any:
        row: list[Any] = []
        missing: int | None = None
        last: int | None = None
        for index, iterator in enumerate(self.iterators):
            ok, value = self.interp.next_item(iterator)
            if ok:
                row.append(value)
                last = index
            elif missing is None:
                missing = index
        if missing is None:
            return _callback(self.interp, self.func, tuple(row))
        if not self.strict:
            raise StopIteration
        if missing:
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"](
                    f"map() argument {missing + 1} is shorter than {_argument_range(missing)}"
                )
            )
        if last is not None:
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"](
                    f"map() argument {last + 1} is longer than {_argument_range(last)}"
                )
            )
        raise StopIteration


def _argument_range(index: int) -> str:
    """``argument 1`` for the second source, ``arguments 1-2`` for the third, as CPython says."""
    return "argument 1" if index == 1 else f"arguments 1-{index}"


def _map_argument() -> Any:
    """``map()``'s argument binding: keywords first, the positional arity, then the sources."""

    def bind(interp: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        if len(kwargs) > 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"map() takes at most 1 keyword argument ({len(kwargs)} given)"
                )
            )
        strict = False
        if "strict" in kwargs:
            strict = interp.truth(kwargs["strict"])
        elif kwargs:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"map() got an unexpected keyword argument '{next(iter(kwargs))}'"
                )
            )
        if len(args) < 2:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("map() must have at least two arguments.")
            )
        return _MapIterator(interp, args[0], args[1:], strict)

    return bind


class _FilterIterator:
    """``filter()``'s lazy iterator: the source is acquired once, predicates run per item."""

    __slots__ = ("interp", "iterator", "predicate")

    def __init__(self, interp: Any, predicate: Any, iterable: Any) -> None:
        self.interp = interp
        self.predicate = predicate
        self.iterator = interp.iterate(iterable)

    def __iter__(self) -> _FilterIterator:
        return self

    def __next__(self) -> Any:
        while True:
            ok, value = self.interp.next_item(self.iterator)
            if not ok:
                raise StopIteration
            keep = (
                self.interp.truth(value)
                if self.predicate is None
                else self.interp.truth(_callback(self.interp, self.predicate, (value,)))
            )
            if keep:
                return value


#: Builtins this port models as their own type, with the host class their values belong to.
_OWN_TYPES: tuple[tuple[type, str], ...] = (
    (SuperProxy, "super"),
    (_MapIterator, "map"),
    (_FilterIterator, "filter"),
)


def _filter_argument() -> Any:
    def bind(interp: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        if kwargs:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("filter() takes no keyword arguments"))
        if len(args) != 2:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"filter expected 2 arguments, got {len(args)}")
            )
        return _FilterIterator(interp, args[0], args[1])

    return bind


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
                return [
                    interp.call_dunder(value, "__getitem__", (index,))
                    for index in range(length - 1, -1, -1)
                ]
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"'{interp.type_name(value)}' object is not reversible"
                )
            )
        try:
            return list(reversed(value))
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


def _open(interp: Any) -> Any:
    def open_(*args: Any, **kwargs: Any) -> Any:
        from sandbox.rt.fs import open_file
        from sandbox.rt.stdlib.builtin_mods import _STREAM_CLASSES

        # One matrix for both entry points, so ``open()`` and ``io.open()`` agree on the stream
        # an argument list builds and on the type it reports.
        return open_file(interp, *args, **kwargs, classes=_STREAM_CLASSES)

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
