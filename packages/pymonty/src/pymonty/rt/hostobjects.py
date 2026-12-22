"""Host objects: a host class or class instance in front of a snippet.

A sandbox reaches a host object only when the host wraps it in a policy — :class:`ClassInstance`
for one object, :class:`ClassType` for a class. The wrapper lists what crosses *eagerly* (a
snapshot taken at send time), what may be fetched *on demand* (every read a host round trip), and
which methods the sandbox may call. Every policy defaults to nothing, and ``'all'`` never exposes
an underscore-prefixed name (``docs/host-objects.md``).

Inside the sandbox an instance is a :class:`HostInstance`: the eager attributes plus the class
identity. Its divergences from a real CPython object are the reference's and are pinned by tests —
``type(x)`` is a stand-in class object (one per host class, so ``type(a) is type(b)``), equality
uses the eager attributes only, an instance is never hashable, and sandbox ``setattr`` writes the
sandbox copy while the host object stays untouched (``docs/limitations/classes.md``).

The sandbox-visible class object is the port's own :class:`~pymonty.rt.classes.NativeClass` over a
per-class :class:`HostInstance` subclass, so ``type()``, ``type_name()`` and every error message
that names a type ("``'Point' object is not subscriptable``") report the host class's bare name
without another dispatch point in the evaluator.
"""

from __future__ import annotations

import uuid
from typing import Any

#: ``'all'`` or an explicit set of names, for eager_attrs/lazy_attrs/allowed_methods.
ALL = "all"


def _names(policy: Any) -> Any:
    """Normalise a policy: ``'all'``, ``None``, or an ordered, duplicate-free tuple of names."""
    if policy is None or policy == ALL:
        return policy
    if isinstance(policy, str):
        raise TypeError(f"a policy is 'all' or a set of names, not {policy!r}")
    return tuple(dict.fromkeys(policy))


def _allows(policy: Any, name: str) -> bool:
    """Whether a policy exposes ``name``: ``'all'`` skips underscore names."""
    if policy == ALL:
        return not name.startswith("_")
    if policy is None:
        return False
    return name in policy


class ClassInstance:
    """A host object offered to the sandbox, with the policy that governs it.

    ``eager_attrs`` cross with the object; ``lazy_attrs`` are fetched when the snippet reads them;
    ``allowed_methods`` are the methods it may call. A subclass may override
    :meth:`convert_value` to wrap the objects a method returns.
    """

    __slots__ = ("allowed_methods", "eager_attrs", "id", "lazy_attrs", "value")

    def __init__(
        self,
        value: Any,
        *,
        eager_attrs: Any = None,
        lazy_attrs: Any = None,
        allowed_methods: Any = None,
        id: Any = None,
    ) -> None:
        self.value = value
        self.eager_attrs = _names(eager_attrs)
        self.lazy_attrs = _names(lazy_attrs)
        self.allowed_methods = _names(allowed_methods)
        self.id = id

    def convert_value(self, name: str, value: Any) -> Any:
        """The wrapper a method's result crosses back through (nothing is wrapped by default)."""
        return value

    def __repr__(self) -> str:
        return (
            f"ClassInstance({self.value!r}, eager_attrs={self.eager_attrs!r}, "
            f"lazy_attrs={self.lazy_attrs!r}, allowed_methods={self.allowed_methods!r})"
        )


