"""Operator semantics: the parser gives precedence, this module gives coercion and dispatch.

For values that are ordinary host objects the operators are the host's own, so results and error
messages match CPython exactly. Sandbox instances dispatch their dunders through the interpreter
instead, in CPython's left-then-reflected order.
"""

from __future__ import annotations

import operator
import sys
from typing import Any

from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.formatting import percent_format
from pymonty.rt.resources import ResourceError

BINARY_OPS = {
    "Add": (operator.add, "__add__", "__radd__"),
    "Sub": (operator.sub, "__sub__", "__rsub__"),
    "Mult": (operator.mul, "__mul__", "__rmul__"),
    "MatMult": (operator.matmul, "__matmul__", "__rmatmul__"),
    "Div": (operator.truediv, "__truediv__", "__rtruediv__"),
    "Mod": (operator.mod, "__mod__", "__rmod__"),
    "Pow": (operator.pow, "__pow__", "__rpow__"),
    "LShift": (operator.lshift, "__lshift__", "__rlshift__"),
    "RShift": (operator.rshift, "__rshift__", "__rrshift__"),
    "BitOr": (operator.or_, "__or__", "__ror__"),
    "BitXor": (operator.xor, "__xor__", "__rxor__"),
    "BitAnd": (operator.and_, "__and__", "__rand__"),
    "FloorDiv": (operator.floordiv, "__floordiv__", "__rfloordiv__"),
}

UNARY_OPS = {
    "USub": (operator.neg, "__neg__"),
    "UAdd": (operator.pos, "__pos__"),
    "Invert": (operator.invert, "__invert__"),
    "Not": (operator.not_, "__bool__"),
}

COMPARE_OPS = {
    "Eq": (operator.eq, "__eq__", "__eq__"),
    "NotEq": (operator.ne, "__ne__", "__ne__"),
    "Lt": (operator.lt, "__lt__", "__gt__"),
    "LtE": (operator.le, "__le__", "__ge__"),
    "Gt": (operator.gt, "__gt__", "__lt__"),
    "GtE": (operator.ge, "__ge__", "__le__"),
}

_SYMBOLS = {
    "Add": "+",
    "Sub": "-",
    "Mult": "*",
    "MatMult": "@",
    "Div": "/",
    "Mod": "%",
    "Pow": "**",
    "LShift": "<<",
    "RShift": ">>",
    "BitOr": "|",
    "BitXor": "^",
    "BitAnd": "&",
    "FloorDiv": "//",
    "USub": "-",
    "UAdd": "+",
    "Invert": "~",
}


def _is_instance(interp: Any, value: Any) -> bool:
    return interp.is_sandbox_instance(value)


def preflight(interp: Any, op: str, left: Any, right: Any) -> None:
    """Refuse a result too big to build before the host builds it.

    ``docs/resource-limits.md:81`` — "Monty can reject oversized operations before allocating,
    for example ``'x' * 10**12``". The size of each of these results is computable from its
    operands, so with a ``max_memory`` set the budget is checked first and the allocation never
    happens; with no budget, or for any other operand shape, this is one compare.
    """
    tracker = getattr(interp, "resources", None)
    if tracker is None or tracker.max_memory is None:
        return
    try:
        if op == "Mult":
            _preflight_repeat(tracker, left, right)
        elif op == "Pow":
            _preflight_pow(tracker, left, right)
        elif op == "LShift":
            _preflight_lshift(tracker, left, right)
    except ResourceError as error:
        raise interp.resource_exit(error) from None


def _preflight_repeat(tracker: Any, left: Any, right: Any) -> None:
    """``'x' * n``, ``[0] * n``, ``bytes * n`` and their reflected forms."""
    sequence, count = (left, right) if _is_int(right) else (right, left)
    if not _is_int(count) or count < 1:
        return
    item_bytes = _item_bytes(sequence)
    if item_bytes:
        tracker.check_repeat_size(item_bytes, count)


def _item_bytes(value: Any) -> int:
    """Bytes one repetition of ``value`` occupies, or 0 when ``value`` is not repeatable."""
    if isinstance(value, str):
        return sys.getsizeof(value) - sys.getsizeof("")
    if isinstance(value, bytes | bytearray):
        return len(value)
    if isinstance(value, list | tuple):
        return _ITEM_BYTES[type(value)] * len(value)
    return 0


def _preflight_pow(tracker: Any, left: Any, right: Any) -> None:
    if not (_is_int(left) and _is_int(right)):
        return
    tracker.check_pow_size(abs(left).bit_length(), right)


