"""``@dataclass`` for sandbox classes.

Per ``docs/limitations/dataclasses.md`` only ``eq=`` and ``frozen=`` are accepted, ``field()``
understands ``default=``/``default_factory=``, and ``__post_init__`` runs; ``fields()``,
``asdict()``, ``astuple()`` and ``replace()`` do not exist, and every other option or argument
raises ``NotImplementedError`` where it is written.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import Field, NativeClass, NativeFunction, SandboxClass, SandboxInstance
from pymonty.rt.exceptions import EXCEPTION_CLASSES, FrozenInstanceError, MontyExit


class MissingType:
    """``dataclasses.MISSING``'s type: one instance exists, and no more can be made."""

    __slots__ = ()

    def __new__(cls, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"]("cannot create 'dataclasses._MISSING_TYPE' instances")
        )

    def __repr__(self) -> str:
        return f"<dataclasses._MISSING_TYPE object at {hex(id(self))}>"


MISSING = object.__new__(MissingType)


class SandboxField:
    """``dataclasses.Field``: what ``field()`` returns and the decorator adopts.

    ``metadata`` and ``_field_type`` are the two members whose objects this port does not
    implement, so reading either raises the refusal the reference documents.
    """

    __slots__ = (
        "compare",
        "default",
        "default_factory",
        "doc",
        "hash",
        "init",
        "kw_only",
        "name",
        "repr",
        "type",
    )

    def __init__(
        self,
        default: Any = MISSING,
        default_factory: Any = MISSING,
        init: bool = True,
        repr: bool = True,
        hash: Any = None,
        compare: bool = True,
        kw_only: Any = MISSING,
        doc: str | None = None,
    ) -> None:
        self.name: Any = None
        self.type: Any = None
        self.default = default
        self.default_factory = default_factory
        self.init = init
        self.repr = repr
        self.hash = hash
        self.compare = compare
        self.kw_only = kw_only
        self.doc = doc

    def __repr__(self) -> str:
        return (
            f"Field(name={self.name!r},type={self.type!r},"
            f"default={_missing_repr(self.default)},"
            f"default_factory={_missing_repr(self.default_factory)},"
            f"init={self.init!r},repr={self.repr!r},hash={self.hash!r},"
            f"compare={self.compare!r},metadata=mappingproxy({{}}),"
            f"kw_only={_missing_repr(self.kw_only)},doc={self.doc!r},_field_type=None)"
        )

    def __getattr__(self, name: str) -> Any:
        if name == "metadata":
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    "Field.metadata is not yet supported, types.MappingProxyType is not "
                    "implemented"
                )
            )
        if name == "_field_type":
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    "dataclasses._FIELD is not yet supported, types.MappingProxyType is not "
                    "implemented"
                )
            )
        # A plain host ``AttributeError``: class creation asks for ``__set_name__`` with
        # ``getattr(value, name, None)``, and the sandbox-facing wording comes from the
        # interpreter's own instance path.
        raise AttributeError(name)


def _missing_repr(value: Any) -> str:
    return "MISSING" if value is MISSING else repr(value)


#: ``field()``'s arguments that exist and read back, with CPython's defaults.
_FIELD_SUPPORTED = {"default": MISSING, "default_factory": MISSING}
#: ``field()``'s other arguments, which this port refuses at the call.
_FIELD_REFUSED = {
    "init": True,
    "repr": True,
    "hash": None,
    "compare": True,
    "metadata": None,
    "kw_only": False,
    "doc": None,
}


def field_marker(**kwargs: Any) -> SandboxField:
    """``dataclasses.field(...)``: ``default``/``default_factory``, everything else refused."""
    for name in _FIELD_REFUSED:
        if name in kwargs and kwargs[name] is not _FIELD_REFUSED[name]:
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    f"field() does not yet support the {name} argument"
                )
            )
        kwargs.pop(name, None)
    unknown = [name for name in kwargs if name not in _FIELD_SUPPORTED]
    if unknown:
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"field() got an unexpected keyword argument '{unknown[0]}'"
            )
        )
    default = kwargs.get("default", MISSING)
    default_factory = kwargs.get("default_factory", MISSING)
    if default is not MISSING and default_factory is not MISSING:
        raise MontyExit(
            EXCEPTION_CLASSES["ValueError"]("cannot specify both default and default_factory")
        )
    return SandboxField(default=default, default_factory=default_factory)