class ClassType:
    """A host class offered to the sandbox, with the policy for it and its instances.

    ``init=True`` grants construction; without it a call raises
    ``TypeError: cannot instantiate host class 'Point'``. ``eager_attrs``/``lazy_attrs``/
    ``allowed_methods`` are the class's own, and ``instance_*`` govern the instances it builds.
    """

    __slots__ = (
        "allowed_methods",
        "cls",
        "eager_attrs",
        "id",
        "init",
        "instance_allowed_methods",
        "instance_eager_attrs",
        "instance_lazy_attrs",
        "lazy_attrs",
    )

    def __init__(
        self,
        cls: type,
        *,
        init: bool = False,
        eager_attrs: Any = None,
        lazy_attrs: Any = None,
        allowed_methods: Any = None,
        instance_eager_attrs: Any = None,
        instance_lazy_attrs: Any = None,
        instance_allowed_methods: Any = None,
        id: Any = None,
    ) -> None:
        if not isinstance(cls, type):
            raise TypeError(f"ClassType needs a class, not {type(cls).__name__}")
        self.cls = cls
        self.init = init
        self.eager_attrs = _names(eager_attrs)
        self.lazy_attrs = _names(lazy_attrs)
        self.allowed_methods = _names(allowed_methods)
        self.instance_eager_attrs = _names(instance_eager_attrs)
        self.instance_lazy_attrs = _names(instance_lazy_attrs)
        self.instance_allowed_methods = _names(instance_allowed_methods)
        self.id = id

    def instance_policy(self) -> ClassInstance:
        """The wrapper an instance this class builds crosses back through."""
        return ClassInstance(
            None,
            eager_attrs=self.instance_eager_attrs,
            lazy_attrs=self.instance_lazy_attrs,
            allowed_methods=self.instance_allowed_methods,
        )

    def __repr__(self) -> str:
        return f"ClassType({self.cls.__qualname__}, init={self.init})"


class _ClassState:
    """One host class in one session: its id, its sandbox class object and its own policy."""

    __slots__ = ("class_id", "hclass", "native", "wrapper")

    def __init__(self, class_id: str, hclass: type, native: Any, wrapper: Any) -> None:
        self.class_id = class_id
        self.hclass = hclass
        self.native = native
        self.wrapper = wrapper


class HostInstance:
    """The sandbox value for one host object; one subclass per host class carries the identity."""

    __slots__ = ("__dict__", "_class_id", "_instance_id", "_store")

    def __init__(self, store: InstanceStore, class_id: str, instance_id: str) -> None:
        object.__setattr__(self, "_store", store)
        object.__setattr__(self, "_class_id", class_id)
        object.__setattr__(self, "_instance_id", instance_id)

    # -- the sandbox view -------------------------------------------------------------------
    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return self._store.instance_getattr(self, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        self.__dict__[name] = value

    def __repr__(self) -> str:
        return self._store.instance_repr(self)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, HostInstance):
            return NotImplemented
        return self._store.instance_equal(self, other)

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        if result is NotImplemented:
            return result
        return not result

    #: A host instance is never hashable, as CPython's rule for a dataclass defines it.
    __hash__ = None  # type: ignore[assignment]


class HostMethod:
    """A method the sandbox may call: a host round trip, never a value it can keep."""

    __slots__ = ("_instance", "_name")

    def __init__(self, instance: HostInstance, name: str) -> None:
        self._instance = instance
        self._name = name

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._instance._store.instance_call(self._instance, self._name, args, kwargs)

    def __repr__(self) -> str:
        return f"<host method {self._name}>"