def _preflight_lshift(tracker: Any, left: Any, right: Any) -> None:
    if not (_is_int(left) and _is_int(right)):
        return
    tracker.check_lshift_size(abs(left).bit_length(), right)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


#: Bytes one repeated item costs: a pointer per list/tuple slot, and the sequence's own payload.
_ITEM_BYTES = {list: 8, tuple: 8}


AUG_OPS = {
    "Add": (operator.iadd, "__iadd__"),
    "Sub": (operator.isub, "__isub__"),
    "Mult": (operator.imul, "__imul__"),
    "MatMult": (operator.imatmul, "__imatmul__"),
    "Div": (operator.itruediv, "__itruediv__"),
    "Mod": (operator.imod, "__imod__"),
    "Pow": (operator.ipow, "__ipow__"),
    "LShift": (operator.ilshift, "__ilshift__"),
    "RShift": (operator.irshift, "__irshift__"),
    "BitOr": (operator.ior, "__ior__"),
    "BitXor": (operator.ixor, "__ixor__"),
    "BitAnd": (operator.iand, "__iand__"),
    "FloorDiv": (operator.ifloordiv, "__ifloordiv__"),
}


#: The host containers whose augmented assignment Monty answers with the binary operation.
_AUGASSIGN_BINARY = (bytearray, bytes, frozenset, set, str, tuple)


def augassign(interp: Any, op: str, left: Any, right: Any) -> Any:
    """``left <op>= right``: the in-place dunder first, then the binary operation."""
    host, dunder = AUG_OPS[op]
    if op == "Mod" and isinstance(left, str | bytes | bytearray):
        return percent_format(interp, left, right)
    if _is_instance(interp, left):
        # classes.md: a class a snippet defines never sees an in-place dunder — `x += y` is
        # `x = x + y`. A native type still mutates in place, as the host operator does.
        return binop(interp, op, left, right)
    if op == "Mult" and isinstance(left, list | bytearray):
        # operators.md: `*=` on a mutable sequence replaces the value with `__rmul__`'s result,
        # else repeats in place so an alias observes the change.
        return _inplace_repeat(interp, left, right)
    preflight(interp, op, left, right)
    inplace = getattr(type(left), dunder, None)
    if type(left) in _AUGASSIGN_BINARY:
        # classes.md: the builtin containers keep the binary answer, so `alias = data;
        # data += [2]` leaves `alias` alone. A module type's own `__iadd__` still mutates —
        # and so does a subclass's, which is why this tests the type exactly: a Counter is a
        # dict, but `c |= Counter(...)` must run Counter's own `__ior__`.
        inplace = None
        host = BINARY_OPS[op][0]
    if inplace is not None:
        try:
            result = inplace(left, right)
        except MontyExit:
            raise
        except TypeError as exc:
            if _host_names_operand_pair(interp, left, right, str(exc)):
                raise _type_error(interp, op, left, right) from None
            raise interp.fail(exc) from None
        except Exception as exc:
            raise interp.fail(exc) from None
        if result is not NotImplemented:
            return result
    try:
        return host(left, right)
    except MontyExit:
        raise
    except TypeError as exc:
        if _host_names_operand_pair(interp, left, right, str(exc)):
            raise _type_error(interp, op, left, right) from None
        raise interp.fail(exc) from None
    except Exception as exc:
        raise interp.fail(exc) from None