#: ``@dataclass(...)``'s options, the two this port honours and the rest it refuses.
_OPTIONS_REFUSED = {
    "init": True,
    "repr": True,
    "order": False,
    "unsafe_hash": False,
    "kw_only": False,
    "slots": False,
    "weakref_slot": False,
    "match_args": True,
}


def make_dataclass_decorator(interp: Any) -> Any:
    wrappers: dict[tuple[Any, ...], Any] = {}

    def dataclass(
        cls: Any = None, *, eq: bool = True, frozen: bool = False, **options: Any
    ) -> Any:
        for name in _OPTIONS_REFUSED:
            if name in options and options[name] is not _OPTIONS_REFUSED[name]:
                raise MontyExit(
                    EXCEPTION_CLASSES["NotImplementedError"](
                        f"dataclass() does not yet support the {name} option"
                    )
                )
            options.pop(name, None)
        if options:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"dataclass() got an unexpected keyword argument '{next(iter(options))}'"
                )
            )
        key = (bool(eq), bool(frozen), cls is None)
        if cls is not None and key in wrappers:
            return apply_dataclass(interp, cls, eq=bool(eq), frozen=bool(frozen))
        wrap = _wrap(interp, bool(eq), bool(frozen))
        wrappers[key] = wrap
        if cls is None:
            # ``dataclass(frozen=True) is dataclass(frozen=True)``: one wrapper per option set.
            return wrap
        return wrap(cls)

    return dataclass


def _wrap(interp: Any, eq: bool, frozen: bool) -> Any:
    def wrap(klass: Any) -> Any:
        return apply_dataclass(interp, klass, eq=eq, frozen=frozen)

    return NativeFunction("dataclass", wrap)


def apply_dataclass(interp: Any, cls: Any, *, eq: bool, frozen: bool) -> Any:
    if not isinstance(cls, SandboxClass):
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"dataclass() should be called on a class, not '{interp.type_name(cls)}'"
            )
        )
    annotations = _annotations_of(interp, cls)
    fields: list[SandboxField] = []
    for name, annotation in annotations.items():
        if _is_initvar(annotation):
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    f"dataclass() does not yet support InitVar (field {name}), which would "
                    "become an ordinary field"
                )
            )
        if _is_classvar(annotation):
            continue
        marker = cls.namespace.get(name)
        if isinstance(marker, SandboxField):
            item = marker
        elif isinstance(marker, Field):
            item = SandboxField(
                default=marker.default if marker.has_default else MISSING,
                default_factory=(
                    MISSING if marker.default_factory is None else marker.default_factory
                ),
            )
            if marker.has_default and _mutable(marker.default):
                raise _mutable_error(marker.default, name)
        else:
            item = SandboxField()
            if name in cls.namespace:
                if _mutable(marker):
                    raise _mutable_error(marker, name)
                item.default = marker
        item.name = name
        item.type = annotation
        if item.kw_only is MISSING:
            item.kw_only = False
        fields.append(item)
    _check_ordering(fields)
    cls.dataclass_fields = fields
    # The mapping a snippet reads: ``name -> Field``, in definition order.
    cls.namespace["__dataclass_fields__"] = {item.name: item for item in fields}
    cls.is_dataclass = True
    cls.dataclass_params = _Params(eq=eq, frozen=frozen)
    cls.namespace["__dataclass_params__"] = cls.dataclass_params
    cls.namespace["__init__"] = NativeFunction("__init__", _make_init(interp, cls, fields))
    cls.namespace["__repr__"] = NativeFunction("__repr__", _make_repr(interp, cls, fields))
    if eq:
        cls.namespace["__eq__"] = NativeFunction("__eq__", _make_eq(interp, cls, fields))
        cls.namespace["__hash__"] = (
            NativeFunction("__hash__", _make_hash(interp, cls, fields)) if frozen else None
        )
    if frozen:
        cls.namespace["__setattr__"] = NativeFunction("__setattr__", _frozen_setattr(cls, fields))
    if "__match_args__" not in cls.namespace:
        cls.namespace["__match_args__"] = tuple(item.name for item in fields)
    return cls


