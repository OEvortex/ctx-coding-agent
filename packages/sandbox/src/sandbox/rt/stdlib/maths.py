"""``math``, ``decimal``, ``random`` and ``statistics``: numbers and the distributions over them.

`math` keeps the host libm for its transcendental kernels — the reference module is a thin
wrapper over libm too, so the values are the ones CPython reports — but every argument check,
coercion rule, domain error and message is this port's own, transcribed from
``reff/crates/monty/src/modules/math/`` and ``reff/docs/limitations/math.md``.

`decimal` is a port of CPython's pure-Python ``_pydecimal`` (PSF licensed) with the behaviour of
the C ``_decimal`` module: coefficients are integers here instead of digit strings, but the
context, the flags, the traps and the rounding rules are the reference's.  Nothing host-side is
reachable from the sandbox: `Decimal` and `Context` are sandbox classes whose instances hold
their state in host slots, so no host object, type or module ever reaches a snippet.

`random` is CPython's MT19937 core with the ``Lib/random.py`` method bodies ported on top, as
``reff/docs/limitations/random.md`` documents, so a seeded generator is bit-identical to CPython's
and no host ``Random`` instance exists.  `statistics` offers exactly the functions Monty provides.
"""

from __future__ import annotations

# Kernel calls only: libm evaluates the maths, exactly as Monty's own modules do, and no host
# module, class or object is ever handed to sandbox code — every value returned here is a sandbox
# value, and ``decimal``, ``random`` and ``statistics`` touch no host counterpart at all.
import math as _libm
import struct as _struct
from fractions import Fraction
from typing import Any

from sandbox.rt.classes import NativeFunction, SandboxClass, SandboxInstance
from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from sandbox.rt.ops import _NOT_IMPLEMENTED as _NO_DUNDER
from sandbox.rt.stdlib._facade import SandboxModule, fn, module

# ======================================================================================
# Shared helpers
# ======================================================================================


def _error(name: str, message: str) -> MontyExit:
    return MontyExit(EXCEPTION_CLASSES[name](message))


def _type_name(interp: Any, value: Any) -> str:
    return interp.type_name(value)


# ======================================================================================
# decimal — signals
# ======================================================================================


class DecimalException(ArithmeticError):
    """``decimal.DecimalException``: the base of every decimal condition."""


class Clamped(DecimalException):
    pass


class InvalidOperation(DecimalException):
    pass


class ConversionSyntax(InvalidOperation):
    pass


class DivisionByZero(DecimalException, ZeroDivisionError):
    pass


class DivisionImpossible(InvalidOperation):
    pass


class DivisionUndefined(InvalidOperation, ZeroDivisionError):
    pass


class Inexact(DecimalException):
    pass


class InvalidContext(InvalidOperation):
    pass


class Rounded(DecimalException):
    pass


class Subnormal(DecimalException):
    pass


class Overflow(Inexact, Rounded):
    pass


class Underflow(Inexact, Rounded, Subnormal):
    pass


class FloatOperation(DecimalException, TypeError):
    pass


#: ``ConversionSyntax`` and friends are reported through ``InvalidOperation``, as ``_pydecimal``
#: does with ``_condition_map``.
_CONDITIONS: dict[type[DecimalException], type[DecimalException]] = {
    ConversionSyntax: InvalidOperation,
    DivisionImpossible: InvalidOperation,
    DivisionUndefined: InvalidOperation,
    InvalidContext: InvalidOperation,
}

#: The nine conditions a context keeps a flag and a trap for, in ``_decimal``'s order.
_SIGNALS: tuple[type[DecimalException], ...] = (
    Clamped,
    InvalidOperation,
    DivisionByZero,
    Inexact,
    Rounded,
    Subnormal,
    Overflow,
    Underflow,
    FloatOperation,
)

_DEFAULT_TRAPS = {
    Clamped: 0,
    InvalidOperation: 1,
    DivisionByZero: 1,
    Inexact: 0,
    Rounded: 0,
    Subnormal: 0,
    Overflow: 1,
    Underflow: 0,
    FloatOperation: 0,
}

ROUND_CEILING = "ROUND_CEILING"
ROUND_DOWN = "ROUND_DOWN"
ROUND_FLOOR = "ROUND_FLOOR"
ROUND_HALF_DOWN = "ROUND_HALF_DOWN"
ROUND_HALF_EVEN = "ROUND_HALF_EVEN"
ROUND_HALF_UP = "ROUND_HALF_UP"
ROUND_05UP = "ROUND_05UP"
ROUND_UP = "ROUND_UP"

MAX_PREC = 999999999999999999
MAX_EMAX = 999999999999999999
MIN_EMIN = -999999999999999999
MIN_ETINY = MIN_EMIN - (MAX_PREC - 1)
IEEE_CONTEXT_MAX_BITS = 512

#: The reference caps a coefficient (or NaN payload) at this many digits,
#: ``docs/limitations/decimal.md``.
_MAX_DIGITS = 4300

# ======================================================================================
# decimal — the value
# ======================================================================================


class _D:
    """A decimal value: ``(-1)**sign * coeff * 10**exp``, or one of the specials.

    ``kind`` is ``"f"`` finite, ``"F"`` infinity, ``"n"`` quiet NaN or ``"N"`` signaling NaN;
    ``payload`` is a NaN's diagnostic digits.
    """

    __slots__ = ("coeff", "exp", "kind", "payload", "sign")

    def __init__(
        self, sign: int, coeff: int, exp: int, kind: str = "f", payload: str = ""
    ) -> None:
        self.sign = sign
        self.coeff = coeff
        self.exp = exp
        self.kind = kind
        self.payload = payload

    def copy(self) -> _D:
        return _D(self.sign, self.coeff, self.exp, self.kind, self.payload)

    def is_finite(self) -> bool:
        return self.kind == "f"

    def is_nan(self) -> bool:
        return self.kind in "nN"

    def is_snan(self) -> bool:
        return self.kind == "N"

    def is_infinite(self) -> bool:
        return self.kind == "F"

    def is_zero(self) -> bool:
        return self.kind == "f" and self.coeff == 0

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        if self.kind != "f":
            return {"F": "Inf", "n": "NaN", "N": "sNaN"}[self.kind]
        return f"{'-' if self.sign else ''}{self.coeff}E{self.exp}"


def _nan(sign: int = 0, payload: str = "") -> _D:
    return _D(sign, 0, 0, "n", payload)


def _infinity(sign: int) -> _D:
    return _D(sign, 0, 0, "F")


_QNAN = _D(0, 0, 0, "n", "")


def _digits(coeff: int) -> int:
    """Number of decimal digits in a non-negative coefficient (1 for zero).

    Counted from the bit length, so a coefficient too long for the host's ``int``-to-``str``
    limit still reports its size.
    """
    if coeff < 10:
        return 1
    guess = coeff.bit_length() * 30103 // 100_000 + 1
    if coeff < 10 ** (guess - 1):
        return guess - 1
    if coeff >= 10**guess:
        return guess + 1
    return guess


def _adjusted(value: _D) -> int:
    if value.kind == "f":
        if value.coeff == 0:
            return value.exp
        return value.exp + _digits(value.coeff) - 1
    return {"F": 0, "n": -1, "N": -1}[value.kind]


def _pad(value: _D, exp: int) -> _D:
    """``_rescale``'s exact branch: the same value with a smaller exponent."""
    return _D(value.sign, value.coeff * 10 ** (value.exp - exp), exp)


