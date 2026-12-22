"""``@dataclass`` for sandbox classes.

Per ``docs/limitations/dataclasses.md`` only ``eq=`` and ``frozen=`` are accepted, ``field()``
understands ``default=``/``default_factory=``, and ``__post_init__`` runs; ``fields()``,
``asdict()``, ``astuple()`` and ``replace()`` do not exist, and every other option or argument
raises ``NotImplementedError`` where it is written.
"""

from __future__ import annotations

import threading
from typing import Any

from sandbox.rt.classes import Field, NativeClass, NativeFunction, SandboxClass, SandboxInstance
from sandbox.rt.exceptions import EXCEPTION_CLASSES, FrozenInstanceError, MontyExit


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


# An operand error names the host type, so the class carries the spelling a snippet expects.
MissingType.__name__ = "dataclasses._MISSING_TYPE"
MissingType.__qualname__ = "_MISSING_TYPE"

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
            f"default={self.default!r},"
            f"default_factory={self.default_factory!r},"
            f"init={self.init!r},repr={self.repr!r},hash={self.hash!r},"
            f"compare={self.compare!r},metadata=mappingproxy({{}}),"
            f"kw_only={self.kw_only!r},doc={self.doc!r},_field_type=None)"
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


_HASH_MISSING = object()


def _declared(value: Any) -> bool:
    """Did the class body itself write a usable ``__eq__``?

    A sandbox function is not host-callable, so ``callable()`` alone would miss it.
    """
    from sandbox.rt.classes import BoundMethod, NativeFunction, SandboxFunction

    if isinstance(value, SandboxFunction | NativeFunction | BoundMethod):
        return True
    return callable(value)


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
    wrappers: dict[tuple[bool, bool], Any] = {}

    def dataclass(
        cls: Any = None, /, *, eq: bool = True, frozen: bool = False, **options: Any
    ) -> Any:
        for name in _OPTIONS_REFUSED:
            # The reference reads each option for truth, so ``eq=(1,)`` enables equality and
            # ``match_args=()`` disables it, whatever object carries the answer.
            if name in options and bool(options[name]) is not _OPTIONS_REFUSED[name]:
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
        key = (bool(eq), bool(frozen))
        if key not in wrappers:

            def wrap(cls: Any) -> Any:
                return apply_dataclass(interp, cls, eq=key[0], frozen=key[1])

            wrap.__qualname__ = "dataclass.<locals>.wrap"

            # One wrapper per option set, named as CPython's nested ``def wrap`` is.
            wrappers[key] = NativeFunction("dataclass", wrap)
        return wrappers[key] if cls is None else wrappers[key](cls)

    return dataclass