class _Params:
    """``__dataclass_params__``: CPython's ten flags, normalised to what the decorator acted on."""

    __slots__ = (
        "eq",
        "frozen",
        "init",
        "kw_only",
        "match_args",
        "order",
        "repr",
        "slots",
        "unsafe_hash",
        "weakref_slot",
    )

    def __init__(self, *, eq: bool, frozen: bool) -> None:
        self.init = True
        self.repr = True
        self.eq = eq
        self.order = False
        self.unsafe_hash = False
        self.frozen = frozen
        self.match_args = True
        self.kw_only = False
        self.slots = False
        self.weakref_slot = False

    def __repr__(self) -> str:
        return (
            f"_DataclassParams(init={self.init!r},repr={self.repr!r},eq={self.eq!r},"
            f"order={self.order!r},unsafe_hash={self.unsafe_hash!r},frozen={self.frozen!r},"
            f"match_args={self.match_args!r},kw_only={self.kw_only!r},slots={self.slots!r},"
            f"weakref_slot={self.weakref_slot!r})"
        )


def _annotations_of(interp: Any, cls: SandboxClass) -> dict[str, Any]:
    try:
        annotations = interp.getattr(cls, "__annotations__") or {}
    except MontyExit:
        annotations = {}
    if isinstance(annotations, dict):
        return annotations
    # A compiled class body keeps its annotations as a spec; the names are its fields, in order.
    return {name: None for name in annotations.entries}


def _text_of(annotation: Any) -> str | None:
    if isinstance(annotation, str):
        return annotation
    name = getattr(annotation, "__name__", None)
    return name if isinstance(name, str) else None


def _is_classvar(annotation: Any) -> bool:
    """A ``ClassVar`` object, its alias, or a string/``ForwardRef`` spelling by text."""
    text = _text_of(annotation)
    if text is not None:
        return text.startswith("ClassVar") or ".ClassVar" in text
    origin = getattr(annotation, "__origin__", None)
    return getattr(origin, "__name__", None) == "ClassVar" or _qualname(annotation) == "ClassVar"


def _is_initvar(annotation: Any) -> bool:
    text = _text_of(annotation)
    if text is not None:
        return text.startswith("InitVar") or ".InitVar" in text
    origin = getattr(annotation, "__origin__", None)
    return getattr(origin, "__name__", None) == "InitVar" or _qualname(annotation) == "InitVar"


def _qualname(value: Any) -> str:
    name = getattr(value, "_name", None) or getattr(value, "__qualname__", None)
    return name if isinstance(name, str) else ""


def _mutable(value: Any) -> bool:
    return isinstance(value, list | dict | set | bytearray)


def _mutable_error(value: Any, name: str) -> MontyExit:
    kind = type(value).__name__
    return MontyExit(
        EXCEPTION_CLASSES["ValueError"](
            f"mutable default <class '{kind}'> for field {name} is not allowed: use "
            "default_factory"
        )
    )


def _has_default(item: SandboxField) -> bool:
    return item.default is not MISSING or item.default_factory is not MISSING


def _check_ordering(fields: list[SandboxField]) -> None:
    seen: SandboxField | None = None
    for item in fields:
        if _has_default(item):
            seen = item
        elif seen is not None:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"non-default argument '{item.name}' follows default argument '{seen.name}'"
                )
            )


def _frozen_setattr(cls: SandboxClass, fields: list[SandboxField]) -> Any:
    names = {item.name for item in fields}

    def __setattr__(self: Any, name: str, value: Any) -> None:
        if not isinstance(self, SandboxInstance) or self.cls is not cls:
            raise MontyExit(
                EXCEPTION_CLASSES["FrozenInstanceError"](f"cannot assign to field {name!r}")
            )
        if name in names:
            raise MontyExit(
                EXCEPTION_CLASSES["FrozenInstanceError"](f"cannot assign to field {name!r}")
            )
        object.__setattr__(self, name, value)

    return __setattr__