class InstanceStore:
    """The session's host-object registry: one sandbox identity per wrapper id.

    The reference keeps every wrapper it is sent until the session ends and routes method calls
    and lazy reads back to it by uuid; this store is that table. Re-sending a wrapper id overwrites
    its entry, with the last wrapper's policy winning.
    """

    def __init__(self, interp: Any) -> None:
        self.interp = interp
        self._classes: dict[str, _ClassState] = {}
        self._instances: dict[str, HostInstance] = {}
        self._wrappers: dict[str, ClassInstance] = {}

    # -- classes ----------------------------------------------------------------------------
    def class_state(self, cls: type, wrapper: ClassType | None = None) -> _ClassState:
        """The sandbox class object for a host class, created once per session."""
        from pymonty.rt.classes import NativeClass

        key = wrapper.id if wrapper is not None and wrapper.id is not None else None
        for state in self._classes.values():
            if state.hclass is cls and (key is None or state.class_id == str(key)):
                if wrapper is not None:
                    state.wrapper = wrapper
                return state
        class_id = str(key) if key is not None else f"{cls.__module__}.{cls.__qualname__}"
        hclass = type(
            cls.__qualname__,
            (HostInstance,),
            {"__slots__": (), "__init__": _host_noop, "__new__": _host_new},
        )
        hclass.__module__ = cls.__module__
        native = NativeClass(cls.__qualname__, hclass)
        if wrapper is not None:
            # The class's own eager attributes: a ``ClassType(eager_attrs=...)`` grant. They live
            # on the sandbox class object, so ``Point.VERSION`` reads without another dispatch.
            source = _attribute_source(cls)
            for name in wrapper.eager_attrs or ():
                if name in source and not name.startswith("_"):
                    setattr(hclass, name, source[name])
        state = _ClassState(class_id, cls, native, wrapper)

        def _resolve() -> _ClassState:
            return state

        _BINDINGS[hclass] = _HostClassBinding(self, _resolve)
        self._classes[class_id] = state
        self.interp.native_classes.setdefault(hclass, native)
        return state

    def class_for(self, cls: type) -> _ClassState:
        return self.class_state(cls)

    def class_by_name(self, name: str) -> _ClassState | None:
        for state in self._classes.values():
            if state.hclass.__qualname__ == name:
                return state
        return None

    # -- instances --------------------------------------------------------------------------
    def import_instance(self, wrapper: ClassInstance) -> HostInstance:
        """Register a wrapper and return the sandbox instance it stands for."""
        from pymonty.rt import externals

        value = wrapper.value
        state = self.class_state(type(value), self._type_wrapper(type(value)))
        instance_id = str(wrapper.id) if wrapper.id is not None else uuid.uuid4().hex
        self._wrappers[instance_id] = wrapper
        instance = self._instances.get(instance_id)
        if instance is None:
            # Bypass ``__new__``: that hook is what a *snippet* call runs (host construction).
            instance = object.__new__(state.native.cls)
            HostInstance.__init__(instance, self, state.class_id, instance_id)
            self._instances[instance_id] = instance
        attrs = self._eager_attrs(wrapper, value)
        instance.__dict__.clear()
        for name, item in attrs:
            instance.__dict__[name] = externals.import_result(item, self)
        return instance

    def original(self, instance: HostInstance) -> Any:
        """The host object a sandbox instance stands for (the sender's original, by identity)."""
        wrapper = self._wrappers.get(instance._instance_id)
        return None if wrapper is None else wrapper.value

    def wrapper(self, instance: HostInstance) -> ClassInstance:
        wrapper = self._wrappers.get(instance._instance_id)
        if wrapper is None:
            wrapper = ClassInstance(None)
            self._wrappers[instance._instance_id] = wrapper
        return wrapper

    def _type_wrapper(self, cls: type) -> ClassType | None:
        state = self._classes.get(f"{cls.__module__}.{cls.__qualname__}")
        return None if state is None else state.wrapper

    def _eager_attrs(self, wrapper: ClassInstance, value: Any) -> list[tuple[str, Any]]:
        """The attributes sent with the object, in the policy's order (or the object's own)."""
        policy = wrapper.eager_attrs
        if policy is None:
            return []
        source = _attribute_source(value)
        if policy == ALL:
            return [(name, item) for name, item in source.items() if not name.startswith("_")]
        return [(name, source[name]) for name in policy if name in source]

    def instance_equal(self, left: HostInstance, right: HostInstance) -> bool:
        """Equality by class id and eager attributes — a host ``__eq__`` never runs."""
        return left._class_id == right._class_id and left.__dict__ == right.__dict__

    def instance_repr(self, instance: HostInstance) -> str:
        """``Point(x=1, y=2)``: every attribute the sandbox holds, in insertion order."""
        from pymonty.rt.formatting import repr_of

        name = type(instance).__qualname__
        parts = ", ".join(
            f"{key}={repr_of(self.interp, value)}" for key, value in instance.__dict__.items()
        )
        return f"{name}({parts})"

    def instance_getattr(self, instance: HostInstance, name: str) -> Any:
        """An allowed method, then a lazy read from the host (the eager copy is an attribute)."""
        if name in instance.__dict__:
            return instance.__dict__[name]
        wrapper = self.wrapper(instance)
        if _allows(wrapper.allowed_methods, name) and callable(
            getattr(type(wrapper.value), name, None)
        ):
            return HostMethod(instance, name)
        if _allows(wrapper.lazy_attrs, name):
            return self._read_lazy(instance, wrapper, name)
        raise self._no_attribute(instance, name)

    def instance_setattr(self, instance: HostInstance, name: str, value: Any) -> None:
        """Write the sandbox copy; the host object is never touched."""
        instance.__dict__[name] = value

    def instance_call(self, instance: HostInstance, name: str, args: tuple, kwargs: dict) -> Any:
        """Call one allowed host method: a host round trip, its result converted back."""
        from pymonty.rt import externals

        wrapper = self.wrapper(instance)
        if not _allows(wrapper.allowed_methods, name):
            raise self._no_attribute(instance, name)
        method = getattr(wrapper.value, name, None)
        if not callable(method):
            raise self._no_attribute(instance, name)
        self.interp.note_host_interaction()
        try:
            result = method(*args, **kwargs)
        except Exception as exc:
            from pymonty.rt.exceptions import MontyExit

            raise MontyExit(externals.sandbox_exception(exc)) from None
        return externals.import_result(wrapper.convert_value(name, result), self)

    def construct(self, state: _ClassState, args: tuple, kwargs: dict) -> HostInstance:
        """``init=True`` construction: the host builds the object, the sandbox gets a copy."""
        wrapper = state.wrapper
        if wrapper is None or not wrapper.init:
            from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit

            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"cannot instantiate host class '{state.hclass.__qualname__}'"
                )
            )
        self.interp.note_host_interaction()
        try:
            value = state.hclass(*args, **kwargs)
        except Exception as exc:
            from pymonty.rt.exceptions import MontyExit

            raise MontyExit(externals_exception(exc)) from None
        policy = wrapper.instance_policy()
        policy.value = value
        return self.import_instance(policy)

    def _read_lazy(self, instance: HostInstance, wrapper: ClassInstance, name: str) -> Any:
        from pymonty.rt import externals
        from pymonty.rt.exceptions import MontyExit

        self.interp.note_host_interaction()
        try:
            value = getattr(wrapper.value, name)
        except AttributeError:
            raise self._no_attribute(instance, name) from None
        except Exception as exc:
            raise MontyExit(externals.sandbox_exception(exc)) from None
        return externals.import_result(wrapper.convert_value(name, value), self)

    def _no_attribute(self, instance: HostInstance, name: str) -> Any:
        from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit

        return MontyExit(
            EXCEPTION_CLASSES["AttributeError"](
                f"'{type(instance).__qualname__}' object has no attribute '{name}'"
            )
        )


