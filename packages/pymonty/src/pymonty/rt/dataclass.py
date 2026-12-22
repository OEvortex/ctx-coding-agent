"""``@dataclass`` for sandbox classes.

Per ``docs/limitations/dataclasses.md`` only ``eq=`` and ``frozen=`` are accepted, ``field()``
understands ``default=``/``default_factory=``, and ``__post_init__`` runs; ``fields()`` and
``asdict()`` do not exist.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import Field, NativeFunction, SandboxClass, SandboxInstance
from pymonty.rt.exceptions import EXCEPTION_CLASSES, FrozenInstanceError, MontyExit

MISSING = object()


class DataclassField:
    """One field of a dataclass: its name, default (or factory) and whether it has one."""

    __slots__ = ("default", "factory", "has_default", "name")

    def __init__(self, name: str, default: Any, factory: Any, has_default: bool) -> None:
        self.name = name
        self.default = default
        self.factory = factory
        self.has_default = has_default

    def __repr__(self) -> str:
        return f"DataclassField({self.name})"


def field_marker(default: Any = MISSING, default_factory: Any = MISSING) -> Field:
    """``dataclasses.field(...)``."""
    if default is not MISSING and default_factory is not MISSING:
        raise MontyExit(
            EXCEPTION_CLASSES["ValueError"]("cannot specify both default and default_factory")
        )
    if default_factory is not MISSING:
        return Field(default_factory=default_factory)
    return Field(
        default=None if default is MISSING else default, has_default=default is not MISSING
    )


def make_dataclass_decorator(interp: Any) -> Any:
    def dataclass(
        cls: Any = None,
        *,
        eq: bool = True,
        frozen: bool = False,
        init: bool = True,
        repr: bool = True,
        order: bool = False,
        unsafe_hash: bool = False,
        kw_only: bool = False,
        slots: bool = False,
        weakref_slot: bool = False,
        match_args: bool = True,
    ) -> Any:
        rejected = [
            name
            for name, value, allowed in (
                ("init", init, True),
                ("repr", repr, True),
                ("order", order, False),
                ("unsafe_hash", unsafe_hash, False),
                ("kw_only", kw_only, False),
                ("slots", slots, False),
                ("weakref_slot", weakref_slot, False),
                ("match_args", match_args, True),
            )
            if value is not allowed
        ]
        if rejected:
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    f"dataclass option {rejected[0]}= is not supported by the Monty subset"
                )
            )

        def wrap(klass: Any) -> Any:
            return apply_dataclass(interp, klass, eq=eq, frozen=frozen)

        if cls is None:
            return wrap
        return wrap(cls)

    return dataclass


def apply_dataclass(interp: Any, cls: SandboxClass, *, eq: bool, frozen: bool) -> SandboxClass:
    if not isinstance(cls, SandboxClass):
        raise MontyExit(EXCEPTION_CLASSES["TypeError"]("dataclass() expects a class"))
    fields: list[DataclassField] = []
    for base in cls.bases:
        if isinstance(base, SandboxClass) and base.is_dataclass:
            fields.extend(base.dataclass_fields)
    annotations = cls.namespace.get("__annotations__") or {}
    if not isinstance(annotations, dict):
        # A compiled class body keeps its annotations as a spec; the fields are its names, in
        # declaration order. Evaluating them is ``get_type_hints``' job, not the decorator's.
        annotations = {name: None for name in annotations.entries}
    for name in annotations:
        default = MISSING
        factory = None
        has_default = False
        if name in cls.namespace:
            value = cls.namespace[name]
            if isinstance(value, Field):
                factory = value.default_factory
                if value.has_default:
                    default = value.default
                has_default = value.has_default or factory is not None
            else:
                default = value
                has_default = True
        fields.append(DataclassField(name, default, factory, has_default))
    cls.dataclass_fields = fields
    cls.is_dataclass = True
    cls.dataclass_params = {"eq": eq, "frozen": frozen}
    cls.namespace["__init__"] = NativeFunction("__init__", _make_init(interp, cls, fields))
    cls.namespace["__repr__"] = NativeFunction("__repr__", _make_repr(interp, cls, fields))
    if eq:
        cls.namespace["__eq__"] = NativeFunction("__eq__", _make_eq(interp, cls, fields))
        cls.namespace["__hash__"] = (
            None if not frozen else NativeFunction("__hash__", _make_hash(interp, cls, fields))
        )
    cls.namespace["__match_args__"] = tuple(item.name for item in fields)
    return cls


def _make_init(interp: Any, cls: SandboxClass, fields: list[DataclassField]) -> Any:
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
            if item.factory is not None:
                values[item.name] = interp.call(item.factory, (), {}, None)
                continue
            if item.has_default:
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


def _make_repr(interp: Any, cls: SandboxClass, fields: list[DataclassField]) -> Any:
    def __repr__(self: Any) -> str:
        parts = []
        for item in fields:
            value = self.attrs.get(item.name)
            parts.append(f"{item.name}={interp.repr_value(value)}")
        return f"{cls.name}({', '.join(parts)})"

    return __repr__


def _make_eq(interp: Any, cls: SandboxClass, fields: list[DataclassField]) -> Any:
    def __eq__(self: Any, other: Any) -> Any:
        if not isinstance(other, SandboxInstance) or other.cls is not cls:
            return NotImplemented
        for item in fields:
            left = self.attrs.get(item.name)
            right = other.attrs.get(item.name)
            from pymonty.rt.ops import truth

            if not truth(interp, interp.rich_eq(left, right)):
                return False
        return True

    return __eq__


def _make_hash(interp: Any, cls: SandboxClass, fields: list[DataclassField]) -> Any:
    """CPython's generated ``__hash__``: the hash of the field tuple, so ``eq`` implies it.

    ``@dataclass(frozen=True, eq=True)`` alone generates one; a non-frozen dataclass is unhashable,
    and one with ``eq=False`` keeps whatever the class body left.
    """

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


def is_frozen(cls: SandboxClass) -> bool:
    return any(klass.is_dataclass and klass.dataclass_params.get("frozen") for klass in cls.mro)


def frozen_error(name: str) -> MontyExit:
    return MontyExit(FrozenInstanceError(f"cannot assign to field {name!r}"))