def _make_init(interp: Any, cls: SandboxClass, fields: list[SandboxField]) -> Any:
    def __init__(self: Any, *args: Any, **kwargs: Any) -> None:
        if len(args) > len(fields):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{cls.name}.__init__() takes {len(fields) + 1} positional arguments but "
                    f"{len(args) + 1} were given"
                )
            )
        values: dict[str, Any] = {}
        for index, item in enumerate(fields):
            if index < len(args):
                values[item.name] = args[index]
                continue
            if item.name in kwargs:
                values[item.name] = kwargs.pop(item.name)
                continue
            if item.default_factory is not MISSING:
                values[item.name] = interp.call(item.default_factory, (), {}, None)
                continue
            if item.default is not MISSING:
                values[item.name] = item.default
                continue
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{cls.name}.__init__() missing 1 required positional argument: '{item.name}'"
                )
            )
        if kwargs:
            key = next(iter(kwargs))
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{cls.name}.__init__() got an unexpected keyword argument '{key}'"
                )
            )
        for name, value in values.items():
            self.attrs[name] = value
        found, post_init = cls.lookup("__post_init__")
        if found:
            interp.call(post_init, (self,), {}, None)

    return __init__


def _make_repr(interp: Any, cls: SandboxClass, fields: list[SandboxField]) -> Any:
    def __repr__(self: Any) -> str:
        parts = []
        for item in fields:
            value = self.attrs.get(item.name)
            parts.append(f"{item.name}={interp.repr_value(value)}")
        return f"{cls.name}({', '.join(parts)})"

    return __repr__


def _make_eq(interp: Any, cls: SandboxClass, fields: list[SandboxField]) -> Any:
    def __eq__(self: Any, other: Any) -> Any:
        if not isinstance(other, SandboxInstance) or other.cls is not cls:
            return NotImplemented
        for item in fields:
            left = self.attrs.get(item.name)
            right = other.attrs.get(item.name)
            if not interp.rich_eq(left, right):
                return False
        return True

    return __eq__


def _make_hash(interp: Any, cls: SandboxClass, fields: list[SandboxField]) -> Any:
    """CPython's generated ``__hash__``: the hash of the field tuple, so ``eq`` implies it."""

    def __hash__(self: Any) -> int:
        if not isinstance(self, SandboxInstance):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{cls.name}.__hash__() requires a class instance as self, "
                    f"not '{interp.type_name(self)}'"
                )
            )
        values = tuple(interp.getattr(self, item.name) for item in fields)
        try:
            return hash(values)
        except MontyExit:
            raise
        except TypeError as exc:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"](str(exc))) from None

    return __hash__


def is_dataclass(interp: Any, value: Any) -> bool:
    """``dataclasses.is_dataclass``: a decorated class, or an instance of one."""
    if isinstance(value, SandboxClass):
        return value.is_dataclass
    if isinstance(value, SandboxInstance):
        return value.cls.is_dataclass
    return False


def is_frozen(cls: SandboxClass) -> bool:
    return any(
        klass.is_dataclass and bool(getattr(klass.dataclass_params, "frozen", False))
        for klass in cls.mro
    )


def frozen_error(name: str) -> MontyExit:
    return MontyExit(FrozenInstanceError(f"cannot assign to field {name!r}"))


def build_module(interp: Any, module_class: Any) -> Any:
    """The ``dataclasses`` module: the two helpers, the sentinel, ``Field`` and the error."""
    field_class = NativeClass("Field", SandboxField, None, interp)
    missing_class = NativeClass("_MISSING_TYPE", MissingType, "dataclasses._MISSING_TYPE", interp)
    interp.native_classes.setdefault(SandboxField, field_class)
    interp.native_classes.setdefault(MissingType, missing_class)
    return module_class(
        "dataclasses",
        {
            "dataclass": NativeFunction("dataclass", make_dataclass_decorator(interp)),
            "field": NativeFunction("field", field_marker),
            "FrozenInstanceError": FrozenInstanceError,
            "Field": field_class,
            "MISSING": MISSING,
            "is_dataclass": NativeFunction(
                "is_dataclass", lambda value: is_dataclass(interp, value)
            ),
        },
    )