def binop(interp: Any, op: str, left: Any, right: Any) -> Any:
    """``left <op> right``."""
    if op == "BitOr" and (isinstance(left, type) or isinstance(right, type)):
        # A type object's ``|`` builds a typing union. The host would build a
        # ``types.UnionType`` for a pair of classes, which the sandbox does not have.
        from pymonty.rt import typing_rt

        return typing_rt.union_or(left, right)
    host, forward, reflected = BINARY_OPS[op]
    if op == "Mod" and isinstance(left, str | bytes | bytearray):
        # format.md: the template's own printf formatter, so the directives and every refusal
        # carry Monty's wording ("%d requires a real number, not str").
        return percent_format(interp, left, right)
    if not _is_instance(interp, left) and not _is_instance(interp, right):
        preflight(interp, op, left, right)
        try:
            return host(left, right)
        except MontyExit:
            raise
        except TypeError as exc:
            if _host_names_operand_pair(interp, left, right, str(exc)):
                raise _type_error(interp, op, left, right) from None
            raise interp.fail(exc) from None
        except Exception as exc:
            raise interp.fail(exc) from None
    if op == "Mult" and _is_sequence(left) and _is_instance(interp, right):
        # operators.md: a user type's `__rmul__` runs before its `__index__` becomes the count.
        return _repeat_by_instance(interp, left, right)
    if _subclass_overrides(interp, left, right, reflected):
        # A reflected dunder the right operand's subclass defines wins over the left's.
        result = interp.call_dunder(right, reflected, (left,))
        if result is not _NOT_IMPLEMENTED:
            return result
        if _is_instance(interp, left):
            result = interp.call_dunder(left, forward, (right,))
            if result is not _NOT_IMPLEMENTED:
                return result
        raise _type_error(interp, op, left, right)
    if _is_instance(interp, left):
        result = interp.call_dunder(left, forward, (right,))
        if result is not _NOT_IMPLEMENTED:
            return result
    if _is_instance(interp, left) and _is_instance(interp, right) and left.cls is right.cls:
        # operators.md: two instances of the same class never retry the reflected dunder.
        raise _type_error(interp, op, left, right)
    if _is_instance(interp, right):
        result = interp.call_dunder(right, reflected, (left,))
        if result is not _NOT_IMPLEMENTED:
            return result
    raise _type_error(interp, op, left, right)


#: The builtin sequences whose ``*`` repeats them (a module's ``deque`` is left out: its
#: repetition is its own type's, reached through the host operator below).
_SEQUENCES = (str, bytes, bytearray, list, tuple)


def _is_sequence(value: Any) -> bool:
    return isinstance(value, _SEQUENCES)


def _subclass_overrides(interp: Any, left: Any, right: Any, dunder: str) -> bool:
    """Whether ``right``'s class is a subclass of ``left``'s that defines ``dunder`` itself."""
    if not (_is_instance(interp, left) and _is_instance(interp, right)):
        return False
    if left.cls is right.cls or left.cls not in right.cls.mro[1:]:
        return False
    return dunder in right.cls.namespace


def _repeat_by_instance(interp: Any, sequence: Any, count: Any) -> Any:
    """``sequence * count`` for a sandbox instance: its ``__rmul__``, else its ``__index__``."""
    result = interp.call_dunder(count, "__rmul__", (sequence,))
    if result is not _NOT_IMPLEMENTED:
        return result
    index = interp.call_dunder(count, "__index__", ())
    if index is _NOT_IMPLEMENTED:
        raise _sequence_type_error(interp, count)
    try:
        return sequence * int(index)
    except MontyExit:
        raise
    except Exception as exc:
        raise interp.fail(exc) from None


def _inplace_repeat(interp: Any, sequence: Any, count: Any) -> Any:
    """``sequence *= count`` for a mutable sequence, which a repeated list keeps its identity."""
    if _is_instance(interp, count):
        result = interp.call_dunder(count, "__rmul__", (sequence,))
        if result is not _NOT_IMPLEMENTED:
            return result
        index = interp.call_dunder(count, "__index__", ())
        if index is _NOT_IMPLEMENTED:
            raise _repeat_error(interp, count)
        count = int(index)
    try:
        return operator.imul(sequence, count)
    except MontyExit:
        raise
    except Exception as exc:
        raise interp.fail(exc) from None


def _sequence_type_error(interp: Any, count: Any) -> MontyExit:
    from pymonty.rt.exceptions import EXCEPTION_CLASSES

    return interp.fail(
        EXCEPTION_CLASSES["TypeError"](
            f"can't multiply sequence by non-int of type '{interp.type_name(count)}'"
        )
    )


def _repeat_error(interp: Any, count: Any) -> MontyExit:
    from pymonty.rt.exceptions import EXCEPTION_CLASSES

    return interp.fail(
        EXCEPTION_CLASSES["TypeError"](
            f"'{interp.type_name(count)}' object cannot be interpreted as an integer"
        )
    )


class _NotImplemented:
    __slots__ = ()

    def __repr__(self) -> str:
        return "NotImplemented"


_NOT_IMPLEMENTED = _NotImplemented()
#: The same sentinel, for :mod:`pymonty.rt.formatting`, which cannot import it at module load.
NOT_IMPLEMENTED = _NOT_IMPLEMENTED


def _host_names_operand(interp: Any, value: Any, message: str) -> bool:
    """Does ``message`` name ``value`` by the host's name for its type?

    ``len + 1`` reaches the host operator, whose refusal names the port's ``NativeFunction``
    instead of the sandbox's ``builtin_function_or_method``. A refusal that names no operand at
    all (``'int' object is not subscriptable`` from an in-place hook) is not rewording bait: it is
    the answer, and rewriting it would replace the hook's own error with the operator's.
    """
    host_name = type(value).__name__
    return interp.type_name(value) != host_name and host_name in message