def _truncate_below(value: _D, exp: int) -> _D:
    """Drop digits below ``exp`` without rounding (used where no rounding is allowed)."""
    if value.exp >= exp:
        return _pad(value, exp)
    return _D(value.sign, value.coeff // 10 ** (exp - value.exp), exp)


# ======================================================================================
# decimal — rounding
# ======================================================================================


def _round_last_digits(value: _D, keep: int, rounding: str) -> tuple[int, int]:
    """Split the coefficient at ``keep`` digits and return ``(kept, delta)``.

    ``delta`` is -1 when digits are discarded without changing the value, 0 when nothing
    nonzero was discarded, and 1 when the kept part must increase by one.
    """
    digits = _digits(value.coeff)
    dropped = digits - keep
    if dropped <= 0:
        return value.coeff, 0
    power = 10**dropped
    kept, rest = divmod(value.coeff, power)
    if rest == 0:
        return kept, 0
    if rounding == ROUND_DOWN:
        return kept, -1
    if rounding == ROUND_UP:
        return kept, 1
    if rounding == ROUND_CEILING:
        return kept, -1 if value.sign else 1
    if rounding == ROUND_FLOOR:
        return kept, 1 if value.sign else -1
    if rounding == ROUND_05UP:
        return kept, 1 if kept % 10 in (0, 5) else -1
    doubled = rest * 2
    if doubled > power:
        return kept, 1
    if doubled < power:
        return kept, -1
    if rounding == ROUND_HALF_UP:
        return kept, 1
    if rounding == ROUND_HALF_DOWN:
        return kept, -1
    # ROUND_HALF_EVEN
    return kept, 1 if kept % 2 else -1


# ======================================================================================
# decimal — the context
# ======================================================================================


class _Context:
    """One decimal context: the settings plus its flags and traps."""

    __slots__ = (
        "capitals",
        "clamp",
        "emax",
        "emin",
        "flags",
        "ignored",
        "prec",
        "rounding",
        "traps",
    )

    def __init__(
        self,
        prec: int = 28,
        rounding: str = ROUND_HALF_EVEN,
        emin: int = -999999,
        emax: int = 999999,
        capitals: int = 1,
        clamp: int = 0,
        flags: dict[Any, int] | None = None,
        traps: dict[Any, int] | None = None,
    ) -> None:
        self.prec = prec
        self.rounding = rounding
        self.emin = emin
        self.emax = emax
        self.capitals = capitals
        self.clamp = clamp
        self.flags = dict.fromkeys(_SIGNALS, 0) if flags is None else dict(flags)
        self.traps = dict(_DEFAULT_TRAPS) if traps is None else dict(traps)
        self.ignored: set[type[DecimalException]] = set()

    def copy(self) -> _Context:
        result = _Context(
            self.prec,
            self.rounding,
            self.emin,
            self.emax,
            self.capitals,
            self.clamp,
            self.flags,
            self.traps,
        )
        result.ignored = set(self.ignored)
        return result

    def Etiny(self) -> int:
        return self.emin - self.prec + 1

    def Etop(self) -> int:
        return self.emax - self.prec + 1

    def validate(self) -> _D | None:
        """``_decimal`` checks the settings when they are first used."""
        if self.rounding not in _ROUNDING_MODES:
            return _signal(self, InvalidContext)
        if not 1 <= self.prec <= MAX_PREC:
            return _signal(self, InvalidContext)
        if not MIN_EMIN <= self.emin <= self.emax <= MAX_EMAX:
            return _signal(self, InvalidContext)
        return None


_ROUNDING_MODES = (
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
    ROUND_05UP,
)


def _largest_finite(sign: int, ctx: _Context) -> _D:
    return _D(sign, 10**ctx.prec - 1, ctx.Etop())


def _handle(condition: type[DecimalException], ctx: _Context, *args: Any) -> _D | None:
    """The default result of an untrapped condition, as ``_pydecimal``'s ``handle`` methods."""
    if condition is DivisionByZero:
        return _infinity(args[0] if args else 0)
    if condition is Overflow:
        sign = args[0] if args else 0
        if ctx.rounding in (ROUND_HALF_UP, ROUND_HALF_EVEN, ROUND_HALF_DOWN, ROUND_UP):
            return _infinity(sign)
        if sign == 0:
            return _infinity(0) if ctx.rounding == ROUND_FLOOR else _largest_finite(0, ctx)
        return _infinity(1) if ctx.rounding == ROUND_CEILING else _largest_finite(1, ctx)
    if condition is Underflow:
        return _D(0, 0, 0)
    if issubclass(condition, InvalidOperation):
        operand = args[0] if args else None
        if isinstance(operand, _D) and operand.is_nan():
            return _D(operand.sign, 0, 0, "n", operand.payload)
        return _QNAN.copy()
    return None


def _nan_result(ctx: _Context, condition: type[DecimalException]) -> _D:
    """Signal ``condition`` and answer its NaN default, for the parsing paths."""
    result = _signal(ctx, condition)
    return result if result is not None else _QNAN.copy()


def _signal(ctx: _Context, condition: type[DecimalException], *args: Any) -> _D | None:
    """Record a condition, then raise it when the context traps it."""
    if _record(ctx, condition):
        _trap(ctx, condition)
    return _handle(condition, ctx, *args)


def _record(ctx: _Context, condition: type[DecimalException]) -> bool:
    """Flag a condition and answer whether the context traps it."""
    reported = _CONDITIONS.get(condition, condition)
    if reported in ctx.ignored:
        return False
    ctx.flags[reported] = 1
    return bool(ctx.traps.get(reported, 0))


def _trap(ctx: _Context, *conditions: type[DecimalException]) -> None:
    """Raise the trapped conditions of one operation, in C ``_decimal``'s order.

    The class is the first trapped signal in ``signal_map`` order and the message lists every
    trapped condition, as ``_decimal`` does.
    """
    trapped = [item for item in conditions if _CONDITIONS.get(item, item) not in ctx.ignored]
    trapped = [item for item in trapped if ctx.traps.get(_CONDITIONS.get(item, item), 0)]
    if not trapped:
        return
    listed = [item for item in _MESSAGE_ORDER if item in trapped]
    message = "[" + ", ".join(f"<class 'decimal.{item.__name__}'>" for item in listed) + "]"
    signals = {_CONDITIONS.get(item, item) for item in trapped}
    # The class is the first trapped signal, so a `DivisionUndefined` raises `InvalidOperation`
    # (and never a `ZeroDivisionError`); only the message names the condition itself.
    raise next(item for item in _SIGNAL_ORDER if item in signals)(message)


#: C ``_decimal``'s ``signal_map`` order: the class a trapped operation raises.
_SIGNAL_ORDER: tuple[type[DecimalException], ...] = (
    InvalidOperation,
    FloatOperation,
    DivisionByZero,
    Overflow,
    Underflow,
    Subnormal,
    Inexact,
    Rounded,
    Clamped,
)

#: C ``_decimal``'s ``cond_map`` order, which a trap message lists conditions in.
_MESSAGE_ORDER: tuple[type[DecimalException], ...] = (
    InvalidOperation,
    ConversionSyntax,
    DivisionImpossible,
    DivisionUndefined,
    InvalidContext,
    FloatOperation,
    DivisionByZero,
    Overflow,
    Underflow,
    Subnormal,
    Inexact,
    Rounded,
    Clamped,
)


# ======================================================================================
# decimal — rounding and rescaling
# ======================================================================================


def _fix_nan(value: _D, ctx: _Context) -> _D:
    payload = value.payload
    limit = ctx.prec - ctx.clamp
    if len(payload) > limit:
        payload = payload[len(payload) - limit :].lstrip("0")
    return _D(value.sign, 0, 0, value.kind, payload)


def _fix(value: _D, ctx: _Context) -> _D:
    """Round ``value`` to the context's precision and exponent range, raising its conditions."""
    if value.kind != "f":
        return _fix_nan(value, ctx) if value.is_nan() else value.copy()
    etiny = ctx.Etiny()
    etop = ctx.Etop()
    if value.coeff == 0:
        exp_max = etop if ctx.clamp else ctx.emax
        new_exp = min(max(value.exp, etiny), exp_max)
        if new_exp != value.exp:
            _signal(ctx, Clamped)
            return _D(value.sign, 0, new_exp)
        return value.copy()
    exp_min = _digits(value.coeff) + value.exp - ctx.prec
    if exp_min > etop:
        for condition in (Overflow, Inexact, Rounded):
            _record(ctx, condition)
        _trap(ctx, Overflow, Inexact, Rounded)
        return _handle(Overflow, ctx, value.sign) or _QNAN.copy()
    subnormal = exp_min < etiny
    if subnormal:
        exp_min = etiny
    if value.exp < exp_min:
        keep = _digits(value.coeff) + value.exp - exp_min
        source = value
        if keep < 0:
            source = _D(value.sign, 1, exp_min - 1)
            keep = 0
        coeff, changed = _round_last_digits(source, keep, ctx.rounding)
        if changed > 0:
            coeff += 1
            if _digits(coeff) > ctx.prec:
                coeff //= 10
                exp_min += 1
        if exp_min > etop:
            ans = _handle(Overflow, ctx, value.sign) or _QNAN.copy()
        else:
            ans = _D(value.sign, coeff, exp_min)
        raised: list[type[DecimalException]] = [Overflow] if exp_min > etop else []
        if changed and subnormal:
            raised.append(Underflow)
        if subnormal:
            raised.append(Subnormal)
        if changed:
            raised.append(Inexact)
        raised.append(Rounded)
        if ans.is_zero():
            raised.append(Clamped)
        for condition in raised:
            _record(ctx, condition)
        _trap(ctx, *raised)
        return ans
    if subnormal:
        _signal(ctx, Subnormal)
    if ctx.clamp and value.exp > etop:
        _signal(ctx, Clamped)
        return _D(value.sign, value.coeff * 10 ** (value.exp - etop), etop)
    return value.copy()


def _rescale(value: _D, exp: int, rounding: str) -> _D:
    """The same value at exponent ``exp``, rounding as asked and raising nothing."""
    if value.kind != "f":
        return value.copy()
    if value.coeff == 0:
        return _D(value.sign, 0, exp)
    if value.exp >= exp:
        return _pad(value, exp)
    keep = _digits(value.coeff) + value.exp - exp
    source = value
    if keep < 0:
        source = _D(value.sign, 1, exp - 1)
        keep = 0
    coeff, changed = _round_last_digits(source, keep, rounding)
    if changed == 1:
        coeff += 1
    return _D(value.sign, coeff, exp)


# ======================================================================================
# decimal — arithmetic
# ======================================================================================


def _ignored_nans(a: _D, b: _D, ctx: _Context) -> _D | None:
    """``max``/``min``: a quiet NaN is ignored in favour of the other operand."""
    left_nan, right_nan = a.is_nan(), b.is_nan()
    if left_nan and right_nan:
        return _signal(ctx, InvalidOperation, a) if a.is_snan() else _fix_nan(a, ctx)
    if left_nan:
        return (a.is_snan() and _signal(ctx, InvalidOperation, a)) or b.copy()
    if right_nan:
        return (b.is_snan() and _signal(ctx, InvalidOperation, b)) or a.copy()
    return None


def _quiet_nans(a: _D, b: _D | None, ctx: _Context, *, signaling: bool = False) -> _D | None:
    """``_check_nans``/``_compare_check_nans``: the NaN result, or None when there is none."""
    operands = (a,) if b is None else (a, b)
    nans = [item for item in operands if item.is_nan()]
    if not nans:
        return None
    for item in nans:
        if item.is_snan():
            return _signal(ctx, InvalidOperation, item)
    if signaling:
        # A signaling comparison answers with the first NaN, quieted: ordering signals on any.
        return _signal(ctx, InvalidOperation, nans[0])
    return _fix_nan(nans[0], ctx)


def _add(a: _D, b: _D, ctx: _Context) -> _D:
    if a.kind != "f" or b.kind != "f":
        nan = _quiet_nans(a, b, ctx)
        if nan is not None:
            return nan
        if a.is_infinite():
            if a.sign != b.sign and b.is_infinite():
                return _signal(ctx, InvalidOperation) or _QNAN.copy()
            return a.copy()
        if b.is_infinite():
            return b.copy()
    exp = min(a.exp, b.exp)
    negative_zero = ctx.rounding == ROUND_FLOOR and a.sign != b.sign
    if a.is_zero() and b.is_zero():
        sign = min(a.sign, b.sign)
        if negative_zero:
            sign = 1
        return _fix(_D(sign, 0, exp), ctx)
    if a.is_zero():
        return _fix(_rescale(b, max(exp, b.exp - ctx.prec - 1), ctx.rounding), ctx)
    if b.is_zero():
        return _fix(_rescale(a, max(exp, a.exp - ctx.prec - 1), ctx.rounding), ctx)
    if a.exp >= b.exp:
        left = a.coeff * 10 ** (a.exp - b.exp)
        right = b.coeff
    else:
        left = a.coeff
        right = b.coeff * 10 ** (b.exp - a.exp)
    if a.sign == b.sign:
        sign = a.sign
        total = left + right
    else:
        if left == right:
            return _fix(_D(1 if negative_zero else 0, 0, exp), ctx)
        if left > right:
            sign = a.sign
            total = left - right
        else:
            sign = b.sign
            total = right - left
    return _fix(_D(sign, total, exp), ctx)


def _negate(value: _D) -> _D:
    result = value.copy()
    result.sign ^= 1
    return result


def _subtract(a: _D, b: _D, ctx: _Context) -> _D:
    if a.kind != "f" or b.kind != "f":
        nan = _quiet_nans(a, b, ctx)
        if nan is not None:
            return nan
    return _add(a, _negate(b), ctx)


def _multiply(a: _D, b: _D, ctx: _Context) -> _D:
    sign = a.sign ^ b.sign
    if a.kind != "f" or b.kind != "f":
        nan = _quiet_nans(a, b, ctx)
        if nan is not None:
            return nan
        if a.is_infinite():
            if b.is_zero():
                return _signal(ctx, InvalidOperation) or _QNAN.copy()
            return _infinity(sign)
        if b.is_infinite():
            if a.is_zero():
                return _signal(ctx, InvalidOperation) or _QNAN.copy()
            return _infinity(sign)
    exp = a.exp + b.exp
    if a.is_zero() or b.is_zero():
        return _fix(_D(sign, 0, exp), ctx)
    return _fix(_D(sign, a.coeff * b.coeff, exp), ctx)


def _divide(a: _D, b: _D, ctx: _Context) -> _D:
    sign = a.sign ^ b.sign
    if a.kind != "f" or b.kind != "f":
        nan = _quiet_nans(a, b, ctx)
        if nan is not None:
            return nan
        if a.is_infinite() and b.is_infinite():
            return _signal(ctx, InvalidOperation) or _QNAN.copy()
        if a.is_infinite():
            return _infinity(sign)
        if b.is_infinite():
            _signal(ctx, Clamped)
            return _D(sign, 0, ctx.Etiny())
    if b.is_zero():
        if a.is_zero():
            return _signal(ctx, DivisionUndefined) or _QNAN.copy()
        return _signal(ctx, DivisionByZero, sign) or _infinity(sign)
    if a.is_zero():
        return _fix(_D(sign, 0, a.exp - b.exp), ctx)
    shift = _digits(b.coeff) - _digits(a.coeff) + ctx.prec + 1
    exp = a.exp - b.exp - shift
    if shift >= 0:
        coeff, remainder = divmod(a.coeff * 10**shift, b.coeff)
    else:
        coeff, remainder = divmod(a.coeff, b.coeff * 10**-shift)
    if remainder:
        if coeff % 5 == 0:
            coeff += 1
    else:
        ideal_exp = a.exp - b.exp
        while exp < ideal_exp and coeff % 10 == 0:
            coeff //= 10
            exp += 1
    return _fix(_D(sign, coeff, exp), ctx)


def _divide_pair(a: _D, b: _D, ctx: _Context) -> tuple[_D, _D]:
    """``self // other`` and ``self % other`` to the context's precision."""
    sign = a.sign ^ b.sign
    ideal_exp = a.exp if b.is_infinite() else min(a.exp, b.exp)
    expdiff = _adjusted(a) - _adjusted(b)
    if a.is_zero() or b.is_infinite() or expdiff <= -2:
        return _D(sign, 0, 0), _rescale(a, ideal_exp, ctx.rounding)
    if expdiff <= ctx.prec:
        if a.exp >= b.exp:
            left = a.coeff * 10 ** (a.exp - b.exp)
            right = b.coeff
        else:
            left = a.coeff
            right = b.coeff * 10 ** (b.exp - a.exp)
        quotient, remainder = divmod(left, right)
        if quotient < 10**ctx.prec:
            return _D(sign, quotient, 0), _D(a.sign, remainder, ideal_exp)
    ans = _signal(ctx, DivisionImpossible) or _QNAN.copy()
    return ans, ans


def _divmod(a: _D, b: _D, ctx: _Context) -> tuple[_D, _D]:
    nan = _quiet_nans(a, b, ctx)
    if nan is not None:
        return nan, nan
    sign = a.sign ^ b.sign
    if a.is_infinite():
        if b.is_infinite():
            ans = _signal(ctx, InvalidOperation) or _QNAN.copy()
            return ans, ans
        return _infinity(sign), _signal(ctx, InvalidOperation) or _QNAN.copy()
    if b.is_zero():
        if a.is_zero():
            ans = _signal(ctx, DivisionUndefined) or _QNAN.copy()
            return ans, ans
        for condition in (DivisionByZero, InvalidOperation):
            _record(ctx, condition)
        _trap(ctx, DivisionByZero, InvalidOperation)
        return _infinity(sign), _QNAN.copy()
    quotient, remainder = _divide_pair(a, b, ctx)
    return _fix(quotient, ctx), _fix(remainder, ctx)


def _floor_divide(a: _D, b: _D, ctx: _Context) -> _D:
    nan = _quiet_nans(a, b, ctx)
    if nan is not None:
        return nan
    if a.is_infinite():
        if b.is_infinite():
            return _signal(ctx, InvalidOperation) or _QNAN.copy()
        return _infinity(a.sign ^ b.sign)
    if b.is_zero():
        if a.is_zero():
            return _signal(ctx, DivisionUndefined) or _QNAN.copy()
        return _signal(ctx, DivisionByZero, a.sign ^ b.sign) or _infinity(a.sign ^ b.sign)
    return _fix(_divide_pair(a, b, ctx)[0], ctx)


def _modulo(a: _D, b: _D, ctx: _Context) -> _D:
    nan = _quiet_nans(a, b, ctx)
    if nan is not None:
        return nan
    if a.is_infinite():
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if b.is_zero():
        if a.is_zero():
            return _signal(ctx, DivisionUndefined) or _QNAN.copy()
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    return _fix(_divide_pair(a, b, ctx)[1], ctx)


def _remainder_near(a: _D, b: _D, ctx: _Context) -> _D:
    nan = _quiet_nans(a, b, ctx)
    if nan is not None:
        return nan
    if a.is_infinite():
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if b.is_zero():
        if a.is_zero():
            return _signal(ctx, DivisionUndefined) or _QNAN.copy()
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if b.is_infinite():
        return _fix(a, ctx)
    ideal_exp = min(a.exp, b.exp)
    if a.is_zero():
        return _fix(_D(a.sign, 0, ideal_exp), ctx)
    expdiff = _adjusted(a) - _adjusted(b)
    if expdiff >= ctx.prec + 1:
        return _signal(ctx, DivisionImpossible) or _QNAN.copy()
    if expdiff <= -2:
        return _fix(_rescale(a, ideal_exp, ctx.rounding), ctx)
    if a.exp >= b.exp:
        left = a.coeff * 10 ** (a.exp - b.exp)
        right = b.coeff
    else:
        left = a.coeff
        right = b.coeff * 10 ** (b.exp - a.exp)
    quotient, remainder = divmod(left, right)
    if 2 * remainder + (quotient & 1) > right:
        remainder -= right
        quotient += 1
    if quotient >= 10**ctx.prec:
        return _signal(ctx, DivisionImpossible) or _QNAN.copy()
    sign = a.sign
    if remainder < 0:
        sign = 1 - sign
        remainder = -remainder
    return _fix(_D(sign, remainder, ideal_exp), ctx)


def _integer_value(value: _D) -> int | None:
    """The exact signed integer a finite decimal denotes, or None for anything else."""
    if not value.is_finite():
        return None
    if value.exp >= 0:
        result = value.coeff * 10**value.exp
    else:
        dropped = 10**-value.exp
        if value.coeff % dropped:
            return None
        result = value.coeff // dropped
    return -result if value.sign else result


def _is_integral(value: _D) -> bool:
    """``is_integer``: a finite value whose exponent is not negative past its coefficient."""
    if value.kind != "f":
        return False
    if value.exp >= 0 or value.coeff == 0:
        return True
    return value.coeff % 10 ** (-value.exp) == 0


def _is_even(value: _D) -> bool:
    """``_iseven``: for an integral value, whether it is even."""
    if value.is_zero() or value.exp > 0:
        return True
    if value.exp == 0:
        return value.coeff % 2 == 0
    return (value.coeff // 10 ** (-value.exp)) % 2 == 0


def _numerically_one(value: _D) -> bool:
    return value.kind == "f" and not value.sign and _compare(value, _D(0, 1, 0)) == 0


def _strip_tens(value: _D) -> tuple[int, int]:
    """The coefficient and exponent with the coefficient's trailing zeros moved into it."""
    coeff = value.coeff
    exp = value.exp
    if coeff:
        text = str(coeff)
        zeros = len(text) - len(text.rstrip("0"))
        coeff //= 10**zeros
        exp += zeros
    return coeff, exp


def _integral_parts(value: _D) -> tuple[int, int]:
    """An integral value as ``(coeff, exp)`` with a non-negative exponent."""
    if value.exp >= 0:
        return value.coeff, value.exp
    coeff, exp = _strip_tens(value)
    return coeff, max(exp, 0)


def _integral_value(value: _D) -> int:
    coeff, exp = _integral_parts(value)
    return coeff * 10**exp


def _power(a: _D, b: _D, ctx: _Context) -> _D:
    """``a ** b``: special cases, exact powers, then ``exp(b * ln(a))``."""
    nan = _quiet_nans(a, b, ctx)
    if nan is not None:
        return nan
    if b.is_zero():
        if a.is_zero():
            return _signal(ctx, InvalidOperation) or _QNAN.copy()
        return _D(0, 1, 0)
    result_sign = 0
    if a.sign:
        if _is_integral(b):
            result_sign = 0 if _is_even(b) else 1
        elif not a.is_zero():
            return _signal(ctx, InvalidOperation) or _QNAN.copy()
    base = _D(0, a.coeff, a.exp, a.kind, a.payload)
    if base.is_zero():
        return _infinity(result_sign) if b.sign else _D(result_sign, 0, 0)
    if base.is_infinite():
        return _D(result_sign, 0, 0) if b.sign else _infinity(result_sign)
    if _numerically_one(base):
        return _power_of_one(base, b, result_sign, ctx)
    base_adj = _adjusted(base)
    if b.is_infinite():
        if (b.sign == 1) == (base_adj < 0):
            return _infinity(result_sign)
        return _D(result_sign, 0, 0)
    prec = ctx.prec
    bound = _log10_exp_bound(base) + _adjusted(b)
    far = None
    if (base_adj >= 0) == (b.sign == 1):
        etiny = ctx.Etiny()
        if bound >= _dec_len(-etiny):
            far = _D(result_sign, 1, etiny - 1)
    elif bound >= _dec_len(ctx.emax):
        far = _D(result_sign, 1, ctx.emax + 1)
    if far is not None:
        return _fix(far, ctx)
    if not _is_integral(b):
        return _power_real(base, b, ctx)
    exact = _power_exact(base, b, prec + 1)
    if exact is None:
        coeff, exp = _dpower_for(base, b, prec)
        answer = _D(result_sign, coeff, exp)
    else:
        answer = _D(result_sign, exact.coeff, exact.exp)
    return _fix(answer, ctx)


def _dpower_for(base: _D, other: _D, prec: int) -> tuple[int, int]:
    """``dpower`` raising the working precision until the result is unambiguously roundable."""
    xc, xe = _strip_tens(base)
    yc, ye = _strip_tens(other)
    if other.sign:
        yc = -yc
    extra = 3
    while True:
        coeff, exp = _dpower(xc, xe, yc, ye, prec + extra)
        if _roundable(coeff, prec):
            return coeff, exp
        extra += 3


def _power_real(base: _D, other: _D, ctx: _Context) -> _D:
    """A non-integer power of a positive finite value, as libmpdec's ``_mpd_qpow_real``."""
    prec = ctx.prec
    work_prec = max(_digits(base.coeff), prec) + _LIBMPDEC_POW_GUARD_DIGITS
    work = _work_context(work_prec)
    log = _ln_value(base, work)
    product_exp = log.exp + other.exp
    product = _fix(_D(log.sign ^ other.sign, log.coeff * other.coeff, product_exp), work)
    raised = _work_context(work_prec)
    result = _exp_value(product, raised)
    _merge_flags(ctx, raised)
    if result.kind == "f" and _numerically_one(result):
        result = _D(0, 10 ** (prec - 1), 1 - prec)
    elif result.is_infinite():
        result = _D(0, 1, _LIBMPDEC_EXP_INF)
    return _fix(result, ctx)


def _power_of_one(value: _D, other: _D, result_sign: int, ctx: _Context) -> _D:
    """``1 ** other``: the exponent of the answer and its flags depend on ``other``."""
    prec = ctx.prec
    if _is_integral(other):
        if other.sign:
            multiplier = 0
        elif _compare(other, _D(0, prec, 0)) > 0:
            multiplier = prec
        else:
            multiplier = _integral_value(other)
        exponent = value.exp * multiplier
        if exponent < 1 - prec:
            _signal(ctx, Rounded)
            exponent = 1 - prec
    else:
        _signal(ctx, Inexact)
        _signal(ctx, Rounded)
        exponent = 1 - prec
    return _D(result_sign, 10 ** abs(exponent), exponent)


def _power_exact(value: _D, other: _D, p: int) -> _D | None:
    """``value ** other`` when it is exactly representable in ``p`` digits, else None."""
    xc, xe = _strip_tens(value)
    yc, ye = _strip_tens(other)
    if xc == 1:
        product = xe * yc
        while product and product % 10 == 0:
            product //= 10
            ye += 1
        if ye < 0:
            return None
        exponent = product * 10**ye
        if other.sign:
            exponent = -exponent
        if _is_integral(other) and not other.sign:
            ideal = value.exp * _integral_value(other)
            zeros = min(exponent - ideal, p - 1)
        else:
            zeros = 0
        return _D(0, 10 ** max(zeros, 0), _clamp_exponent(exponent - zeros))
    if other.sign:
        last_digit = int(str(xc).rstrip("0")[-1])
        if last_digit in (2, 4, 6, 8):
            if xc & (xc - 1):
                return None
            e = xc.bit_length() - 1
            emax = p * 93 // 65
            shifted = _negative_power_exponent(e, xe, yc, ye, emax)
            if shifted is None:
                return None
            e, xe = shifted
            base = 5
        elif last_digit == 5:
            e = xc.bit_length() * 28 // 65
            quotient, remainder = divmod(5**e, xc)
            if remainder:
                return None
            while quotient % 5 == 0:
                quotient //= 5
                e -= 1
            emax = p * 10 // 3
            shifted = _negative_power_exponent(e, xe, yc, ye, emax)
            if shifted is None:
                return None
            e, xe = shifted
            base = 2
        else:
            return None
        result = base**e
        if len(str(result)) > p:
            return None
        return _D(0, result, _clamp_exponent(-e - xe))
    m = yc * 10**ye
    if xc > 1 and m > p * 100 // _log10_lb(xc):
        return None
    coeff = xc**m
    exponent = xe * m
    length = len(str(coeff))
    if length > p:
        return None
    if _is_integral(other) and not other.sign:
        ideal = value.exp * _integral_value(other)
        zeros = min(exponent - ideal, p - length)
    else:
        zeros = 0
    return _D(0, coeff * 10 ** max(zeros, 0), _clamp_exponent(exponent - zeros))


def _negative_power_exponent(
    e: int, xe: int, yc: int, ye: int, emax: int
) -> tuple[int, int] | None:
    """``-e*y`` and ``-xe*y`` must both be integers no larger than ``emax``."""
    if ye >= _dec_len(emax):
        return None
    scaled = _decimal_lshift_exact(e * yc, ye)
    scaled_xe = _decimal_lshift_exact(xe * yc, ye)
    if scaled is None or scaled_xe is None or scaled > emax:
        return None
    return scaled, scaled_xe


def _clamp_exponent(exp: int) -> int:
    return max(-_EXPONENT_CLAMP, min(exp, _EXPONENT_CLAMP))


def _power_modulo(a: _D, b: _D, modulo: _D, ctx: _Context) -> _D:
    """``pow(a, b, modulo)``: exact, for integers only."""
    operands = (a, b, modulo)
    for item in operands:
        if item.is_snan():
            return _signal(ctx, InvalidOperation, item) or _QNAN.copy()
    for item in operands:
        if item.kind == "n":
            return _fix_nan(item, ctx)
    if (
        not (_is_integral(a) and _is_integral(b) and _is_integral(modulo))
        or (b.sign and not b.is_zero())
        or modulo.is_zero()
        or _adjusted(modulo) >= ctx.prec
        or (b.is_zero() and a.is_zero())
    ):
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    sign = 0 if _is_even(b) else a.sign
    modulus = _integral_value(modulo)
    base_int, base_exp = _integral_parts(a)
    exp_int, exp_exp = _integral_parts(b)
    base = base_int % modulus * pow(10, base_exp, modulus) % modulus
    if exp_exp <= _MAX_DIRECT_EXPONENT_DIGITS:
        result = pow(base, exp_int * 10**exp_exp, modulus)
    else:
        acc = pow(base, exp_int, modulus)
        for _ in range(exp_exp):
            acc = pow(acc, 10, modulus)
        result = acc
    return _D(sign, result, 0)


# ======================================================================================
# decimal — correctly rounded exp, ln and log10
# ======================================================================================

#: ``libmpdec``'s guard digits for a non-integer power: ``4 + MPD_EXPDIGITS`` on 64-bit.
_LIBMPDEC_POW_GUARD_DIGITS = 23
#: ``libmpdec``'s ``MPD_EXP_INF``, the exponent it gives an overflowed power before rounding.
_LIBMPDEC_EXP_INF = 2_000_000_000_000_000_001
#: Exact exponents are clamped to this magnitude when they do not fit an ``i64``.
_EXPONENT_CLAMP = 4_000_000_000_000_000_000
#: The largest power of ten the three-argument form multiplies into its exponent.
_MAX_DIRECT_EXPONENT_DIGITS = 10_000


def _work_context(prec: int) -> _Context:
    """A quiet context at ``prec`` digits with libmpdec's widest exponent range."""
    work = _Context(
        prec=prec,
        rounding=ROUND_HALF_EVEN,
        emin=MIN_EMIN,
        emax=MAX_EMAX,
        clamp=0,
        traps=dict.fromkeys(_SIGNALS, 0),
    )
    return work


def _merge_flags(ctx: _Context, source: _Context) -> None:
    """Carry a scratch context's conditions into ``ctx``, raising the trapped ones."""
    for signal in _SIGNALS:
        if source.flags.get(signal):
            _signal(ctx, signal)


def _round_half_even(value: _D, ctx: _Context) -> _D:
    """``_fix`` under ``ROUND_HALF_EVEN``, whatever the context's rounding."""
    rounding = ctx.rounding
    ctx.rounding = ROUND_HALF_EVEN
    try:
        return _fix(value, ctx)
    finally:
        ctx.rounding = rounding


def _exp_value(value: _D, ctx: _Context) -> _D:
    """``exp()``: correctly rounded, always round half-even."""
    nan = _quiet_nans(value, None, ctx)
    if nan is not None:
        return nan
    if value.kind == "F":
        return _D(0, 0, 0) if value.sign else value.copy()
    if value.is_zero():
        return _D(0, 1, 0)
    p = ctx.prec
    adj = _adjusted(value)
    if not value.sign and adj > _dec_len((ctx.emax + 1) * 3):
        answer = _D(0, 1, ctx.emax + 1)
    elif value.sign and adj > _dec_len((-ctx.Etiny() + 1) * 3):
        answer = _D(0, 1, ctx.Etiny() - 1)
    elif not value.sign and adj < -p:
        answer = _D(0, 10**p + 1, -p)
    elif value.sign and adj < -p - 1:
        answer = _D(0, int("9" * (p + 1)), -p - 1)
    else:
        coeff = -value.coeff if value.sign else value.coeff
        extra = 3
        while True:
            digits, exp = _dexp(coeff, value.exp, p + extra)
            if _roundable(digits, p):
                break
            extra += 3
        answer = _D(0, digits, exp)
    return _round_half_even(answer, ctx)


def _ln_value(value: _D, ctx: _Context) -> _D:
    """``ln()``: correctly rounded, always round half-even."""
    nan = _quiet_nans(value, None, ctx)
    if nan is not None:
        return nan
    if value.is_zero():
        return _infinity(1)
    if value.kind == "F":
        return _infinity(0) if not value.sign else (_signal(ctx, InvalidOperation) or _QNAN.copy())
    if _numerically_one(value):
        return _D(0, 0, 0)
    if value.sign:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    p = ctx.prec
    places = p - _ln_exp_bound(value) + 2
    while True:
        coeff = _dlog(value.coeff, value.exp, places)
        if _roundable(coeff, p):
            break
        places += 3
    answer = _D(1 if coeff < 0 else 0, abs(coeff), -places)
    return _round_half_even(answer, ctx)


def _log10_value(value: _D, ctx: _Context) -> _D:
    """``log10()``: correctly rounded, always round half-even."""
    nan = _quiet_nans(value, None, ctx)
    if nan is not None:
        return nan
    if value.is_zero():
        return _infinity(1)
    if value.kind == "F":
        return _infinity(0) if not value.sign else (_signal(ctx, InvalidOperation) or _QNAN.copy())
    if value.sign:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if _numerically_one(value):
        return _D(0, 0, 0)
    if str(value.coeff).rstrip("0") == "1":
        adjusted = _adjusted(value)
        answer = _D(1 if adjusted < 0 else 0, abs(adjusted), 0)
    else:
        p = ctx.prec
        places = p - _log10_exp_bound(value) + 2
        while True:
            coeff = _dlog10(value.coeff, value.exp, places)
            if _roundable(coeff, p):
                break
            places += 3
        answer = _D(1 if coeff < 0 else 0, abs(coeff), -places)
    return _round_half_even(answer, ctx)


def _logb_value(value: _D, ctx: _Context) -> _D:
    """``logb()``: the adjusted exponent; ``logb(0)`` is ``-Infinity`` with DivisionByZero."""
    nan = _quiet_nans(value, None, ctx)
    if nan is not None:
        return nan
    if value.is_infinite():
        return _infinity(0)
    if value.is_zero():
        return _signal(ctx, DivisionByZero, 1) or _infinity(1)
    adjusted = _adjusted(value)
    return _fix(_D(1 if adjusted < 0 else 0, abs(adjusted), 0), ctx)


def _ln_exp_bound(value: _D) -> int:
    """``_ln_exp_bound``: ``r`` such that ``ln(value) >= 10**r``."""
    adj = _adjusted(value)
    if adj >= 1:
        return _dec_len(adj * 23 // 10) - 1
    if adj <= -2:
        return _dec_len((-1 - adj) * 23 // 10) - 1
    whole = 10 ** (-value.exp)
    if adj == 0:
        num = str(value.coeff - whole)
        den = str(value.coeff)
        return len(num) - len(den) - (1 if num < den else 0)
    return value.exp + _dec_len(whole - value.coeff) - 1


def _log10_exp_bound(value: _D) -> int:
    """``_log10_exp_bound``: ``r`` such that ``log10(value) >= 10**r``."""
    adj = _adjusted(value)
    if adj >= 1:
        return _dec_len(adj) - 1
    if adj <= -2:
        return _dec_len(-1 - adj) - 1
    whole = 10 ** (-value.exp)
    if adj == 0:
        num = str(value.coeff - whole)
        den = str(value.coeff * 231)
        return len(num) - len(den) - (1 if num < den else 0) + 2
    num = str(whole - value.coeff)
    return len(num) + value.exp - (1 if num < "231" else 0) - 1


def _dec_len(n: int) -> int:
    """``len(str(abs(n)))``."""
    return len(str(abs(n)))


def _str_len(n: int) -> int:
    """``len(str(n))``, counting a minus sign."""
    return len(str(n))


def _div_nearest(a: int, b: int) -> int:
    """The integer nearest ``a / b`` for ``b > 0``, ties to even."""
    q, r = divmod(a, b)
    return q + 1 if 2 * r + (q & 1) > b else q


def _rshift_nearest(x: int, shift: int) -> int:
    return _div_nearest(x, 1 << shift)


def _sqrt_nearest(n: int, a: int) -> int:
    """The integer nearest ``sqrt(n)`` for positive ``n``, from the estimate ``a``."""
    b = 0
    while a != b:
        b = a
        a = (a - (-n) // a) // 2
    return a


def _series_terms(m: int) -> int:
    return (10 * _dec_len(m) + 23) // 24


def _ilog(x: int, m: int) -> int:
    """An integer approximation to ``m * log(x / m)``, with error at most 22."""
    y = x - m
    r = 0
    while True:
        big = (abs(y) << (8 - r)) >= m if r <= 8 else (abs(y) >> (r - 8)) >= m
        if not big:
            break
        root = _sqrt_nearest(m * (m + _rshift_nearest(y, r)), m)
        y = _div_nearest((m * y) << 1, m + root)
        r += 1
    terms = _series_terms(m)
    yshift = _rshift_nearest(y, r)
    w = _div_nearest(m, terms)
    for k in range(terms - 1, 0, -1):
        w = _div_nearest(m, k) - _div_nearest(yshift * w, m)
    return _div_nearest(w * y, m)


def _iexp(x: int, m: int) -> int:
    """An integer approximation to ``m * exp(x / m)`` for small non-negative ``x``."""
    r = ((x << 8) // m).bit_length() if x else 0
    terms = _series_terms(m)
    y = _div_nearest(x, terms)
    mshift = m << r
    for i in range(terms - 1, 0, -1):
        y = _div_nearest(x * (mshift + y), mshift * i)
    for k in range(r - 1, -1, -1):
        mshift = m << (k + 2)
        y = _div_nearest(y * (y + mshift), mshift)
    return m + y


def _roundable(coeff: int, p: int) -> bool:
    """Whether an approximation with an error below one unit in its last place rounds safely."""
    below = _dec_len(coeff) - p - 1
    if below < 0:
        return True
    return coeff % (10**below * 5) != 0


def _log10_digits(p: int) -> int:
    """``floor(10**p * ln(10))`` for ``p >= 0``."""
    take = p + 1
    if take <= len(_LOG10_DIGITS):
        return int(_LOG10_DIGITS[:take])
    extra = 3
    while True:
        m = 10 ** (p + extra + 2)
        digits = str(_div_nearest(_ilog(m * 10, m), 100))
        if digits[-extra:].strip("0"):
            break
        extra += 3
    trimmed = digits.rstrip("0")
    return int(trimmed[:-1][:take])


def _dlog(c: int, e: int, p: int) -> int:
    """An integer approximation to ``10**p * ln(c * 10**e)`` with error at most one."""
    p += 2
    length = _dec_len(c)
    f = e + length - (1 if e + length >= 1 else 0)
    if p > 0:
        shift = e + p - f
        scaled = c * 10**shift if shift >= 0 else _div_nearest(c, 10 ** (-shift))
        log_d = _ilog(scaled, 10**p)
    else:
        log_d = 0
    if f:
        extra = _dec_len(f) - 1
        if p + extra >= 0:
            f_log_ten = _div_nearest(f * _log10_digits(p + extra), 10**extra)
        else:
            f_log_ten = 0
    else:
        f_log_ten = 0
    return _div_nearest(f_log_ten + log_d, 100)


def _dlog10(c: int, e: int, p: int) -> int:
    """An integer approximation to ``10**p * log10(c * 10**e)`` with error at most one."""
    p += 2
    length = _dec_len(c)
    f = e + length - (1 if e + length >= 1 else 0)
    if p > 0:
        m = 10**p
        shift = e + p - f
        scaled = c * 10**shift if shift >= 0 else _div_nearest(c, 10 ** (-shift))
        log_d = _div_nearest(_ilog(scaled, m) * m, _log10_digits(p))
        log_tenpower = f * m
    else:
        log_d = 0
        log_tenpower = _div_nearest(f, 10 ** (-p))
    return _div_nearest(log_tenpower + log_d, 100)


def _dexp(c: int, e: int, p: int) -> tuple[int, int]:
    """``(d, f)`` with ``10**(p-1) <= d <= 10**p`` and ``d * 10**f`` within one unit of
    ``exp(c * 10**e)``."""
    p += 2
    extra = max(e + _str_len(c) - 1, 0)
    shift = e + p + extra
    scaled = c * 10**shift if shift >= 0 else c // 10 ** (-shift)
    quot, rem = divmod(scaled, _log10_digits(p + extra))
    rem = _div_nearest(rem, 10**extra)
    coeff = _div_nearest(_iexp(rem, 10**p), 1000)
    return coeff, quot - p + 3


def _dpower(xc: int, xe: int, yc: int, ye: int, p: int) -> tuple[int, int]:
    """``(c, e)`` with ``10**(p-1) <= c <= 10**p`` and ``c * 10**e`` within one unit of
    ``x**y``, for positive ``x != 1`` and non-zero ``y``."""
    b = _dec_len(yc) + ye
    lxc = _dlog(xc, xe, p + b + 1)
    shift = ye - b
    pc = lxc * yc * 10**shift if shift >= 0 else _div_nearest(lxc * yc, 10 ** (-shift))
    if pc == 0:
        if (_dec_len(xc) + xe >= 1) == (yc > 0):
            return 10 ** (p - 1) + 1, 1 - p
        return 10**p - 1, -p
    coeff, exp = _dexp(pc, -(p + 1), p + 1)
    return _div_nearest(coeff, 10), exp + 1


def _log10_lb(c: int) -> int:
    """A lower bound for ``100 * log10(c)``, for positive ``c``."""
    digits = str(c)
    correction = {1: 100, 2: 70, 3: 53, 4: 40, 5: 31, 6: 23, 7: 16, 8: 10}.get(int(digits[0]), 5)
    return 100 * len(digits) - correction


def _decimal_lshift_exact(n: int, e: int) -> int | None:
    """``n * 10**e`` if that is an integer, else None."""
    if n == 0:
        return 0
    if e >= 0:
        return n * 10**e
    text = str(abs(n))
    zeros = len(text) - len(text.rstrip("0"))
    if zeros < -e:
        return None
    return n // 10 ** (-e)


#: The first 1000 digits of ``ln(10)``, truncated.
_LOG10_DIGITS = (
    "2302585092994045684017991454684364207601101488628772976033327900967572609677352480235997205089598298"
    "3419677840422862486334095254650828067566662873690987816894829072083255546808437998948262331985283935"
    "0530896537773262884616336622228769821988674654366747440424327436515504893431493939147961940440022210"
    "5101714174800368808401264708068556774321622835522011480466371565912137345074785694768346361679210180"
    "6445070648000277502684916746550586856935673420670581136429224554405758925724208241314695689016758940"
    "2567763113569192920333765871416602301057030896345720754403708474699401682692828084811842893148485249"
    "4864487192780967627127577539702766860595249671667418348570442250719796500471495105049221477656763693"
    "8662976979522110718264549734772662425709429322582798502585509785265383207606726317164309505995087807"
    "5237103331011978575473315414218084275438635917781170543098274823850456480190956102992918243182375253"
    "5770975053956518769751037497088869218020518933950723853920514463419726528728696511086257149219884997"
)


def _next_value(value: _D, ctx: _Context, *, down: bool) -> _D:
    """The shared body of ``next_minus`` and ``next_plus``."""
    nan = _quiet_nans(value, None, ctx)
    if nan is not None:
        return nan
    if value.kind == "F":
        if value.sign == (1 if down else 0):
            return value.copy()
        return _largest_finite(0 if down else 1, ctx)
    quiet = _quiet_context(ctx, ROUND_FLOOR if down else ROUND_CEILING)
    stepped = _fix(value, quiet)
    if _compare(stepped, value) != 0:
        return stepped
    tiny = _D(0, 1, ctx.Etiny() - 1)
    if down:
        return _subtract(value, tiny, quiet)
    return _add(value, tiny, quiet)


def _next_toward_value(value: _D, other: _D, ctx: _Context) -> _D:
    nan = _quiet_nans(value, other, ctx)
    if nan is not None:
        return nan
    ordering = _compare(value, other)
    if ordering == 0:
        return _D(other.sign, value.coeff, value.exp, value.kind, value.payload)
    answer = _next_value(value, ctx, down=ordering > 0)
    if answer.is_infinite():
        _signal(ctx, Overflow)
        _signal(ctx, Inexact)
        _signal(ctx, Rounded)
    elif _adjusted(answer) < ctx.emin:
        _signal(ctx, Underflow)
        _signal(ctx, Subnormal)
        _signal(ctx, Inexact)
        _signal(ctx, Rounded)
        if answer.is_zero():
            _signal(ctx, Clamped)
    return answer


def _quiet_context(ctx: _Context, rounding: str | None = None) -> _Context:
    """A copy that records conditions without raising them."""
    quiet = ctx.copy()
    quiet.ignored = set(_SIGNALS)
    if rounding is not None:
        quiet.rounding = rounding
    return quiet


def _rotate(value: _D, other: _D, ctx: _Context) -> _D:
    """``rotate``: rotate the coefficient, padded to ``prec`` digits, by ``other`` places."""
    nan = _quiet_nans(value, other, ctx)
    if nan is not None:
        return nan
    places = _integer_value(other)
    if other.exp != 0 or places is None or not -ctx.prec <= places <= ctx.prec:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if value.is_infinite():
        return value.copy()
    digits = str(value.coeff)
    padding = ctx.prec - len(digits)
    if padding > 0:
        digits = "0" * padding + digits
    elif padding < 0:
        digits = digits[-padding:]
    split = places if places >= 0 else len(digits) + places
    rotated = digits[split:] + digits[:split]
    return _D(value.sign, int(rotated.lstrip("0") or "0"), value.exp)


def _logical(value: _D, other: _D | None, ctx: _Context, operation: str) -> _D:
    """``logical_and``/``or``/``xor``/``invert``: digit-wise over the padded coefficients."""
    nan = _quiet_nans(value, other, ctx)
    if nan is not None:
        return nan
    if other is None:
        other = _D(0, int("1" * ctx.prec), 0)
    if not _is_logical(value) or not _is_logical(other):
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    prec = ctx.prec
    left = str(value.coeff).rjust(prec, "0")[-prec:]
    right = str(other.coeff).rjust(prec, "0")[-prec:]
    pairs = zip(left, right, strict=True)
    if operation == "and":
        digits = "".join("1" if a == "1" and b == "1" else "0" for a, b in pairs)
    elif operation == "or":
        digits = "".join("1" if a == "1" or b == "1" else "0" for a, b in pairs)
    elif operation == "xor":
        digits = "".join("1" if a != b else "0" for a, b in pairs)
    else:
        digits = "".join("1" if a == "0" else "0" for a, _ in pairs)
    return _D(0, int(digits or "0"), 0)


def _is_logical(value: _D) -> bool:
    return (
        value.kind == "f"
        and not value.sign
        and value.exp == 0
        and not str(value.coeff).strip("01")
    )


def _compare_magnitude(value: _D, whole: int) -> int:
    """Compare ``|value|`` against a small integer."""
    if value.is_zero():
        return -1 if whole else 0
    other = _D(0, whole, 0)
    difference = _adjusted(value) - _adjusted(other)
    if difference != 0:
        return 1 if difference > 0 else -1
    exp = min(value.exp, 0)
    left = value.coeff * 10 ** (value.exp - exp)
    right = whole * 10 ** (0 - exp)
    return (left > right) - (left < right)


# ======================================================================================
# decimal — comparison and conversion
# ======================================================================================


def _compare(a: _D, b: _D) -> int:
    """``_cmp``: -1, 0 or 1 for two values without NaNs."""
    if a.kind != "f" or b.kind != "f":
        left = 1 if a.is_infinite() and not a.sign else (-1 if a.is_infinite() else 0)
        right = 1 if b.is_infinite() and not b.sign else (-1 if b.is_infinite() else 0)
        return (left > right) - (left < right)
    if a.coeff == 0:
        if b.coeff == 0:
            return 0
        return -1 if b.sign == 0 else 1
    if b.coeff == 0:
        return -1 if a.sign else 1
    if a.sign != b.sign:
        return -1 if a.sign else 1
    exp = min(a.exp, b.exp)
    left = a.coeff * 10 ** (a.exp - exp)
    right = b.coeff * 10 ** (b.exp - exp)
    result = (left > right) - (left < right)
    return -result if a.sign else result


def _to_string(value: _D, ctx: _Context, eng: bool = False) -> str:
    sign = "-" if value.sign else ""
    if value.kind != "f":
        if value.kind == "F":
            return sign + "Infinity"
        if value.kind == "n":
            return sign + "NaN" + value.payload
        return sign + "sNaN" + value.payload
    digits = str(value.coeff)
    left = value.exp + len(digits)
    if value.exp <= 0 and left > -6:
        dotplace = left
    elif not eng:
        dotplace = 1
    elif value.coeff == 0:
        dotplace = (left + 1) % 3 - 1
    else:
        dotplace = (left - 1) % 3 + 1
    if dotplace <= 0:
        intpart = "0"
        fracpart = "." + "0" * -dotplace + digits
    elif dotplace >= len(digits):
        intpart = digits + "0" * (dotplace - len(digits))
        fracpart = ""
    else:
        intpart = digits[:dotplace]
        fracpart = "." + digits[dotplace:]
    if left == dotplace:
        exponent = ""
    else:
        marker = "e" if not ctx.capitals else "E"
        exponent = f"{marker}{left - dotplace:+d}"
    return sign + intpart + fracpart + exponent


def _to_tuple(value: _D) -> tuple[int, tuple[int, ...], int | str]:
    if value.kind != "f":
        if value.kind == "F":
            return (value.sign, (0,), "F")
        return (
            value.sign,
            tuple(int(char) for char in value.payload),
            {  # type: ignore[arg-type]
                "n": "n",
                "N": "N",
            }[value.kind],
        )
    return (value.sign, tuple(int(char) for char in str(value.coeff)), value.exp)


def _integer_ratio(value: _D) -> tuple[int, int]:
    """``as_integer_ratio`` for a finite value."""
    if value.coeff == 0:
        return 0, 1
    numerator = value.coeff
    if value.exp >= 0:
        numerator = numerator * 10**value.exp
        denominator = 1
    else:
        d5 = -value.exp
        while d5 > 0 and numerator % 5 == 0:
            numerator //= 5
            d5 -= 1
        d2 = -value.exp
        shift = min((numerator & -numerator).bit_length() - 1, d2)
        if shift:
            numerator >>= shift
            d2 -= shift
        denominator = 5**d5 << d2
    return (-numerator if value.sign else numerator), denominator


_MODULUS = (1 << 61) - 1
_HASH_INF = 314159


def _hash_value(value: _D, fallback: int) -> int:
    if value.kind != "f":
        if value.is_snan():
            raise _error("TypeError", "Cannot hash a signaling NaN value")
        if value.is_nan():
            return fallback
        return -_HASH_INF if value.sign else _HASH_INF
    numerator, denominator = _integer_ratio(value)
    if numerator == 0:
        return 0
    answer = abs(numerator) % _MODULUS
    if denominator != 1:
        answer = answer * pow(denominator, -1, _MODULUS) % _MODULUS
    if numerator < 0:
        answer = -answer
    return -2 if answer == -1 else answer


def _truncate_to_int(value: _D) -> int:
    if value.is_nan():
        raise _error("ValueError", "Cannot convert NaN to integer")
    if value.is_infinite():
        raise _error("OverflowError", "Cannot convert infinity to integer")
    numerator, denominator = _integer_ratio(value)
    quotient = abs(numerator) // denominator
    return -quotient if numerator < 0 else quotient


def _round_significant(value: _D, digits: int, rounding: str) -> _D:
    """``_round``: round to ``digits`` significant figures, re-rescaling after a carry."""
    if value.kind != "f" or value.coeff == 0:
        return value.copy()
    answer = _rescale(value, _adjusted(value) + 1 - digits, rounding)
    if _adjusted(answer) != _adjusted(value):
        answer = _rescale(answer, _adjusted(answer) + 1 - digits, rounding)
    return answer


def _group(text: str, separator: str) -> str:
    if not separator or len(text) <= 3:
        return text
    parts = []
    while len(text) > 3:
        parts.insert(0, text[-3:])
        text = text[:-3]
    parts.insert(0, text)
    return separator.join(parts)


def _fixed_text(value: _D, places: int | None, ctx: _Context, alternate: bool = False) -> str:
    """Fixed-point text: every digit, no exponent."""
    if value.kind != "f":
        return _to_string(value, ctx).lstrip("-")
    if value.coeff == 0:
        if places is None:
            text = "0" if value.exp >= 0 else "0." + "0" * -value.exp
        elif places:
            text = "0." + "0" * places
        else:
            text = "0"
        return text + "." if alternate and "." not in text else text
    target = None if places is None else -places
    if target is not None and value.exp < target:
        scaled = _rescale(value, target, ctx.rounding)
        digits, exponent = str(scaled.coeff), scaled.exp
    else:
        digits, exponent = str(value.coeff), value.exp
    if target is not None and exponent > target:
        # Pad to the requested number of fraction digits without building a huge integer.
        digits += "0" * (exponent - target)
        exponent = target
    point = len(digits) + exponent
    if point <= 0:
        text = "0." + "0" * (-point) + digits
    elif point >= len(digits):
        text = digits + "0" * (point - len(digits))
    else:
        text = digits[:point] + "." + digits[point:]
    # `#` keeps the decimal point even with nothing after it.
    return text + "." if alternate and "." not in text else text


def _exponential_text(
    value: _D, places: int | None, ctx: _Context, upper: bool = False, alternate: bool = False
) -> str:
    """Scientific text with ``places`` fractional digits and ``%+d``-style exponents."""
    if value.kind != "f":
        text = _to_string(value, ctx).lstrip("-")
        return text.upper() if upper else text
    if places is None:
        places = max(_digits(value.coeff) - 1, 0)
    if value.coeff == 0:
        # A zero keeps its own exponent, and the written one carries the places.
        marker = "E" if upper else "e"
        mantissa = "0" + ("." + "0" * places if places or alternate else "")
        return f"{mantissa}{marker}{value.exp + places:+d}"
    scaled = _round_significant(value, places + 1, ctx.rounding)
    digits = str(scaled.coeff)
    if len(digits) < places + 1:
        digits += "0" * (places + 1 - len(digits))
    mantissa = digits[0] + ("." + digits[1:] if places else ("." if alternate else ""))
    marker = "E" if upper else "e"
    return f"{mantissa}{marker}{_adjusted(scaled):+d}"


def _general_text(
    value: _D, precision: int | None, ctx: _Context, upper: bool = False, alternate: bool = False
) -> str:
    """``g``/``n``/no type: significant-digit rounding with the ``%g`` exponent switch."""
    if value.kind != "f":
        text = _to_string(value, ctx).lstrip("-")
        return text.upper() if upper else text
    if precision is None:
        # Without a precision, `g` writes the value as `str()` does.
        return _marker_case(_to_string(value, ctx).lstrip("-"), upper)
    else:
        limit = precision or 1
        rounded = (
            _round_significant(value, limit, ctx.rounding)
            if _digits(value.coeff) > limit
            else value
        )
        if rounded.coeff == 0:
            return "0"
    adjusted = _adjusted(rounded)
    if adjusted < -4 or adjusted >= limit:
        text = _exponential_text(
            rounded, limit - 1 if precision is not None else None, ctx, upper, alternate
        )
        if precision is not None and not alternate:
            text = _strip_mantissa_zeros(text)
        return text
    text = _fixed_text(rounded, None, ctx, alternate)
    if precision is not None and not alternate:
        text = _strip_fraction_zeros(text)
    return _marker_case(text, upper)


def _strip_mantissa_zeros(text: str) -> str:
    mantissa, marker, exponent = text.partition("e" if "e" in text else "E")
    if "." in mantissa:
        mantissa = mantissa.rstrip("0").rstrip(".")
    return mantissa + marker + exponent


def _strip_fraction_zeros(text: str) -> str:
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _exponential_mantissa(value: _D, ctx: _Context, upper: bool) -> str:
    digits = str(value.coeff)
    places = len(digits) - 1
    if places <= 0:
        return _exponential_text(value, 0, ctx, upper)
    return _exponential_text(value, places, ctx, upper)


def _marker_case(text: str, upper: bool) -> str:
    return text.replace("e", "E") if upper else text.replace("E", "e")


class _FormatSpec:
    __slots__ = (
        "align",
        "alternate",
        "coerce_zero",
        "fill",
        "fraction_grouping",
        "grouping",
        "precision",
        "sign",
        "type",
        "width",
        "zero",
    )

    def __init__(self) -> None:
        self.alternate = False
        self.fill = " "
        self.align = ""
        self.coerce_zero = False
        self.sign = ""
        self.zero = False
        self.width = 0
        self.grouping = ""
        self.fraction_grouping = ""
        self.precision: int | None = None
        self.type = ""


def _parse_format_spec(spec: str, original: str) -> _FormatSpec:
    parsed = _FormatSpec()
    rest = spec

    def invalid() -> MontyExit:
        return _error("ValueError", "invalid format string")

    if len(rest) >= 2 and rest[1] in "<>=^" and rest[0] not in "<>=^":
        parsed.fill, parsed.align = rest[0], rest[1]
        rest = rest[2:]
    elif rest and rest[0] in "<>=^":
        parsed.align = rest[0]
        rest = rest[1:]
    if rest and rest[0] in "+- ":
        parsed.sign = rest[0]
        rest = rest[1:]
    for option in "z#":
        if rest.startswith(option):
            if option == "#":
                parsed.alternate = True
            else:
                parsed.coerce_zero = True
            rest = rest[1:]
    if rest.startswith("0"):
        parsed.zero = True
        if not parsed.align:
            parsed.align, parsed.fill = "=", "0"
        elif parsed.align in "<^":
            raise invalid()
        rest = rest[1:]
    digits = ""
    while rest and rest[0].isdigit():
        digits += rest[0]
        rest = rest[1:]
    if digits:
        parsed.width = _format_number(digits)
    if rest and rest[0] in ",_":
        parsed.grouping = rest[0]
        rest = rest[1:]
    if rest.startswith("."):
        rest = rest[1:]
        digits = ""
        while rest and rest[0].isdigit():
            digits += rest[0]
            rest = rest[1:]
        if digits:
            parsed.precision = _format_number(digits)
        # A grouping option after the precision groups the fraction instead.
        if rest and rest[0] in ",_":
            parsed.fraction_grouping = rest[0]
            rest = rest[1:]
        elif not digits:
            raise invalid()
    if rest and rest[0] in "eEfFgGn%":
        parsed.type = rest[0]
        rest = rest[1:]
    if rest or (parsed.type == "n" and (parsed.grouping or parsed.fraction_grouping)):
        raise invalid()
    return parsed


def _format_number(digits: str) -> int:
    """A width or precision int, with C's ``ssize_t`` overflow."""
    if len(digits.lstrip("0")) > 19:
        raise _error("OverflowError", "Python int too large to convert to C ssize_t")
    value = int(digits)
    if value > 2**63 - 1:
        raise _error("OverflowError", "Python int too large to convert to C ssize_t")
    return value


def _format_decimal(value: _D, spec: Any, ctx: _Context) -> str:
    text = spec if isinstance(spec, str) else str(spec)
    parsed = _parse_format_spec(text, text)
    kind = parsed.type
    upper = kind in "EFG"
    if value.kind != "f":
        # A special keeps its spelling and is padded with spaces, never zeros.
        unsigned = _to_string(value, ctx).lstrip("-")
        if kind == "%":
            unsigned += "%"
        if parsed.fill == "0" and parsed.align == "=":
            parsed.fill, parsed.align = " ", ">"
    elif kind in ("f", "F"):
        unsigned = _fixed_text(value, parsed.precision, ctx, parsed.alternate)
    elif kind in ("e", "E"):
        unsigned = _exponential_text(value, parsed.precision, ctx, upper, parsed.alternate)
    elif kind in ("g", "G", "n"):
        unsigned = _general_text(value, parsed.precision, ctx, upper, parsed.alternate)
    elif kind == "%":
        percent = _D(value.sign, value.coeff, value.exp + 2)
        unsigned = _fixed_text(percent, parsed.precision, ctx) + "%"
    else:
        # No type letter: ``str()`` without a precision, and with one only a value carrying more
        # digits than that is rounded (``_pydecimal.__format__``'s ``gG`` branch), so
        # ``format(Decimal('0.1'), '.2')`` stays ``0.1`` while ``999.999`` becomes ``1.0E+3``.
        if parsed.precision is not None and _digits(value.coeff) > parsed.precision:
            rounded = _round_significant(value, parsed.precision or 1, ctx.rounding)
            unsigned = _to_string(rounded, ctx).lstrip("-")
        else:
            unsigned = _to_string(value, ctx).lstrip("-")
        if parsed.alternate and "." not in unsigned:
            marker_at = unsigned.find("E") if "E" in unsigned else len(unsigned)
            unsigned = unsigned[:marker_at] + "." + unsigned[marker_at:]
    negative = value.sign == 1
    if parsed.coerce_zero and not unsigned.strip("0.,%eE+-_").strip():
        # `z` drops the sign of a zero result.
        negative = False
    sign_char = (
        "-" if negative else ("+" if parsed.sign == "+" else (" " if parsed.sign == " " else ""))
    )
    if parsed.fraction_grouping and "." in unsigned:
        head, _, tail = unsigned.partition(".")
        separator = parsed.fraction_grouping
        tail = separator.join(tail[at : at + 3] for at in range(0, len(tail), 3))
        unsigned = head + "." + tail
    if parsed.grouping:
        head, _, tail = unsigned.partition(".")
        suffix = "." + tail if tail else ""
        unsigned = _group(head, parsed.grouping) + suffix
        if parsed.align == "=" and parsed.fill == "0":
            # Zero fill goes inside the groups, so the commas count towards the width.
            while len(unsigned) + len(sign_char) < parsed.width:
                head = "0" + head
                unsigned = _group(head, parsed.grouping) + suffix
    body = sign_char + unsigned
    if len(body) >= parsed.width:
        return body
    padding = parsed.width - len(body)
    if parsed.align == "=":
        return sign_char + parsed.fill * padding + unsigned
    if parsed.align == "<":
        return body + parsed.fill * padding
    if parsed.align == "^":
        before = padding // 2
        return parsed.fill * before + body + parsed.fill * (padding - before)
    return parsed.fill * padding + body


# ======================================================================================
# decimal — Decimal methods
# ======================================================================================


def _quantize(value: _D, exp: _D, rounding: str, ctx: _Context) -> _D:
    nan = _quiet_nans(value, exp, ctx)
    if nan is not None:
        return nan
    if exp.is_infinite() or value.is_infinite():
        if exp.is_infinite() and value.is_infinite():
            return value.copy()
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if not (ctx.Etiny() <= exp.exp <= ctx.emax):
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if value.is_zero():
        return _fix(_D(value.sign, 0, exp.exp), ctx)
    if _adjusted(value) > ctx.emax:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if _adjusted(value) - exp.exp + 1 > ctx.prec:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    ans = _rescale(value, exp.exp, rounding)
    if _adjusted(ans) > ctx.emax:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if _digits(ans.coeff) > ctx.prec:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if not ans.is_zero() and _adjusted(ans) < ctx.emin:
        _signal(ctx, Subnormal)
    if ans.exp > value.exp:
        if _compare(ans, value) != 0:
            _signal(ctx, Inexact)
        _signal(ctx, Rounded)
    return _fix(ans, ctx)


def _normalize(value: _D, ctx: _Context) -> _D:
    nan = _quiet_nans(value, None, ctx)
    if nan is not None:
        return nan
    fixed = _fix(value, ctx)
    if fixed.is_infinite():
        return fixed
    if fixed.is_zero():
        return _D(fixed.sign, 0, 0)
    exp_max = ctx.Etop() if ctx.clamp else ctx.emax
    coeff = fixed.coeff
    exp = fixed.exp
    while coeff % 10 == 0 and exp < exp_max:
        coeff //= 10
        exp += 1
    return _D(fixed.sign, coeff, exp)


def _to_integral(value: _D, rounding: str, ctx: _Context, *, exact: bool) -> _D:
    nan = _quiet_nans(value, None, ctx)
    if nan is not None:
        return nan
    if not value.is_finite():
        return value.copy()
    if value.exp >= 0:
        return value.copy()
    if value.is_zero():
        return _D(value.sign, 0, 0)
    ans = _rescale(value, 0, rounding)
    if exact:
        if _compare(ans, value) != 0:
            _signal(ctx, Inexact)
        _signal(ctx, Rounded)
    return ans


def _dec_sqrt(value: _D, ctx: _Context) -> _D:
    """``sqrt``: two extra digits and a last-digit nudge, then one half-even rounding."""
    nan = _quiet_nans(value, None, ctx)
    if nan is not None:
        return nan
    if value.is_infinite() and not value.sign:
        return value.copy()
    if value.is_zero():
        return _fix(_D(value.sign, 0, value.exp // 2), ctx)
    if value.sign:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    precision = ctx.prec + 1
    exponent = value.exp >> 1
    coeff = value.coeff
    if value.exp & 1:
        coeff *= 10
        length = (_digits(value.coeff) >> 1) + 1
    else:
        length = (_digits(value.coeff) + 1) >> 1
    shift = precision - length
    if shift >= 0:
        coeff *= 100**shift
        is_exact = True
    else:
        coeff, remainder = divmod(coeff, 100**-shift)
        is_exact = not remainder
    exponent -= shift
    root = 10**precision
    while True:
        quotient = coeff // root
        if root <= quotient:
            break
        root = (root + quotient) >> 1
    is_exact = is_exact and root * root == coeff
    if is_exact:
        if shift >= 0:
            root //= 10**shift
        else:
            root *= 10**-shift
        exponent += shift
    elif root % 5 == 0:
        root += 1
    ans = _D(0, root, exponent)
    rounding = ctx.rounding
    ctx.rounding = ROUND_HALF_EVEN
    try:
        return _fix(ans, ctx)
    finally:
        ctx.rounding = rounding


def _fma(a: _D, b: _D, c: _D, ctx: _Context) -> _D:
    nan = _quiet_nans(a, b, ctx)
    if nan is not None:
        return nan
    product: _D | None = None
    if a.kind != "f" or b.kind != "f":
        if a.is_infinite():
            if b.is_zero():
                return _signal(ctx, InvalidOperation) or _QNAN.copy()
            product = _infinity(a.sign ^ b.sign)
        elif b.is_infinite():
            if a.is_zero():
                return _signal(ctx, InvalidOperation) or _QNAN.copy()
            product = _infinity(a.sign ^ b.sign)
    if product is None:
        product = _D(a.sign ^ b.sign, a.coeff * b.coeff, a.exp + b.exp)
    nan = _quiet_nans(c, None, ctx)
    if nan is not None:
        return nan
    return _fix(_add(product, c, ctx), ctx)


def _apply_rounding_arg(value: Any, default: str) -> str:
    if value is None:
        return default
    if isinstance(value, str) and value in _ROUNDING_MODES:
        return value
    raise _error("TypeError", _ROUNDING_MESSAGE)


def _number_class(value: _D, ctx: _Context) -> str:
    if value.is_snan():
        return "sNaN"
    if value.is_nan():
        return "NaN"
    if value.is_infinite():
        return "-Infinity" if value.sign else "+Infinity"
    if value.is_zero():
        return "-Zero" if value.sign else "+Zero"
    if _adjusted(value) < ctx.emin:
        return "-Subnormal" if value.sign else "+Subnormal"
    return "-Normal" if value.sign else "+Normal"


def _shift(value: _D, other: _D, ctx: _Context) -> _D:
    """``shift``: rotate the coefficient digits inside the precision window."""
    nan = _quiet_nans(value, other, ctx)
    if nan is not None:
        return nan
    if other.exp != 0:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    places = _integer_value(other)
    if places is None or not -ctx.prec <= places <= ctx.prec:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if value.is_infinite():
        return value.copy()
    digits = str(value.coeff)
    padding = ctx.prec - len(digits)
    if padding > 0:
        digits = "0" * padding + digits
    elif padding < 0:
        digits = digits[-padding:]
    shifted = digits[:places] if places < 0 else (digits + "0" * places)[-ctx.prec :]
    return _D(value.sign, int(shifted.lstrip("0") or "0"), value.exp)


def _scaleb(value: _D, other: _D, ctx: _Context) -> _D:
    nan = _quiet_nans(value, other, ctx)
    if nan is not None:
        return nan
    if not other.is_finite():
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    exponent = _integer_value(other)
    if exponent is None:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    if value.is_infinite():
        return value.copy()
    if abs(exponent) > 10**6:
        return _signal(ctx, InvalidOperation) or _QNAN.copy()
    return _fix(_D(value.sign, value.coeff, value.exp + exponent), ctx)


def _compare_total(a: _D, b: _D, magnitude: bool) -> int:
    if magnitude:
        a = _D(a.sign, a.coeff, a.exp, a.kind, a.payload)
        b = _D(b.sign, b.coeff, b.exp, b.kind, b.payload)
        a.sign = 0
        b.sign = 0
        return _compare_total(a, b, False)
    rank = {"n": 0, "N": 0, "F": 1}
    left_kind = rank.get(a.kind, 2)
    right_kind = rank.get(b.kind, 2)
    if left_kind != right_kind:
        return (left_kind > right_kind) - (left_kind < right_kind)
    if a.kind != "f":
        if a.sign != b.sign:
            return 1 if a.sign else -1
        return (a.payload > b.payload) - (a.payload < b.payload)
    if a.sign != b.sign:
        return -1 if a.sign else 1
    ordering = _compare(a, b)
    if ordering:
        return ordering
    exp_a, exp_b = a.exp, b.exp
    digits_a = str(a.coeff) if a.coeff else ""
    digits_b = str(b.coeff) if b.coeff else ""
    padded_a = digits_a + "0" * max(0, exp_a - exp_b)
    padded_b = digits_b + "0" * max(0, exp_b - exp_a)
    if padded_a != padded_b:
        return 1 if padded_a > padded_b else -1
    if exp_a != exp_b:
        return 1 if exp_a > exp_b else -1
    return 0


# ======================================================================================
# decimal — sandbox classes
# ======================================================================================


class _DecInstance(SandboxInstance):
    """A sandbox ``Decimal``: the value lives in a host slot, never in ``attrs``."""

    __slots__ = ("decimal",)

    def __init__(self, cls: Any, value: _D) -> None:
        super().__init__(cls)
        object.__setattr__(self, "decimal", value)


class _CtxInstance(SandboxInstance):
    """A sandbox ``Context``."""

    __slots__ = ("settings",)

    def __init__(self, cls: Any, settings: _Context) -> None:
        super().__init__(cls)
        object.__setattr__(self, "settings", settings)


class _SignalDict:
    """``ctx.flags``/``ctx.traps``: a live view over a context's condition mapping."""

    __slots__ = ("field", "settings")

    def __init__(self, settings: _Context, field: str) -> None:
        self.settings = settings
        self.field = field

    @property
    def _data(self) -> dict[type[DecimalException], int]:
        return getattr(self.settings, self.field)

    def __getitem__(self, key: Any) -> Any:
        signal = _signal_class(key)
        if signal is None or signal not in self._data:
            raise MontyExit(EXCEPTION_CLASSES["KeyError"](repr(key)))
        return bool(self._data[signal])

    def __setitem__(self, key: Any, value: Any) -> None:
        signal = _signal_class(key)
        if signal is None or signal not in self._data:
            raise MontyExit(EXCEPTION_CLASSES["KeyError"](repr(key)))
        self._data[signal] = int(bool(value))

    def __delitem__(self, key: Any) -> None:
        del key
        raise _error("ValueError", "signal keys cannot be deleted")

    def __contains__(self, key: Any) -> bool:
        signal = _signal_class(key)
        return signal is not None and signal in self._data

    def __len__(self) -> int:
        return len(self._data)

    def __iter__(self) -> Any:
        return iter(list(self._data))

    def keys(self) -> list[Any]:
        return list(self._data)

    def values(self) -> list[bool]:
        return [bool(flag) for flag in self._data.values()]

    def items(self) -> list[tuple[Any, bool]]:
        return [(key, bool(flag)) for key, flag in self._data.items()]

    def get(self, key: Any, default: Any = None) -> Any:
        signal = _signal_class(key)
        if signal is None or signal not in self._data:
            return default
        return bool(self._data[signal])

    def copy(self) -> dict[Any, bool]:
        return {key: bool(flag) for key, flag in self._data.items()}

    def update(self, *args: Any, **kwargs: Any) -> None:
        pairs: list[tuple[Any, Any]] = []
        if args:
            source = args[0]
            if isinstance(source, _SignalDict):
                pairs = list(source._data.items())
            elif isinstance(source, dict):
                pairs = list(source.items())
            else:
                for item in source:
                    key, value = item
                    pairs.append((key, value))
        pairs.extend(kwargs.items())
        for key, value in pairs:
            signal = _signal_class(key)
            if signal is None or signal not in self._data:
                raise MontyExit(EXCEPTION_CLASSES["KeyError"](repr(key)))
            self._data[signal] = int(bool(value))

    def clear(self) -> None:
        raise _error("ValueError", "signal keys cannot be deleted")

    def pop(self, key: Any, *default: Any) -> Any:
        del key, default
        raise _error("ValueError", "signal keys cannot be deleted")

    def popitem(self) -> Any:
        raise _error("ValueError", "signal keys cannot be deleted")

    def setdefault(self, key: Any, default: Any = None) -> Any:
        del key, default
        raise _error("ValueError", "signal keys cannot be deleted")

    def __eq__(self, other: Any) -> Any:
        if isinstance(other, _SignalDict):
            return all(
                bool(self._data.get(signal)) == bool(other._data.get(signal))
                for signal in _SIGNAL_ORDER
            )
        if isinstance(other, dict):
            if not other:
                raise _error("ValueError", "invalid signal dict")
            if len(other) != len(_SIGNAL_ORDER):
                return False
            for key, flag in other.items():
                signal = _signal_class(key)
                if signal is None or bool(self._data.get(signal)) != bool(flag):
                    return False
            return True
        return NotImplemented

    def __ne__(self, other: Any) -> Any:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __hash__(self) -> int:
        raise _error("TypeError", "unhashable type: 'SignalDict'")

    def __reduce__(self) -> Any:
        raise _error("TypeError", "cannot pickle 'SignalDict' object")

    def __reduce_ex__(self, protocol: Any = None) -> Any:
        del protocol
        raise _error("TypeError", "cannot pickle 'SignalDict' object")

    def __copy__(self) -> Any:
        raise _error("TypeError", "cannot pickle 'SignalDict' object")

    def __deepcopy__(self, memo: Any = None) -> Any:
        del memo
        raise _error("TypeError", "cannot pickle 'SignalDict' object")

    def __repr__(self) -> str:
        inner = ", ".join(
            f"<class 'decimal.{signal.__name__}'>{':True' if self._data[signal] else ':False'}"
            for signal in _SIGNAL_ORDER
        )
        return "{" + inner + "}"


class SignalDict(_SignalDict):
    """The sandbox-visible name of the flags/traps mapping."""


_SIGNAL_CLASSES = {
    cls.__name__: cls
    for cls in (
        DecimalException,
        Clamped,
        InvalidOperation,
        ConversionSyntax,
        DivisionByZero,
        DivisionImpossible,
        DivisionUndefined,
        Inexact,
        InvalidContext,
        Rounded,
        Subnormal,
        Overflow,
        Underflow,
        FloatOperation,
    )
}


def _signal_class(value: Any) -> type[DecimalException] | None:
    if isinstance(value, type) and issubclass(value, DecimalException):
        return value
    return _SIGNAL_CLASSES.get(getattr(value, "__name__", ""))


class _DecimalSession:
    __slots__ = (
        "context",
        "context_class",
        "current",
        "decimal_class",
        "default_settings",
        "interp",
        "local_class",
        "templates",
    )

    def __init__(self, interp: Any) -> None:
        self.interp = interp
        self.context = _Context()
        self.default_settings = self.context
        self.current: Any = None
        self.decimal_class: Any = None
        self.context_class: Any = None
        self.local_class: Any = None
        self.templates: Any = ()


def _decimal_of(
    session: _DecimalSession, value: Any, method: bool = False, floats: bool = False
) -> Any:
    """A Decimal, an exact int or a float; anything else is refused as `_decimal` does."""
    if isinstance(value, _DecInstance):
        return value.decimal
    if isinstance(value, bool):
        return _D(0, 1 if value else 0, 0)
    if isinstance(value, int):
        return _D(1 if value < 0 else 0, abs(value), 0)
    if isinstance(value, float) and floats:
        _record(session.context, FloatOperation)
        return _from_float(session, value)
    if method:
        raise _error(
            "TypeError",
            f"conversion from {session.interp.type_name(value)} to Decimal is not supported",
        )
    return _MISSING


class _Missing:
    __slots__ = ()


_MISSING = _Missing()


def _wrap_decimal(session: _DecimalSession, value: _D) -> Any:
    return _DecInstance(session.decimal_class, value)


def _optional_context(session: _DecimalSession, kwargs: dict[str, Any]) -> _Context:
    """``context=`` keyword: an explicit ``Context`` or the session's current one."""
    if "context" in kwargs:
        given = kwargs.pop("context")
        if given is None:
            return session.context
        if not isinstance(given, _CtxInstance):
            raise _error("TypeError", "optional argument must be a context")
        return given.settings
    return session.context


def _bounded(session: _DecimalSession, value: _D) -> _D:
    """The reference's coefficient cap: ``docs/limitations/decimal.md``."""
    if value.kind == "f" and _digits(value.coeff) > _MAX_DIGITS:
        raise _error(
            "ValueError",
            "Exceeds the limit (4300 digits) for a Decimal coefficient: value has "
            f"{_digits(value.coeff)} digits",
        )
    if value.is_nan() and len(value.payload) > _MAX_DIGITS:
        raise _error(
            "ValueError",
            "Exceeds the limit (4300 digits) for a Decimal coefficient: value has "
            f"{len(value.payload)} digits",
        )
    return value


# -- construction --------------------------------------------------------------------


def _parse_number(session: _DecimalSession, value: Any, ctx: _Context) -> _D:
    """``Decimal(value)`` for every input the reference accepts."""
    if value is None:
        raise _error("TypeError", "conversion from NoneType to Decimal is not supported")
    if isinstance(value, _DecInstance):
        return value.decimal.copy()
    if isinstance(value, bool):
        return _D(0, 1 if value else 0, 0)
    if isinstance(value, int):
        return _bounded(session, _D(1 if value < 0 else 0, abs(value), 0))
    if isinstance(value, float):
        # A float operand is flagged, and trapped when the context says so.
        _record(ctx, FloatOperation)
        _trap(ctx, FloatOperation)
        return _from_float(session, value)
    if isinstance(value, str):
        return _parse_string(session, value, ctx)
    if isinstance(value, tuple | list):
        return _parse_tuple(session, value)
    raise _error(
        "TypeError",
        f"conversion from {session.interp.type_name(value)} to Decimal is not supported",
    )


def _from_float(session: _DecimalSession, value: float) -> _D:
    if value != value:
        return _D(0, 0, 0, "n", "")
    if value in (float("inf"), float("-inf")):
        return _infinity(1 if value < 0 else 0)
    sign = 1 if _libm.copysign(1.0, value) < 0 else 0
    numerator, denominator = abs(value).as_integer_ratio()
    shift = denominator.bit_length() - 1
    coeff = numerator * 5**shift
    return _bounded(session, _D(sign, coeff, -shift))


def _ascii_digits(text: str) -> str:
    """Folds every Unicode decimal digit onto its ASCII form, as ``_decimal`` accepts them."""
    if text.isascii():
        return text
    folded = []
    for char in text:
        if char.isascii():
            folded.append(char)
            continue
        try:
            folded.append(str(int(char)))
        except ValueError:
            folded.append(char)
    return "".join(folded)


def _parse_string(session: _DecimalSession, text: str, ctx: _Context) -> _D:
    body = _ascii_digits(text.strip())
    sign = 0
    if body and body[0] in "+-":
        sign = 1 if body[0] == "-" else 0
        body = body[1:]
    lowered = body.lower()
    if lowered in ("infinity", "inf"):
        return _infinity(sign)
    for name, kind in (("snan", "N"), ("nan", "n")):
        if lowered.startswith(name):
            payload = body[len(name) :]
            if payload and not (payload.isdigit() and payload.isascii()):
                return _nan_result(ctx, ConversionSyntax)
            return _D(sign, 0, 0, kind, payload)
    cleaned = body.replace("_", "")
    if not cleaned:
        return _nan_result(ctx, ConversionSyntax)
    digits = ""
    exponent = 0
    seen_point = False
    index = 0
    while index < len(cleaned):
        char = cleaned[index]
        if char.isdigit() and char.isascii():
            digits += char
        elif char == "." and not seen_point:
            seen_point = True
        elif char in "eE" and digits:
            try:
                exponent = int(cleaned[index + 1 :])
            except ValueError:
                return _nan_result(ctx, ConversionSyntax)
            break
        else:
            return _nan_result(ctx, ConversionSyntax)
        index += 1
    if not digits:
        return _nan_result(ctx, ConversionSyntax)
    if len(digits) > _MAX_DIGITS:
        raise _error(
            "ValueError",
            "Exceeds the limit (4300 digits) for a Decimal coefficient: value has "
            f"{len(digits)} digits",
        )
    point = body.replace("_", "").find(".")
    scale = point if point >= 0 else len(cleaned)
    exp_part = cleaned.find("e")
    if exp_part < 0:
        exp_part = cleaned.find("E")
    if exp_part >= 0:
        scale = point if 0 <= point < exp_part else exp_part
    exponent = exponent + (scale - len(digits))
    coeff = int(digits)
    return _bounded(session, _D(sign, coeff, exponent))


def _parse_tuple(session: _DecimalSession, value: Any) -> _D:
    if len(value) != 3:
        raise _error("ValueError", "argument must be a sequence of length 3")
    sign, digits, exponent = value
    if isinstance(sign, bool) or not isinstance(sign, int) or sign not in (0, 1):
        raise _error("ValueError", "sign must be an integer with the value 0 or 1")
    if isinstance(exponent, str) and exponent not in ("F", "n", "N", ""):
        raise _error("ValueError", "string argument in the third position must be 'F', 'n' or 'N'")
    if not isinstance(exponent, str) and (
        isinstance(exponent, bool) or not isinstance(exponent, int)
    ):
        raise _error("ValueError", "exponent must be an integer")
    payload = ""
    for digit in digits:
        # A bool is an integer digit here, as in `_decimal`.
        if not isinstance(digit, int) or not 0 <= digit <= 9:
            raise _error("ValueError", "coefficient must be a tuple of digits")
        payload += str(int(digit))
    if isinstance(exponent, str):
        # A NaN's payload is its digits; an infinity ignores them.
        return _D(sign, 0, 0, exponent or "f", payload if exponent in ("n", "N") else "")
    if not payload:
        raise _error("ValueError", "digit tuple must be non-empty")
    return _bounded(session, _D(sign, int(payload), exponent))


# -- Decimal: construction and operators ---------------------------------------------


def _self_decimal(value: Any) -> _D:
    return value.decimal


def _m_new(session: _DecimalSession, cls: Any, *args: Any, **kwargs: Any) -> Any:
    rounds = "context" in kwargs
    ctx = _optional_context(session, kwargs)
    if kwargs:
        name = next(iter(kwargs))
        raise _error("TypeError", f"Decimal() got an unexpected keyword argument '{name}'")
    if len(args) > 2:
        raise _error("TypeError", f"Decimal() takes at most 2 arguments ({len(args)} given)")
    if len(args) == 2:
        if args[1] is None:
            rounds = False
        elif isinstance(args[1], _CtxInstance):
            ctx = args[1].settings
        else:
            raise _error("TypeError", "optional argument must be a context")
    value = _parse_number(session, args[0], ctx) if args else _D(0, 0, 0)
    return _DecInstance(cls, _fix(value, ctx) if rounds else value)


def _m_init(session: _DecimalSession, self_obj: Any, *args: Any, **kwargs: Any) -> None:
    del session, self_obj, args, kwargs


def _binary(
    session: _DecimalSession,
    func: Any,
    self_obj: Any,
    other: Any,
    kwargs: dict[str, Any],
    *,
    reflected: bool = False,
) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other)
    if right is _MISSING:
        return NotImplemented
    left = _self_decimal(self_obj)
    return _wrap_decimal(session, func(right, left, ctx) if reflected else func(left, right, ctx))


def _m_add(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _add, self_obj, other, kwargs)


def _m_radd(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _add, self_obj, other, kwargs, reflected=True)


def _m_sub(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _subtract, self_obj, other, kwargs)


def _m_rsub(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _subtract, self_obj, other, kwargs, reflected=True)


def _m_mul(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _multiply, self_obj, other, kwargs)


def _m_rmul(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _multiply, self_obj, other, kwargs, reflected=True)


def _m_truediv(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _divide, self_obj, other, kwargs)


def _m_rtruediv(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _divide, self_obj, other, kwargs, reflected=True)


def _m_floordiv(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _floor_divide, self_obj, other, kwargs)


def _m_rfloordiv(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _floor_divide, self_obj, other, kwargs, reflected=True)


def _m_mod(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _modulo, self_obj, other, kwargs)


def _m_rmod(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _binary(session, _modulo, self_obj, other, kwargs, reflected=True)


def _pair_result(session: _DecimalSession, values: tuple[_D, _D]) -> tuple[Any, Any]:
    return _wrap_decimal(session, values[0]), _wrap_decimal(session, values[1])


def _m_divmod(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other)
    if right is _MISSING:
        return NotImplemented
    return _pair_result(session, _divmod(_self_decimal(self_obj), right, ctx))


def _m_rdivmod(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other)
    if right is _MISSING:
        return NotImplemented
    return _pair_result(session, _divmod(right, _self_decimal(self_obj), ctx))


def _m_pow(
    session: _DecimalSession, self_obj: Any, other: Any, modulo: Any = None, **kwargs: Any
) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other)
    if right is _MISSING:
        return NotImplemented
    base = _self_decimal(self_obj)
    if modulo is None:
        return _wrap_decimal(session, _power(base, right, ctx))
    return _wrap_decimal(
        session, _power_modulo(base, right, _decimal_of(session, modulo, method=True), ctx)
    )


def _m_rpow(
    session: _DecimalSession, self_obj: Any, other: Any, modulo: Any = None, **kwargs: Any
) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    left = _decimal_of(session, other)
    if left is _MISSING:
        return NotImplemented
    exponent = _self_decimal(self_obj)
    if modulo is None:
        return _wrap_decimal(session, _power(left, exponent, ctx))
    return _wrap_decimal(
        session, _power_modulo(left, exponent, _decimal_of(session, modulo, method=True), ctx)
    )


def _unary(session: _DecimalSession, func: Any, self_obj: Any, kwargs: dict[str, Any]) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(session, func(_self_decimal(self_obj), ctx))


def _m_neg(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    def negate(value: _D, ctx: _Context) -> _D:
        nan = _quiet_nans(value, None, ctx)
        if nan is not None:
            return nan
        if value.is_zero() and ctx.rounding != ROUND_FLOOR:
            return _fix(_D(0, 0, value.exp), ctx)
        return _fix(_negate(value), ctx)

    return _unary(session, negate, self_obj, kwargs)


def _m_pos(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    def positive(value: _D, ctx: _Context) -> _D:
        nan = _quiet_nans(value, None, ctx)
        if nan is not None:
            return nan
        if value.is_zero() and ctx.rounding != ROUND_FLOOR:
            return _fix(_D(0, 0, value.exp), ctx)
        return _fix(value, ctx)

    return _unary(session, positive, self_obj, kwargs)


def _m_abs(session: _DecimalSession, self_obj: Any, *args: Any, **kwargs: Any) -> Any:
    do_round = True
    if args:
        do_round = bool(args[0])
    ctx = _optional_context(session, dict(kwargs))
    value = _self_decimal(self_obj)
    if not do_round:
        return _wrap_decimal(session, value.copy())

    def absolute(item: _D, context: _Context) -> _D:
        nan = _quiet_nans(item, None, context)
        if nan is not None:
            return nan
        if item.sign:
            if item.is_zero() and context.rounding != ROUND_FLOOR:
                return _fix(_D(0, 0, item.exp), context)
            return _fix(_negate(item), context)
        if item.is_zero() and context.rounding != ROUND_FLOOR:
            return _fix(_D(0, 0, item.exp), context)
        return _fix(item, context)

    return _wrap_decimal(session, absolute(value, ctx))


def _m_bool(session: _DecimalSession, self_obj: Any) -> bool:
    value = _self_decimal(self_obj)
    return value.kind != "f" or value.coeff != 0


def _m_hash(session: _DecimalSession, self_obj: Any) -> int:
    return _hash_value(_self_decimal(self_obj), id(self_obj))


# -- Decimal: comparisons ------------------------------------------------------------


def _comparison(
    session: _DecimalSession,
    self_obj: Any,
    other: Any,
    *,
    signaling: bool,
    ordering: Any,
    equality: Any = None,
    not_equal: bool = False,
) -> Any:
    ctx = session.context
    if isinstance(other, complex):
        if signaling:
            return NotImplemented
        if other.imag:
            return not_equal
        other = float(other.real)
    right = _decimal_of(session, other, floats=True)
    if right is _MISSING:
        return NotImplemented
    if isinstance(other, float):
        # A float operand flags FloatOperation; only the ordering comparisons trap it.
        _record(ctx, FloatOperation)
        if signaling:
            _trap(ctx, FloatOperation)
    left = _self_decimal(self_obj)
    if signaling:
        nan = _quiet_nans(left, right, ctx, signaling=True)
    else:
        nan = _quiet_nans(left, right, ctx)
    if nan is not None:
        # A NaN is unequal to everything, including itself.
        return not_equal
    return ordering(_compare(left, right))


def _m_eq(session: _DecimalSession, self_obj: Any, other: Any) -> Any:
    return _comparison(session, self_obj, other, signaling=False, ordering=lambda c: c == 0)


def _m_ne(session: _DecimalSession, self_obj: Any, other: Any) -> Any:
    return _comparison(
        session, self_obj, other, signaling=False, ordering=lambda c: c != 0, not_equal=True
    )


def _m_lt(session: _DecimalSession, self_obj: Any, other: Any) -> Any:
    return _comparison(session, self_obj, other, signaling=True, ordering=lambda c: c < 0)


def _m_le(session: _DecimalSession, self_obj: Any, other: Any) -> Any:
    return _comparison(session, self_obj, other, signaling=True, ordering=lambda c: c <= 0)


def _m_gt(session: _DecimalSession, self_obj: Any, other: Any) -> Any:
    return _comparison(session, self_obj, other, signaling=True, ordering=lambda c: c > 0)


def _m_ge(session: _DecimalSession, self_obj: Any, other: Any) -> Any:
    return _comparison(session, self_obj, other, signaling=True, ordering=lambda c: c >= 0)


# -- Decimal: conversions -------------------------------------------------------------


def _m_repr(session: _DecimalSession, self_obj: Any) -> str:
    return f"Decimal('{_to_string(_self_decimal(self_obj), session.context)}')"


def _m_str(session: _DecimalSession, self_obj: Any) -> str:
    return _to_string(_self_decimal(self_obj), session.context)


def _m_format(session: _DecimalSession, self_obj: Any, spec: Any = "", *args: Any) -> str:
    if not isinstance(spec, str):
        raise _error(
            "TypeError",
            f"__format__() argument 1 must be str, not {session.interp.type_name(spec)}",
        )
    if args:
        override = args[0]
        if not isinstance(override, dict):
            raise _error("TypeError", "optional argument must be a dict")
    text = _format_decimal(_self_decimal(self_obj), spec, session.context)
    # A one-character result is a single-character string, which the sandbox interns.
    return chr(ord(text)) if len(text) == 1 else text


def _m_exp(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(session, _exp_value(_self_decimal(self_obj), ctx))


def _m_ln(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(session, _ln_value(_self_decimal(self_obj), ctx))


def _m_log10(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(session, _log10_value(_self_decimal(self_obj), ctx))


def _m_logb(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(session, _logb_value(_self_decimal(self_obj), ctx))


def _m_next_minus(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(session, _next_value(_self_decimal(self_obj), ctx, down=True))


def _m_next_plus(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(session, _next_value(_self_decimal(self_obj), ctx, down=False))


def _m_next_toward(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(
        session,
        _next_toward_value(_self_decimal(self_obj), _decimal_of(session, other, method=True), ctx),
    )


def _m_rotate(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(
        session, _rotate(_self_decimal(self_obj), _decimal_of(session, other, method=True), ctx)
    )


def _m_float(session: _DecimalSession, self_obj: Any) -> float:
    value = _self_decimal(self_obj)
    if value.is_nan():
        if value.is_snan():
            raise _error("ValueError", "cannot convert signaling NaN to float")
        return float("-nan") if value.sign else float("nan")
    return float(_to_string(value, session.context))


def _m_int(session: _DecimalSession, self_obj: Any) -> int:
    return _to_integer(_self_decimal(self_obj), ROUND_DOWN)


def _m_complex(session: _DecimalSession, self_obj: Any) -> complex:
    return complex(_m_float(session, self_obj))


def _m_round(session: _DecimalSession, self_obj: Any, places: Any = None) -> Any:
    value = _self_decimal(self_obj)
    if places is not None:
        if isinstance(places, bool) or not isinstance(places, int):
            raise _error("TypeError", "optional arg must be an integer")
        return _wrap_decimal(
            session, _quantize(value, _D(0, 1, -places), session.context.rounding, session.context)
        )
    return _to_integer(value, ROUND_HALF_EVEN)


def _to_integer(value: _D, rounding: str) -> int:
    """``int(d)`` under a rounding, with ``_decimal``'s errors for the specials."""
    if value.is_nan():
        raise _error("ValueError", "cannot convert NaN to integer")
    if value.is_infinite():
        raise _error("OverflowError", "cannot convert Infinity to integer")
    return _truncate_to_int(_rescale(value, 0, rounding))


def _m_floor(session: _DecimalSession, self_obj: Any) -> int:
    return _to_integer(_self_decimal(self_obj), ROUND_FLOOR)


def _m_ceil(session: _DecimalSession, self_obj: Any) -> int:
    return _to_integer(_self_decimal(self_obj), ROUND_CEILING)


def _m_conjugate(session: _DecimalSession, self_obj: Any) -> Any:
    return self_obj


def _m_copy_abs(session: _DecimalSession, self_obj: Any) -> Any:
    value = _self_decimal(self_obj)
    return _wrap_decimal(session, _D(0, value.coeff, value.exp, value.kind, value.payload))


def _m_copy_negate(session: _DecimalSession, self_obj: Any) -> Any:
    return _wrap_decimal(session, _negate(_self_decimal(self_obj)))


def _m_copy_sign(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    value = _self_decimal(self_obj)
    return _wrap_decimal(
        session, _D(right.sign, value.coeff, value.exp, value.kind, value.payload)
    )


def _m_as_tuple(session: _DecimalSession, self_obj: Any) -> Any:
    return _AsTuple(*_to_tuple(_self_decimal(self_obj)))


def _m_as_integer_ratio(session: _DecimalSession, self_obj: Any) -> Any:
    value = _self_decimal(self_obj)
    if value.is_nan():
        raise _error("ValueError", "cannot convert NaN to integer ratio")
    if value.is_infinite():
        raise _error("OverflowError", "cannot convert Infinity to integer ratio")
    return _integer_ratio(value)


def _m_compare(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    left = _self_decimal(self_obj)
    nan = _quiet_nans(left, right, ctx)
    if nan is not None:
        return _wrap_decimal(session, nan)
    return _wrap_decimal(session, _signed_result(_compare(left, right)))


def _m_compare_signal(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    left = _self_decimal(self_obj)
    nan = _quiet_nans(left, right, ctx, signaling=True)
    if nan is not None:
        return _wrap_decimal(session, nan)
    return _wrap_decimal(session, _signed_result(_compare(left, right)))


def _m_compare_total(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    return _wrap_decimal(
        session, _signed_result(_compare_total(_self_decimal(self_obj), right, False))
    )


def _m_compare_total_mag(
    session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any
) -> Any:
    _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    return _wrap_decimal(
        session, _signed_result(_compare_total(_self_decimal(self_obj), right, True))
    )


def _m_quantize(
    session: _DecimalSession, self_obj: Any, exp: Any, rounding: Any = None, **kwargs: Any
) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    target = _decimal_of(session, exp, method=True)
    mode = _apply_rounding_arg(rounding, ctx.rounding)
    return _wrap_decimal(session, _quantize(_self_decimal(self_obj), target, mode, ctx))


def _m_normalize(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(session, _normalize(_self_decimal(self_obj), ctx))


def _m_to_integral(
    session: _DecimalSession, self_obj: Any, rounding: Any = None, **kwargs: Any
) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    mode = _apply_rounding_arg(rounding, ctx.rounding)
    return _wrap_decimal(session, _to_integral(_self_decimal(self_obj), mode, ctx, exact=False))


def _m_to_integral_exact(
    session: _DecimalSession, self_obj: Any, rounding: Any = None, **kwargs: Any
) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    mode = _apply_rounding_arg(rounding, ctx.rounding)
    return _wrap_decimal(session, _to_integral(_self_decimal(self_obj), mode, ctx, exact=True))


def _m_sqrt(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    return _wrap_decimal(session, _dec_sqrt(_self_decimal(self_obj), ctx))


def _m_fma(session: _DecimalSession, self_obj: Any, other: Any, third: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    left = _self_decimal(self_obj)
    second = _decimal_of(session, other, method=True)
    addend = _decimal_of(session, third, method=True)
    return _wrap_decimal(session, _fma(left, second, addend, ctx))


def _m_remainder_near(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    return _wrap_decimal(session, _remainder_near(_self_decimal(self_obj), right, ctx))


def _same_quantum(left: _D, right: _D) -> bool:
    if not left.is_finite() or not right.is_finite():
        return (left.is_nan() and right.is_nan()) or (left.is_infinite() and right.is_infinite())
    return left.exp == right.exp


def _m_same_quantum(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> bool:
    _optional_context(session, dict(kwargs))
    return _same_quantum(_self_decimal(self_obj), _decimal_of(session, other, method=True))


def _m_number_class(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> str:
    ctx = _optional_context(session, dict(kwargs))
    return _number_class(_self_decimal(self_obj), ctx)


def _m_scaleb(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    return _wrap_decimal(session, _scaleb(_self_decimal(self_obj), right, ctx))


def _m_shift(session: _DecimalSession, self_obj: Any, places: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    other = _decimal_of(session, places, method=True)
    return _wrap_decimal(session, _shift(_self_decimal(self_obj), other, ctx))


def _logical_method(
    session: _DecimalSession, self_obj: Any, other: Any, kwargs: dict, op: str
) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = None if other is None else _decimal_of(session, other, method=True)
    return _wrap_decimal(session, _logical(_self_decimal(self_obj), right, ctx, op))


def _m_logical_and(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _logical_method(session, self_obj, other, kwargs, "and")


def _m_logical_or(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _logical_method(session, self_obj, other, kwargs, "or")


def _m_logical_xor(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _logical_method(session, self_obj, other, kwargs, "xor")


def _m_logical_invert(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    return _logical_method(session, self_obj, None, kwargs, "invert")


def _m_maxmin(
    session: _DecimalSession, self_obj: Any, other: Any, kwargs: dict[str, Any], mode: str
) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    left = self_obj
    right = other
    left_value = _decimal_of(session, left, method=True)
    right_value = _decimal_of(session, right, method=True)
    nan = _ignored_nans(left_value, right_value, ctx)
    if nan is not None:
        return _wrap_decimal(session, nan)
    magnitude = mode.endswith("_mag")
    if magnitude:
        left_cmp = _compare_total(left_value, right_value, True)
        right_cmp = -left_cmp
    else:
        left_cmp = _compare(left_value, right_value)
        if left_cmp == 0:
            left_cmp = _compare_total(left_value, right_value, False)
        right_cmp = -left_cmp
    if mode.startswith("max"):
        chosen = right if right_cmp > left_cmp else left
    else:
        chosen = right if right_cmp < left_cmp else left
    return _wrap_decimal(session, _fix(_decimal_of(session, chosen, method=True), ctx))


def _m_max(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _m_maxmin(session, self_obj, other, kwargs, "max")


def _m_min(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _m_maxmin(session, self_obj, other, kwargs, "min")


def _m_max_mag(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _m_maxmin(session, self_obj, other, kwargs, "max_mag")


def _m_min_mag(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    return _m_maxmin(session, self_obj, other, kwargs, "min_mag")


def _m_to_eng_string(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> str:
    ctx = _optional_context(session, dict(kwargs))
    return _to_string(_self_decimal(self_obj), ctx, eng=True)


def _m_adjusted(session: _DecimalSession, self_obj: Any) -> int:
    return _adjusted(_self_decimal(self_obj))


def _m_radix(session: _DecimalSession, self_obj: Any) -> Any:
    return _wrap_decimal(session, _D(0, 10, 0))


# -- Decimal: the rest of the named methods ------------------------------------------


def _m_is_canonical(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    return True


def _m_is_finite(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    return _self_decimal(self_obj).is_finite()


def _m_is_infinite(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    return _self_decimal(self_obj).is_infinite()


def _m_is_nan(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    return _self_decimal(self_obj).is_nan()


def _m_is_qnan(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    return _self_decimal(self_obj).kind == "n"


def _m_is_snan(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    return _self_decimal(self_obj).is_snan()


def _m_is_signed(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    return bool(_self_decimal(self_obj).sign)


def _m_is_zero(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    return _self_decimal(self_obj).is_zero()


def _m_is_normal(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    ctx = _optional_context(session, dict(kwargs))
    value = _self_decimal(self_obj)
    return value.is_finite() and not value.is_zero() and _adjusted(value) >= ctx.emin


def _m_is_subnormal(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> bool:
    ctx = _optional_context(session, dict(kwargs))
    value = _self_decimal(self_obj)
    return value.is_finite() and not value.is_zero() and _adjusted(value) < ctx.emin


def _m_from_float(session: _DecimalSession, cls: Any, value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _error("TypeError", "argument must be int or float")
    parsed = (
        _D(1 if value < 0 else 0, abs(value), 0)
        if isinstance(value, int)
        else _from_float(session, value)
    )
    return _DecInstance(cls, _bounded(session, parsed))


def _m_from_number(session: _DecimalSession, cls: Any, value: Any) -> Any:
    if isinstance(value, int | float):
        return _m_from_float(session, cls, value)
    if isinstance(value, _DecInstance):
        return _DecInstance(cls, value.decimal.copy())
    raise _error(
        "TypeError",
        f"conversion from {session.interp.type_name(value)} to Decimal is not supported",
    )


_DECIMAL_METHODS: dict[str, Any] = {
    "adjusted": _m_adjusted,
    "as_integer_ratio": _m_as_integer_ratio,
    "as_tuple": _m_as_tuple,
    "canonical": _m_conjugate,
    "compare": _m_compare,
    "compare_signal": _m_compare_signal,
    "compare_total": _m_compare_total,
    "compare_total_mag": _m_compare_total_mag,
    "conjugate": _m_conjugate,
    "copy_abs": _m_copy_abs,
    "copy_negate": _m_copy_negate,
    "copy_sign": _m_copy_sign,
    "exp": _m_exp,
    "fma": _m_fma,
    "is_canonical": _m_is_canonical,
    "is_finite": _m_is_finite,
    "is_infinite": _m_is_infinite,
    "is_nan": _m_is_nan,
    "is_normal": _m_is_normal,
    "is_qnan": _m_is_qnan,
    "is_signed": _m_is_signed,
    "is_snan": _m_is_snan,
    "is_subnormal": _m_is_subnormal,
    "is_zero": _m_is_zero,
    "ln": _m_ln,
    "log10": _m_log10,
    "logb": _m_logb,
    "logical_and": _m_logical_and,
    "logical_invert": _m_logical_invert,
    "logical_or": _m_logical_or,
    "logical_xor": _m_logical_xor,
    "max": _m_max,
    "max_mag": _m_max_mag,
    "min": _m_min,
    "min_mag": _m_min_mag,
    "next_minus": _m_next_minus,
    "next_plus": _m_next_plus,
    "next_toward": _m_next_toward,
    "normalize": _m_normalize,
    "number_class": _m_number_class,
    "quantize": _m_quantize,
    "radix": _m_radix,
    "remainder_near": _m_remainder_near,
    "rotate": _m_rotate,
    "same_quantum": _m_same_quantum,
    "scaleb": _m_scaleb,
    "shift": _m_shift,
    "sqrt": _m_sqrt,
    "to_eng_string": _m_to_eng_string,
    "to_integral": _m_to_integral,
    "to_integral_exact": _m_to_integral_exact,
    "to_integral_value": _m_to_integral,
}


# -- Context ---------------------------------------------------------------------------


def _ctx_settings(session: _DecimalSession, self_obj: Any) -> _Context:
    return self_obj.settings


def _m_ctx_get(session: _DecimalSession, self_obj: Any, name: str) -> Any:
    settings = _ctx_settings(session, self_obj)
    if name in ("flags", "traps"):
        return SignalDict(settings, name)
    return getattr(settings, name)


_ROUNDING_MESSAGE = (
    "valid values for rounding are:\n"
    "  [ROUND_CEILING, ROUND_FLOOR, ROUND_UP, ROUND_DOWN,\n"
    "   ROUND_HALF_UP, ROUND_HALF_DOWN, ROUND_HALF_EVEN,\n"
    "   ROUND_05UP]"
)
_SIGNAL_MESSAGE = (
    "valid values for signals are:\n"
    "  [InvalidOperation, FloatOperation, DivisionByZero,\n"
    "   Overflow, Underflow, Subnormal, Inexact, Rounded,\n"
    "   Clamped]"
)


def _signal_set(value: Any, *, constructor: bool = False) -> dict[type[DecimalException], int]:
    """A ``flags=``/``traps=`` value: a list of signals (in the constructor), a signal dict."""
    if isinstance(value, _SignalDict):
        return {signal: value._data.get(signal, 0) for signal in _SIGNAL_ORDER}
    if constructor and isinstance(value, list):
        chosen: dict[type[DecimalException], int] = dict.fromkeys(_SIGNAL_ORDER, 0)
        for item in value:
            signal = _signal_class(item)
            if signal is None or signal not in _SIGNAL_ORDER:
                raise MontyExit(EXCEPTION_CLASSES["KeyError"](_SIGNAL_MESSAGE))
            chosen[signal] = 1
        return chosen
    if isinstance(value, dict):
        if len(value) != len(_SIGNAL_ORDER):
            raise MontyExit(EXCEPTION_CLASSES["KeyError"]("invalid signal dict"))
        chosen = {}
        for key, flag in value.items():
            signal = _signal_class(key)
            if signal is None or signal not in _SIGNAL_ORDER:
                raise MontyExit(EXCEPTION_CLASSES["KeyError"]("invalid signal dict"))
            chosen[signal] = int(bool(flag))
        return {signal: chosen.get(signal, 0) for signal in _SIGNAL_ORDER}
    raise _error("TypeError", "argument must be a signal dict")


def _ctx_integer(value: Any, type_name: Any) -> int:
    """An integer attribute, with C's ``PyLong_AsSsize_t`` errors."""
    if isinstance(value, int):
        if -(2**63) <= value < 2**63:
            return int(value)
        raise _error("OverflowError", "Python int too large to convert to C ssize_t")
    raise _error("TypeError", "an integer is required")


def _m_ctx_set(
    session: _DecimalSession, self_obj: Any, name: str, value: Any, *, constructor: bool = False
) -> None:
    settings = _ctx_settings(session, self_obj)
    if name == "rounding":
        if not isinstance(value, str) or value not in _ROUNDING_MODES:
            raise _error("TypeError", _ROUNDING_MESSAGE)
        settings.rounding = value
        return
    if name in ("flags", "traps"):
        setattr(settings, name, _signal_set(value, constructor=constructor))
        return
    number = _ctx_integer(value, session.interp.type_name)
    if name == "prec":
        if not 1 <= number <= MAX_PREC:
            raise _error("ValueError", "valid range for prec is [1, MAX_PREC]")
        settings.prec = number
    elif name == "Emin":
        if not MIN_EMIN <= number <= 0:
            raise _error("ValueError", "valid range for Emin is [MIN_EMIN, 0]")
        settings.emin = number
    elif name == "Emax":
        if not 0 <= number <= MAX_EMAX:
            raise _error("ValueError", "valid range for Emax is [0, MAX_EMAX]")
        settings.emax = number
    elif name == "capitals":
        if number not in (0, 1):
            raise _error("ValueError", "valid values for capitals are 0 or 1")
        settings.capitals = number
    elif name == "clamp":
        if number not in (0, 1):
            raise _error("ValueError", "valid values for clamp are 0 or 1")
        settings.clamp = number
    else:
        raise _error("AttributeError", "'decimal.Context' object has no attribute 'x'")


#: ``Context()``'s parameters, in order.
_CONTEXT_FIELDS = ("prec", "rounding", "Emin", "Emax", "capitals", "clamp", "flags", "traps")

#: The settings slot behind each writable attribute.
_CONTEXT_SETTING_KEYS = {
    "prec": "prec",
    "rounding": "rounding",
    "Emin": "emin",
    "Emax": "emax",
    "capitals": "capitals",
    "clamp": "clamp",
}


class _ContextFieldInstance(SandboxInstance):
    """One ``Context`` field: the descriptor object CPython's C type exposes as a getset."""

    __slots__ = ()


def _context_descriptor_class(session: _DecimalSession, object_class: Any) -> SandboxClass:
    """The ``getset_descriptor`` class a ``Context`` field is an instance of.

    A host descriptor cannot carry ``__objclass__`` into the sandbox (``interpreter._DUMPER``
    refuses it for every host value), so the descriptor is a sandbox instance whose class answers
    the whole descriptor protocol.
    """

    def field(instance: Any) -> str:
        return instance.attrs["field"]

    def check(instance: Any, obj: Any) -> None:
        if not isinstance(obj, _CtxInstance):
            type_name = session.interp.type_name(obj)
            raise _error(
                "TypeError",
                f"descriptor '{field(instance)}' for 'decimal.Context' objects "
                f"doesn't apply to a '{type_name}' object",
            )

    def get(instance: Any, obj: Any, owner: Any = None) -> Any:
        if obj is None:
            return instance
        check(instance, obj)
        return _m_ctx_get(session, obj, _CONTEXT_SETTING_KEYS[field(instance)])

    def set_(instance: Any, obj: Any, value: Any) -> None:
        check(instance, obj)
        _m_ctx_set(session, obj, field(instance), value)

    def delete(instance: Any, obj: Any) -> None:
        del instance, obj
        raise _error("AttributeError", "context attributes cannot be deleted")

    def representation(instance: Any) -> str:
        return f"<attribute '{field(instance)}' of 'decimal.Context' objects>"

    namespace = {
        "__get__": NativeFunction("__get__", get),
        "__set__": NativeFunction("__set__", set_),
        "__delete__": NativeFunction("__delete__", delete),
        "__repr__": NativeFunction("__repr__", representation),
        "__doc__": None,
    }
    return SandboxClass(
        "getset_descriptor", "getset_descriptor", (object_class,), namespace, session.interp
    )


def _context_field(descriptor_class: SandboxClass, name: str) -> _ContextFieldInstance:
    descriptor = _ContextFieldInstance(descriptor_class)
    descriptor.attrs["field"] = name
    descriptor.attrs["__qualname__"] = f"Context.{name}"
    return descriptor


def _m_ctx_init(session: _DecimalSession, self_obj: Any, *args: Any, **kwargs: Any) -> None:
    if len(args) > len(_CONTEXT_FIELDS):
        raise _error("TypeError", f"Context() takes at most 8 arguments ({len(args)} given)")
    for name, value in zip(_CONTEXT_FIELDS, args, strict=False):
        if value is not None:
            _m_ctx_set(session, self_obj, name, value, constructor=True)
    values = dict(kwargs)
    for name in _CONTEXT_FIELDS:
        if name in values:
            value = values.pop(name)
            if value is not None:
                _m_ctx_set(session, self_obj, name, value, constructor=True)
    for name in values:
        raise _error("TypeError", f"Context() got an unexpected keyword argument '{name}'")


def _m_ctx_new(session: _DecimalSession, cls: Any, *args: Any, **kwargs: Any) -> Any:
    settings = session.default_settings.copy()
    settings.flags = dict.fromkeys(_SIGNAL_ORDER, 0)
    instance = _CtxInstance(cls, settings)
    _m_ctx_init(session, instance, *args, **kwargs)
    return instance


#: The order ``Context.__repr__`` lists conditions in, as ``_decimal`` prints them.
_REPR_ORDER = (
    Clamped,
    InvalidOperation,
    DivisionByZero,
    Inexact,
    FloatOperation,
    Overflow,
    Rounded,
    Subnormal,
    Underflow,
)


def _m_ctx_repr(session: _DecimalSession, self_obj: Any) -> str:
    settings = _ctx_settings(session, self_obj)
    flags = ", ".join(signal.__name__ for signal in _REPR_ORDER if settings.flags.get(signal))
    traps = ", ".join(signal.__name__ for signal in _REPR_ORDER if settings.traps.get(signal))
    return (
        f"Context(prec={settings.prec}, rounding={settings.rounding}, Emin={settings.emin}, "
        f"Emax={settings.emax}, capitals={settings.capitals}, clamp={settings.clamp}, "
        f"flags=[{flags}], traps=[{traps}])"
    )


def _m_ctx_etiny(session: _DecimalSession, self_obj: Any) -> int:
    return _ctx_settings(session, self_obj).Etiny()


def _m_ctx_etop(session: _DecimalSession, self_obj: Any) -> int:
    return _ctx_settings(session, self_obj).Etop()


def _m_ctx_clear_flags(session: _DecimalSession, self_obj: Any) -> None:
    settings = _ctx_settings(session, self_obj)
    for signal in settings.flags:
        settings.flags[signal] = 0


def _m_ctx_copy(session: _DecimalSession, self_obj: Any) -> Any:
    return _CtxInstance(session.context_class, _ctx_settings(session, self_obj).copy())


def _m_ctx_create_decimal(
    session: _DecimalSession, self_obj: Any, *args: Any, **kwargs: Any
) -> Any:
    if kwargs:
        raise _error("TypeError", "Context.create_decimal() takes no keyword arguments")
    if len(args) > 1:
        raise _error("TypeError", f"create_decimal expected at most 1 argument, got {len(args)}")
    value = args[0] if args else 0
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(session, _fix(_parse_number(session, value, settings), settings))


def _m_ctx_create_decimal_from_float(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _error("TypeError", "argument must be int or float")
    parsed = (
        _D(1 if value < 0 else 0, abs(value), 0)
        if isinstance(value, int)
        else _from_float(session, value)
    )
    return _wrap_decimal(session, _fix(parsed, settings))


def _ctx_binary(session: _DecimalSession, self_obj: Any, func: Any, left: Any, right: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(
        session,
        func(
            _decimal_of(session, left, method=True),
            _decimal_of(session, right, method=True),
            settings,
        ),
    )


def _ctx_unary(session: _DecimalSession, self_obj: Any, func: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(session, func(_decimal_of(session, value, method=True), settings))


def _m_ctx_add(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_binary(session, self_obj, _add, x, y)


def _m_ctx_subtract(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_binary(session, self_obj, _subtract, x, y)


def _m_ctx_multiply(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_binary(session, self_obj, _multiply, x, y)


def _m_ctx_divide(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_binary(session, self_obj, _divide, x, y)


def _m_ctx_divmod(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _pair_result(
        session,
        _divmod(
            _decimal_of(session, x, method=True), _decimal_of(session, y, method=True), settings
        ),
    )


def _m_ctx_remainder(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_binary(session, self_obj, _modulo, x, y)


def _m_ctx_remainder_near(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_binary(session, self_obj, _remainder_near, x, y)


def _m_ctx_divide_int(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_binary(session, self_obj, _floor_divide, x, y)


def _m_ctx_power(
    session: _DecimalSession, self_obj: Any, x: Any, y: Any, modulo: Any = None
) -> Any:
    settings = _ctx_settings(session, self_obj)
    base = _decimal_of(session, x, method=True)
    exponent = _decimal_of(session, y, method=True)
    if modulo is None:
        return _wrap_decimal(session, _power(base, exponent, settings))
    return _wrap_decimal(
        session, _power_modulo(base, exponent, _decimal_of(session, modulo, method=True), settings)
    )


def _m_ctx_abs(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    parsed = _decimal_of(session, value, method=True)
    sign = 0
    return _wrap_decimal(
        session, _fix(_D(sign, parsed.coeff, parsed.exp, parsed.kind, parsed.payload), settings)
    )


def _m_ctx_plus(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    parsed = _decimal_of(session, value, method=True)
    nan = _quiet_nans(parsed, None, settings)
    if nan is not None:
        return _wrap_decimal(session, nan)
    return _wrap_decimal(session, _fix(parsed, settings))


def _m_ctx_minus(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    parsed = _decimal_of(session, value, method=True)
    nan = _quiet_nans(parsed, None, settings)
    if nan is not None:
        return _wrap_decimal(session, nan)
    return _wrap_decimal(session, _fix(_negate(parsed), settings))


def _m_ctx_sqrt(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    return _ctx_unary(session, self_obj, _dec_sqrt, value)


def _m_ctx_quantize(
    session: _DecimalSession, self_obj: Any, x: Any, y: Any, rounding: Any = None
) -> Any:
    settings = _ctx_settings(session, self_obj)
    mode = _apply_rounding_arg(rounding, settings.rounding)
    return _wrap_decimal(
        session,
        _quantize(
            _decimal_of(session, x, method=True),
            _decimal_of(session, y, method=True),
            mode,
            settings,
        ),
    )


def _m_ctx_normalize(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    return _ctx_unary(session, self_obj, _normalize, value)


def _m_ctx_to_integral_value(
    session: _DecimalSession, self_obj: Any, value: Any, rounding: Any = None
) -> Any:
    settings = _ctx_settings(session, self_obj)
    mode = _apply_rounding_arg(rounding, settings.rounding)
    return _wrap_decimal(
        session,
        _to_integral(_decimal_of(session, value, method=True), mode, settings, exact=False),
    )


def _m_ctx_to_integral_exact(
    session: _DecimalSession, self_obj: Any, value: Any, rounding: Any = None
) -> Any:
    settings = _ctx_settings(session, self_obj)
    mode = _apply_rounding_arg(rounding, settings.rounding)
    return _wrap_decimal(
        session, _to_integral(_decimal_of(session, value, method=True), mode, settings, exact=True)
    )


def _signed_result(value: int) -> _D:
    """A small signed integer as a ``Decimal``, used by the ``compare*`` methods."""
    return _D(1 if value < 0 else 0, abs(value), 0)


def _m_ctx_compare(
    session: _DecimalSession, self_obj: Any, x: Any, y: Any, signal: bool = False
) -> Any:
    settings = _ctx_settings(session, self_obj)
    left = _decimal_of(session, x, method=True)
    right = _decimal_of(session, y, method=True)
    nan = _quiet_nans(left, right, settings, signaling=signal)
    if nan is not None:
        return _wrap_decimal(session, nan)
    return _wrap_decimal(session, _signed_result(_compare(left, right)))


def _m_ctx_compare_signal(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _m_ctx_compare(session, self_obj, x, y, signal=True)


def _m_ctx_copy_abs(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    parsed = _decimal_of(session, value, method=True)
    return _wrap_decimal(session, _D(0, parsed.coeff, parsed.exp, parsed.kind, parsed.payload))


def _m_ctx_copy_negate(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    return _wrap_decimal(session, _negate(_decimal_of(session, value, method=True)))


def _m_ctx_copy_sign(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    left = _decimal_of(session, x, method=True)
    right = _decimal_of(session, y, method=True)
    return _wrap_decimal(session, _D(right.sign, left.coeff, left.exp, left.kind, left.payload))


def _m_ctx_copy_decimal(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    return _wrap_decimal(session, _decimal_of(session, value, method=True).copy())


def _m_ctx_fma(session: _DecimalSession, self_obj: Any, x: Any, y: Any, z: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(
        session,
        _fma(
            _decimal_of(session, x, method=True),
            _decimal_of(session, y, method=True),
            _decimal_of(session, z, method=True),
            settings,
        ),
    )


def _m_ctx_scaleb(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_binary(session, self_obj, _scaleb, x, y)


def _m_ctx_shift(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(
        session,
        _shift(
            _decimal_of(session, x, method=True), _decimal_of(session, y, method=True), settings
        ),
    )


def _m_ctx_exp(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    return _ctx_unary(session, self_obj, _exp_value, value)


def _m_ctx_ln(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    return _ctx_unary(session, self_obj, _ln_value, value)


def _m_ctx_log10(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    return _ctx_unary(session, self_obj, _log10_value, value)


def _m_ctx_logb(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    return _ctx_unary(session, self_obj, _logb_value, value)


def _m_ctx_next_minus(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(
        session, _next_value(_decimal_of(session, value, method=True), settings, down=True)
    )


def _m_ctx_next_plus(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(
        session, _next_value(_decimal_of(session, value, method=True), settings, down=False)
    )


def _m_ctx_next_toward(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(
        session,
        _next_toward_value(
            _decimal_of(session, x, method=True), _decimal_of(session, y, method=True), settings
        ),
    )


def _m_ctx_rotate(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(
        session,
        _rotate(
            _decimal_of(session, x, method=True), _decimal_of(session, y, method=True), settings
        ),
    )


def _m_ctx_logical_and(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_logical(session, self_obj, x, y, "and")


def _m_ctx_logical_or(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_logical(session, self_obj, x, y, "or")


def _m_ctx_logical_xor(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    return _ctx_logical(session, self_obj, x, y, "xor")


def _m_ctx_logical_invert(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(
        session, _logical(_decimal_of(session, value, method=True), None, settings, "invert")
    )


def _ctx_logical(session: _DecimalSession, self_obj: Any, x: Any, y: Any, op: str) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(
        session,
        _logical(
            _decimal_of(session, x, method=True),
            _decimal_of(session, y, method=True),
            settings,
            op,
        ),
    )


def _m_ctx_compare_total(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    left = _decimal_of(session, x, method=True)
    right = _decimal_of(session, y, method=True)
    nan = _quiet_nans(left, right, settings)
    if nan is not None:
        return _wrap_decimal(session, nan)
    return _wrap_decimal(session, _signed_result(_compare_total(left, right, False)))


def _m_ctx_compare_total_mag(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    left = _decimal_of(session, x, method=True)
    right = _decimal_of(session, y, method=True)
    nan = _quiet_nans(left, right, settings)
    if nan is not None:
        return _wrap_decimal(session, nan)
    return _wrap_decimal(session, _signed_result(_compare_total(left, right, True)))


def _ctx_predicate(session: _DecimalSession, self_obj: Any, value: Any, name: str) -> bool:
    settings = _ctx_settings(session, self_obj)
    parsed = _decimal_of(session, value, method=True)
    if name == "is_canonical":
        return True
    if name == "is_finite":
        return parsed.is_finite()
    if name == "is_infinite":
        return parsed.is_infinite()
    if name == "is_nan":
        return parsed.is_nan()
    if name == "is_qnan":
        return parsed.kind == "n"
    if name == "is_snan":
        return parsed.is_snan()
    if name == "is_signed":
        return bool(parsed.sign)
    if name == "is_zero":
        return parsed.is_zero()
    if name == "is_normal":
        return parsed.is_finite() and not parsed.is_zero() and _adjusted(parsed) >= settings.emin
    return parsed.is_finite() and not parsed.is_zero() and _adjusted(parsed) < settings.emin


def _m_ctx_is_canonical(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_canonical")


def _m_ctx_is_finite(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_finite")


def _m_ctx_is_infinite(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_infinite")


def _m_ctx_is_nan(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_nan")


def _m_ctx_is_qnan(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_qnan")


def _m_ctx_is_snan(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_snan")


def _m_ctx_is_signed(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_signed")


def _m_ctx_is_zero(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_zero")


def _m_ctx_is_normal(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_normal")


def _m_ctx_is_subnormal(session: _DecimalSession, self_obj: Any, value: Any) -> bool:
    return _ctx_predicate(session, self_obj, value, "is_subnormal")


def _m_ctx_canonical(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    if not isinstance(value, _DecInstance):
        raise _error("TypeError", "argument must be a Decimal")
    return value


def _m_ctx_same_quantum(session: _DecimalSession, self_obj: Any, x: Any, y: Any) -> bool:
    return _same_quantum(
        _decimal_of(session, x, method=True), _decimal_of(session, y, method=True)
    )


def _m_ctx_number_class(session: _DecimalSession, self_obj: Any, value: Any) -> str:
    settings = _ctx_settings(session, self_obj)
    return _number_class(_decimal_of(session, value, method=True), settings)


def _m_ctx_to_sci_string(session: _DecimalSession, self_obj: Any, value: Any) -> str:
    settings = _ctx_settings(session, self_obj)
    return _to_string(_decimal_of(session, value, method=True), settings)


def _m_ctx_to_eng_string(session: _DecimalSession, self_obj: Any, value: Any) -> str:
    settings = _ctx_settings(session, self_obj)
    return _to_string(_decimal_of(session, value, method=True), settings, eng=True)


def _m_ctx_apply(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(session, _fix(_decimal_of(session, value, method=True), settings))


def _m_ctx_radix(session: _DecimalSession, self_obj: Any) -> Any:
    return _wrap_decimal(session, _D(0, 10, 0))


def _m_ctx_clear_traps(session: _DecimalSession, self_obj: Any) -> None:
    settings = _ctx_settings(session, self_obj)
    settings.traps = dict.fromkeys(_SIGNAL_ORDER, 0)


def _m_ctx_maxmin(session: _DecimalSession, self_obj: Any, x: Any, y: Any, mode: str) -> Any:
    settings = _ctx_settings(session, self_obj)
    left = _decimal_of(session, x, method=True)
    right = _decimal_of(session, y, method=True)
    nan = _ignored_nans(left, right, settings)
    if nan is not None:
        return _wrap_decimal(session, nan)
    ordering = (
        _compare_total(left, right, True) if mode.endswith("_mag") else _compare(left, right)
    )
    if ordering == 0:
        ordering = _compare_total(left, right, False)
    if mode.startswith("max"):
        chosen = right if ordering < 0 else left
    else:
        chosen = right if ordering > 0 else left
    return _wrap_decimal(session, _fix(chosen, settings))


_CONTEXT_METHODS: dict[str, Any] = {
    "Etiny": _m_ctx_etiny,
    "_apply": _m_ctx_apply,
    "clear_traps": _m_ctx_clear_traps,
    "radix": _m_ctx_radix,
    "canonical": _m_ctx_canonical,
    "same_quantum": _m_ctx_same_quantum,
    "number_class": _m_ctx_number_class,
    "to_sci_string": _m_ctx_to_sci_string,
    "to_eng_string": _m_ctx_to_eng_string,
    "to_integral": _m_ctx_to_integral_value,
    "is_canonical": _m_ctx_is_canonical,
    "is_finite": _m_ctx_is_finite,
    "is_infinite": _m_ctx_is_infinite,
    "is_nan": _m_ctx_is_nan,
    "is_qnan": _m_ctx_is_qnan,
    "is_snan": _m_ctx_is_snan,
    "is_signed": _m_ctx_is_signed,
    "is_zero": _m_ctx_is_zero,
    "is_normal": _m_ctx_is_normal,
    "is_subnormal": _m_ctx_is_subnormal,
    "Etop": _m_ctx_etop,
    "clear_flags": _m_ctx_clear_flags,
    "copy": _m_ctx_copy,
    "create_decimal": _m_ctx_create_decimal,
    "create_decimal_from_float": _m_ctx_create_decimal_from_float,
    "add": _m_ctx_add,
    "subtract": _m_ctx_subtract,
    "multiply": _m_ctx_multiply,
    "divide": _m_ctx_divide,
    "divmod": _m_ctx_divmod,
    "remainder": _m_ctx_remainder,
    "remainder_near": _m_ctx_remainder_near,
    "divide_int": _m_ctx_divide_int,
    "power": _m_ctx_power,
    "abs": _m_ctx_abs,
    "plus": _m_ctx_plus,
    "minus": _m_ctx_minus,
    "sqrt": _m_ctx_sqrt,
    "quantize": _m_ctx_quantize,
    "normalize": _m_ctx_normalize,
    "to_integral_value": _m_ctx_to_integral_value,
    "to_integral_exact": _m_ctx_to_integral_exact,
    "compare": _m_ctx_compare,
    "compare_signal": _m_ctx_compare_signal,
    "copy_abs": _m_ctx_copy_abs,
    "copy_negate": _m_ctx_copy_negate,
    "copy_sign": _m_ctx_copy_sign,
    "copy_decimal": _m_ctx_copy_decimal,
    "fma": _m_ctx_fma,
    "scaleb": _m_ctx_scaleb,
    "shift": _m_ctx_shift,
    "max": lambda session, self_obj, x, y: _m_ctx_maxmin(session, self_obj, x, y, "max"),
    "min": lambda session, self_obj, x, y: _m_ctx_maxmin(session, self_obj, x, y, "min"),
    "exp": _m_ctx_exp,
    "ln": _m_ctx_ln,
    "log10": _m_ctx_log10,
    "logb": _m_ctx_logb,
    "logical_and": _m_ctx_logical_and,
    "logical_or": _m_ctx_logical_or,
    "logical_xor": _m_ctx_logical_xor,
    "logical_invert": _m_ctx_logical_invert,
    "next_minus": _m_ctx_next_minus,
    "next_plus": _m_ctx_next_plus,
    "next_toward": _m_ctx_next_toward,
    "rotate": _m_ctx_rotate,
    "compare_total": _m_ctx_compare_total,
    "compare_total_mag": _m_ctx_compare_total_mag,
    "max_mag": lambda session, self_obj, x, y: _m_ctx_maxmin(session, self_obj, x, y, "max_mag"),
    "min_mag": lambda session, self_obj, x, y: _m_ctx_maxmin(session, self_obj, x, y, "min_mag"),
}


# -- decimal: assembling the module ----------------------------------------------------


class DecimalTuple(tuple):
    """``decimal.DecimalTuple``: the three-field tuple ``Decimal.__init__`` accepts."""

    __slots__ = ()

    def __new__(cls, sign: int, digits: Any, exponent: Any) -> DecimalTuple:
        return tuple.__new__(cls, (sign, digits, exponent))

    @property
    def sign(self) -> int:
        return self[0]

    @property
    def digits(self) -> Any:
        return self[1]

    @property
    def exponent(self) -> Any:
        return self[2]

    def __repr__(self) -> str:
        return f"DecimalTuple(sign={self[0]!r}, digits={self[1]!r}, exponent={self[2]!r})"


class _AsTuple(DecimalTuple):
    """``as_tuple()``'s result: printed like a ``DecimalTuple``, but not that class."""

    __slots__ = ()


#: Each ``Decimal`` method's arguments: the keyword names, in order, that C ``_decimal`` accepts,
#: how many of them are required, and how many may be given positionally.
_METHOD_ARGUMENTS: dict[str, tuple[tuple[str, ...], int, int]] = {
    "compare": (("other",), 1, 2),
    "compare_signal": (("other",), 1, 2),
    "compare_total": (("other",), 1, 2),
    "compare_total_mag": (("other",), 1, 2),
    "copy_sign": (("other",), 1, 2),
    "logical_and": (("other",), 1, 2),
    "logical_or": (("other",), 1, 2),
    "logical_xor": (("other",), 1, 2),
    "max": (("other",), 1, 2),
    "max_mag": (("other",), 1, 2),
    "min": (("other",), 1, 2),
    "min_mag": (("other",), 1, 2),
    "next_toward": (("other",), 1, 2),
    "remainder_near": (("other",), 1, 2),
    "rotate": (("other",), 1, 2),
    "same_quantum": (("other", "context"), 1, 2),
    "scaleb": (("other",), 1, 2),
    "shift": (("other",), 1, 2),
    "quantize": (("exp", "rounding", "context"), 1, 3),
    "fma": (("other", "third", "context"), 2, 3),
    "to_integral": (("rounding", "context"), 0, 2),
    "to_integral_exact": (("rounding", "context"), 0, 2),
    "to_integral_value": (("rounding", "context"), 0, 2),
    "__round__": (("ndigits", "context"), 0, 2),
    "__format__": (("spec", "override"), 0, 2),
    "__deepcopy__": (("memo",), 1, 1),
}

#: The methods that take only an optional ``context``.
_CONTEXT_ARGUMENT_METHODS = frozenset(
    {
        "canonical",
        "exp",
        "is_normal",
        "is_subnormal",
        "ln",
        "log10",
        "logb",
        "logical_invert",
        "next_minus",
        "next_plus",
        "normalize",
        "number_class",
        "sqrt",
        "to_eng_string",
    }
)


def _bind_method(
    name: str, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> tuple[list[Any], dict[str, Any]]:
    """Bind one ``Decimal`` method call the way C ``_decimal`` does, with its error wording."""
    if name in _CONTEXT_ARGUMENT_METHODS:
        names, required, maximum = ("context",), 0, 1
    elif name in _METHOD_ARGUMENTS:
        names, required, maximum = _METHOD_ARGUMENTS[name]
    else:
        if args or kwargs:
            raise _error("TypeError", f"Decimal.{name}() takes no arguments ({len(args)} given)")
        return [], {}
    if len(args) > maximum:
        plural = "" if maximum == 1 else "s"
        raise _error(
            "TypeError", f"{name}() takes at most {maximum} argument{plural} ({len(args)} given)"
        )
    supplied: dict[str, Any] = {}
    for index, parameter in enumerate(names):
        if index < len(args):
            if parameter in kwargs:
                raise _error(
                    "TypeError", f"{name}() got multiple values for argument '{parameter}'"
                )
            supplied[parameter] = args[index]
        elif parameter in kwargs:
            supplied[parameter] = kwargs[parameter]
    for parameter in list(kwargs):
        if parameter not in names:
            raise _error("TypeError", f"{name}() got an unexpected keyword argument '{parameter}'")
    for index, parameter in enumerate(names[:required]):
        if parameter not in supplied:
            raise _error(
                "TypeError", f"{name}() missing required argument '{parameter}' (pos {index + 1})"
            )
    positional = [
        supplied[parameter]
        for parameter in names
        if parameter != "context" and parameter in supplied
    ]
    while len(positional) > required and positional[-1] is None:
        positional.pop()
    extra = {"context": supplied["context"]} if "context" in supplied else {}
    return positional, extra


#: ``Context`` methods that take no arguments, one, or two.
_CONTEXT_NO_ARGS = frozenset({"Etiny", "Etop", "clear_flags", "clear_traps", "copy", "radix"})
_CONTEXT_UNARY = frozenset(
    {
        "_apply",
        "abs",
        "canonical",
        "copy_abs",
        "copy_negate",
        "copy_decimal",
        "exp",
        "is_canonical",
        "is_finite",
        "is_infinite",
        "is_nan",
        "is_normal",
        "is_qnan",
        "is_signed",
        "is_snan",
        "is_subnormal",
        "is_zero",
        "ln",
        "log10",
        "logb",
        "logical_invert",
        "minus",
        "next_minus",
        "next_plus",
        "normalize",
        "number_class",
        "plus",
        "sqrt",
        "to_eng_string",
        "to_sci_string",
    }
)
_CONTEXT_TWICE = frozenset(
    {
        "add",
        "compare",
        "compare_signal",
        "compare_total",
        "compare_total_mag",
        "copy_sign",
        "divide",
        "divide_int",
        "divmod",
        "logical_and",
        "logical_or",
        "logical_xor",
        "max",
        "max_mag",
        "min",
        "min_mag",
        "multiply",
        "next_toward",
        "remainder",
        "remainder_near",
        "rotate",
        "scaleb",
        "shift",
        "subtract",
    }
)
_CONTEXT_THRICE = frozenset(
    {"fma", "quantize", "to_integral", "to_integral_exact", "to_integral_value"}
)


def _bind_context_method(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> list[Any]:
    """Bind a ``Context`` method's positional arguments, with C ``_decimal``'s wording."""
    if name == "power":
        names = ("a", "b", "modulo")
        supplied: dict[str, Any] = {}
        for index, parameter in enumerate(names):
            if index < len(args):
                supplied[parameter] = args[index]
            elif parameter in kwargs:
                supplied[parameter] = kwargs[parameter]
        for parameter in kwargs:
            if parameter not in names:
                raise _error(
                    "TypeError", f"power() got an unexpected keyword argument '{parameter}'"
                )
        for index, parameter in enumerate(names[:2]):
            if parameter not in supplied:
                raise _error(
                    "TypeError",
                    f"power() missing required argument '{parameter}' (pos {index + 1})",
                )
        if len(args) > 3:
            raise _error("TypeError", f"power() takes at most 3 arguments ({len(args)} given)")
        ordered = [supplied["a"], supplied["b"]]
        if "modulo" in supplied:
            ordered.append(supplied["modulo"])
        return ordered
    if name in _CONTEXT_NO_ARGS:
        if args:
            raise _error("TypeError", f"Context.{name}() takes no arguments ({len(args)} given)")
        return []
    if name in _CONTEXT_UNARY:
        required, maximum = 1, 1
    elif name in _CONTEXT_TWICE:
        required, maximum = 2, 2
    elif name == "fma":
        required, maximum = 3, 3
    elif name in _CONTEXT_THRICE:
        required, maximum = (2, 3) if name == "quantize" else (1, 3)
    else:
        return list(args)
    if len(args) < required:
        plural = "" if required == 1 else "s"
        raise _error(
            "TypeError",
            f"{name}() takes exactly {required} positional argument{plural} ({len(args)} given)",
        )
    if len(args) > maximum:
        plural = "" if maximum == 1 else "s"
        raise _error(
            "TypeError", f"{name}() takes at most {maximum} argument{plural} ({len(args)} given)"
        )
    return list(args)


def _bound_table(
    session: _DecimalSession, table: dict[str, Any], owner: str, forward: Any
) -> dict[str, Any]:
    """The `__getattr__` that serves ``owner``'s methods from ``table``."""

    def lookup(instance: Any, name: Any) -> Any:
        if not isinstance(name, str):
            raise _error(
                "TypeError", f"attribute name must be string, not {session.interp.type_name(name)}"
            )
        method = table.get(name)
        if method is None:
            qualifier = "decimal."
            raise _error(
                "AttributeError", f"'{qualifier}{owner}' object has no attribute '{name}'"
            )

        def call(*args: Any, **kwargs: Any) -> Any:
            if owner == "Decimal":
                bound, extra = _bind_method(name, args, kwargs)
                return method(session, instance, *bound, **extra)
            if name in ("create_decimal", "create_decimal_from_float"):
                return method(session, instance, *args, **kwargs)
            bound = _bind_context_method(name, args, kwargs)
            return method(session, instance, *bound)

        return NativeFunction(name, call)

    return {"__getattr__": NativeFunction("__getattr__", lookup), **forward}


def _readonly_attribute(name: str) -> None:
    raise _error(
        "AttributeError", f"attribute '{name}' of 'decimal.Decimal' objects is not writable"
    )


def _m_reduce(session: _DecimalSession, self_obj: Any) -> Any:
    return (session.decimal_class, (_to_string(_self_decimal(self_obj), session.context),))


def _bind(session: _DecimalSession, func: Any) -> Any:
    def call(*args: Any, **kwargs: Any) -> Any:
        return func(session, *args, **kwargs)

    return NativeFunction(getattr(func, "__name__", "method"), call)


def _build_decimal_classes(session: _DecimalSession, object_class: Any) -> None:
    namespace: dict[str, Any] = {
        "__new__": _bind(session, _m_new),
        "__init__": _bind(session, _m_init),
        "__repr__": _bind(session, _m_repr),
        "__str__": _bind(session, _m_str),
        "__format__": _bind(session, _m_format),
        "__hash__": _bind(session, _m_hash),
        "__bool__": _bind(session, _m_bool),
        "__eq__": _bind(session, _m_eq),
        "__ne__": _bind(session, _m_ne),
        "__lt__": _bind(session, _m_lt),
        "__le__": _bind(session, _m_le),
        "__gt__": _bind(session, _m_gt),
        "__ge__": _bind(session, _m_ge),
        "__neg__": _bind(session, _m_neg),
        "__pos__": _bind(session, _m_pos),
        "__abs__": _bind(session, _m_abs),
        "__add__": _bind(session, _m_add),
        "__radd__": _bind(session, _m_radd),
        "__sub__": _bind(session, _m_sub),
        "__rsub__": _bind(session, _m_rsub),
        "__mul__": _bind(session, _m_mul),
        "__rmul__": _bind(session, _m_rmul),
        "__truediv__": _bind(session, _m_truediv),
        "__rtruediv__": _bind(session, _m_rtruediv),
        "__floordiv__": _bind(session, _m_floordiv),
        "__rfloordiv__": _bind(session, _m_rfloordiv),
        "__mod__": _bind(session, _m_mod),
        "__rmod__": _bind(session, _m_rmod),
        "__divmod__": _bind(session, _m_divmod),
        "__rdivmod__": _bind(session, _m_rdivmod),
        "__pow__": _bind(session, _m_pow),
        "__rpow__": _bind(session, _m_rpow),
        "__int__": _bind(session, _m_int),
        "__trunc__": _bind(session, _m_int),
        "__floor__": _bind(session, _m_floor),
        "__ceil__": _bind(session, _m_ceil),
        "__round__": _bind(session, _m_round),
        "__float__": _bind(session, _m_float),
        "__complex__": _bind(session, _m_complex),
        "__copy__": NativeFunction("__copy__", lambda instance: instance),
        "__deepcopy__": NativeFunction("__deepcopy__", lambda instance, memo: instance),
        "real": property(
            fget=NativeFunction("real", lambda instance: instance),
            fset=NativeFunction("real", lambda instance, value: _readonly_attribute("real")),
        ),
        "imag": property(
            fget=NativeFunction("imag", lambda instance: _wrap_decimal(session, _D(0, 0, 0))),
            fset=NativeFunction("imag", lambda instance, value: _readonly_attribute("imag")),
        ),
        "__reduce__": _bind(session, _m_reduce),
    }
    decimal_class = SandboxClass(
        "decimal.Decimal", "Decimal", (object_class,), namespace, session.interp
    )
    decimal_class.namespace["from_float"] = classmethod(_bind(session, _m_from_float))
    decimal_class.namespace["from_number"] = classmethod(_bind(session, _m_from_number))
    for name, method in _bound_table(session, _DECIMAL_METHODS, "Decimal", {}).items():
        decimal_class.namespace[name] = method
    session.decimal_class = decimal_class

    def set_attribute(instance: Any, name: Any, value: Any) -> None:
        if name not in _CONTEXT_FIELDS:
            raise _error("AttributeError", f"'decimal.Context' object has no attribute '{name}'")
        _m_ctx_set(session, instance, name, value)

    context_namespace: dict[str, Any] = {
        "__new__": _bind(session, _m_ctx_new),
        "__setattr__": NativeFunction("__setattr__", set_attribute),
        "__init__": _bind(session, _m_ctx_init),
        "__repr__": _bind(session, _m_ctx_repr),
        "__str__": _bind(session, _m_ctx_repr),
        "__copy__": NativeFunction("__copy__", lambda instance: _m_ctx_copy(session, instance)),
        "__deepcopy__": NativeFunction(
            "__deepcopy__", lambda instance, memo: _m_ctx_copy(session, instance)
        ),
    }
    descriptor_class = _context_descriptor_class(session, object_class)
    for name in _CONTEXT_SETTING_KEYS:
        context_namespace[name] = _context_field(descriptor_class, name)
    table = _bound_table(session, _CONTEXT_METHODS, "Context", {})
    context_namespace.update(table)
    missing = table["__getattr__"].func

    def get_attribute(instance: Any, name: Any) -> Any:
        # `flags`/`traps` are instance-only in CPython: `hasattr(Context, 'flags')` is False.
        if name in ("flags", "traps"):
            return _m_ctx_get(session, instance, name)
        return missing(instance, name)

    context_namespace["__getattr__"] = NativeFunction("__getattr__", get_attribute)
    session.context_class = SandboxClass(
        "Context", "Context", (object_class,), context_namespace, session.interp
    )
    for name in _CONTEXT_SETTING_KEYS:
        context_namespace[name].attrs["__objclass__"] = session.context_class

    def local_lookup(instance: Any, name: Any) -> Any:
        handlers = {"__enter__": _m_local_enter, "__exit__": _m_local_exit}
        handler = handlers.get(name)
        if handler is None:
            raise _error("AttributeError", f"'_ContextManager' object has no attribute '{name}'")

        def call(*args: Any, **kwargs: Any) -> Any:
            return handler(session, instance, *args, **kwargs)

        return NativeFunction(name, call)

    local_namespace = {
        "__init__": _bind(session, _m_local_init),
        "__getattr__": NativeFunction("__getattr__", local_lookup),
    }
    session.local_class = SandboxClass(
        "_ContextManager", "_ContextManager", (object_class,), local_namespace, session.interp
    )


class _LocalInstance(SandboxInstance):
    __slots__ = ("manager",)

    def __init__(self, cls: Any, manager: Any) -> None:
        super().__init__(cls)
        object.__setattr__(self, "manager", manager)


class _LocalManager:
    __slots__ = ("entered", "previous_context", "previous_instance", "settings")

    def __init__(self, settings: _Context) -> None:
        self.settings = settings
        self.entered = False
        self.previous_context: _Context | None = None
        self.previous_instance: Any = None


def _m_local_init(session: _DecimalSession, self_obj: Any, ctx: Any = None) -> None:
    if ctx is None:
        settings = session.context.copy()
    elif isinstance(ctx, _CtxInstance):
        settings = ctx.settings.copy()
    else:
        raise _error("TypeError", "optional argument must be a context")
    self_obj.manager.settings = settings


def _m_local_enter(session: _DecimalSession, self_obj: Any) -> Any:
    manager: _LocalManager = self_obj.manager
    manager.previous_context = session.context
    manager.previous_instance = session.current
    instance = _CtxInstance(session.context_class, manager.settings)
    session.context = manager.settings
    session.current = instance
    manager.entered = True
    return instance


def _m_local_exit(session: _DecimalSession, self_obj: Any, *args: Any) -> None:
    manager: _LocalManager = self_obj.manager
    if manager.entered and manager.previous_context is not None:
        session.context = manager.previous_context
        session.current = manager.previous_instance
        manager.entered = False
    return None


def _m_getcontext(session: _DecimalSession, *args: Any) -> Any:
    if args:
        raise _error("TypeError", f"_decimal.getcontext() takes no arguments ({len(args)} given)")
    if session.current is None:
        session.current = _CtxInstance(session.context_class, session.context)
    return session.current


def _m_setcontext(session: _DecimalSession, *args: Any) -> None:
    if not args:
        raise _error("TypeError", "_decimal.setcontext() takes exactly one argument (0 given)")
    if len(args) > 1:
        raise _error(
            "TypeError", f"_decimal.setcontext() takes exactly one argument ({len(args)} given)"
        )
    ctx = args[0]
    if not isinstance(ctx, _CtxInstance):
        raise _error("TypeError", "argument must be a context")
    if any(ctx is template for template in session.templates):
        # A template is installed as a copy, so it stays unchanged.
        ctx = _CtxInstance(session.context_class, ctx.settings.copy())
    session.context = ctx.settings
    session.current = ctx
    return None


def _m_localcontext(session: _DecimalSession, *args: Any, **kwargs: Any) -> Any:
    if len(args) > 1:
        raise _error("TypeError", f"localcontext() takes at most 1 argument ({len(args)} given)")
    manager = _LocalManager(session.context.copy())
    instance = _LocalInstance(session.local_class, manager)
    if args and args[0] is not None:
        _m_local_init(session, instance, args[0])
    if kwargs:
        _m_ctx_init(session, _CtxInstance(session.context_class, manager.settings), **kwargs)
    return instance


def _m_ieee_context(session: _DecimalSession, bits: Any) -> Any:
    if isinstance(bits, bool) or not isinstance(bits, int):
        raise _error(
            "TypeError",
            f"'{session.interp.type_name(bits)}' object cannot be interpreted as an integer",
        )
    if bits not in (32, 64, 128, 256):
        raise _error("ValueError", "argument must be a multiple of 32, with a maximum of 512")
    table = {
        32: (7, -95, 96),
        64: (16, -383, 384),
        128: (34, -6143, 6144),
        256: (70, -1572863, 1572864),
    }
    prec, emin, emax = table[bits]
    settings = _Context(
        prec=prec, emin=emin, emax=emax, capitals=1, clamp=1, traps=dict.fromkeys(_SIGNALS, 0)
    )
    return _CtxInstance(session.context_class, settings)


def _template(prec: int, rounding: str, traps: dict[Any, int]) -> _Context:
    settings = _Context(prec=prec, rounding=rounding)
    settings.traps = traps
    return settings


def build_decimal(interp: Any) -> SandboxModule:
    session = _DecimalSession(interp)
    _build_decimal_classes(session, interp.object_class)

    basic_traps = dict(_DEFAULT_TRAPS)
    basic_traps[Underflow] = 1
    basic_traps[Clamped] = 1
    extended_traps = dict.fromkeys(_SIGNALS, 0)

    attrs: dict[str, Any] = {
        "Decimal": session.decimal_class,
        "Context": session.context_class,
        "getcontext": fn("getcontext", _bind(session, _m_getcontext)),
        "setcontext": fn("setcontext", _bind(session, _m_setcontext)),
        "localcontext": fn("localcontext", _bind(session, _m_localcontext)),
        "IEEEContext": fn("IEEEContext", _bind(session, _m_ieee_context)),
        "DefaultContext": _CtxInstance(
            session.context_class, _template(28, ROUND_HALF_EVEN, dict(_DEFAULT_TRAPS))
        ),
        "BasicContext": _CtxInstance(
            session.context_class, _template(9, ROUND_HALF_UP, basic_traps)
        ),
        "ExtendedContext": _CtxInstance(
            session.context_class, _template(9, ROUND_HALF_EVEN, extended_traps)
        ),
        "DecimalTuple": DecimalTuple,
        "MAX_PREC": MAX_PREC,
        "MAX_EMAX": MAX_EMAX,
        "MIN_EMIN": MIN_EMIN,
        "MIN_ETINY": MIN_ETINY,
        "IEEE_CONTEXT_MAX_BITS": IEEE_CONTEXT_MAX_BITS,
        "HAVE_THREADS": True,
        "HAVE_CONTEXTVAR": True,
        "__version__": "1.70",
        "__libmpdec_version__": "4.0.1",
        ROUND_CEILING: ROUND_CEILING,
        ROUND_DOWN: ROUND_DOWN,
        ROUND_FLOOR: ROUND_FLOOR,
        ROUND_HALF_DOWN: ROUND_HALF_DOWN,
        ROUND_HALF_EVEN: ROUND_HALF_EVEN,
        ROUND_HALF_UP: ROUND_HALF_UP,
        ROUND_05UP: ROUND_05UP,
        ROUND_UP: ROUND_UP,
    }
    for name, signal in _SIGNAL_CLASSES.items():
        attrs[name] = signal
    # ``type(getcontext().flags)`` is CPython's own ``abc``-side mapping, not this file's.
    interp.native_modules.setdefault(SignalDict, "abc")
    session.default_settings = attrs["DefaultContext"].settings
    session.templates = (attrs["DefaultContext"], attrs["BasicContext"], attrs["ExtendedContext"])
    return module("decimal", attrs)


# ======================================================================================
# math — argument handling
# ======================================================================================

_INT64_MAX = 2**63 - 1


def _fmt_float(value: float) -> str:
    """Rust's ``{:?}`` for ``f64``, which is what the reference writes into its messages."""
    if value != value:
        return "NaN"
    if value == float("inf"):
        return "inf"
    if value == float("-inf"):
        return "-inf"
    text = repr(value)
    if "e" in text:
        mantissa, _, exponent = text.partition("e")
        sign = "-" if exponent.startswith("-") else ""
        digits = exponent.lstrip("+-").lstrip("0") or "0"
        return f"{mantissa}e{sign}{digits}"
    return text


def _domain_error() -> MontyExit:
    return _error("ValueError", "math domain error")


def _range_error() -> MontyExit:
    return _error("OverflowError", "math range error")


def _check_range(result: float, given: float) -> None:
    if result in (float("inf"), float("-inf")) and -float("inf") < given < float("inf"):
        raise _range_error()


def _no_kwargs(name: str) -> MontyExit:
    return _error("TypeError", f"{name}() takes no keyword arguments")


def _one_arg(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    """Monty's ``get_one_arg``: keywords are reported before the positional count."""
    if kwargs:
        raise _no_kwargs(name)
    if len(args) != 1:
        raise _error("TypeError", f"{name}() takes exactly one argument ({len(args)} given)")
    return args[0]


def _two_args(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[Any, Any]:
    """Monty's ``get_two_args``: only positional arguments are counted."""
    del kwargs
    if len(args) != 2:
        raise _error("TypeError", f"{name} expected 2 arguments, got {len(args)}")
    return args[0], args[1]


def _one_or_two_args(
    name: str, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> tuple[Any, Any | None]:
    if kwargs:
        raise _no_kwargs(name)
    if len(args) == 1:
        return args[0], None
    if len(args) == 2:
        return args[0], args[1]
    if not args:
        raise _error("TypeError", f"{name} expected at least 1 argument, got 0")
    raise _error("TypeError", f"{name} expected at most 2 arguments, got {len(args)}")


def _positional(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[Any, ...]:
    if kwargs:
        raise _no_kwargs(name)
    return args


def _decimal_float(value: Any) -> float:
    parsed: _D = value.decimal
    if parsed.is_snan():
        raise _error("ValueError", "cannot convert signaling NaN to float")
    if parsed.is_nan():
        return float("nan")
    if parsed.is_infinite():
        return float("-inf") if parsed.sign else float("inf")
    return float(_to_string(parsed, _STR_CONTEXT))


_STR_CONTEXT = _Context()


def _real(value: Any, type_name: Any) -> float:
    """``value_to_float``: ints, bools, floats and Decimals convert; nothing else does."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, int):
        try:
            return float(value)
        except OverflowError:
            raise _error("OverflowError", "int too large to convert to float") from None
    if isinstance(value, float):
        return value
    if isinstance(value, _DecInstance):
        return _decimal_float(value)
    raise _error("TypeError", f"must be real number, not {type_name(value)}")


def _integer(value: Any, type_name: Any) -> int:
    """``value_to_bigint``: ints and bools only, with CPython's ``__index__`` message."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    raise _error("TypeError", f"'{type_name(value)}' object cannot be interpreted as an integer")


def _dunder(session: Any, value: Any, name: str) -> Any:
    """A user dunder's result, or ``_MISSING`` when the value's type does not define it."""
    result = session.interp.call_dunder(value, name, ())
    return _MISSING if result is _NO_DUNDER else result


class _MathSession:
    __slots__ = ("interp",)

    def __init__(self, interp: Any) -> None:
        self.interp = interp

    def type_name(self, value: Any) -> str:
        return self.interp.type_name(value)


def _float_arg(session: _MathSession, value: Any) -> float:
    return _real(value, session.type_name)


def _int_arg(session: _MathSession, value: Any) -> int:
    return _integer(value, session.type_name)


# ======================================================================================
# math — rounding
# ======================================================================================


def _rounding_float(session: _MathSession, value: Any) -> float:
    """The fallback `floor`/`ceil` use: ``float()`` conversion minus string parsing."""
    if isinstance(value, float | int | bool | _DecInstance):
        return _float_arg(session, value)
    if session.interp.is_sandbox_instance(value):
        result = _dunder(session, value, "__float__")
        if result is _MISSING:
            result = _dunder(session, value, "__index__")
        if result is not _MISSING:
            return float(result)
    raise _error("TypeError", f"must be real number, not {session.type_name(value)}")


def _floor(session: _MathSession, args: Any, kwargs: Any) -> Any:
    value = _one_arg("math.floor", args, kwargs)
    if isinstance(value, bool | int):
        return int(value)
    result = _dunder(session, value, "__floor__")
    if result is not _MISSING:
        return result
    number = _rounding_float(session, value)
    if number == float("inf") or number == float("-inf"):
        raise _error("OverflowError", "cannot convert float infinity to integer")
    if number != number:
        raise _error("ValueError", "cannot convert float NaN to integer")
    return _libm.floor(number)


def _ceil(session: _MathSession, args: Any, kwargs: Any) -> Any:
    value = _one_arg("math.ceil", args, kwargs)
    if isinstance(value, bool | int):
        return int(value)
    result = _dunder(session, value, "__ceil__")
    if result is not _MISSING:
        return result
    number = _rounding_float(session, value)
    if number == float("inf") or number == float("-inf"):
        raise _error("OverflowError", "cannot convert float infinity to integer")
    if number != number:
        raise _error("ValueError", "cannot convert float NaN to integer")
    return _libm.ceil(number)


def _trunc(session: _MathSession, args: Any, kwargs: Any) -> Any:
    value = _one_arg("math.trunc", args, kwargs)
    if isinstance(value, bool | int):
        return int(value)
    if isinstance(value, float):
        return value.__trunc__()
    if isinstance(value, _DecInstance):
        return _truncate_to_int(value.decimal)
    result = _dunder(session, value, "__trunc__")
    if result is not _MISSING:
        return result
    raise _error("TypeError", f"type {session.type_name(value)} doesn't define __trunc__ method")


# ======================================================================================
# math — roots and powers
# ======================================================================================


def _sqrt(session: _MathSession, args: Any, kwargs: Any) -> float:
    value = _one_arg("math.sqrt", args, kwargs)
    number = _float_arg(session, value)
    if number < 0.0:
        raise _error("ValueError", f"expected a nonnegative input, got {_fmt_float(number)}")
    return _libm.sqrt(number)


def _isqrt(session: _MathSession, args: Any, kwargs: Any) -> int:
    value = _one_arg("math.isqrt", args, kwargs)
    number = _int_arg(session, value)
    if number < 0:
        raise _error("ValueError", "isqrt() argument must be nonnegative")
    return _integer_sqrt(number)


def _integer_sqrt(number: int) -> int:
    if number < 2:
        return number
    guess = 1 << ((number.bit_length() + 1) // 2)
    while True:
        next_guess = (guess + number // guess) // 2
        if next_guess >= guess:
            return guess
        guess = next_guess


def _cbrt(session: _MathSession, args: Any, kwargs: Any) -> float:
    value = _one_arg("math.cbrt", args, kwargs)
    return _libm.cbrt(_float_arg(session, value))


def _pow(session: _MathSession, args: Any, kwargs: Any) -> float:
    left, right = _two_args("math.pow", args, kwargs)
    base = _float_arg(session, left)
    exponent = _float_arg(session, right)
    result = _libm.pow(base, exponent)
    if result != result and base == base and exponent == exponent:
        raise _domain_error()
    if result in (float("inf"), float("-inf")):
        finite = -float("inf") < base < float("inf") and -float("inf") < exponent < float("inf")
        if finite:
            if base == 0.0 and exponent < 0.0:
                raise _domain_error()
            raise _range_error()
    return result


def _exp(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.exp", args, kwargs))
    result = _libm.exp(number)
    _check_range(result, number)
    return result


def _exp2(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.exp2", args, kwargs))
    result = _libm.exp2(number)
    _check_range(result, number)
    return result


def _expm1(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.expm1", args, kwargs))
    result = _libm.expm1(number)
    _check_range(result, number)
    return result


# ======================================================================================
# math — logarithms
# ======================================================================================


def _bigint_frexp(number: int) -> tuple[float, int]:
    """``_PyLong_Frexp``: ``m * 2**e`` with the top 64 bits rounded and a sticky bit."""
    bits = number.bit_length()
    shift = max(bits - 64, 0)
    top = number >> shift
    if shift:
        lowest = (number & -number).bit_length() - 1
        if lowest < shift:
            top |= 1
    mantissa = _libm.ldexp(float(top), -64)
    exponent = bits
    if mantissa >= 1.0:
        return 0.5, exponent + 1
    return mantissa, exponent


def _log_arg(session: _MathSession, value: Any, function: Any) -> float:
    """``loghelper``: positive inputs only, and ints beyond the float range are split."""
    if isinstance(value, bool):
        if not value:
            raise _error("ValueError", "expected a positive input")
        return function(1.0)
    if isinstance(value, int):
        if value <= 0:
            raise _error("ValueError", "expected a positive input")
        try:
            converted = float(value)
        except OverflowError:
            mantissa, exponent = _bigint_frexp(value)
            return function(mantissa) + function(2.0) * exponent
        return function(converted)
    number = _float_arg(session, value)
    if number <= 0.0:
        raise _error("ValueError", f"expected a positive input, got {_fmt_float(number)}")
    return function(number)


def _log(session: _MathSession, args: Any, kwargs: Any) -> float:
    value, base = _one_or_two_args("log", args, kwargs)
    numerator = _log_arg(session, value, _libm.log)
    if base is None:
        return numerator
    denominator = _log_arg(session, base, _libm.log)
    if denominator == 0.0:
        raise _error("ZeroDivisionError", "division by zero")
    return numerator / denominator


def _log2(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _log_arg(session, _one_arg("math.log2", args, kwargs), _libm.log2)


def _log10(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _log_arg(session, _one_arg("math.log10", args, kwargs), _libm.log10)


def _log1p(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.log1p", args, kwargs))
    if number <= -1.0:
        raise _error("ValueError", f"expected argument value > -1, got {_fmt_float(number)}")
    return _libm.log1p(number)


# ======================================================================================
# math — trigonometry and hyperbolic functions
# ======================================================================================


def _require_finite(number: float) -> None:
    if number in (float("inf"), float("-inf")):
        raise _error("ValueError", f"expected a finite input, got {_fmt_float(number)}")


def _require_unit_range(number: float) -> None:
    if number == number and not -1.0 <= number <= 1.0:
        raise _error(
            "ValueError", f"expected a number in range from -1 up to 1, got {_fmt_float(number)}"
        )


def _trig(session: _MathSession, args: Any, kwargs: Any, name: str, function: Any) -> float:
    number = _float_arg(session, _one_arg(f"math.{name}", args, kwargs))
    _require_finite(number)
    return function(number)


def _sin(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _trig(session, args, kwargs, "sin", _libm.sin)


def _cos(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _trig(session, args, kwargs, "cos", _libm.cos)


def _tan(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _trig(session, args, kwargs, "tan", _libm.tan)


def _asin(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.asin", args, kwargs))
    _require_unit_range(number)
    return _libm.asin(number)


def _acos(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.acos", args, kwargs))
    _require_unit_range(number)
    return _libm.acos(number)


def _atan(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _libm.atan(_float_arg(session, _one_arg("math.atan", args, kwargs)))


def _atan2(session: _MathSession, args: Any, kwargs: Any) -> float:
    y, x = _two_args("math.atan2", args, kwargs)
    return _libm.atan2(_float_arg(session, y), _float_arg(session, x))


def _sinh(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.sinh", args, kwargs))
    result = _libm.sinh(number)
    _check_range(result, number)
    return result


def _cosh(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.cosh", args, kwargs))
    result = _libm.cosh(number)
    _check_range(result, number)
    return result


def _tanh(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _libm.tanh(_float_arg(session, _one_arg("math.tanh", args, kwargs)))


def _asinh(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _libm.asinh(_float_arg(session, _one_arg("math.asinh", args, kwargs)))


def _acosh(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.acosh", args, kwargs))
    if number < 1.0:
        raise _error(
            "ValueError", f"expected argument value not less than 1, got {_fmt_float(number)}"
        )
    return _libm.acosh(number)


def _atanh(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.atanh", args, kwargs))
    if number <= -1.0 or number >= 1.0:
        raise _error("ValueError", f"expected a number between -1 and 1, got {_fmt_float(number)}")
    return _libm.atanh(number)


_DEGREES = 180.0 / _libm.pi
_RADIANS = _libm.pi / 180.0


def _degrees(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _float_arg(session, _one_arg("math.degrees", args, kwargs)) * _DEGREES


def _radians(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _float_arg(session, _one_arg("math.radians", args, kwargs)) * _RADIANS


# ======================================================================================
# math — float properties
# ======================================================================================


def _fabs(session: _MathSession, args: Any, kwargs: Any) -> float:
    return abs(_float_arg(session, _one_arg("math.fabs", args, kwargs)))


def _isnan(session: _MathSession, args: Any, kwargs: Any) -> bool:
    number = _float_arg(session, _one_arg("math.isnan", args, kwargs))
    return number != number


def _isinf(session: _MathSession, args: Any, kwargs: Any) -> bool:
    number = _float_arg(session, _one_arg("math.isinf", args, kwargs))
    return number in (float("inf"), float("-inf"))


def _isfinite(session: _MathSession, args: Any, kwargs: Any) -> bool:
    number = _float_arg(session, _one_arg("math.isfinite", args, kwargs))
    return -float("inf") < number < float("inf")


def _copysign(session: _MathSession, args: Any, kwargs: Any) -> float:
    left, right = _two_args("math.copysign", args, kwargs)
    return _libm.copysign(_float_arg(session, left), _float_arg(session, right))


def _isclose(session: _MathSession, args: Any, kwargs: Any) -> bool:
    extra = dict(kwargs)
    rel_tol = extra.pop("rel_tol", 1e-9)
    abs_tol = extra.pop("abs_tol", 0.0)
    # `a` and `b` are positional-or-keyword, like CPython's `math.isclose`.
    named = [extra.pop("a", _MISSING), extra.pop("b", _MISSING)]
    if extra:
        raise _error(
            "TypeError", f"isclose() got an unexpected keyword argument '{next(iter(extra))}'"
        )
    if len(args) > 2:
        raise _error(
            "TypeError", f"isclose() takes at most 2 positional arguments ({len(args)} given)"
        )
    operands: list[Any] = []
    for position, (label, value) in enumerate(zip(("a", "b"), named, strict=True)):
        if position < len(args):
            if value is not _MISSING:
                raise _error("TypeError", f"isclose() got multiple values for argument '{label}'")
            operands.append(args[position])
        elif value is not _MISSING:
            operands.append(value)
        else:
            raise _error(
                "TypeError", f"isclose() missing required argument '{label}' (pos {position + 1})"
            )
    left = _float_arg(session, operands[0])
    right = _float_arg(session, operands[1])
    relative = _float_arg(session, rel_tol)
    absolute = _float_arg(session, abs_tol)
    if relative < 0.0 or absolute < 0.0:
        raise _error("ValueError", "tolerances must be non-negative")
    if left == right:
        return True
    if left in (float("inf"), float("-inf")) or right in (float("inf"), float("-inf")):
        return False
    if left != left or right != right:
        return False
    difference = abs(left - right)
    return difference <= max(relative * max(abs(left), abs(right)), absolute)


def _nextafter_steps(start: float, target: float, steps: int) -> float:
    """``math_nextafter_impl``: the float ``steps`` steps from ``start`` towards ``target``."""
    sign_bit = 1 << 63
    if steps == 0 or start != start:
        return start
    if target != target:
        return target
    bits_start = _float_bits(start)
    bits_target = _float_bits(target)
    if bits_start == bits_target:
        return start
    magnitude_start = bits_start & ~sign_bit
    magnitude_target = bits_target & ~sign_bit
    if (bits_start ^ bits_target) & sign_bit:
        if magnitude_start + magnitude_target <= steps:
            return target
        if magnitude_start < steps:
            return _bits_float((bits_target & sign_bit) | (steps - magnitude_start))
        return _bits_float(bits_start - steps)
    if magnitude_start > magnitude_target:
        if magnitude_start - magnitude_target >= steps:
            return _bits_float(bits_start - steps)
        return target
    if magnitude_target - magnitude_start >= steps:
        return _bits_float(bits_start + steps)
    return target


def _float_bits(value: float) -> int:
    return int.from_bytes(_struct.pack("<d", value), "little")


def _bits_float(bits: int) -> float:
    return _struct.unpack("<d", (bits & ((1 << 64) - 1)).to_bytes(8, "little"))[0]


def _nextafter(session: _MathSession, args: Any, kwargs: Any) -> float:
    total = len(args) + len(kwargs)
    if total > 3:
        raise _error("TypeError", f"nextafter() takes at most 3 arguments ({total} given)")
    if len(args) != 2:
        raise _error(
            "TypeError", f"nextafter() takes exactly 2 positional arguments ({len(args)} given)"
        )
    extra = {name: value for name, value in kwargs.items() if name != "steps"}
    if extra:
        raise _error(
            "TypeError", f"nextafter() got an unexpected keyword argument '{next(iter(extra))}'"
        )
    steps: Any = kwargs.get("steps", _MISSING)
    start = _float_arg(session, args[0])
    target = _float_arg(session, args[1])
    if steps is _MISSING or steps is None:
        return _libm.nextafter(start, target)
    # `steps` goes through `__index__` and saturates: any count past `u64` already covers every
    # float between the two arguments.
    if isinstance(steps, SandboxInstance):
        count = session.interp.index_of(steps)
    else:
        count = _int_arg(session, steps)
    if count < 0:
        raise _error("ValueError", "steps must be a non-negative integer")
    return _nextafter_steps(start, target, min(count, (1 << 64) - 1))


def _ulp(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.ulp", args, kwargs))
    if number != number:
        return float("nan")
    if number in (float("inf"), float("-inf")):
        return float("inf")
    magnitude = abs(number)
    if magnitude == 0.0:
        return _bits_float(1)
    following = _libm.nextafter(magnitude, float("inf"))
    return following - magnitude


# ======================================================================================
# math — integer arithmetic
# ======================================================================================


def _product_range(low: int, high: int) -> int:
    if low > high:
        return 1
    if high - low < 32:
        result = 1
        for factor in range(low, high + 1):
            result *= factor
        return result
    middle = low + (high - low) // 2
    return _product_range(low, middle) * _product_range(middle + 1, high)


def _factorial_of(number: int) -> int:
    if number < 0:
        raise _error("ValueError", "factorial() not defined for negative values")
    if number > _INT64_MAX:
        raise _error("OverflowError", "factorial() argument should not exceed 9223372036854775807")
    return _product_range(2, number)


def _factorial(session: _MathSession, args: Any, kwargs: Any) -> int:
    return _factorial_of(_int_arg(session, _one_arg("math.factorial", args, kwargs)))


def _gcd_of(left: int, right: int) -> int:
    left, right = abs(left), abs(right)
    while right:
        left, right = right, left % right
    return left


def _gcd(session: _MathSession, args: Any, kwargs: Any) -> int:
    result = 0
    for value in _positional("math.gcd", args, kwargs):
        result = _gcd_of(result, _int_arg(session, value))
    return result


def _lcm(session: _MathSession, args: Any, kwargs: Any) -> int:
    result = 1
    for value in _positional("math.lcm", args, kwargs):
        number = _int_arg(session, value)
        result = abs(result * number) // _gcd_of(result, number) if result and number else 0
    return result


def _falling_product(base: int, count: int, binomial: bool) -> int:
    result = 1
    for index in range(count):
        result *= base - index
        if binomial:
            result //= index + 1
    return result


def _comb(session: _MathSession, args: Any, kwargs: Any) -> int:
    left, right = _two_args("math.comb", args, kwargs)
    total = _int_arg(session, left)
    chosen = _int_arg(session, right)
    if total < 0:
        raise _error("ValueError", "n must be a non-negative integer")
    if chosen < 0:
        raise _error("ValueError", "k must be a non-negative integer")
    if chosen > total:
        return 0
    chosen = min(chosen, total - chosen)
    if chosen > _INT64_MAX:
        raise _error("OverflowError", "min(n - k, k) must not exceed 9223372036854775807")
    return _falling_product(total, chosen, True)


def _perm(session: _MathSession, args: Any, kwargs: Any) -> int:
    total_value, chosen_value = _one_or_two_args("perm", args, kwargs)
    total = _int_arg(session, total_value)
    if chosen_value is None:
        return _factorial_of(total)
    chosen = _int_arg(session, chosen_value)
    if total < 0:
        raise _error("ValueError", "n must be a non-negative integer")
    if chosen < 0:
        raise _error("ValueError", "k must be a non-negative integer")
    if chosen > total:
        return 0
    if chosen > _INT64_MAX:
        raise _error("OverflowError", "k must not exceed 9223372036854775807")
    return _falling_product(total, chosen, False)


# ======================================================================================
# math — modular arithmetic and decomposition
# ======================================================================================


def _fmod(session: _MathSession, args: Any, kwargs: Any) -> float:
    left, right = _two_args("math.fmod", args, kwargs)
    first = _float_arg(session, left)
    second = _float_arg(session, right)
    if (
        (second == 0.0 or first in (float("inf"), float("-inf")))
        and first == first
        and second == second
    ):
        raise _domain_error()
    return _libm.fmod(first, second)


def _remainder(session: _MathSession, args: Any, kwargs: Any) -> float:
    left, right = _two_args("math.remainder", args, kwargs)
    first = _float_arg(session, left)
    second = _float_arg(session, right)
    if first != first or second != second:
        return float("nan")
    if second == 0.0:
        raise _domain_error()
    if first in (float("inf"), float("-inf")):
        raise _domain_error()
    if second in (float("inf"), float("-inf")):
        return first
    return _libm.remainder(first, second)


def _modf(session: _MathSession, args: Any, kwargs: Any) -> Any:
    return _libm.modf(_float_arg(session, _one_arg("math.modf", args, kwargs)))


def _frexp(session: _MathSession, args: Any, kwargs: Any) -> Any:
    return _libm.frexp(_float_arg(session, _one_arg("math.frexp", args, kwargs)))


def _ldexp(session: _MathSession, args: Any, kwargs: Any) -> float:
    value, exponent = _two_args("math.ldexp", args, kwargs)
    number = _float_arg(session, value)
    shift = _int_arg(session, exponent)
    if number != number or number in (float("inf"), float("-inf")) or number == 0.0:
        return number
    shift = max(min(shift, 2**31 - 1), -(2**31))
    result = _libm.ldexp(number, shift)
    if result in (float("inf"), float("-inf")):
        raise _range_error()
    return result


# ======================================================================================
# math — special functions
# ======================================================================================


def _check_gamma_pole(number: float) -> None:
    if not -float("inf") < number < float("inf"):
        return
    if number <= 0.0 and number == _libm.floor(number):
        raise _error(
            "ValueError", f"expected a noninteger or positive integer, got {_fmt_float(number)}"
        )


def _gamma(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.gamma", args, kwargs))
    if number == float("-inf"):
        raise _error(
            "ValueError", f"expected a noninteger or positive integer, got {_fmt_float(number)}"
        )
    _check_gamma_pole(number)
    result = _libm.gamma(number)
    _check_range(result, number)
    return result


def _lgamma(session: _MathSession, args: Any, kwargs: Any) -> float:
    number = _float_arg(session, _one_arg("math.lgamma", args, kwargs))
    _check_gamma_pole(number)
    result = _libm.lgamma(number)
    _check_range(result, number)
    return result


def _erf(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _libm.erf(_float_arg(session, _one_arg("math.erf", args, kwargs)))


def _erfc(session: _MathSession, args: Any, kwargs: Any) -> float:
    return _libm.erfc(_float_arg(session, _one_arg("math.erfc", args, kwargs)))


# ======================================================================================
# math — sums, norms and products
# ======================================================================================

_FMA = getattr(_libm, "fma", None)


def _two_sum(left: float, right: float) -> tuple[float, float]:
    total = left + right
    recovered = total - left
    return total, (left - (total - recovered)) + (right - recovered)


def _fast_two_sum(left: float, right: float) -> tuple[float, float]:
    total = left + right
    return total, (left - total) + right


def _two_product(left: float, right: float) -> tuple[float, float]:
    product = left * right
    if not (
        -float("inf") < left < float("inf")
        and -float("inf") < right < float("inf")
        and -float("inf") < product < float("inf")
    ):
        return product, 0.0
    if _FMA is not None:
        return product, _FMA(left, right, -product)
    split = 134217729.0
    scaled = split * left
    high_left = scaled - (scaled - left)
    low_left = left - high_left
    scaled = split * right
    high_right = scaled - (scaled - right)
    low_right = right - high_right
    error = ((high_left * high_right - product) + high_left * low_right) + low_left * high_right
    return product, error + low_left * low_right


def _vector_norm(values: list[float]) -> float:
    """``hypot``/``dist``'s scaled compensated norm, as the reference implements it."""
    largest = 0.0
    for value in values:
        if value > largest:
            largest = value
    if largest in (float("inf"), float("-inf")):
        return largest
    if any(value != value for value in values):
        return float("nan")
    if largest == 0.0 or len(values) <= 1:
        return largest
    _, exponent = _libm.frexp(largest)
    if exponent < -1023:
        scaled = [value / 5e-324 for value in values]
        return 5e-324 * _vector_norm(scaled)
    scale = _libm.ldexp(1.0, -exponent)
    total = 1.0
    square_errors = 0.0
    sum_errors = 0.0
    for value in values:
        square, error = _two_product(value * scale, value * scale)
        total, residual = _fast_two_sum(total, square)
        square_errors += error
        sum_errors += residual
    root = _libm.sqrt(total - 1.0 + (square_errors + sum_errors))
    square, error = _two_product(-root, root)
    total, residual = _fast_two_sum(total, square)
    square_errors += error
    sum_errors += residual
    correction = total - 1.0 + (square_errors + sum_errors)
    root += correction / (2.0 * root)
    return root / scale


def _hypot(session: _MathSession, args: Any, kwargs: Any) -> float:
    values = []
    for value in _positional("math.hypot", args, kwargs):
        values.append(abs(_float_arg(session, value)))
    return _vector_norm(values)


def _dist(session: _MathSession, args: Any, kwargs: Any) -> float:
    if kwargs:
        raise _no_kwargs("math.dist")
    if len(args) < 2:
        raise _error("TypeError", f"dist expected 2 arguments, got {len(args)}")
    if len(args) > 2:
        raise _error("TypeError", f"dist expected 2 arguments, got {len(args)}")
    left = _collect(session, args[0])
    right = _collect(session, args[1])
    if len(left) != len(right):
        raise _error("ValueError", "both points must have the same number of dimensions")
    return _vector_norm(
        [
            abs(_float_arg(session, first) - _float_arg(session, second))
            for first, second in zip(left, right, strict=True)
        ]
    )


def _collect(session: _MathSession, value: Any) -> list[Any]:
    interp = session.interp
    iterator = interp.iterate(value)
    out = []
    while True:
        found, item = interp.next_item(iterator)
        if not found:
            return out
        out.append(item)


def _fsum(session: _MathSession, args: Any, kwargs: Any) -> float:
    if kwargs:
        raise _no_kwargs("math.fsum")
    if len(args) != 1:
        raise _error("TypeError", f"math.fsum() takes exactly one argument ({len(args)} given)")
    partials: list[float] = []
    special_sum = 0.0
    inf_sum = 0.0
    for item in _collect(session, args[0]):
        original = _float_arg(session, item)
        total = original
        retained = 0
        for index in range(len(partials)):
            addend = partials[index]
            if abs(total) < abs(addend):
                total, addend = addend, total
            high = total + addend
            low = addend - (high - total)
            if low != 0.0:
                partials[retained] = low
                retained += 1
            total = high
        del partials[retained:]
        if total != 0.0:
            if -float("inf") < total < float("inf"):
                partials.append(total)
            else:
                if -float("inf") < original < float("inf"):
                    raise _error("OverflowError", "intermediate overflow in fsum")
                if original in (float("inf"), float("-inf")):
                    inf_sum += original
                special_sum += original
                partials.clear()
    if special_sum == 0.0:
        return _round_partials(partials)
    if inf_sum != inf_sum:
        raise _error("ValueError", "-inf + inf in fsum")
    return special_sum


def _round_partials(partials: list[float]) -> float:
    high = partials.pop() if partials else 0.0
    low = 0.0
    while partials:
        addend = partials.pop()
        previous = high
        high = previous + addend
        low = addend - (high - previous)
        if low != 0.0:
            break
    if partials:
        tail = partials[-1]
        if (low < 0.0 and tail < 0.0) or (low > 0.0 and tail > 0.0):
            correction = low * 2.0
            rounded = high + correction
            if correction == rounded - high:
                high = rounded
    return high


def _prod(session: _MathSession, args: Any, kwargs: Any) -> Any:
    from sandbox.rt.ops import binop

    # The reference's ``at_most_total`` pre-count: ``iterable`` is positional-only, ``start``
    # keyword-only, and the total includes a keyword the call could not use.
    total = len(args) + len(kwargs)
    if total > 2:
        raise _error("TypeError", f"prod() takes at most 2 arguments ({total} given)")
    if len(args) != 1:
        raise _error(
            "TypeError", f"prod() takes exactly 1 positional argument ({len(args)} given)"
        )
    extra = {name: value for name, value in kwargs.items() if name != "start"}
    if extra:
        raise _error(
            "TypeError", f"prod() got an unexpected keyword argument '{next(iter(extra))}'"
        )
    start = kwargs.get("start", 1)
    result = start
    for item in _collect(session, args[0]):
        result = binop(session.interp, "Mult", result, item)
    return result


class _Triple:
    __slots__ = ("hi", "lo", "tiny")

    def __init__(self) -> None:
        self.hi = 0.0
        self.lo = 0.0
        self.tiny = 0.0

    def add_product(self, left: float, right: float) -> _Triple:
        product, product_low = _two_product(left, right)
        high, sum_low = _two_sum(self.hi, product)
        low_sum, low_error = _two_sum(self.lo, product_low)
        low, tiny = _two_sum(low_sum, sum_low)
        result = _Triple()
        result.hi = high
        result.lo = low
        result.tiny = self.tiny + low_error + tiny
        return result

    def to_float(self) -> float:
        high, low = _two_sum(self.lo, self.hi)
        return self.tiny + low + high


def _sumprod(session: _MathSession, args: Any, kwargs: Any) -> Any:
    from sandbox.rt.ops import binop

    if kwargs:
        raise _no_kwargs("math.sumprod")
    if len(args) != 2:
        raise _error("TypeError", f"sumprod expected 2 arguments, got {len(args)}")
    interp = session.interp
    left_iterator = interp.iterate(args[0])
    right_iterator = interp.iterate(args[1])
    total: Any = 0
    integer_total: int | None = 0
    float_total: _Triple | None = _Triple()
    float_used = False
    while True:
        left_found, left = interp.next_item(left_iterator)
        right_found, right = interp.next_item(right_iterator)
        if left_found != right_found:
            raise _error("ValueError", "Inputs are not the same length")
        if not left_found:
            if integer_total is not None:
                total = binop(interp, "Add", total, integer_total)
            elif float_total is not None and float_used:
                total = binop(interp, "Add", total, float_total.to_float())
            return total
        if integer_total is not None:
            if _is_plain_int(left) and _is_plain_int(right):
                integer_total = integer_total + left * right
                continue
            pending = integer_total
            integer_total = None
            total = binop(interp, "Add", total, pending)
        if float_total is not None:
            try:
                pair = _float_pair(session, left, right)
            except MontyExit:
                pair = None
            if pair is not None:
                candidate = float_total.add_product(pair[0], pair[1])
                if -float("inf") < candidate.hi < float("inf"):
                    float_total = candidate
                    float_used = True
                    continue
            pending_float = float_total.to_float() if float_used else None
            float_total = None
            if pending_float is not None:
                total = binop(interp, "Add", total, pending_float)
        product = binop(interp, "Mult", left, right)
        total = binop(interp, "Add", total, product)


def _is_plain_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _float_pair(session: _MathSession, left: Any, right: Any) -> tuple[float, float] | None:
    """The compensated path accepts a float paired with a float, int or bool."""
    convertible = float | int
    if isinstance(left, float) and isinstance(right, convertible):
        return _float_arg(session, left), _float_arg(session, right)
    if isinstance(right, float) and isinstance(left, convertible):
        return _float_arg(session, left), _float_arg(session, right)
    return None


def _fma_math(session: _MathSession, args: Any, kwargs: Any) -> float:
    if kwargs:
        raise _no_kwargs("math.fma")
    if len(args) != 3:
        raise _error("TypeError", f"fma expected 3 arguments, got {len(args)}")
    first = _float_arg(session, args[0])
    second = _float_arg(session, args[1])
    third = _float_arg(session, args[2])
    result = _FMA(first, second, third) if _FMA is not None else _exact_fma(first, second, third)
    if result != result and first == first and second == second and third == third:
        raise _error("ValueError", "invalid operation in fma")
    if result in (float("inf"), float("-inf")) and all(
        -float("inf") < item < float("inf") for item in (first, second, third)
    ):
        raise _error("OverflowError", "overflow in fma")
    return result


def _exact_fma(first: float, second: float, third: float) -> float:
    from fractions import Fraction

    if not (
        -float("inf") < first < float("inf")
        and -float("inf") < second < float("inf")
        and -float("inf") < third < float("inf")
    ):
        return first * second + third
    return float(Fraction(first) * Fraction(second) + Fraction(third))


# ======================================================================================
# math — the module
# ======================================================================================

_MATH_FUNCTIONS: dict[str, Any] = {
    "floor": _floor,
    "ceil": _ceil,
    "trunc": _trunc,
    "sqrt": _sqrt,
    "isqrt": _isqrt,
    "cbrt": _cbrt,
    "pow": _pow,
    "exp": _exp,
    "exp2": _exp2,
    "expm1": _expm1,
    "log": _log,
    "log1p": _log1p,
    "log2": _log2,
    "log10": _log10,
    "fabs": _fabs,
    "isnan": _isnan,
    "isinf": _isinf,
    "isfinite": _isfinite,
    "copysign": _copysign,
    "isclose": _isclose,
    "nextafter": _nextafter,
    "ulp": _ulp,
    "sin": _sin,
    "cos": _cos,
    "tan": _tan,
    "asin": _asin,
    "acos": _acos,
    "atan": _atan,
    "atan2": _atan2,
    "sinh": _sinh,
    "cosh": _cosh,
    "tanh": _tanh,
    "asinh": _asinh,
    "acosh": _acosh,
    "atanh": _atanh,
    "degrees": _degrees,
    "radians": _radians,
    "factorial": _factorial,
    "gcd": _gcd,
    "lcm": _lcm,
    "comb": _comb,
    "perm": _perm,
    "fmod": _fmod,
    "remainder": _remainder,
    "modf": _modf,
    "frexp": _frexp,
    "ldexp": _ldexp,
    "gamma": _gamma,
    "lgamma": _lgamma,
    "erf": _erf,
    "erfc": _erfc,
    "hypot": _hypot,
    "dist": _dist,
    "fsum": _fsum,
    "prod": _prod,
    "sumprod": _sumprod,
    "fma": _fma_math,
}


def _math_caller(session: _MathSession, implementation: Any) -> Any:
    def call(*args: Any, **kwargs: Any) -> Any:
        try:
            return implementation(session, args, kwargs)
        except MontyExit as exc:
            # An error raised at the call site itself names the caller; one that already carries
            # frames came from further in and keeps its own.
            frame = session.interp.current_frame
            if frame is not None and not exc.entries:
                exc.add_entry(frame.entry())
            raise

    return call


def build_math(interp: Any) -> SandboxModule:
    session = _MathSession(interp)
    attrs: dict[str, Any] = {}
    for name, implementation in _MATH_FUNCTIONS.items():
        attrs[name] = fn(name, _math_caller(session, implementation))
    attrs["pi"] = _libm.pi
    attrs["e"] = _libm.e
    attrs["tau"] = _libm.tau
    attrs["inf"] = float("inf")
    attrs["nan"] = float("nan")
    return module("math", attrs)


# ======================================================================================
# statistics
# ======================================================================================


class StatisticsError(ValueError):
    """``statistics.StatisticsError``."""


def _statistics_data(session: _MathSession, name: str, args: Any, kwargs: Any) -> list[Any]:
    if kwargs:
        keyword = next(iter(kwargs))
        raise _error("TypeError", f"{name}() got an unexpected keyword argument '{keyword}'")
    if not args:
        raise _error("TypeError", f"{name}() missing 1 required positional argument: 'data'")
    if len(args) > 1:
        raise _error(
            "TypeError", f"{name}() takes 1 positional argument but {len(args)} were given"
        )
    return _collect(session, args[0])


def _sorted_items(session: _MathSession, items: list[Any]) -> list[Any]:
    from sandbox.rt.builtins import _sort

    return _sort(session.interp, items, False)


def _element(session: _MathSession, value: Any) -> tuple[Any, bool]:
    """``statistics.element``: an exact ``Fraction``, or the float itself when it is not finite."""
    if isinstance(value, bool):
        return Fraction(int(value), 1), False
    if isinstance(value, int):
        return Fraction(value, 1), False
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return value, True
        return Fraction(*value.as_integer_ratio()), True
    raise _error(
        "TypeError", f"can't convert type '{session.type_name(value)}' to numerator/denominator"
    )


def _sum_of(session: _MathSession, items: list[Any]) -> tuple[Any, bool, int]:
    """An exact running sum: ``(total, has_float, count)``, the total float once non-finite."""
    total = Fraction(0, 1)
    special: float | None = None
    has_float = False
    count = 0
    for item in items:
        element, is_float = _element(session, item)
        count += 1
        has_float = has_float or is_float
        if isinstance(element, Fraction):
            total += element
        else:
            special = element if special is None else special + element
    return (total if special is None else special), has_float, count


def _exact_mean(session: _MathSession, items: list[Any], name: str) -> tuple[Any, bool]:
    """The exact mean, so ``mean([0.1, 0.2, 0.3])`` is exactly ``0.2``."""
    total, has_float, count = _sum_of(session, items)
    if not count:
        raise MontyExit(StatisticsError(f"{name} requires at least one data point"))
    return total / count, has_float


def _convert_ratio(value: Any, has_float: bool) -> Any:
    if not isinstance(value, Fraction):
        return value
    value = Fraction(value)  # reduced
    if not has_float and value.denominator == 1:
        return int(value)
    return float(value)


def _st_mean(session: _MathSession, args: Any, kwargs: Any) -> Any:
    items = _statistics_data(session, "mean", args, kwargs)
    mean, has_float = _exact_mean(session, items, "mean")
    return _convert_ratio(mean, has_float)


def _st_fmean(session: _MathSession, args: Any, kwargs: Any) -> float:
    if len(args) > 2:
        raise _error(
            "TypeError",
            f"fmean() takes from 1 to 2 positional arguments but {len(args)} were given",
        )
    remaining = dict(kwargs)
    data = remaining.pop("data", None)
    if data is not None and args:
        raise _error("TypeError", "fmean() got multiple values for argument 'data'")
    if data is None and args:
        data = args[0]
    weights = remaining.pop("weights", None)
    if weights is not None and len(args) == 2:
        raise _error("TypeError", "fmean() got multiple values for argument 'weights'")
    if weights is None and len(args) == 2:
        weights = args[1]
    if remaining:
        name = next(iter(remaining))
        raise _error("TypeError", f"fmean() got an unexpected keyword argument '{name}'")
    if weights is not None:
        # The weights are read first, and a sequence is kept by reference: `sumprod` walks both
        # side by side, so a weight appended while the data is consumed is seen.
        if isinstance(weights, list):
            weight_items = weights
        elif isinstance(weights, tuple):
            weight_items = list(weights)
        else:
            weight_items = _collect(session, weights)
        items = _collect(session, data)
        weights = weight_items
        if len(items) != len(weights):
            raise MontyExit(StatisticsError("data and weights must be the same length"))
        products = [
            _float_arg(session, item) * _float_arg(session, weight)
            for item, weight in zip(items, weights, strict=True)
        ]
        total = _fsum(session, (products,), {})
        weight_total = _fsum(session, ([_float_arg(session, weight) for weight in weights],), {})
        if not weight_total:
            raise MontyExit(StatisticsError("sum of weights must be non-zero"))
        return total / weight_total
    count = _length_hint(session, data)
    items = _collect(session, data)
    if count is None:
        count = len(items)
    if not count:
        raise MontyExit(StatisticsError("fmean requires at least one data point"))
    return _fsum(session, (items,), {}) / count


def _length_hint(session: _MathSession, value: Any) -> int | None:
    """``len()`` as ``list()`` uses it: a ``TypeError`` just means no hint is available."""
    try:
        return session.interp.length(value)
    except MontyExit as exc:
        if isinstance(exc.value, TypeError):
            return None
        raise
    except TypeError:
        return None


def _st_median(session: _MathSession, args: Any, kwargs: Any) -> Any:
    items = _sorted_items(session, _statistics_data(session, "median", args, kwargs))
    if not items:
        raise MontyExit(StatisticsError("no median for empty data"))
    from sandbox.rt.ops import binop

    index = len(items) // 2
    if len(items) % 2:
        return items[index]
    return binop(
        session.interp, "Div", binop(session.interp, "Add", items[index - 1], items[index]), 2
    )


def _st_median_low(session: _MathSession, args: Any, kwargs: Any) -> Any:
    items = _sorted_items(session, _statistics_data(session, "median_low", args, kwargs))
    if not items:
        raise MontyExit(StatisticsError("no median for empty data"))
    return items[(len(items) - 1) // 2]


def _st_median_high(session: _MathSession, args: Any, kwargs: Any) -> Any:
    items = _sorted_items(session, _statistics_data(session, "median_high", args, kwargs))
    if not items:
        raise MontyExit(StatisticsError("no median for empty data"))
    return items[len(items) // 2]


def _count_items(session: _MathSession, items: list[Any]) -> list[tuple[Any, int]]:
    """Count by equality, keeping first-encounter order (``Counter``'s own behaviour)."""
    from sandbox.rt.ops import compare_bool

    counts: list[tuple[Any, int]] = []
    for item in items:
        for index, (seen, count) in enumerate(counts):
            if compare_bool(session.interp, "Eq", seen, item):
                counts[index] = (seen, count + 1)
                break
        else:
            counts.append((item, 1))
    return counts


def _st_mode(session: _MathSession, args: Any, kwargs: Any) -> Any:
    items = _statistics_data(session, "mode", args, kwargs)
    if not items:
        raise MontyExit(StatisticsError("no mode for empty data"))
    counts = _count_items(session, items)
    return max(counts, key=lambda pair: pair[1])[0]


def _st_multimode(session: _MathSession, args: Any, kwargs: Any) -> list[Any]:
    items = _statistics_data(session, "multimode", args, kwargs)
    if not items:
        return []
    counts = _count_items(session, items)
    highest = max(count for _, count in counts)
    return [value for value, count in counts if count == highest]


def _sum_squares(session: _MathSession, items: list[Any]) -> tuple[Any, bool, int]:
    """``_ss(data)``: the exact ``(n * sum(x*x) - sum(x)**2) / n`` from one pass over the data."""
    total = Fraction(0, 1)
    squares = Fraction(0, 1)
    special: float | None = None
    has_float = False
    count = 0
    for item in items:
        element, is_float = _element(session, item)
        count += 1
        has_float = has_float or is_float
        if isinstance(element, Fraction):
            total += element
            squares += element * element
        else:
            special = element if special is None else special + element
    if special is not None:
        return special, has_float, count
    if not count:
        return Fraction(0, 1), has_float, count
    return (count * squares - total * total) / count, has_float, count


def _sum_squares_about(
    session: _MathSession, items: list[Any], center: Any
) -> tuple[Any, bool, int]:
    """``_ss(data, c)``: the exact sum of ``(x - c) * (x - c)``, using the data's own operators."""
    from sandbox.rt.ops import binop

    interp = session.interp
    squares = []
    for item in items:
        deviation = binop(interp, "Sub", item, center)
        squares.append(binop(interp, "Mult", deviation, deviation))
    return _sum_of(session, squares)


def _integer_sqrt_of_frac_rto(numerator: int, denominator: int) -> int:
    """``isqrt(numerator / denominator)``, rounded to odd against double rounding."""
    root = _libm.isqrt(numerator // denominator)
    if root * root * denominator == numerator:
        return root
    return root | 1


def _float_sqrt_of_frac(numerator: int, denominator: int) -> float:
    """``_float_sqrt_of_frac``: the correctly rounded root of ``numerator / denominator``."""
    sqrt_bit_width = 109  # 2 * float_info.mant_dig + 3
    quotient = (numerator.bit_length() - denominator.bit_length() - sqrt_bit_width) // 2
    if quotient >= 0:
        scaled = _integer_sqrt_of_frac_rto(numerator, denominator << (2 * quotient))
        return (scaled << quotient) / 1
    scaled = _integer_sqrt_of_frac_rto(numerator << (-2 * quotient), denominator)
    return scaled / (1 << -quotient)


def _spread_binding(session: _MathSession, name: str, args: Any, kwargs: Any) -> tuple[Any, Any]:
    """``spread(data, center=None)``: the center is optional, positional or by its own name."""
    center_name = "xbar" if name in ("variance", "stdev") else "mu"
    if len(args) > 2:
        raise _error(
            "TypeError",
            f"{name}() takes from 1 to 2 positional arguments but {len(args)} were given",
        )
    remaining = dict(kwargs)
    given = "data" in remaining
    data = remaining.pop("data", None)
    if given and args:
        raise _error("TypeError", f"{name}() got multiple values for argument 'data'")
    if given or args:
        data = args[0] if args else data
    else:
        raise _error("TypeError", f"{name}() missing 1 required positional argument: 'data'")
    center = remaining.pop(center_name, None)
    if center is not None and len(args) == 2:
        raise _error("TypeError", f"{name}() got multiple values for argument '{center_name}'")
    if center is None and len(args) == 2:
        center = args[1]
    if remaining:
        keyword = next(iter(remaining))
        raise _error("TypeError", f"{name}() got an unexpected keyword argument '{keyword}'")
    return data, center


def _variance_of(
    session: _MathSession, items: list[Any], name: str, ddof: int, center: Any = None
) -> Any:
    if center is None:
        total, has_float, count = _sum_squares(session, items)
    else:
        total, has_float, count = _sum_squares_about(session, items, center)
    divisor = count - ddof
    if divisor <= 0:
        requirement = "two data points" if ddof else "one data point"
        raise MontyExit(StatisticsError(f"{name} requires at least {requirement}"))
    if name in ("pstdev", "stdev"):
        # A negative total means a user-defined `__sub__`/`__mul__` produced it.
        if not isinstance(total, Fraction):
            raise MontyExit(EXCEPTION_CLASSES["ValueError"]("inf or nan encountered in data"))
        quotient = total / divisor
        numerator, denominator = quotient.numerator, quotient.denominator
        if numerator < 0:
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"]("isqrt() argument must be nonnegative")
            )
        return _float_sqrt_of_frac(numerator, denominator)
    return _convert_ratio(total / divisor, has_float)


def _st_pvariance(session: _MathSession, args: Any, kwargs: Any) -> Any:
    data, center = _spread_binding(session, "pvariance", args, kwargs)
    return _variance_of(session, _collect(session, data), "pvariance", 0, center)


def _st_variance(session: _MathSession, args: Any, kwargs: Any) -> Any:
    data, center = _spread_binding(session, "variance", args, kwargs)
    return _variance_of(session, _collect(session, data), "variance", 1, center)


def _st_pstdev(session: _MathSession, args: Any, kwargs: Any) -> Any:
    data, center = _spread_binding(session, "pstdev", args, kwargs)
    return _variance_of(session, _collect(session, data), "pstdev", 0, center)


def _st_stdev(session: _MathSession, args: Any, kwargs: Any) -> Any:
    data, center = _spread_binding(session, "stdev", args, kwargs)
    return _variance_of(session, _collect(session, data), "stdev", 1, center)


def _st_quantiles(session: _MathSession, args: Any, kwargs: Any) -> list[Any]:
    from sandbox.rt.ops import binop, compare_bool

    extra = dict(kwargs)
    n = extra.pop("n", 4)
    method = extra.pop("method", "exclusive")
    if extra:
        raise _error(
            "TypeError", f"quantiles() got an unexpected keyword argument '{next(iter(extra))}'"
        )
    if not args:
        raise _error("TypeError", "quantiles() missing 1 required positional argument: 'data'")
    if len(args) > 1:
        raise _error(
            "TypeError", f"quantiles() takes 1 positional argument but {len(args)} were given"
        )
    interp = session.interp
    # `n` is compared with `<`, used as a repeat count, and only then as a `range` bound.
    if compare_bool(interp, "Lt", n, 1):
        raise MontyExit(StatisticsError("n must be at least 1"))
    items = _sorted_items(session, _collect(session, args[0]))
    if not items:
        raise MontyExit(StatisticsError("must have at least one data point"))
    if len(items) == 1:
        repeat = binop(interp, "Sub", n, 1)
        return binop(interp, "Mult", [items[0]], repeat)
    if method == "exclusive":
        inclusive = False
    elif method == "inclusive":
        inclusive = True
    else:
        raise MontyExit(EXCEPTION_CLASSES["ValueError"](f"Unknown method: {method!r}"))
    n = _int_arg(session, n)
    span = len(items) - 1 if inclusive else len(items) + 1
    cuts = []
    for index in range(1, n):
        scaled = index * span
        position = scaled // n
        if not inclusive:
            position = max(1, min(len(items) - 1, position))
        delta = scaled - position * n
        low = position if inclusive else position - 1
        left = binop(interp, "Mult", items[low], n - delta)
        right = binop(interp, "Mult", items[low + 1], delta)
        cuts.append(binop(interp, "Div", binop(interp, "Add", left, right), n))
    return cuts


def build_statistics(interp: Any) -> SandboxModule:
    session = _MathSession(interp)
    functions = {
        "mean": _st_mean,
        "fmean": _st_fmean,
        "median": _st_median,
        "median_low": _st_median_low,
        "median_high": _st_median_high,
        "mode": _st_mode,
        "multimode": _st_multimode,
        "pvariance": _st_pvariance,
        "variance": _st_variance,
        "pstdev": _st_pstdev,
        "stdev": _st_stdev,
        "quantiles": _st_quantiles,
    }
    attrs: dict[str, Any] = {}
    for name, implementation in functions.items():
        attrs[name] = fn(name, _math_caller(session, implementation))
    attrs["StatisticsError"] = StatisticsError
    return module("statistics", attrs)


# ======================================================================================
# random — MT19937, following CPython's ``Modules/_randommodule.c``
# ======================================================================================

_MT_N = 624
_MT_M = 397
_MT_MATRIX_A = 0x9908B0DF
_UPPER_MASK = 0x80000000
_LOWER_MASK = 0x7FFFFFFF


class _MT19937:
    """CPython's Mersenne Twister core, word for word."""

    __slots__ = ("index", "state")

    def __init__(self) -> None:
        self.state = [0] * _MT_N
        self.index = _MT_N

    def init_genrand(self, seed: int) -> None:
        self.state[0] = seed & 0xFFFFFFFF
        for index in range(1, _MT_N):
            previous = self.state[index - 1]
            self.state[index] = (1812433253 * (previous ^ (previous >> 30)) + index) & 0xFFFFFFFF
        self.index = _MT_N

    def init_by_array(self, key: list[int]) -> None:
        self.init_genrand(19650218)
        st = self.state
        index = 1
        position = 0
        for _ in range(max(_MT_N, len(key))):
            previous = st[index - 1]
            st[index] = (
                (st[index] ^ ((previous ^ (previous >> 30)) * 1664525)) + key[position] + position
            ) & 0xFFFFFFFF
            index += 1
            position += 1
            if index >= _MT_N:
                st[0] = st[_MT_N - 1]
                index = 1
            if position >= len(key):
                position = 0
        for _ in range(_MT_N - 1):
            previous = st[index - 1]
            st[index] = (
                (st[index] ^ ((previous ^ (previous >> 30)) * 1566083941)) - index
            ) & 0xFFFFFFFF
            index += 1
            if index >= _MT_N:
                st[0] = st[_MT_N - 1]
                index = 1
        st[0] = _UPPER_MASK
        self.index = _MT_N

    def seed_integer(self, value: int) -> None:
        magnitude = abs(value)
        key: list[int] = []
        while magnitude:
            key.append(magnitude & 0xFFFFFFFF)
            magnitude >>= 32
        if not key:
            key = [0]
        self.init_by_array(key)

    def seed_words(self, value: int) -> None:
        """``random_seed``'s ``key_from_u64``: the 64-bit seed's words, low first."""
        words = [value & 0xFFFFFFFF]
        high = (value >> 32) & 0xFFFFFFFF
        if high:
            words.append(high)
        self.init_by_array(words)

    def twist(self) -> None:
        st = self.state
        for index in range(_MT_N):
            value = (st[index] & _UPPER_MASK) | (st[(index + 1) % _MT_N] & _LOWER_MASK)
            st[index] = (
                st[(index + _MT_M) % _MT_N] ^ (value >> 1) ^ (_MT_MATRIX_A if value & 1 else 0)
            )
        self.index = 0

    def next_uint32(self) -> int:
        if self.index >= _MT_N:
            self.twist()
        value = self.state[self.index]
        self.index += 1
        value ^= value >> 11
        value ^= (value << 7) & 0x9D2C5680
        value ^= (value << 15) & 0xEFC60000
        value ^= value >> 18
        return value & 0xFFFFFFFF


class _Random:
    """A generator: the MT core plus CPython's ``Lib/random.py`` method bodies."""

    __slots__ = ("gauss_next", "interp", "mt", "seeded")

    VERSION = 3

    def __init__(self, interp: Any) -> None:
        self.interp = interp
        self.mt = _MT19937()
        self.gauss_next: float | None = None
        self.seeded = False

    # -- seeding -----------------------------------------------------------------
    def seed(self, a: Any = None, version: Any = 2) -> None:
        self.gauss_next = None
        version = _seed_version(version)
        if a is None:
            _os_entropy(self)
        elif isinstance(a, bytearray) and version != 2:
            raise _error("TypeError", "unhashable type: 'bytearray'")
        elif isinstance(a, str | bytes | bytearray):
            if version == 1:
                self.mt.seed_integer(_fold_text_seed(a))
            elif version == 2:
                self.mt.seed_integer(_digest_seed(a))
            else:
                self.mt.seed_words(_hash_seed(self.interp, a))
        elif isinstance(a, bool | int):
            self.mt.seed_integer(int(a))
        elif isinstance(a, float):
            self.mt.seed_words(_float_hash(a) & 0xFFFFFFFFFFFFFFFF)
        else:
            raise _error("TypeError", _SEED_TYPE_MESSAGE)
        self.seeded = True

    def _ensure_seeded(self) -> None:
        if not self.seeded:
            self.seed(None)

    def getstate(self) -> Any:
        return _getstate(self)

    def setstate(self, state: Any) -> None:
        _setstate(self, state)

    # -- raw draws ---------------------------------------------------------------
    def random(self) -> float:
        self._ensure_seeded()
        return _mt_random(self.mt)

    def getrandbits(self, k: Any) -> int:
        k = _random_index(self.interp, k)
        self._ensure_seeded()
        if k < 0:
            # CPython converts the count to a C `size_t`, whose refusal names the value's sign.
            raise _error("ValueError", "Cannot convert negative int")
        if k >= 2**63:
            raise _error("OverflowError", "Python int too large for C uint64_t")
        bits = 0
        shift = 0
        remaining = k
        while remaining > 0:
            word = self.mt.next_uint32()
            if remaining < 32:
                word >>= 32 - remaining
            bits |= word << shift
            shift += 32
            remaining -= 32
        return bits

    def randbytes(self, n: Any) -> bytes:
        n = _random_index(self.interp, n)
        if n < 0:
            raise _error("ValueError", "Cannot convert negative int")
        if n > (2**64 - 1) // 8:
            raise _error("OverflowError", "Python int too large for C uint64_t")
        if n == 0:
            return b""
        return self.getrandbits(n * 8).to_bytes(n, "little")

    def _randbelow(self, stop: int) -> int:
        bits = stop.bit_length()
        candidate = self.getrandbits(bits) if bits else 0
        while candidate >= stop:
            candidate = self.getrandbits(bits)
        return candidate

    # -- integer distributions ---------------------------------------------------
    def randrange(self, start: Any, stop: Any = None, step: Any = _MISSING) -> int:
        interp = self.interp
        istart = _random_index(interp, start)
        if stop is None:
            # CPython tests `step is not _ONE` before calling `__index__` on it.
            if step is not _MISSING and not (type(step) is int and step == 1):
                raise _error("TypeError", "Missing a non-None stop argument")
            if istart > 0:
                return self._randbelow(istart)
            raise _error("ValueError", "empty range for randrange()")
        istop = _random_index(interp, stop)
        if step is _MISSING or (type(step) is int and step == 1):
            istep = 1
        else:
            istep = _random_index(interp, step)
        if istep == 0:
            raise _error("ValueError", "zero step for randrange()")
        width = istop - istart
        count = width if istep == 1 else -(-width // istep)
        if count > 0:
            return istart + istep * self._randbelow(count)
        start_text = interp.str_value(start)
        stop_text = interp.str_value(stop)
        if istep == 1:
            raise _error("ValueError", f"empty range in randrange({start_text}, {stop_text})")
        step_text = interp.str_value(step)
        raise _error(
            "ValueError", f"empty range in randrange({start_text}, {stop_text}, {step_text})"
        )

    def randint(self, a: Any, b: Any) -> int:
        start = _random_index(self.interp, a)
        stop = _random_index(self.interp, b)
        for bound in (start, stop):
            if not -(2**63) <= bound < 2**63:
                raise _error("OverflowError", "Python int too large to convert to C ssize_t")
        if stop < start:
            raise _error("ValueError", f"empty range in randint({start}, {stop})")
        return start + self._randbelow(stop - start + 1)

    # -- sequences ---------------------------------------------------------------
    def choice(self, seq: Any) -> Any:
        interp = self.interp
        length = interp.length(seq)
        if length != 0:
            # A user-defined `__len__` can answer differently, and CPython reads it twice.
            length = interp.length(seq)
        if length == 0:
            raise _error("IndexError", "Cannot choose from an empty sequence")
        return _getitem(interp, seq, self._randbelow(length))

    def shuffle(self, x: Any) -> None:
        interp = self.interp
        length = interp.length(x)
        for index in range(length - 1, 0, -1):
            position = self._randbelow(index + 1)
            _swap_items(interp, x, index, position)

    def sample(self, population: Any, k: Any, counts: Any = None) -> list[Any]:
        interp = self.interp
        if not _is_sequence(population):
            raise _error(
                "TypeError", "Population must be a sequence.  For dicts or sets, use sorted(d)."
            )
        n = interp.length(population)
        count = _random_index(interp, k)
        if counts is None:
            indices = self._sample_indices(n, count)
            return [_getitem(interp, population, index) for index in indices]
        cumulative = _cumulative_counts(interp, counts)
        if n != len(cumulative):
            raise _error("ValueError", "The number of counts does not match the population")
        total = cumulative[-1] if cumulative else 0
        if total < 0:
            raise _error("ValueError", "Counts must be non-negative")
        if total > 2**63 - 1:
            raise _error("OverflowError", "Python int too large to convert to C ssize_t")
        indices = [
            _bisect_right(cumulative, selection)
            for selection in self._sample_indices(total, count)
        ]
        return [_getitem(interp, population, index) for index in indices]

    def _sample_indices(self, n: int, k: int) -> list[int]:
        if not 0 <= k <= n:
            raise _error("ValueError", "Sample larger than population or is negative")
        setsize = 21
        if k > 5:
            setsize += 4 ** _libm.ceil(_libm.log(k * 3, 4))
        if n <= setsize:
            pool = list(range(n))
            result = []
            for index in range(k):
                position = self._randbelow(n - index)
                result.append(pool[position])
                pool[position] = pool[n - index - 1]
            return result
        selected: set[int] = set()
        result = []
        for _ in range(k):
            position = self._randbelow(n)
            while position in selected:
                position = self._randbelow(n)
            selected.add(position)
            result.append(position)
        return result

    def choices(
        self, population: Any, weights: Any = None, cum_weights: Any = None, k: Any = 1
    ) -> list[Any]:
        interp = self.interp
        n = interp.length(population)
        if cum_weights is None:
            if weights is None:
                cumulative = None
            elif isinstance(weights, bool | int):
                raise _error(
                    "TypeError", f"The number of choices must be a keyword argument: k={weights}"
                )
            else:
                cumulative = _cumulative_weights(interp, weights)
        elif weights is None:
            cumulative = [_random_float(interp, item) for item in interp.to_list(cum_weights)]
        else:
            raise _error("TypeError", "Cannot specify both weights and cumulative weights")
        count = max(_random_index(interp, k), 0)
        if cumulative is None:
            indices = [int(self.random() * float(n)) for _ in range(count)]
        else:
            if n != len(cumulative):
                raise _error("ValueError", "The number of weights does not match the population")
            if not cumulative:
                raise _error("IndexError", "list index out of range")
            total = cumulative[-1]
            if not total > 0.0:
                raise _error("ValueError", "Total of weights must be greater than zero")
            if not _libm.isfinite(total):
                raise _error("ValueError", "Total of weights must be finite")
            indices = [
                _bisect_right(cumulative, self.random() * total, len(cumulative) - 1)
                for _ in range(count)
            ]
        return [_getitem(interp, population, index) for index in indices]

    # -- real distributions ------------------------------------------------------
    def uniform(self, a: Any, b: Any) -> float:
        low = _random_float(self.interp, a)
        high = _random_float(self.interp, b)
        return low + (high - low) * self.random()

    def triangular(self, low: Any = 0.0, high: Any = 1.0, mode: Any = None) -> float:
        low_value = low
        low_float = _random_float(self.interp, low)
        high_float = _random_float(self.interp, high)
        mode_float = None if mode is None else _random_float(self.interp, mode)
        u = self.random()
        if mode_float is None:
            c = 0.5
        elif high_float - low_float == 0.0:
            return low_value
        else:
            c = (mode_float - low_float) / (high_float - low_float)
        if u > c:
            u = 1.0 - u
            c = 1.0 - c
            low_float, high_float = high_float, low_float
        return low_float + (high_float - low_float) * _libm.sqrt(u * c)

    def normalvariate(self, mu: Any = 0.0, sigma: Any = 1.0) -> float:
        mean = _random_float(self.interp, mu)
        deviation = _random_float(self.interp, sigma)
        return mean + self._normal_deviate() * deviation

    def _normal_deviate(self) -> float:
        magic = 4.0 * _libm.exp(-0.5) / _libm.sqrt(2.0)
        while True:
            u1 = self.random()
            u2 = 1.0 - self.random()
            z = magic * (u1 - 0.5) / u2
            if z * z / 4.0 <= -_libm.log(u2):
                return z

    def gauss(self, mu: Any = 0.0, sigma: Any = 1.0) -> float:
        mean = _random_float(self.interp, mu)
        deviation = _random_float(self.interp, sigma)
        if self.gauss_next is None:
            x2pi = self.random() * _libm.tau
            g2rad = _libm.sqrt(-2.0 * _libm.log(1.0 - self.random()))
            z = _libm.cos(x2pi) * g2rad
            self.gauss_next = _libm.sin(x2pi) * g2rad
        else:
            z = self.gauss_next
            self.gauss_next = None
        return mean + z * deviation

    def lognormvariate(self, mu: Any, sigma: Any) -> float:
        mean = _random_float(self.interp, mu)
        deviation = _random_float(self.interp, sigma)
        exponent = mean + self._normal_deviate() * deviation
        try:
            result = _libm.exp(exponent)
        except OverflowError:
            raise _error("OverflowError", "math range error") from None
        if result == float("inf") and _libm.isfinite(exponent):
            raise _error("OverflowError", "math range error")
        return result

    def expovariate(self, lambd: Any = 1.0) -> float:
        rate = _random_float(self.interp, lambd)
        numerator = -_libm.log(1.0 - self.random())
        return _float_div(numerator, rate)

    def vonmisesvariate(self, mu: Any, kappa: Any) -> float:
        mean = _random_float(self.interp, mu)
        concentration = _random_float(self.interp, kappa)
        if concentration <= 1e-6:
            return _libm.tau * self.random()
        s = 0.5 / concentration
        r = s + _libm.sqrt(1.0 + s * s)
        while True:
            u1 = self.random()
            z = _libm.cos(_libm.pi * u1)
            d = z / (r + z)
            u2 = self.random()
            if u2 < 1.0 - d * d or u2 <= (1.0 - d) * _libm.exp(d):
                break
        q = 1.0 / r
        f = (q + z) / (1.0 + q * z)
        u3 = self.random()
        angle = _libm.acos(f)
        if u3 > 0.5:
            return (mean + angle) % _libm.tau
        return (mean - angle) % _libm.tau

    def gammavariate(self, alpha: Any, beta: Any) -> float:
        shape = _random_float(self.interp, alpha)
        scale = _random_float(self.interp, beta)
        if shape <= 0.0 or scale <= 0.0:
            raise _error("ValueError", "gammavariate: alpha and beta must be > 0.0")
        return self._gamma_deviate(shape, scale)

    def _gamma_deviate(self, alpha: float, beta: float) -> float:
        magic = 1.0 + _libm.log(4.5)
        if alpha > 1.0:
            inverse = _libm.sqrt(2.0 * alpha - 1.0)
            lower = alpha - _libm.log(4.0)
            upper = alpha + inverse
            while True:
                u1 = self.random()
                if not 1e-7 < u1 < 0.9999999:
                    continue
                u2 = 1.0 - self.random()
                v = _libm.log(u1 / (1.0 - u1)) / inverse
                x = alpha * _libm.exp(v)
                z = u1 * u1 * u2
                r = lower + upper * v - x
                if r + magic - 4.5 * z >= 0.0 or r >= _libm.log(z):
                    return x * beta
        if alpha == 1.0:
            return -_libm.log(1.0 - self.random()) * beta
        while True:
            u = self.random()
            b = (_libm.e + alpha) / _libm.e
            p = b * u
            x = p ** (1.0 / alpha) if p <= 1.0 else -_libm.log((b - p) / alpha)
            u1 = self.random()
            if (u1 <= x ** (alpha - 1.0)) if p > 1.0 else (u1 <= _libm.exp(-x)):
                return x * beta

    def betavariate(self, alpha: Any, beta: Any) -> float:
        first = _random_float(self.interp, alpha)
        second = _random_float(self.interp, beta)
        if first <= 0.0:
            raise _error("ValueError", "gammavariate: alpha and beta must be > 0.0")
        y = self._gamma_deviate(first, 1.0)
        if y == 0.0:
            return 0.0
        if second <= 0.0:
            raise _error("ValueError", "gammavariate: alpha and beta must be > 0.0")
        z = self._gamma_deviate(second, 1.0)
        return y / (y + z)

    def paretovariate(self, alpha: Any) -> float:
        shape = _random_float(self.interp, alpha)
        exponent = _float_div(-1.0, shape)
        u = 1.0 - self.random()
        return _float_pow(u, exponent)

    def weibullvariate(self, alpha: Any, beta: Any) -> float:
        scale = _random_float(self.interp, alpha)
        shape = _random_float(self.interp, beta)
        u = 1.0 - self.random()
        return scale * _float_pow(-_libm.log(u), _float_div(1.0, shape))

    def binomialvariate(self, n: Any = 1, p: Any = 0.5) -> int:
        trials = _random_index(self.interp, n)
        probability = _random_float(self.interp, p)
        if trials < 0:
            raise _error("ValueError", "n must be non-negative")
        if probability <= 0.0 or probability >= 1.0:
            if probability == 0.0:
                return 0
            if probability == 1.0:
                return trials
            raise _error("ValueError", "p must be in the range 0.0 <= p <= 1.0")
        return self._binomial_deviate(trials, probability)

    def _binomial_deviate(self, n: int, p: float) -> int:
        if n == 1:
            return int(self.random() < p)
        if p > 0.5:
            return n - self._binomial_deviate(n, 1.0 - p)
        n_f = float(n)
        if n_f * p < 10.0:
            x = 0
            y = 0
            c = _libm.log2(1.0 - p)
            if c == 0.0:
                return x
            while True:
                r = self.random()
                if r == 0.0:
                    continue
                y += _libm.floor(_libm.log2(r) / c) + 1
                if y > n:
                    return x
                x += 1
        if not (n_f * p >= 10.0 and p <= 0.5):
            raise MontyExit(EXCEPTION_CLASSES["AssertionError"](""))
        spq = _libm.sqrt(n_f * p * (1.0 - p))
        b = 1.15 + 2.53 * spq
        a = -0.0873 + 0.0248 * b + 0.01 * p
        c = n_f * p + 0.5
        vr = 0.92 - 4.2 / b
        setup: tuple[float, float, float, float] | None = None
        while True:
            u = self.random() - 0.5
            us = 0.5 - abs(u)
            if us == 0.0:
                continue
            k = _libm.floor((2.0 * a / us + b) * u + c)
            if k < 0.0 or k > n_f:
                continue
            k_int = int(k)
            v = self.random()
            if us >= 0.07 and v <= vr:
                return k_int
            if setup is None:
                alpha = (2.83 + 5.1 / b) * spq
                lpq = _libm.log(p / (1.0 - p))
                m = _libm.floor((n_f + 1.0) * p)
                h = _libm.lgamma(m + 1.0) + _libm.lgamma(n_f - m + 1.0)
                setup = (alpha, lpq, m, h)
            alpha, lpq, m, h = setup
            v *= alpha / (a / (us * us) + b)
            if (
                _libm.log(v)
                <= h - _libm.lgamma(k + 1.0) - _libm.lgamma(n_f - k + 1.0) + (k - m) * lpq
            ):
                return k_int


def _mt_random(mt: _MT19937) -> float:
    """``random()``: 53 bits from two 32-bit draws, as CPython assembles them."""
    high = mt.next_uint32() >> 5
    low = mt.next_uint32() >> 6
    return (high * 67108864.0 + low) * (1.0 / 9007199254740992.0)


def _random_float(interp: Any, value: Any) -> float:
    """``random.py``'s arithmetic coercion of a parameter to a float."""
    if isinstance(value, float):
        return value
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, int):
        try:
            return float(value)
        except OverflowError:
            raise _error("OverflowError", "int too large to convert to float") from None
    if interp.is_sandbox_instance(value):
        number = interp.call_dunder(value, "__float__", ())
        if number is not _NO_DUNDER:
            return float(number)
        number = interp.call_dunder(value, "__index__", ())
        if number is not _NO_DUNDER:
            return float(number)
    raise _error("TypeError", f"must be real number, not {interp.type_name(value)}")


def _random_index(interp: Any, value: Any) -> int:
    """``operator.index``, with CPython's TypeError for a type without ``__index__``."""
    try:
        return interp.index_of(value)
    except MontyExit:
        raise
    except Exception:
        raise _error(
            "TypeError", f"'{interp.type_name(value)}' object cannot be interpreted as an integer"
        ) from None


def _float_div(numerator: float, divisor: float) -> float:
    if divisor == 0.0:
        raise _error("ZeroDivisionError", "division by zero")
    return numerator / divisor


def _float_pow(base: float, exponent: float) -> float:
    """Python's ``float ** float``, whose overflow message comes from the C library."""
    return base**exponent


def _getitem(interp: Any, sequence: Any, index: int) -> Any:
    from sandbox.rt.ops import getitem

    return getitem(interp, sequence, index)


def _swap_items(interp: Any, sequence: Any, i: int, j: int) -> None:
    """``x[i], x[j] = x[j], x[i]``: both reads happen before either write."""
    from sandbox.rt.ops import getitem, setitem

    first = getitem(interp, sequence, j)
    second = getitem(interp, sequence, i)
    setitem(interp, sequence, i, first)
    setitem(interp, sequence, j, second)


def _is_sequence(value: Any) -> bool:
    """Whether ``sample`` accepts the population: ``collections.abc.Sequence`` members only."""
    if isinstance(value, list | tuple | str | bytes | bytearray | range):
        return True
    cls = getattr(value, "cls", None)
    return bool(cls is not None and cls.name == "deque")


def _cumulative_counts(interp: Any, counts: Any) -> list[int]:
    cumulative: list[int] = []
    total = 0
    for item in interp.to_list(counts):
        if isinstance(item, bool):
            total += int(item)
        elif isinstance(item, int):
            total += item
        else:
            raise _error("TypeError", "Counts must be integers")
        cumulative.append(total)
    return cumulative


def _cumulative_weights(interp: Any, weights: Any) -> list[float]:
    cumulative: list[float] = []
    total = 0.0
    for item in interp.to_list(weights):
        total += _random_float(interp, item)
        cumulative.append(total)
    return cumulative


def _bisect_right(values: list[Any], target: Any, high: int | None = None) -> int:
    low = 0
    if high is None:
        high = len(values)
    while low < high:
        middle = (low + high) // 2
        if target < values[middle]:
            high = middle
        else:
            low = middle + 1
    return low


def _seed_version(version: Any) -> int:
    """The ``version`` a seed call named: anything but 1 or 2 hashes the seed instead."""
    if isinstance(version, bool):
        return int(version)
    if isinstance(version, int):
        return version if version in (1, 2) else 0
    if isinstance(version, float) and version in (1.0, 2.0):
        return int(version)
    return 0


def _hash_seed(interp: Any, value: Any) -> int:
    """The fallback seed for a version CPython hashes: the value's own ``hash()``."""
    from sandbox.rt.builtins import _hash

    return _hash(interp)(value) % 2**64


def _os_entropy(generator: _Random) -> bool:
    """An unseeded generator takes a fresh state from the OS, as the reference's policy asks."""
    generator.mt.init_genrand(int.from_bytes(_os_urandom(2496), "big"))
    return True


def _os_urandom(count: int) -> bytes:
    from os import urandom

    return urandom(count)


_SEED_TYPE_MESSAGE = (
    "The only supported seed types are:\nNone, int, float, str, bytes, and bytearray."
)


def _seed_bytes(value: Any) -> bytes:
    if isinstance(value, str):
        return value.encode("utf-8", "surrogatepass")
    return bytes(value)


def _digest_seed(value: Any) -> int:
    """Version 2: ``int.from_bytes(data + sha512(data).digest())``, as ``random.py`` does."""
    import hashlib as _host_hashlib

    data = _seed_bytes(value)
    return int.from_bytes(data + _host_hashlib.sha512(data).digest(), "big")


def _fold_text_seed(value: Any) -> int:
    """Version 1: ``random.py``'s ``1000003`` fold over the code points (``latin-1`` bytes)."""
    units = [ord(char) for char in value] if isinstance(value, str) else list(bytes(value))
    result = units[0] << 7 if units else 0
    for unit in units:
        result = ((1000003 * result) ^ unit) & 0xFFFFFFFFFFFFFFFF
    result ^= len(units)
    return -2 if result == 0xFFFFFFFFFFFFFFFF else result


def _float_hash(value: float) -> int:
    """CPython's ``_Py_HashDouble``: what ``seed(float)`` goes through."""
    return 0 if value != value else hash(value)


def _getstate(generator: _Random) -> Any:
    generator._ensure_seeded()
    return (3, (*generator.mt.state, generator.mt.index), generator.gauss_next)


def _setstate(generator: _Random, state: Any) -> None:
    interp = generator.interp
    version = _state_version(interp, _getitem(interp, state, 0))
    items = _unpack_exact(interp, state, 3)
    internal = items[1]
    gauss_next = items[2]
    if gauss_next is None:
        gauss: float | None = None
    elif isinstance(gauss_next, float):
        gauss = gauss_next
    elif isinstance(gauss_next, bool | int):
        gauss = float(int(gauss_next))
    else:
        raise _error(
            "TypeError",
            "Random.setstate() gauss_next must be a float or None, not "
            f"{interp.type_name(gauss_next)}",
        )
    if version == 2:
        from sandbox.rt.ops import binop

        entries = [binop(interp, "Mod", item, 2**32) for item in interp.to_list(internal)]
    else:
        if not isinstance(internal, tuple):
            raise _error("TypeError", "state vector must be a tuple")
        if len(internal) != _MT_N + 1:
            raise _error("ValueError", "state vector is the wrong size")
        entries = list(internal)
    if len(entries) != _MT_N + 1:
        raise _error("ValueError", "state vector is the wrong size")
    words = [_state_word(interp, entry) for entry in entries[:_MT_N]]
    index = entries[_MT_N]
    if isinstance(index, bool):
        index = int(index)
    elif not isinstance(index, int):
        raise _error(
            "TypeError", f"'{interp.type_name(index)}' object cannot be interpreted as an integer"
        )
    if not 0 <= index <= _MT_N:
        raise _error("ValueError", "invalid state")
    generator.mt.state = words
    generator.mt.index = index
    generator.gauss_next = gauss
    generator.seeded = True


def _state_version(interp: Any, version: Any) -> int:
    if isinstance(version, bool):
        return int(version)
    if isinstance(version, int):
        if version in (2, 3):
            return version
    elif isinstance(version, float) and version in (2.0, 3.0):
        return int(version)
    raise _error(
        "ValueError",
        f"state with version {interp.str_value(version)} passed to Random.setstate() of version 3",
    )


def _unpack_exact(interp: Any, value: Any, expected: int) -> list[Any]:
    items = interp.to_list(value)
    if len(items) < expected:
        raise _error(
            "ValueError", f"not enough values to unpack (expected {expected}, got {len(items)})"
        )
    if len(items) > expected:
        if isinstance(value, list | tuple | dict):
            raise _error(
                "ValueError", f"too many values to unpack (expected {expected}, got {len(items)})"
            )
        raise _error("ValueError", f"too many values to unpack (expected {expected})")
    return items


def _state_word(interp: Any, entry: Any) -> int:
    negative = "can't convert negative value to unsigned int"
    too_large = "Python int too large to convert to C unsigned long"
    if isinstance(entry, bool):
        return int(entry)
    if isinstance(entry, int):
        if entry < 0:
            raise _error("OverflowError", negative)
        if entry >= 2**64:
            raise _error("OverflowError", too_large)
        return entry & 0xFFFFFFFF
    raise _error("TypeError", "an integer is required")


class _RandomInstance(SandboxInstance):
    """A sandbox ``random.Random``: the generator lives in a host slot."""

    __slots__ = ("generator",)

    def __init__(self, cls: Any, generator: _Random) -> None:
        super().__init__(cls)
        object.__setattr__(self, "generator", generator)


_RANDOM_SPECS: dict[str, tuple[str, tuple[str, ...], int, tuple[str, ...], dict[str, Any]]] = {
    "random": ("random", (), 0, (), {}),
    "seed": ("seed", ("a", "version"), 0, (), {"a": None, "version": 2}),
    "getstate": ("getstate", (), 0, (), {}),
    "setstate": ("setstate", ("state",), 1, (), {}),
    "getrandbits": ("getrandbits", ("k",), 1, (), {}),
    "randbytes": ("randbytes", ("n",), 1, (), {}),
    "randrange": ("randrange", ("start", "stop", "step"), 1, (), {"stop": None, "step": _MISSING}),
    "randint": ("randint", ("a", "b"), 2, (), {}),
    "choice": ("choice", ("seq",), 1, (), {}),
    "choices": (
        "choices",
        ("population", "weights", "cum_weights", "k"),
        1,
        ("cum_weights", "k"),
        {"weights": None, "cum_weights": None, "k": 1},
    ),
    "shuffle": ("shuffle", ("x",), 1, (), {}),
    "sample": ("sample", ("population", "k", "counts"), 2, ("counts",), {"counts": None}),
    "uniform": ("uniform", ("a", "b"), 2, (), {}),
    "triangular": (
        "triangular",
        ("low", "high", "mode"),
        0,
        (),
        {"low": 0.0, "high": 1.0, "mode": None},
    ),
    "normalvariate": ("normalvariate", ("mu", "sigma"), 0, (), {"mu": 0.0, "sigma": 1.0}),
    "gauss": ("gauss", ("mu", "sigma"), 0, (), {"mu": 0.0, "sigma": 1.0}),
    "lognormvariate": ("lognormvariate", ("mu", "sigma"), 2, (), {}),
    "expovariate": ("expovariate", ("lambd",), 0, (), {"lambd": 1.0}),
    "vonmisesvariate": ("vonmisesvariate", ("mu", "kappa"), 2, (), {}),
    "gammavariate": ("gammavariate", ("alpha", "beta"), 2, (), {}),
    "betavariate": ("betavariate", ("alpha", "beta"), 2, (), {}),
    "paretovariate": ("paretovariate", ("alpha",), 1, (), {}),
    "weibullvariate": ("weibullvariate", ("alpha", "beta"), 2, (), {}),
    "binomialvariate": ("binomialvariate", ("n", "p"), 0, (), {"n": 1, "p": 0.5}),
}

_NO_KEYWORD_FUNCTIONS = frozenset({"getrandbits", "getstate", "setstate", "random", "randbytes"})


def _bind_arguments(
    name: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    params: tuple[str, ...],
    required: int,
    keyword_only: tuple[str, ...],
    defaults: dict[str, Any],
) -> dict[str, Any]:
    """CPython's ``def``-style binding of one call, with its own error messages."""
    positional = tuple(param for param in params if param not in keyword_only)
    if len(args) > len(positional):
        given = len(args)
        if required == len(positional):
            plural = "" if given == 1 else "s"
            raise _error(
                "TypeError",
                f"{name}() takes {len(positional)} positional argument{plural} "
                f"but {given} were given",
            )
        raise _error(
            "TypeError",
            f"{name}() takes from {required} to {len(positional)} positional arguments "
            f"but {given} were given",
        )
    bound: dict[str, Any] = {}
    for index, value in enumerate(args):
        bound[positional[index]] = value
    remaining = dict(kwargs)
    for key in list(remaining):
        if key not in params:
            raise _error("TypeError", f"{name}() got an unexpected keyword argument '{key}'")
        if key in bound:
            raise _error("TypeError", f"{name}() got multiple values for argument '{key}'")
        bound[key] = remaining.pop(key)
    missing = [param for param in params if param not in bound and param not in defaults]
    if missing:
        noun = "arguments" if len(missing) > 1 else "argument"
        named = ", ".join(repr(param) for param in missing)
        raise _error(
            "TypeError", f"{name}() missing {len(missing)} required positional {noun}: {named}"
        )
    for param, value in defaults.items():
        bound.setdefault(param, value)
    return bound


def _call_random(
    generator: _Random, name: str, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> Any:
    """One `random` function or `Random` method, with its arguments bound."""
    method, params, required, keyword_only, defaults = _RANDOM_SPECS[name]
    if name in _NO_KEYWORD_FUNCTIONS and kwargs:
        raise _error("TypeError", f"Random.{name}() takes no keyword arguments")
    bound = _bind_arguments(
        f"Random.{name}", args, kwargs, params, required, keyword_only, defaults
    )
    return getattr(generator, method)(**bound)


class _RandomSession:
    __slots__ = ("generator", "interp", "random_class")

    def __init__(self, interp: Any) -> None:
        self.interp = interp
        self.generator = _Random(interp)
        self.random_class: Any = None


def build_random(interp: Any) -> SandboxModule:
    session = _RandomSession(interp)

    def lookup(instance: Any, name: Any) -> Any:
        if not isinstance(name, str):
            raise _error("TypeError", "attribute name must be string")
        if name == "VERSION":
            return 3
        spec = _RANDOM_SPECS.get(name)
        if spec is None:
            raise _error("AttributeError", f"'Random' object has no attribute '{name}'")

        def call(*args: Any, **kwargs: Any) -> Any:
            return _call_random(instance.generator, name, args, kwargs)

        return NativeFunction(name, call)

    def new(cls: Any, *args: Any, **kwargs: Any) -> Any:
        if len(args) > 1:
            raise _error("TypeError", "Random() takes at most 1 argument")
        seed_value = args[0] if args else _MISSING
        if "x" in kwargs:
            if args:
                raise _error(
                    "TypeError", "argument for Random() given by name ('x') and position (1)"
                )
            seed_value = kwargs.pop("x")
        if kwargs:
            keyword = next(iter(kwargs))
            raise _error("TypeError", f"Random() got an unexpected keyword argument '{keyword}'")
        generator = _Random(interp)
        if seed_value is not _MISSING:
            generator.seed(seed_value)
        return _RandomInstance(cls, generator)

    def init(instance: Any, *args: Any, **kwargs: Any) -> None:
        del instance, args, kwargs

    def representation(instance: Any) -> str:
        return f"<random.Random object at {hex(id(instance))}>"

    namespace = {
        "__new__": NativeFunction("__new__", new),
        "__init__": NativeFunction("__init__", init),
        "__getattr__": NativeFunction("__getattr__", lookup),
        "__repr__": NativeFunction("__repr__", representation),
    }
    random_class = SandboxClass("Random", "Random", (interp.object_class,), namespace, interp)
    session.random_class = random_class

    attrs: dict[str, Any] = {"Random": random_class, "SEED_DEFAULT": None}
    for name in _RANDOM_SPECS:

        def bound(*args: Any, _name: str = name, **kwargs: Any) -> Any:
            return _call_random(session.generator, _name, args, kwargs)

        attrs[name] = fn(name, bound)
    return module("random", attrs)