def apply_dataclass(interp: Any, cls: Any, *, eq: bool, frozen: bool) -> Any:
    if not isinstance(cls, SandboxClass):
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"dataclass() should be called on a class, not '{interp.type_name(cls)}'"
            )
        )
    annotations = _annotations_of(interp, cls)
    fields: list[SandboxField] = []
    names: list[str] = []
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
        # The class attribute is the default a snippet reads; a factory or a bare annotation
        # leaves no value behind, as CPython's decorator does.
        if item.default is not MISSING:
            cls.namespace[name] = item.default
        else:
            cls.namespace.pop(name, None)
        if item.kw_only is MISSING:
            item.kw_only = False
        fields.append(item)
        names.append(name)
    _check_ordering(fields)
    cls.dataclass_fields = fields
    # The mapping a snippet reads: ``name -> Field``, in definition order.
    cls.namespace["__dataclass_fields__"] = {item.name: item for item in fields}
    cls.is_dataclass = True
    cls.dataclass_params = _DataclassParams(eq=eq, frozen=frozen)
    cls.namespace["__dataclass_params__"] = cls.dataclass_params
    # The generated methods keep this snapshot, taken as each field was adopted: a shared
    # ``field()`` object may be adopted again (even twice by one class) and change its name.
    specs = [
        _Spec(name, item.default, item.default_factory)
        for name, item in zip(names, fields, strict=True)
    ]
    # Whether the hook exists is decided now, but the generated ``__init__`` reads
    # ``self.__post_init__`` per call, so a later reassignment on the class wins.
    found_post_init, post_init = cls.lookup("__post_init__")
    if found_post_init:
        try:
            # A descriptor the class namespace holds is read with no instance; one whose
            # ``__get__`` refuses means there is no hook at all.
            interp.unbind_descriptor(post_init, cls)
        except MontyExit as exc:
            if not isinstance(exc.value, AttributeError):
                raise
            found_post_init = False
    # A dunder the class body wrote itself stays: the decorator only fills in the missing ones.
    written = cls.namespace
    if not callable(written.get("__init__")):
        cls.namespace["__init__"] = _make_init(interp, cls, specs, found_post_init, frozen=frozen)
    if not callable(written.get("__repr__")):
        cls.namespace["__repr__"] = _make_repr(interp, cls, specs)
    body_eq = callable(written.get("__eq__"))
    class_hash = written.get("__hash__", MISSING)
    # CPython's ``has_explicit_hash``: the ``None`` class creation inserts beside a body
    # ``__eq__`` is the implicit opt-out, not an author's answer.
    has_explicit_hash = not (class_hash is MISSING or (class_hash is None and body_eq))
    if eq and not body_eq:
        cls.namespace["__eq__"] = _make_eq(interp, cls, specs)
    if eq:
        if has_explicit_hash:
            # A ``__hash__`` the body wrote is the author's own, keyed on or left out.
            pass
        elif frozen:
            cls.namespace["__hash__"] = _make_hash(interp, cls, specs)
        else:
            cls.namespace["__hash__"] = None
    if frozen:
        if "__setattr__" in cls.namespace:
            # CPython's ``_set_new_attribute`` refuses to replace one it finds there.
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"Cannot overwrite attribute __setattr__ in class {cls.bare_name()}"
                )
            )
        setattr_fn, delattr_fn = _frozen_setattr(interp, cls, specs)
        cls.namespace["__setattr__"] = setattr_fn
        cls.namespace["__delattr__"] = delattr_fn
    if "__match_args__" not in cls.namespace:
        cls.namespace["__match_args__"] = tuple(item.name for item in specs)
    return cls


class _DataclassParams:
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


class _Spec:
    """One field as the generated methods see it: a snapshot of what was adopted.

    A single ``field()`` object may be adopted by more than one class, and each adoption
    rewrites its name; the methods built for a class keep the snapshot taken for it.
    """

    __slots__ = ("default", "default_factory", "name")

    def __init__(self, name: str, default: Any, default_factory: Any) -> None:
        self.name = name
        self.default = default
        self.default_factory = default_factory


def _annotations_of(interp: Any, cls: SandboxClass) -> dict[str, Any]:
    try:
        annotations = interp.getattr(cls, "__annotations__") or {}
    except MontyExit:
        annotations = {}
    if isinstance(annotations, dict):
        return annotations
    # A compiled class body keeps its annotations as a spec; the names are its fields, in order.
    return {name: None for name in annotations.entries}


def _safe_attr(value: Any, name: str) -> Any:
    """A typing alias refuses attribute reads with the sandbox's error; treat it as absent."""
    try:
        return getattr(value, name, None)
    except MontyExit:
        return None


def _text_of(annotation: Any) -> str | None:
    if isinstance(annotation, str):
        return annotation
    name = _safe_attr(annotation, "__name__")
    return name if isinstance(name, str) else None


def _origin_text(annotation: Any) -> str:
    """The name a typed alias was made from: ``ClassVar[int]`` answers ``ClassVar``."""
    origin = _safe_attr(annotation, "__origin__")
    if origin is None:
        return ""
    for attr in ("__name__", "_name"):
        name = _safe_attr(origin, attr)
        if isinstance(name, str):
            return name
    return repr(origin).rsplit(".", 1)[-1]


def _is_classvar(annotation: Any) -> bool:
    """A ``ClassVar`` object, its alias, or a string/``ForwardRef`` spelling by text."""
    text = _text_of(annotation)
    if text is not None:
        return text.startswith("ClassVar") or ".ClassVar" in text
    return _origin_text(annotation) == "ClassVar" or _qualname(annotation) == "ClassVar"