def _host_names_operand_pair(interp: Any, left: Any, right: Any, message: str) -> bool:
    return _host_names_operand(interp, left, message) or _host_names_operand(
        interp, right, message
    )


def _type_error(interp: Any, op: str, left: Any, right: Any) -> MontyExit:
    from pymonty.rt.exceptions import EXCEPTION_CLASSES

    if op == "Mult":
        # exception_private.rs: a refused `*` names the side that is a sequence.
        if _is_sequence(left):
            return _repeat_error(interp, right)
        if _is_sequence(right):
            return interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    f"can't multiply sequence by non-int of type '{interp.type_name(left)}'"
                )
            )
    symbol = _SYMBOLS[op]
    message = (
        f"unsupported operand type(s) for {symbol}: "
        f"'{interp.type_name(left)}' and '{interp.type_name(right)}'"
    )
    return interp.fail(EXCEPTION_CLASSES["TypeError"](message))


def unary(interp: Any, op: str, value: Any) -> Any:
    host, dunder = UNARY_OPS[op]
    if op == "Not":
        return not truth(interp, value)
    if _is_instance(interp, value):
        result = interp.call_dunder(value, dunder, ())
        if result is not _NOT_IMPLEMENTED:
            return result
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"bad operand type for unary {_SYMBOLS.get(op, op)}: '{interp.type_name(value)}'"
            )
        )
    try:
        return host(value)
    except MontyExit:
        raise
    except TypeError as exc:
        if _host_names_operand(interp, value, str(exc)):
            raise interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    f"bad operand type for unary {_SYMBOLS.get(op, op)}: "
                    f"'{interp.type_name(value)}'"
                )
            ) from None
        raise interp.fail(exc) from None
    except Exception as exc:
        raise interp.fail(exc) from None


_UNHASHABLE_MARKER = "unhashable type: "


def _hash_context(interp: Any, exc: BaseException, value: Any, container: str) -> BaseException:
    """Monty words a failed hash by the container it kept the value out of.

    ``SandboxInstance.__hash__`` hands its ``MontyExit`` up to host code as the native
    ``TypeError``, so both forms arrive here.
    """
    error = exc.value if isinstance(exc, MontyExit) else exc
    if not isinstance(error, TypeError) or _UNHASHABLE_MARKER not in str(error):
        return error
    name = interp.type_name(value)
    return EXCEPTION_CLASSES["TypeError"](
        f"cannot use '{name}' as a {container} (unhashable type: '{name}')"
    )


_DICT_VIEW_TYPES = (type({}.items()), type({}.keys()), type({}.values()))


def _container_label(target: Any) -> str | None:
    """How Monty names the container in a hash failure, for the containers that word one."""
    if isinstance(target, dict):
        return "dict key"
    if isinstance(target, set):
        return "set element"
    if isinstance(target, _DICT_VIEW_TYPES):
        return "dict key"
    return None


def _reword_hash(interp: Any, exc: BaseException, value: Any, target: Any) -> BaseException:
    label = _container_label(target)
    if label is None:
        return exc.value if isinstance(exc, MontyExit) else exc
    return _hash_context(interp, exc, value, label)


#: The port's own classes, which a host refusal names as ``NativeFunction`` and the like. A
#: refusal that names only sandbox types is already worded the way the snippet reads it.
_PORT_CLASS_NAMES = (
    "BoundMethod",
    "NativeClass",
    "NativeFunction",
    "SandboxClass",
    "SandboxFunction",
    "SandboxGenerator",
    "SandboxInstance",
    "SuperProxy",
)


def reword_argument_type_error(
    interp: Any, exc: BaseException, args: tuple[Any, ...]
) -> BaseException:
    """Name a refused constructor argument the way the snippet sees it.

    ``bytes(instance)`` is the host's own constructor, so it spells the port's class
    (``cannot convert 'SandboxInstance' object to bytes``).
    """
    if not isinstance(exc, TypeError):
        return exc
    text = str(exc)
    if "cannot convert " not in text:
        return exc
    for arg in args:
        name = interp.type_name(arg)
        if f"'{name}'" in text:
            continue
        for port in _PORT_CLASS_NAMES:
            if f"'{port}'" in text:
                return EXCEPTION_CLASSES["TypeError"](text.replace(f"'{port}'", f"'{name}'"))
    return exc


