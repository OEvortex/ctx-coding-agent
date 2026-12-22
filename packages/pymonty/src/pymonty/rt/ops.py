"""Operator semantics: the parser gives precedence, this module gives coercion and dispatch.

For values that are ordinary host objects the operators are the host's own, so results and error
messages match CPython exactly. Sandbox instances dispatch their dunders through the interpreter
instead, in CPython's left-then-reflected order.
"""

from __future__ import annotations

import operator
from typing import Any

from pymonty.rt.exceptions import MontyExit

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
}


def _is_instance(interp: Any, value: Any) -> bool:
    return interp.is_sandbox_instance(value)


def binop(interp: Any, op: str, left: Any, right: Any) -> Any:
    """``left <op> right``."""
    host, forward, reflected = BINARY_OPS[op]
    if not _is_instance(interp, left) and not _is_instance(interp, right):
        try:
            return host(left, right)
        except MontyExit:
            raise
        except Exception as exc:
            raise interp.fail(exc) from None
    if _is_instance(interp, left):
        result = interp.call_dunder(left, forward, (right,))
        if result is not _NOT_IMPLEMENTED:
            return result
    if _is_instance(interp, right):
        result = interp.call_dunder(right, reflected, (left,))
        if result is not _NOT_IMPLEMENTED:
            return result
    if _is_instance(interp, left) and _is_instance(interp, right):
        pass
    raise _type_error(interp, op, left, right)


class _NotImplemented:
    __slots__ = ()

    def __repr__(self) -> str:
        return "NotImplemented"


_NOT_IMPLEMENTED = _NotImplemented()


def _type_error(interp: Any, op: str, left: Any, right: Any) -> MontyExit:
    from pymonty.rt.exceptions import EXCEPTION_CLASSES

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
        from pymonty.rt.exceptions import EXCEPTION_CLASSES

        raise interp.fail(
            EXCEPTION_CLASSES["TypeError"](
                f"bad operand type for unary {_SYMBOLS.get(op, op)}: '{interp.type_name(value)}'"
            )
        )
    try:
        return host(value)
    except MontyExit:
        raise
    except Exception as exc:
        raise interp.fail(exc) from None


def compare(interp: Any, op: str, left: Any, right: Any) -> bool:
    host, forward, reflected = COMPARE_OPS[op]
    if not _is_instance(interp, left) and not _is_instance(interp, right):
        try:
            return host(left, right)
        except MontyExit:
            raise
        except Exception as exc:
            raise interp.fail(exc) from None
    if _is_instance(interp, left):
        result = interp.call_dunder(left, forward, (right,))
        if result is not _NOT_IMPLEMENTED:
            return truth(interp, result)
    if _is_instance(interp, right):
        result = interp.call_dunder(right, reflected, (left,))
        if result is not _NOT_IMPLEMENTED:
            return truth(interp, result)
    if op == "Eq":
        return left is right
    if op == "NotEq":
        return left is not right
    from pymonty.rt.exceptions import EXCEPTION_CLASSES

    raise interp.fail(
        EXCEPTION_CLASSES["TypeError"](
            f"'{op.lower()}' not supported between instances of "
            f"'{interp.type_name(left)}' and '{interp.type_name(right)}'"
        )
    )


def truth(interp: Any, value: Any) -> bool:
    if _is_instance(interp, value):
        result = interp.call_dunder(value, "__bool__", ())
        if result is not _NOT_IMPLEMENTED:
            if not isinstance(result, bool):
                from pymonty.rt.exceptions import EXCEPTION_CLASSES

                raise interp.fail(
                    EXCEPTION_CLASSES["TypeError"](
                        f"__bool__ should return bool, returned {interp.type_name(result)}"
                    )
                )
            return result
        length = interp.call_dunder(value, "__len__", ())
        if length is not _NOT_IMPLEMENTED:
            return length != 0
        return True
    try:
        return bool(value)
    except MontyExit:
        raise
    except Exception as exc:
        raise interp.fail(exc) from None


def compare_op(interp: Any, op: str, left: Any, right: Any) -> bool:
    """Any comparison operator: identity, membership and the six rich comparisons."""
    if op == "Is":
        return left is right
    if op == "IsNot":
        return left is not right
    if op == "In":
        return contains(interp, left, right)
    if op == "NotIn":
        return not contains(interp, left, right)
    return compare(interp, op, left, right)


def contains(interp: Any, needle: Any, haystack: Any) -> bool:
    if _is_instance(interp, haystack):
        result = interp.call_dunder(haystack, "__contains__", (needle,))
        if result is not _NOT_IMPLEMENTED:
            return truth(interp, result)
    if _is_instance(interp, needle) or _is_instance(interp, haystack):
        return _scan_for(interp, needle, haystack)
    try:
        return needle in haystack
    except MontyExit:
        raise
    except TypeError:
        return _scan_for(interp, needle, haystack)
    except Exception as exc:
        raise interp.fail(exc) from None


def _scan_for(interp: Any, needle: Any, haystack: Any) -> bool:
    """Membership by iterating and comparing, for values whose container cannot answer itself."""
    return any(compare(interp, "Eq", item, needle) for item in interp.iterate(haystack))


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
    except MontyExit:
        raise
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
    except MontyExit:
        raise
    except Exception as exc:
        raise interp.fail(exc) from None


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
        raise interp.fail(exc) from None