def _is_initvar(annotation: Any) -> bool:
    text = _text_of(annotation)
    if text is not None:
        return text.startswith("InitVar") or ".InitVar" in text
    return _origin_text(annotation) == "InitVar" or _qualname(annotation) == "InitVar"


def _qualname(value: Any) -> str:
    name = _safe_attr(value, "_name") or _safe_attr(value, "__qualname__")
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


def _check_ordering(fields: list[Any]) -> None:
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


class _FactorySentinel:
    """The default a factory field's parameter carries until the body runs."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<dataclasses._HAS_DEFAULT_FACTORY_CLASS>"


_FACTORY_SENTINEL = _FactorySentinel()
_ACTIVE_REPRS = threading.local()


def _sandbox_def(
    interp: Any, cls: SandboxClass, name: str, signature: str, body: str, namespace: dict
) -> Any:
    """Build a generated method the way CPython does: as a real ``def`` and then compiled.

    The signature is what makes argument binding, its arity wording and a field named ``self``
    behave like hand-written code; the body delegates to a helper this module injects.
    """
    from sandbox.parser import parse
    from sandbox.parser.scope import analyse
    from sandbox.rt.frame import Frame

    source = f"def {name}({signature}):\n    {body}\n"
    program = parse(source, "<dataclass>")
    root = analyse(program)
    node = program.module["body"][0]
    frame = Frame("[dataclass]", root, {}, namespace, None, interp, qualname=cls.name)
    function = interp.make_function(node, frame)
    function.globals = namespace
    # Argument-binding errors name the method the way CPython's generated code does.
    function.name = function.qualname
    return function


def _store_field(interp: Any, instance: Any, name: str, value: Any, *, frozen: bool) -> None:
    """CPython's generated ``__init__``: ``object.__setattr__`` when frozen, else ``self.x``."""
    if frozen:
        interp.object_setattr(instance, name, value)
    else:
        interp.setattr(instance, name, value)


def _make_init(
    interp: Any, cls: SandboxClass, fields: list[Any], post_init: bool, *, frozen: bool
) -> Any:
    receiver = "__dataclass_self__" if any(item.name == "self" for item in fields) else "self"
    namespace: dict[str, Any] = {}
    parameters = [receiver]
    for index, item in enumerate(fields):
        if item.default_factory is not MISSING:
            parameters.append(f"{item.name}=_DC_FACTORY")
        elif item.default is not MISSING:
            key = f"_DC_DEFAULT_{index}"
            namespace[key] = item.default
            parameters.append(f"{item.name}={key}")
        else:
            parameters.append(item.name)

    def dc_init(instance: Any, *values: Any) -> None:
        for item, value in zip(fields, values, strict=False):
            if value is _FACTORY_SENTINEL:
                value = interp.call(item.default_factory, (), {}, None)
            _store_field(interp, instance, item.name, value, frozen=frozen)
        if post_init:
            interp.call(interp.getattr(instance, "__post_init__"), (), {}, None)

    namespace["_DC_FACTORY"] = _FACTORY_SENTINEL
    namespace["_dc_init"] = NativeFunction("_dc_init", dc_init)
    arguments = ", ".join(
        receiver if index == 0 else name
        for index, name in enumerate([receiver, *(item.name for item in fields)])
    )
    body = f"return _dc_init({arguments})"
    return _sandbox_def(interp, cls, "__init__", ", ".join(parameters), body, namespace)


def _make_repr(interp: Any, cls: SandboxClass, fields: list[Any]) -> Any:
    namespace: dict[str, Any] = {}

    def dc_repr(instance: Any) -> str:
        active = getattr(_ACTIVE_REPRS, "ids", None)
        if active is None:
            active = _ACTIVE_REPRS.ids = set()
        if id(instance) in active:
            return "..."
        active.add(id(instance))
        try:
            # Ordinary attribute access, as CPython's generated ``__repr__`` uses: an unset
            # field raises, and ``__class__`` answers the class object.
            parts = [
                f"{item.name}={interp.repr_value(interp.getattr(instance, item.name))}"
                for item in fields
            ]
        finally:
            active.discard(id(instance))
        return f"{cls.name}({', '.join(parts)})"

    namespace["_dc_repr"] = NativeFunction("_dc_repr", dc_repr)
    return _sandbox_def(interp, cls, "__repr__", "self", "return _dc_repr(self)", namespace)