def reword_bound_hash_error(func: Any, exc: BaseException) -> BaseException:
    """Name the container when a bound ``dict``/``set`` method met an unhashable argument.

    ``d.get(key)``, ``d.setdefault(key)`` and the view methods are host bound methods, so their
    hash failure surfaces as the host's bare ``unhashable type:`` message.
    """
    label = _container_label(getattr(func, "__self__", None))
    if label is None or not isinstance(exc, TypeError):
        return exc
    text = str(exc)
    if _UNHASHABLE_MARKER not in text:
        return exc
    name = text.split(_UNHASHABLE_MARKER, 1)[1].strip("'\"")
    return EXCEPTION_CLASSES["TypeError"](
        f"cannot use '{name}' as a {label} (unhashable type: '{name}')"
    )


def bytes_replace(interp: Any, receiver: Any) -> Any:
    """``bytes.replace`` as the reference takes it: ``count`` may be a keyword.

    The host's own ``bytes.replace`` refuses keywords outright (``3.13``), while the reference
    ports the method with ``count`` optional, as ``str.replace`` has it.
    """

    def replace(old: Any, new: Any, count: Any = -1) -> Any:
        return receiver.replace(old, new, count)

    return replace


def dict_insert(interp: Any, target: dict[Any, Any], key: Any, value: Any) -> None:
    """Store one literal/comprehension item, naming the dict when the key cannot be hashed."""
    try:
        target[key] = value
    except (MontyExit, TypeError) as exc:
        raise interp.fail(_hash_context(interp, exc, key, "dict key")) from None


def set_add(interp: Any, target: set[Any], value: Any) -> None:
    """Store one literal/comprehension element, naming the set when it cannot be hashed."""
    try:
        target.add(value)
    except (MontyExit, TypeError) as exc:
        raise interp.fail(_hash_context(interp, exc, value, "set element")) from None


#: The operator a refused comparison names in CPython's message (never the opcode's own name).
COMPARE_SYMBOLS = {"Lt": "<", "LtE": "<=", "Gt": ">", "GtE": ">=", "Eq": "==", "NotEq": "!="}


def compare(interp: Any, op: str, left: Any, right: Any, raw: bool = False) -> Any:
    """A rich comparison: ``raw`` keeps the dunder's own result for the ``==`` operator."""
    host, forward, reflected = COMPARE_OPS[op]
    if not _is_instance(interp, left) and not _is_instance(interp, right):
        try:
            return host(left, right)
        except MontyExit:
            raise
        except TypeError as exc:
            if _host_names_operand_pair(interp, left, right, str(exc)):
                raise _compare_type_error(interp, op, left, right) from None
            raise interp.fail(exc) from None
        except Exception as exc:
            raise interp.fail(exc) from None
    if _is_instance(interp, left):
        result = interp.call_dunder(left, forward, (right,))
        if result is not _NOT_IMPLEMENTED:
            return result if raw else truth(interp, result)
    if _is_instance(interp, right):
        result = interp.call_dunder(right, reflected, (left,))
        if result is not _NOT_IMPLEMENTED:
            return result if raw else truth(interp, result)
    if op == "NotEq":
        # CPython's default ``__ne__`` negates ``__eq__``; identity is the last resort.
        if _is_instance(interp, left):
            result = interp.call_dunder(left, "__eq__", (right,))
            if result is not _NOT_IMPLEMENTED:
                return not truth(interp, result)
        if _is_instance(interp, right):
            result = interp.call_dunder(right, "__eq__", (left,))
            if result is not _NOT_IMPLEMENTED:
                return not truth(interp, result)
        return left is not right
    if op == "Eq":
        return left is right
    raise _compare_type_error(interp, op, left, right)


def _compare_type_error(interp: Any, op: str, left: Any, right: Any) -> MontyExit:
    return interp.fail(
        EXCEPTION_CLASSES["TypeError"](
            f"'{COMPARE_SYMBOLS.get(op, op)}' not supported between instances of "
            f"'{interp.type_name(left)}' and '{interp.type_name(right)}'"
        )
    )