def externals_exception(exc: BaseException) -> Any:
    from pymonty.rt import externals

    return externals.sandbox_exception(exc)


#: What each sandbox class object needs to construct: read by ``__new__``, which gets only ``cls``.
_BINDINGS: dict[type, _HostClassBinding] = {}


class _HostClassBinding:
    """What a sandbox class object needs to construct: the store and that class's state."""

    __slots__ = ("_resolve", "store")

    def __init__(self, store: InstanceStore, resolve: Any) -> None:
        self.store = store
        self._resolve = resolve

    def __call__(self) -> _ClassState:
        return self._resolve()


def _host_new(cls: type, *args: Any, **kwargs: Any) -> HostInstance:
    """``Point(...)``: the host builds the object when the wrapper granted ``init``."""
    binding = _BINDINGS[cls]
    return binding.store.construct(binding(), args, kwargs)


def _host_noop(self: HostInstance, *args: Any, **kwargs: Any) -> None:
    """Construction populated the instance in ``__new__``; the arguments are already consumed."""
    if type(self) is HostInstance:  # pragma: no cover - defensive: base class is abstract
        raise TypeError("HostInstance cannot be constructed directly")


def _attribute_source(value: Any) -> dict[str, Any]:
    """The attributes a host object offers eagerly: its instance dict, or a dataclass's fields."""
    try:
        return dict(vars(value))
    except TypeError:
        return {}


def store_for(interp: Any) -> InstanceStore:
    """The session's host-object store, created on first use."""
    store = getattr(interp, "host_objects", None)
    if store is None:
        store = InstanceStore(interp)
        interp.host_objects = store
    return store