def _make_eq(interp: Any, cls: SandboxClass, fields: list[Any]) -> Any:
    from sandbox.rt.ops import truth

    namespace: dict[str, Any] = {}

    def dc_eq(instance: Any, other: Any) -> Any:
        # A field may hold the class itself (``__class__``): a class is not an instance, so the
        # generated equality refuses it and the operator falls back to identity.
        if not isinstance(instance, SandboxInstance) or isinstance(instance, SandboxClass):
            return NotImplemented
        if instance is other:
            # CPython compares the field tuples, and a tuple of identical items is equal
            # without recursing, which is what keeps ``cyc == cyc`` from overflowing.
            return True
        if not isinstance(other, SandboxInstance) or other.cls is not cls:
            return NotImplemented
        # An instance compared with itself is equal without reading a field: that is what
        # resolves a cyclic dataclass against itself instead of recursing, and it leaves two
        # distinct instances sharing a field object to that field's own `__eq__`.
        if instance is other:
            return True
        for item in fields:
            # Read through the attribute protocol: a field the constructor never set raises.
            left = interp.getattr(instance, item.name)
            right = interp.getattr(other, item.name)
            if not truth(interp, interp.rich_eq(left, right)):
                return False
        return True

    namespace["_dc_eq"] = NativeFunction("_dc_eq", dc_eq)
    return _sandbox_def(
        interp, cls, "__eq__", "self, other", "return _dc_eq(self, other)", namespace
    )


def _make_hash(interp: Any, cls: SandboxClass, fields: list[Any]) -> Any:
    """CPython's generated ``__hash__``: the hash of the field tuple, so ``eq`` implies it."""
    namespace: dict[str, Any] = {}

    def dc_hash(instance: Any) -> int:
        values = tuple(instance.attrs.get(item.name) for item in fields)
        try:
            return hash(values)
        except MontyExit:
            raise
        except TypeError as exc:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"](str(exc))) from None

    namespace["_dc_hash"] = NativeFunction("_dc_hash", dc_hash)
    return _sandbox_def(interp, cls, "__hash__", "self", "return _dc_hash(self)", namespace)


def _frozen_setattr(interp: Any, cls: SandboxClass, fields: list[Any]) -> Any:
    namespace: dict[str, Any] = {}

    def dc_setattr(instance: Any, name: str, value: Any) -> None:
        del instance, value
        raise MontyExit(
            EXCEPTION_CLASSES["FrozenInstanceError"](f"cannot assign to field {name!r}")
        )

    def dc_delattr(instance: Any, name: str) -> None:
        del instance
        raise MontyExit(EXCEPTION_CLASSES["FrozenInstanceError"](f"cannot delete field {name!r}"))

    namespace["_dc_setattr"] = NativeFunction("_dc_setattr", dc_setattr)
    namespace["_dc_delattr"] = NativeFunction("_dc_delattr", dc_delattr)
    return (
        _sandbox_def(
            interp,
            cls,
            "__setattr__",
            "self, name, value",
            "return _dc_setattr(self, name, value)",
            namespace,
        ),
        _sandbox_def(
            interp, cls, "__delattr__", "self, name", "return _dc_delattr(self, name)", namespace
        ),
    )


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
    # Each type reports the module a snippet imports it from, not the file it lives in.
    field_class = NativeClass("Field", SandboxField, "dataclasses.Field", interp, heap=True)
    params_class = NativeClass(
        "_DataclassParams", _DataclassParams, "dataclasses._DataclassParams", interp, heap=True
    )
    missing_class = NativeClass("_MISSING_TYPE", MissingType, "dataclasses._MISSING_TYPE", interp)
    interp.native_modules.setdefault(FrozenInstanceError, "dataclasses")
    interp.native_classes.setdefault(SandboxField, field_class)
    interp.native_classes.setdefault(_DataclassParams, params_class)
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