def truth(interp: Any, value: Any) -> bool:
    if value is NotImplemented:
        # CPython only warns; the reference refuses it, so a predicate returning it fails loudly.
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                "NotImplemented should not be used in a boolean context"
            )
        )
    if _is_instance(interp, value):
        found, member = value.cls.lookup("__bool__")
        if found:
            # truthiness.rs's bool frame swallows an AttributeError raised while binding a hook
            # (a descriptor whose ``__get__`` refuses), so the hook counts as absent there.
            try:
                return _bool_result(interp, value, _bind_hook(interp, value, member))
            except _HookAbsent:
                return True
        found, _ = value.cls.lookup("__len__")
        if not found:
            return True
        # ``length`` binds and validates the hook, so `bool` and `len` agree on the answer.
        return interp.length(value) != 0
    try:
        return bool(value)
    except MontyExit:
        raise
    except Exception as exc:
        raise interp.fail(exc) from None


def ternary_pow(interp: Any, base: Any, exponent: Any, modulus: Any) -> Any:
    """``pow(base, exponent, modulus)`` over the two dunders, which carry the modulus too.

    ``value.rs:py_pow`` runs the same left-then-reflected order as ``**`` — same-class instances
    skip the retry, a subclass that overrides ``__rpow__`` goes first — and gives both hooks the
    modulus. Everything else about the modular form (the float, integer and zero-modulus
    refusals, in CPython's order) stays with the caller, which sees the sentinel here.
    """
    if _subclass_overrides(interp, base, exponent, "__rpow__"):
        result = interp.call_dunder(exponent, "__rpow__", (base, modulus))
        if result is not _NOT_IMPLEMENTED:
            return result
        if _is_instance(interp, base):
            result = interp.call_dunder(base, "__pow__", (exponent, modulus))
            if result is not _NOT_IMPLEMENTED:
                return result
        return _NOT_IMPLEMENTED
    if _is_instance(interp, base):
        result = interp.call_dunder(base, "__pow__", (exponent, modulus))
        if result is not _NOT_IMPLEMENTED:
            return result
    if _is_instance(interp, base) and _is_instance(interp, exponent) and base.cls is exponent.cls:
        return _NOT_IMPLEMENTED
    if _is_instance(interp, exponent):
        result = interp.call_dunder(exponent, "__rpow__", (base, modulus))
        if result is not _NOT_IMPLEMENTED:
            return result
    return _NOT_IMPLEMENTED


#: The largest length CPython accepts, ``ssize_t`` on a 64-bit host.
_SSIZE_MAX = 2**63 - 1


class _HookAbsent(Exception):
    """A hook's descriptor refused to bind; the reference reads that as "no hook"."""

    def __init__(self, exit_: MontyExit) -> None:
        super().__init__()
        self.exit = exit_


def _bind_hook(interp: Any, instance: Any, member: Any) -> Any:
    """The hook a class attribute binds to, running a sandbox descriptor's ``__get__``."""
    from pymonty.rt.classes import SandboxInstance

    if isinstance(member, SandboxInstance):
        found, _ = member.cls.lookup("__get__")
        if found:
            try:
                return interp.call_dunder(member, "__get__", (instance, instance.cls))
            except MontyExit as exit_:
                if isinstance(exit_.value, EXCEPTION_CLASSES["AttributeError"]):
                    raise _HookAbsent(exit_) from None
                raise
    return interp.bind_descriptor(member, instance, instance.cls)


def _bool_result(interp: Any, instance: Any, method: Any) -> bool:
    """Calls ``__bool__``'s bound method and validates the answer."""
    if not _is_callable_hook(interp, method):
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"'{interp.type_name(instance)}' cannot be interpreted as a boolean"
            )
        )
    result = interp.call(method, (), {}, None)
    if result is NotImplemented:
        result = NotImplemented
    if not isinstance(result, bool):
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"{interp.type_name(instance)}.__bool__() must return a bool, "
                f"not {interp.type_name(result)}"
            )
        )
    return result


def _is_callable_hook(interp: Any, method: Any) -> bool:
    from pymonty.rt.classes import (
        BoundMethod,
        NativeFunction,
        SandboxClass,
        SandboxFunction,
        SandboxInstance,
    )

    if isinstance(method, SandboxFunction | BoundMethod | NativeFunction | SandboxClass):
        return True
    if isinstance(method, SandboxInstance):
        found, _ = method.cls.lookup("__call__")
        return found
    return callable(method)


def length_of(interp: Any, instance: Any) -> int:
    """``len(instance)``: bind ``__len__``, call it, and validate the answer."""
    found, member = instance.cls.lookup("__len__")
    if not found:
        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"object of type '{interp.type_name(instance)}' has no len()"
            )
        )
    try:
        method = _bind_hook(interp, instance, member)
    except _HookAbsent as absent:
        # `len()` never swallows a descriptor's refusal: only the bool frame has that filter.
        raise absent.exit from None
    return length_result(interp, interp.call(method, (), {}, None))


def length_result(interp: Any, result: Any) -> int:
    """``__len__``'s answer as CPython reads it: through ``__index__``, bounded by ``ssize_t``.

    ``truthiness.rs`` runs the hook's result through the index protocol and then
    ``ValidateLength``, so a negative answer is a ``ValueError``, one past ``sys.maxsize`` is an
    ``OverflowError``, and anything the protocol cannot turn into an ``int`` names *its own*
    type. ``len()`` reaches :meth:`interpreter.length`, which needs the same treatment.
    """
    if result is _NOT_IMPLEMENTED:
        result = NotImplemented
    if isinstance(result, bool):
        return int(result)
    if not isinstance(result, int):
        index = _index_dunder(interp, result)
        if index is _NOT_IMPLEMENTED:
            raise interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    f"'{interp.type_name(result)}' object cannot be interpreted as an integer"
                )
            )
        if not isinstance(index, (bool, int)):
            raise interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    f"{interp.type_name(result)}.__index__() must return an int, "
                    f"not {interp.type_name(index)}"
                )
            )
        result = int(index)
    if result < 0:
        raise interp.fail(EXCEPTION_CLASSES["ValueError"]("__len__() should return >= 0"))
    if result > _SSIZE_MAX:
        raise interp.fail(
            EXCEPTION_CLASSES["OverflowError"]("cannot fit 'int' into an index-sized integer")
        )
    return result


def _index_dunder(interp: Any, value: Any) -> Any:
    """``value.__index__()`` for a sandbox instance, or the sentinel when it has none."""
    if _is_instance(interp, value):
        return interp.call_dunder(value, "__index__", ())
    try:
        return operator.index(value)
    except TypeError:
        return _NOT_IMPLEMENTED


def compare_bool(interp: Any, op: str, left: Any, right: Any) -> bool:
    """A comparison where CPython's ``RichCompareBool`` wants a bool, not the hook's answer."""
    return truth(interp, compare(interp, op, left, right))


def compare_op(interp: Any, op: str, left: Any, right: Any) -> Any:
    """Any comparison operator: identity, membership and the six rich comparisons."""
    if op == "Is":
        return left is right
    if op == "IsNot":
        return left is not right
    if op == "In":
        return contains(interp, left, right)
    if op == "NotIn":
        return not contains(interp, left, right)
    # ``==``/``!=`` answer whatever the dunder returned, as CPython's operators do.
    return compare(interp, op, left, right, raw=True)


_DICT_ITEMS = type({}.items())


def contains(interp: Any, needle: Any, haystack: Any) -> bool:
    if isinstance(haystack, _DICT_ITEMS) and isinstance(needle, tuple) and len(needle) == 2:
        # ``(key, value) in d.items()`` hashes the key, so an unhashable one is refused.
        from pymonty.rt.exceptions import EXCEPTION_CLASSES

        try:
            hash(needle[0])
        except MontyExit as exc:
            raise interp.fail(interp.dict_key_error(needle[0], exc.value)) from None
        except TypeError as exc:
            raise interp.fail(interp.dict_key_error(needle[0], exc)) from None
        except Exception:  # pragma: no cover - defensive: no other hash failure is expected
            raise interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    f"cannot use '{interp.type_name(needle[0])}' as a dict key"
                )
            ) from None
    if _is_instance(interp, haystack):
        result = interp.call_dunder(haystack, "__contains__", (needle,))
        if result is not _NOT_IMPLEMENTED:
            return truth(interp, result)
    if isinstance(haystack, str):
        # The host names its own probe type, so a sandbox needle would print as
        # ``SandboxInstance``; this is CPython's wording with the sandbox's name.
        if isinstance(needle, str):
            return needle in haystack
        from pymonty.rt.exceptions import EXCEPTION_CLASSES

        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"'in <string>' requires string as left operand, not {interp.type_name(needle)}"
            )
        )
    if isinstance(haystack, bytes | bytearray):
        # Bytes membership is a byte-range check, never a scan: a ``str`` probe is a TypeError
        # and an int outside 0..255 a ValueError, both from the host in Monty's own wording.
        try:
            return needle in haystack
        except MontyExit:
            raise
        except Exception as exc:
            raise interp.fail(exc) from None
    if _is_instance(interp, needle) or _is_instance(interp, haystack):
        return _scan_for(interp, needle, haystack)
    try:
        return needle in haystack
    except MontyExit:
        raise
    except TypeError as exc:
        if _container_label(haystack) is not None and _UNHASHABLE_MARKER in str(exc):
            # A hashable container cannot scan instead: Monty names what the value could not
            # enter, as CPython's dict and set raise here rather than fall back to iteration.
            from pymonty.rt.exceptions import EXCEPTION_CLASSES

            name = str(exc).split(_UNHASHABLE_MARKER, 1)[1].strip("'\"")
            raise interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    f"cannot use '{name}' as a {_container_label(haystack)} "
                    f"(unhashable type: '{name}')"
                )
            ) from None
        return _scan_for(interp, needle, haystack)
    except Exception as exc:
        raise interp.fail(exc) from None


def _scan_for(interp: Any, needle: Any, haystack: Any) -> bool:
    """Membership by iterating and comparing, for values whose container cannot answer itself.

    ``PyObject_RichCompareBool``'s identity shortcut comes first, so an object whose ``__eq__``
    says False still matches itself.
    """
    try:
        items = interp.iterate(haystack)
    except MontyExit as exc:
        if isinstance(exc.value, TypeError):
            # CPython's ``in`` names the operand it could not read, in its own words.
            raise interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    f"argument of type '{interp.type_name(haystack)}' is not a container or "
                    "iterable"
                )
            ) from None
        raise
    return any(item is needle or compare_bool(interp, "Eq", item, needle) for item in items)


def getitem(interp: Any, obj: Any, key: Any) -> Any:
    if _is_instance(interp, obj):
        result = interp.call_dunder(obj, "__getitem__", (key,))
        if result is not _NOT_IMPLEMENTED:
            return result
        from pymonty.rt.exceptions import EXCEPTION_CLASSES

        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"'{interp.type_name(obj)}' object is not subscriptable"
            )
        )
    try:
        return obj[key]
    except MontyExit as exc:
        if (
            isinstance(obj, dict)
            and isinstance(exc.value, TypeError)
            and "unhashable" in str(exc.value)
        ):
            raise interp.fail(interp.dict_key_error(key, exc.value)) from None
        raise
    except TypeError as exc:
        if isinstance(obj, dict) and "unhashable" in str(exc):
            raise interp.fail(interp.dict_key_error(key, exc)) from None
        if isinstance(key, slice) and (
            "slice indices must be integers" in str(exc)
            or "cannot be interpreted as an integer" in str(exc)
        ):
            # Monty's wording drops CPython's "None or": a ``None`` bound never reaches here.
            from pymonty.rt.exceptions import EXCEPTION_CLASSES

            raise interp.fail(
                EXCEPTION_CLASSES["TypeError"](
                    "slice indices must be integers or have an __index__ method"
                )
            ) from None
        raise interp.fail(_reword_hash(interp, exc, key, obj)) from None
    except Exception as exc:
        raise interp.fail(exc) from None


def setitem(interp: Any, obj: Any, key: Any, value: Any) -> None:
    if _is_instance(interp, obj):
        result = interp.call_dunder(obj, "__setitem__", (key, value))
        if result is not _NOT_IMPLEMENTED:
            return
        from pymonty.rt.exceptions import EXCEPTION_CLASSES

        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"'{interp.type_name(obj)}' object does not support item assignment"
            )
        )
    try:
        obj[key] = value
    except MontyExit as exc:
        if (
            isinstance(obj, dict)
            and isinstance(exc.value, TypeError)
            and "unhashable" in str(exc.value)
        ):
            raise interp.fail(interp.dict_key_error(key, exc.value)) from None
        raise
    except TypeError as exc:
        if isinstance(obj, dict) and "unhashable" in str(exc):
            raise interp.fail(interp.dict_key_error(key, exc)) from None
        raise interp.fail(exc) from None
    except Exception as exc:
        raise interp.fail(_reword_hash(interp, exc, key, obj)) from None


def delitem(interp: Any, obj: Any, key: Any) -> None:
    if _is_instance(interp, obj):
        result = interp.call_dunder(obj, "__delitem__", (key,))
        if result is not _NOT_IMPLEMENTED:
            return
        from pymonty.rt.exceptions import EXCEPTION_CLASSES

        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"'{interp.type_name(obj)}' object does not support item deletion"
            )
        )
    try:
        del obj[key]
    except MontyExit:
        raise
    except Exception as exc:
        raise interp.fail(_reword_hash(interp, exc, key, obj)) from None
