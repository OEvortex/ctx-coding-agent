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

from pymonty.rt.classes import NativeFunction, SandboxClass, SandboxInstance
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.ops import _NOT_IMPLEMENTED as _NO_DUNDER
from pymonty.rt.stdlib._facade import SandboxModule, fn, module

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
    """Number of decimal digits in a non-negative coefficient (1 for zero)."""
    if coeff == 0:
        return 1
    return len(str(coeff))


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
    reported = _CONDITIONS.get(condition, condition)
    if reported in ctx.ignored:
        return _handle(condition, ctx, *args)
    ctx.flags[reported] = 1
    if not ctx.traps.get(reported, 0):
        return _handle(condition, ctx, *args)
    raise condition(f"[<class 'decimal.{condition.__name__}'>]")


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
        ans = _signal(ctx, Overflow, value.sign)
        _signal(ctx, Inexact)
        _signal(ctx, Rounded)
        return ans if ans is not None else _QNAN.copy()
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
            ans = _signal(ctx, Overflow, value.sign)
        else:
            ans = _D(value.sign, coeff, exp_min)
        if changed and subnormal:
            _signal(ctx, Underflow)
        if subnormal:
            _signal(ctx, Subnormal)
        if changed:
            _signal(ctx, Inexact)
        _signal(ctx, Rounded)
        if ans is None:
            ans = _QNAN.copy()
        if ans.is_zero():
            _signal(ctx, Clamped)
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


def _quiet_nans(a: _D, b: _D | None, ctx: _Context, *, signaling: bool = False) -> _D | None:
    """``_check_nans``/``_compare_check_nans``: the NaN result, or None when there is none."""
    operands = (a,) if b is None else (a, b)
    nans = [item for item in operands if item.is_nan()]
    if not nans:
        return None
    if signaling:
        for item in nans:
            if item.is_snan():
                return _signal(ctx, InvalidOperation, item)
    else:
        for item in nans:
            if item.is_snan():
                return _signal(ctx, InvalidOperation, item)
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
        return (
            _signal(ctx, DivisionByZero, sign) or _infinity(sign),
            _signal(ctx, InvalidOperation) or _QNAN.copy(),
        )
    quotient, remainder = _divide_pair(a, b, ctx)
    return quotient, _fix(remainder, ctx)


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
    return _divide_pair(a, b, ctx)[0]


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
    """The exact integer a finite decimal denotes, or None when it denotes something else."""
    if not value.is_finite():
        return None
    if value.exp >= 0:
        return value.coeff * 10**value.exp
    dropped = 10**-value.exp
    if value.coeff % dropped:
        return None
    return value.coeff // dropped


def _power(a: _D, b: _D, ctx: _Context) -> _D:
    """``a ** b``: exact for integral exponents that fit the precision, refused otherwise."""
    nan = _quiet_nans(a, b, ctx)
    if nan is not None:
        return nan
    if b.is_zero():
        if a.is_zero():
            return _signal(ctx, InvalidOperation) or _QNAN.copy()
        return _fix(_D(0, 1, 0), ctx)
    if b.is_infinite():
        if a.kind == "F":
            return _infinity(0)
        if a.is_zero():
            return _infinity(0) if b.sign == 0 else _D(0, 0, 0)
        magnitude = _compare_magnitude(a, 1)
        if magnitude == 0:
            return _fix(_D(0, 1, 0), ctx)
        larger = magnitude > 0
        if b.sign == 0:
            return _infinity(0) if larger else _D(0, 0, 0)
        return _D(0, 0, 0) if larger else _infinity(0)
    exponent = _integer_value(b)
    if a.is_infinite():
        if exponent is None:
            return _signal(ctx, InvalidOperation) or _QNAN.copy()
        if exponent == 0:
            return _fix(_D(0, 1, 0), ctx)
        if exponent > 0:
            return _infinity(0 if exponent % 2 == 0 else a.sign)
        return _D(0 if exponent % 2 == 0 else a.sign, 0, 0)
    if exponent is None:
        raise NotImplementedError(
            "decimal power with a non-integer exponent needs correctly rounded exp/ln, "
            "which arrive in phase P5"
        )
    if exponent == 0:
        return _fix(_D(0, 1, 0), ctx)
    if a.is_zero():
        if exponent > 0:
            sign = a.sign if exponent % 2 else 0
            return _fix(_D(sign, 0, a.exp * exponent), ctx)
        return _signal(ctx, DivisionByZero, a.sign if exponent % 2 else 0) or _infinity(
            a.sign if exponent % 2 else 0
        )
    magnitude = abs(exponent)
    if _digits(a.coeff) * magnitude > max(ctx.prec, 1) + 8:
        raise NotImplementedError(
            "decimal power whose exact coefficient exceeds the context precision needs "
            "correctly rounded exp/ln, which arrive in phase P5"
        )
    exact = _D(a.sign if exponent % 2 else 0, a.coeff**magnitude, a.exp * magnitude)
    if exponent > 0:
        return _fix(exact, ctx)
    return _divide(_D(0, 1, 0), exact, ctx)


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
            return (value.sign, (), "F")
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
            raise _error("TypeError", "Cannot hash a signaling NaN value.")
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


def _fixed_text(value: _D, places: int | None, ctx: _Context) -> str:
    """Fixed-point text: every digit, no exponent."""
    if value.kind != "f":
        return _to_string(value, ctx).lstrip("-")
    scaled = value if places is None else _rescale(value, -places, ctx.rounding)
    if scaled.coeff == 0:
        if scaled.exp >= 0:
            return "0"
        return "0." + "0" * -scaled.exp
    digits = str(scaled.coeff)
    exponent = scaled.exp
    if exponent >= 0:
        return digits + "0" * exponent
    if -exponent >= len(digits):
        return "0." + "0" * (-exponent - len(digits)) + digits
    return digits[: len(digits) + exponent] + "." + digits[len(digits) + exponent :]


def _exponential_text(value: _D, places: int | None, ctx: _Context, upper: bool = False) -> str:
    """Scientific text with ``places`` fractional digits and ``%+d``-style exponents."""
    if value.kind != "f":
        text = _to_string(value, ctx).lstrip("-")
        return text.upper() if upper else text
    if places is None:
        places = max(_digits(value.coeff) - 1, 0)
    scaled = _round_significant(value, places + 1, ctx.rounding)
    digits = str(scaled.coeff)
    if len(digits) < places + 1:
        digits += "0" * (places + 1 - len(digits))
    mantissa = digits[0] + ("." + digits[1:] if places else "")
    marker = "E" if upper else "e"
    return f"{mantissa}{marker}{_adjusted(scaled):+d}"


def _general_text(value: _D, precision: int | None, ctx: _Context, upper: bool = False) -> str:
    """``g``/``n``: significant-digit rounding with the ``%g``-style exponent switch."""
    if value.kind != "f" or value.coeff == 0:
        text = _to_string(value, ctx).lstrip("-")
        return text.upper() if upper else text
    rounded = value
    if precision is not None and _digits(value.coeff) > precision:
        rounded = _round_significant(value, precision, ctx.rounding)
    adjusted = _adjusted(rounded)
    limit = precision if precision is not None else _digits(rounded.coeff)
    if adjusted < -4 or adjusted > limit - 1:
        return (
            _exponential_text(rounded, None if precision is None else 0, ctx, upper)
            if False
            else (
                _exponential_text(rounded, None, ctx, upper)
                if precision is None
                else _exponential_mantissa(rounded, ctx, upper)
            )
        )
    return _marker_case(_fixed_text(rounded, None, ctx), upper)


def _exponential_mantissa(value: _D, ctx: _Context, upper: bool) -> str:
    digits = str(value.coeff)
    places = len(digits) - 1
    if places <= 0:
        return _exponential_text(value, 0, ctx, upper)
    return _exponential_text(value, places, ctx, upper)


def _marker_case(text: str, upper: bool) -> str:
    if upper:
        return text
    return text.replace("E", "e")


class _FormatSpec:
    __slots__ = ("align", "fill", "grouping", "precision", "sign", "type", "width", "zero")

    def __init__(self) -> None:
        self.fill = " "
        self.align = ""
        self.sign = ""
        self.zero = False
        self.width = 0
        self.grouping = ""
        self.precision: int | None = None
        self.type = ""


def _parse_format_spec(spec: str, original: str) -> _FormatSpec:
    parsed = _FormatSpec()
    rest = spec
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
            rest = rest[1:]
    if rest.startswith("0"):
        parsed.zero = True
        if not parsed.align:
            parsed.align, parsed.fill = "=", "0"
        rest = rest[1:]
    digits = ""
    while rest and rest[0].isdigit():
        digits += rest[0]
        rest = rest[1:]
    if digits:
        parsed.width = int(digits)
    if rest and rest[0] in ",_":
        parsed.grouping = rest[0]
        rest = rest[1:]
    if rest.startswith("."):
        rest = rest[1:]
        digits = ""
        while rest and rest[0].isdigit():
            digits += rest[0]
            rest = rest[1:]
        parsed.precision = int(digits or "0")
    if rest and rest[0] in "eEfFgGn%":
        parsed.type = rest[0]
        rest = rest[1:]
    if rest:
        raise _error(
            "ValueError", f"Invalid format specifier '{original}' for object of type 'Decimal'"
        )
    return parsed


def _format_decimal(value: _D, spec: Any, ctx: _Context) -> str:
    text = spec if isinstance(spec, str) else str(spec)
    parsed = _parse_format_spec(text, text)
    kind = parsed.type
    upper = kind in "EFG"
    if value.kind != "f":
        unsigned = _to_string(value, ctx).lstrip("-")
        if upper:
            unsigned = unsigned.upper()
    elif kind in ("f", "F"):
        unsigned = _fixed_text(value, parsed.precision, ctx)
    elif kind in ("e", "E"):
        unsigned = _exponential_text(value, parsed.precision, ctx, upper)
    elif kind in ("g", "G", "n"):
        unsigned = _general_text(value, parsed.precision, ctx, upper)
    elif kind == "%":
        percent = _D(value.sign, value.coeff, value.exp + 2)
        unsigned = _fixed_text(percent, parsed.precision, ctx) + "%"
    else:
        if parsed.precision is not None:
            unsigned = _general_text(value, parsed.precision, ctx, upper)
        else:
            unsigned = _to_string(value, ctx).lstrip("-")
    if parsed.grouping:
        head, _, tail = unsigned.partition(".")
        unsigned = _group(head, parsed.grouping) + ("." + tail if tail else "")
    negative = value.sign == 1
    sign_char = (
        "-" if negative else ("+" if parsed.sign == "+" else (" " if parsed.sign == " " else ""))
    )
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
    raise _error(
        "TypeError", f"rounding must be one of {', '.join(_ROUNDING_MODES)}, not {value!r}"
    )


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
        return self._data[signal]

    def __setitem__(self, key: Any, value: Any) -> None:
        signal = _signal_class(key)
        if signal is None or signal not in self._data:
            raise MontyExit(EXCEPTION_CLASSES["KeyError"](repr(key)))
        if not isinstance(value, bool) and not isinstance(value, int):
            raise _error("TypeError", "flag or trap value must be 0 or 1")
        self._data[signal] = int(bool(value))

    def __contains__(self, key: Any) -> bool:
        signal = _signal_class(key)
        return signal is not None and signal in self._data

    def __len__(self) -> int:
        return len(self._data)

    def __iter__(self) -> Any:
        return iter(list(self._data))

    def keys(self) -> list[Any]:
        return list(self._data)

    def values(self) -> list[int]:
        return list(self._data.values())

    def items(self) -> list[tuple[Any, int]]:
        return list(self._data.items())

    def get(self, key: Any, default: Any = None) -> Any:
        signal = _signal_class(key)
        return self._data.get(signal, default) if signal is not None else default

    def clear(self) -> None:
        for signal in self._data:
            self._data[signal] = 0

    def __repr__(self) -> str:
        return repr({key.__name__: value for key, value in self._data.items()})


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
    __slots__ = ("context", "context_class", "current", "decimal_class", "interp", "local_class")

    def __init__(self, interp: Any) -> None:
        self.interp = interp
        self.context = _Context()
        self.current: Any = None
        self.decimal_class: Any = None
        self.context_class: Any = None
        self.local_class: Any = None


def _decimal_of(session: _DecimalSession, value: Any, method: bool = False) -> Any:
    """An operand: a Decimal or an exact int; anything else is refused as ``_decimal`` does."""
    if isinstance(value, _DecInstance):
        return value.decimal
    if isinstance(value, bool):
        return _D(0, 1 if value else 0, 0)
    if isinstance(value, int):
        return _D(1 if value < 0 else 0, abs(value), 0)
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
            raise _error("TypeError", "context must be a Context instance or None")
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


def _parse_string(session: _DecimalSession, text: str, ctx: _Context) -> _D:
    body = text.strip()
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
    if isinstance(exponent, str):
        if exponent not in ("F", "n", "N", ""):
            raise _error("ValueError", f"invalid exponent {exponent!r}")
        return _D(sign, 0, 0, exponent or "f", "")
    if isinstance(exponent, bool) or not isinstance(exponent, int):
        raise _error("TypeError", "exponent must be an integer or a string")
    payload = ""
    for digit in digits:
        if isinstance(digit, bool) or not isinstance(digit, int) or not 0 <= digit <= 9:
            raise _error(
                "TypeError",
                f"dictionary must be an integer in range(0, 10) for every digit, not {digit!r}",
            )
        payload += str(digit)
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
    if len(args) > 1:
        raise _error("TypeError", f"Decimal() takes at most 1 argument ({len(args)} given)")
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
    if modulo is not None:
        raise NotImplementedError("decimal power with a modulus arrives in phase P5")
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other)
    if right is _MISSING:
        return NotImplemented
    return _wrap_decimal(session, _power(_self_decimal(self_obj), right, ctx))


def _m_rpow(
    session: _DecimalSession, self_obj: Any, other: Any, modulo: Any = None, **kwargs: Any
) -> Any:
    if modulo is not None:
        raise NotImplementedError("decimal power with a modulus arrives in phase P5")
    ctx = _optional_context(session, dict(kwargs))
    left = _decimal_of(session, other)
    if left is _MISSING:
        return NotImplemented
    return _wrap_decimal(session, _power(left, _self_decimal(self_obj), ctx))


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
) -> Any:
    ctx = session.context
    right = _decimal_of(session, other)
    if right is _MISSING:
        return NotImplemented
    left = _self_decimal(self_obj)
    if signaling:
        nan = _quiet_nans(left, right, ctx, signaling=True)
    else:
        nan = _quiet_nans(left, right, ctx)
    if nan is not None:
        return False if equality is None else equality
    return ordering(_compare(left, right))


def _m_eq(session: _DecimalSession, self_obj: Any, other: Any) -> Any:
    return _comparison(session, self_obj, other, signaling=False, ordering=lambda c: c == 0)


def _m_ne(session: _DecimalSession, self_obj: Any, other: Any) -> Any:
    return _comparison(session, self_obj, other, signaling=False, ordering=lambda c: c != 0)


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
    if args:
        override = args[0]
        if not isinstance(override, dict):
            raise _error("TypeError", "override must be a dict")
    return _format_decimal(_self_decimal(self_obj), spec, session.context)


def _stub(name: str) -> Any:
    def method(session: _DecimalSession, self_obj: Any, *args: Any, **kwargs: Any) -> Any:
        del session, self_obj, args, kwargs
        raise NotImplementedError(
            f"decimal.Decimal.{name}: correctly rounded transcendental results need the "
            "exp/ln kernels, which arrive in phase P5"
        )

    return method


def _m_float(session: _DecimalSession, self_obj: Any) -> float:
    value = _self_decimal(self_obj)
    if value.is_nan():
        if value.is_snan():
            raise _error("ValueError", "Cannot convert signaling NaN to float")
        return float("-nan") if value.sign else float("nan")
    return float(_to_string(value, session.context))


def _m_int(session: _DecimalSession, self_obj: Any) -> int:
    return _truncate_to_int(_self_decimal(self_obj))


def _m_complex(session: _DecimalSession, self_obj: Any) -> complex:
    return complex(_m_float(session, self_obj))


def _m_round(session: _DecimalSession, self_obj: Any, places: Any = None) -> Any:
    value = _self_decimal(self_obj)
    if places is not None:
        if isinstance(places, bool) or not isinstance(places, int):
            raise _error("TypeError", "Second argument to round should be integral")
        return _wrap_decimal(
            session, _quantize(value, _D(0, 1, -places), session.context.rounding, session.context)
        )
    if value.is_nan():
        raise _error("ValueError", "cannot round a NaN")
    if value.is_infinite():
        raise _error("OverflowError", "cannot round an infinity")
    return _truncate_to_int(_rescale(value, 0, ROUND_HALF_EVEN))


def _m_floor(session: _DecimalSession, self_obj: Any) -> int:
    value = _self_decimal(self_obj)
    if value.is_nan():
        raise _error("ValueError", "cannot round a NaN")
    if value.is_infinite():
        raise _error("OverflowError", "cannot round an infinity")
    return _truncate_to_int(_rescale(value, 0, ROUND_FLOOR))


def _m_ceil(session: _DecimalSession, self_obj: Any) -> int:
    value = _self_decimal(self_obj)
    if value.is_nan():
        raise _error("ValueError", "cannot round a NaN")
    if value.is_infinite():
        raise _error("OverflowError", "cannot round an infinity")
    return _truncate_to_int(_rescale(value, 0, ROUND_CEILING))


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
    return _wrap_decimal(session, _D(0, _compare(left, right), 0))


def _m_compare_signal(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    left = _self_decimal(self_obj)
    nan = _quiet_nans(left, right, ctx, signaling=True)
    if nan is not None:
        return _wrap_decimal(session, nan)
    return _wrap_decimal(session, _D(0, _compare(left, right), 0))


def _m_compare_total(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    return _wrap_decimal(session, _D(0, _compare_total(_self_decimal(self_obj), right, False), 0))


def _m_compare_total_mag(
    session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any
) -> Any:
    _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    return _wrap_decimal(session, _D(0, _compare_total(_self_decimal(self_obj), right, True), 0))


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


def _m_same_quantum(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> bool:
    _optional_context(session, dict(kwargs))
    right = _decimal_of(session, other, method=True)
    left = _self_decimal(self_obj)
    if not left.is_finite() or not right.is_finite():
        return (left.is_nan() and right.is_nan()) or (left.is_infinite() and right.is_infinite())
    return left.exp == right.exp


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


def _m_logical_and(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    raise NotImplementedError(
        "decimal.Decimal.logical_and: the digit-wise logical family arrives in phase P5"
    )


def _m_logical_or(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    raise NotImplementedError(
        "decimal.Decimal.logical_or: the digit-wise logical family arrives in phase P5"
    )


def _m_logical_xor(session: _DecimalSession, self_obj: Any, other: Any, **kwargs: Any) -> Any:
    raise NotImplementedError(
        "decimal.Decimal.logical_xor: the digit-wise logical family arrives in phase P5"
    )


def _m_logical_invert(session: _DecimalSession, self_obj: Any, **kwargs: Any) -> Any:
    raise NotImplementedError(
        "decimal.Decimal.logical_invert: the digit-wise logical family arrives in phase P5"
    )


def _m_maxmin(
    session: _DecimalSession, self_obj: Any, other: Any, kwargs: dict[str, Any], mode: str
) -> Any:
    ctx = _optional_context(session, dict(kwargs))
    left = self_obj
    right = other
    left_value = _decimal_of(session, left, method=True)
    right_value = _decimal_of(session, right, method=True)
    nan = _quiet_nans(left_value, right_value, ctx, signaling=True)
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


def _refuse_method(name: str) -> Any:
    def method(session: _DecimalSession, self_obj: Any, *args: Any, **kwargs: Any) -> Any:
        del session, self_obj, args, kwargs
        raise NotImplementedError(f"decimal.Decimal.{name} arrives in phase P5")

    return method


def _m_from_float(session: _DecimalSession, cls: Any, value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _error("TypeError", "argument must be int or float.")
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
    raise _error("TypeError", f"Cannot convert {value!r} to Decimal")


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
    "exp": _stub("exp"),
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
    "ln": _stub("ln"),
    "log10": _stub("log10"),
    "logb": _stub("logb"),
    "logical_and": _m_logical_and,
    "logical_invert": _m_logical_invert,
    "logical_or": _m_logical_or,
    "logical_xor": _m_logical_xor,
    "max": _m_max,
    "max_mag": _m_max_mag,
    "min": _m_min,
    "min_mag": _m_min_mag,
    "next_minus": _refuse_method("next_minus"),
    "next_plus": _refuse_method("next_plus"),
    "next_toward": _refuse_method("next_toward"),
    "normalize": _m_normalize,
    "number_class": _m_number_class,
    "quantize": _m_quantize,
    "radix": _m_radix,
    "remainder_near": _m_remainder_near,
    "rotate": _refuse_method("rotate"),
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


def _m_ctx_set(session: _DecimalSession, self_obj: Any, name: str, value: Any) -> None:
    settings = _ctx_settings(session, self_obj)
    if name == "prec":
        if isinstance(value, bool) or not isinstance(value, int):
            raise _error(
                "TypeError", f"prec must be an integer, not {session.interp.type_name(value)}"
            )
        if not 1 <= value <= MAX_PREC:
            raise _error("ValueError", "prec must be in [1, MAX_PREC]")
        settings.prec = value
    elif name == "rounding":
        if not isinstance(value, str) or value not in _ROUNDING_MODES:
            raise _error("TypeError", f"rounding must be one of {', '.join(_ROUNDING_MODES)}")
        settings.rounding = value
    elif name == "Emin":
        settings.emin = value
    elif name == "Emax":
        settings.emax = value
    elif name in ("capitals", "clamp"):
        setattr(settings, name, int(bool(value)))
    elif name in ("flags", "traps"):
        if not isinstance(value, dict):
            raise _error("TypeError", f"{name} must be a dict")
        target = getattr(settings, name)
        for key, flag in value.items():
            signal = _signal_class(key)
            if signal is None:
                raise _error("TypeError", "keys must be decimal conditions")
            target[signal] = int(bool(flag))
    else:
        raise _error("AttributeError", f"'Context' object has no attribute '{name}'")


def _m_ctx_init(session: _DecimalSession, self_obj: Any, *args: Any, **kwargs: Any) -> None:
    del args
    settings = self_obj.settings
    values = dict(kwargs)
    for key in ("prec", "rounding", "Emin", "Emax", "capitals", "clamp", "flags", "traps"):
        if key in values:
            _m_ctx_set(session, self_obj, key, values.pop(key))
    for key in values:
        raise _error("TypeError", f"Context() got an unexpected keyword argument '{key}'")
    del settings


def _m_ctx_new(session: _DecimalSession, cls: Any, *args: Any, **kwargs: Any) -> Any:
    base = None
    if args:
        if len(args) > 1:
            raise _error("TypeError", "Context() takes at most 1 positional argument")
        base = args[0]
        if not isinstance(base, _CtxInstance):
            raise _error("TypeError", "argument must be a Context instance")
    settings = base.settings.copy() if base is not None else _Context()
    instance = _CtxInstance(cls, settings)
    _m_ctx_init(session, instance, **kwargs)
    return instance


def _m_ctx_repr(session: _DecimalSession, self_obj: Any) -> str:
    settings = _ctx_settings(session, self_obj)
    traps = {key.__name__: bool(value) for key, value in settings.traps.items() if value}
    flags = {key.__name__: bool(value) for key, value in settings.flags.items() if value}
    return (
        f"Context(prec={settings.prec}, rounding={settings.rounding}, Emin={settings.emin}, "
        f"Emax={settings.emax}, capitals={settings.capitals}, clamp={settings.clamp}, "
        f"flags={flags}, traps={traps})"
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
    session: _DecimalSession, self_obj: Any, value: Any = 0, **kwargs: Any
) -> Any:
    if kwargs:
        name = next(iter(kwargs))
        raise _error("TypeError", f"create_decimal() got an unexpected keyword argument '{name}'")
    settings = _ctx_settings(session, self_obj)
    return _wrap_decimal(session, _fix(_parse_number(session, value, settings), settings))


def _m_ctx_create_decimal_from_float(session: _DecimalSession, self_obj: Any, value: Any) -> Any:
    settings = _ctx_settings(session, self_obj)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _error("TypeError", "argument must be int or float.")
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
    if modulo is not None:
        raise NotImplementedError("decimal.Context.power with a modulus arrives in phase P5")
    return _ctx_binary(session, self_obj, _power, x, y)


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


def _m_ctx_compare(
    session: _DecimalSession, self_obj: Any, x: Any, y: Any, signal: bool = False
) -> Any:
    settings = _ctx_settings(session, self_obj)
    left = _decimal_of(session, x, method=True)
    right = _decimal_of(session, y, method=True)
    nan = _quiet_nans(left, right, settings, signaling=signal)
    if nan is not None:
        return _wrap_decimal(session, nan)
    return _wrap_decimal(session, _D(0, _compare(left, right), 0))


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


def _m_ctx_maxmin(session: _DecimalSession, self_obj: Any, x: Any, y: Any, mode: str) -> Any:
    settings = _ctx_settings(session, self_obj)
    left = _decimal_of(session, x, method=True)
    right = _decimal_of(session, y, method=True)
    nan = _quiet_nans(left, right, settings, signaling=True)
    if nan is not None:
        return _wrap_decimal(session, nan)
    ordering = _compare(left, right)
    if ordering == 0:
        ordering = _compare_total(left, right, False)
    if mode.startswith("max"):
        chosen = right if ordering > 0 else left
    else:
        chosen = right if ordering < 0 else left
    return _wrap_decimal(session, _fix(chosen, settings))


_CONTEXT_METHODS: dict[str, Any] = {
    "Etiny": _m_ctx_etiny,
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
    "exp": _refuse_method("Context.exp"),
    "ln": _refuse_method("Context.ln"),
    "log10": _refuse_method("Context.log10"),
    "logb": _refuse_method("Context.logb"),
    "logical_and": _refuse_method("Context.logical_and"),
    "logical_or": _refuse_method("Context.logical_or"),
    "logical_xor": _refuse_method("Context.logical_xor"),
    "logical_invert": _refuse_method("Context.logical_invert"),
    "next_minus": _refuse_method("Context.next_minus"),
    "next_plus": _refuse_method("Context.next_plus"),
    "next_toward": _refuse_method("Context.next_toward"),
    "rotate": _refuse_method("Context.rotate"),
    "compare_total": _refuse_method("Context.compare_total"),
    "compare_total_mag": _refuse_method("Context.compare_total_mag"),
    "max_mag": _refuse_method("Context.max_mag"),
    "min_mag": _refuse_method("Context.min_mag"),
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


def _bound_table(
    session: _DecimalSession, table: dict[str, Any], owner: str, forward: Any
) -> dict[str, Any]:
    def lookup(instance: Any, name: Any) -> Any:
        if not isinstance(name, str):
            raise _error(
                "TypeError", f"attribute name must be string, not {session.interp.type_name(name)}"
            )
        method = table.get(name)
        if method is None:
            raise _error("AttributeError", f"'{owner}' object has no attribute '{name}'")

        def call(*args: Any, **kwargs: Any) -> Any:
            return method(session, instance, *args, **kwargs)

        return NativeFunction(name, call)

    return {"__getattr__": NativeFunction("__getattr__", lookup), **forward}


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
        "__copy__": _bind(session, _m_conjugate),
        "__deepcopy__": lambda *args: args[1],
        "real": property(fget=NativeFunction("real", lambda instance: instance)),
        "imag": property(
            fget=NativeFunction("imag", lambda instance: _wrap_decimal(session, _D(0, 0, 0)))
        ),
    }
    decimal_class = SandboxClass("Decimal", "Decimal", (object_class,), namespace, session.interp)
    decimal_class.namespace["from_float"] = classmethod(_bind(session, _m_from_float))
    decimal_class.namespace["from_number"] = classmethod(_bind(session, _m_from_number))
    for name, method in _bound_table(session, _DECIMAL_METHODS, "Decimal", {}).items():
        decimal_class.namespace[name] = method
    session.decimal_class = decimal_class

    context_namespace: dict[str, Any] = {
        "__new__": _bind(session, _m_ctx_new),
        "__init__": _bind(session, _m_ctx_init),
        "__repr__": _bind(session, _m_ctx_repr),
        "__str__": _bind(session, _m_ctx_repr),
        "__copy__": _bind(session, _m_ctx_copy),
        "__deepcopy__": _bind(session, _m_ctx_copy),
        "prec": property(
            fget=NativeFunction("prec", lambda instance: _m_ctx_get(session, instance, "prec")),
            fset=NativeFunction(
                "prec", lambda instance, value: _m_ctx_set(session, instance, "prec", value)
            ),
        ),
        "rounding": property(
            fget=NativeFunction(
                "rounding", lambda instance: _m_ctx_get(session, instance, "rounding")
            ),
            fset=NativeFunction(
                "rounding",
                lambda instance, value: _m_ctx_set(session, instance, "rounding", value),
            ),
        ),
        "Emin": property(
            fget=NativeFunction("Emin", lambda instance: _m_ctx_get(session, instance, "emin")),
            fset=NativeFunction(
                "Emin", lambda instance, value: _m_ctx_set(session, instance, "Emin", value)
            ),
        ),
        "Emax": property(
            fget=NativeFunction("Emax", lambda instance: _m_ctx_get(session, instance, "emax")),
            fset=NativeFunction(
                "Emax", lambda instance, value: _m_ctx_set(session, instance, "Emax", value)
            ),
        ),
        "capitals": property(
            fget=NativeFunction(
                "capitals", lambda instance: _m_ctx_get(session, instance, "capitals")
            ),
            fset=NativeFunction(
                "capitals",
                lambda instance, value: _m_ctx_set(session, instance, "capitals", value),
            ),
        ),
        "clamp": property(
            fget=NativeFunction("clamp", lambda instance: _m_ctx_get(session, instance, "clamp")),
            fset=NativeFunction(
                "clamp", lambda instance, value: _m_ctx_set(session, instance, "clamp", value)
            ),
        ),
        "flags": property(
            fget=NativeFunction("flags", lambda instance: _m_ctx_get(session, instance, "flags")),
            fset=NativeFunction(
                "flags", lambda instance, value: _m_ctx_set(session, instance, "flags", value)
            ),
        ),
        "traps": property(
            fget=NativeFunction("traps", lambda instance: _m_ctx_get(session, instance, "traps")),
            fset=NativeFunction(
                "traps", lambda instance, value: _m_ctx_set(session, instance, "traps", value)
            ),
        ),
    }
    for name, method in _bound_table(session, _CONTEXT_METHODS, "Context", {}).items():
        context_namespace[name] = method
    session.context_class = SandboxClass(
        "Context", "Context", (object_class,), context_namespace, session.interp
    )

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
        raise _error("TypeError", "argument must be a Context instance or None")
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


def _m_getcontext(session: _DecimalSession) -> Any:
    if session.current is None:
        session.current = _CtxInstance(session.context_class, session.context)
    return session.current


def _m_setcontext(session: _DecimalSession, ctx: Any) -> None:
    if not isinstance(ctx, _CtxInstance):
        raise _error("TypeError", "argument must be a Context instance")
    session.context = ctx.settings
    session.current = ctx
    return None


def _m_localcontext(session: _DecimalSession, *args: Any) -> Any:
    manager = _LocalManager(session.context.copy())
    instance = _LocalInstance(session.local_class, manager)
    if args:
        _m_local_init(session, instance, args[0])
    return instance


def _m_ieee_context(session: _DecimalSession, bits: Any) -> Any:
    if isinstance(bits, bool) or not isinstance(bits, int):
        raise _error(
            "TypeError",
            f"'{session.interp.type_name(bits)}' object cannot be interpreted as an integer",
        )
    if bits not in (32, 64, 128, 256):
        raise ValueError(f"argument must be '32', '64', '128', or '256', not {bits}")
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
    name = "isclose"
    extra = dict(kwargs)
    rel_tol = extra.pop("rel_tol", 1e-9)
    abs_tol = extra.pop("abs_tol", 0.0)
    if extra:
        raise _error(
            "TypeError", f"isclose() got an unexpected keyword argument '{next(iter(extra))}'"
        )
    if len(args) > 2:
        raise _error(
            "TypeError", f"isclose() takes at most 2 positional arguments ({len(args)} given)"
        )
    if len(args) < 2:
        missing = "a" if not args else "b"
        raise _error(
            "TypeError", f"isclose() missing required argument '{missing}' (pos {len(args) + 1})"
        )
    del name
    left = _float_arg(session, args[0])
    right = _float_arg(session, args[1])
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
    steps: Any = _MISSING
    extra = dict(kwargs)
    if "steps" in extra:
        steps = extra.pop("steps")
    if extra:
        raise _error(
            "TypeError", f"nextafter() got an unexpected keyword argument '{next(iter(extra))}'"
        )
    if len(args) > 2:
        raise _error(
            "TypeError", f"nextafter() takes exactly 2 positional arguments ({len(args)} given)"
        )
    if len(args) < 2:
        raise _error(
            "TypeError", f"nextafter() takes exactly 2 positional arguments ({len(args)} given)"
        )
    start = _float_arg(session, args[0])
    target = _float_arg(session, args[1])
    if steps is _MISSING or steps is None:
        return _libm.nextafter(start, target)
    count = _int_arg(session, steps)
    if count < 0:
        raise _error("ValueError", "steps must be a non-negative integer")
    return _nextafter_steps(start, target, count)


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
    if _FMA is not None:
        return product, _FMA(left, right, -product)
    if not (-float("inf") < left < float("inf") and -float("inf") < right < float("inf")):
        return product, 0.0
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
    del kwargs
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
    del kwargs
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
    from pymonty.rt.ops import binop

    extra = dict(kwargs)
    start = extra.pop("start", 1)
    if extra:
        raise _error(
            "TypeError", f"prod() got an unexpected keyword argument '{next(iter(extra))}'"
        )
    if not args:
        raise _error("TypeError", "prod() missing required argument 'iterable' (pos 1)")
    if len(args) > 1:
        raise _error(
            "TypeError", f"prod() takes at most 1 positional argument ({len(args)} given)"
        )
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
    from pymonty.rt.ops import binop

    del kwargs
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
    del kwargs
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
        return implementation(session, args, kwargs)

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
        raise _error("TypeError", f"{name}() takes no keyword arguments")
    if len(args) != 1:
        raise _error("TypeError", f"{name}() missing 1 required positional argument: 'data'")
    return _collect(session, args[0])


def _sorted_items(session: _MathSession, items: list[Any]) -> list[Any]:
    from pymonty.rt.builtins import _sort

    return _sort(session.interp, items, False)


def _exact_ratio(session: _MathSession, value: Any) -> Fraction:
    """``_exact_ratio``: ints and floats exactly; anything else is refused as Monty does."""
    if isinstance(value, bool):
        return Fraction(int(value), 1)
    if isinstance(value, int):
        return Fraction(value, 1)
    if isinstance(value, float):
        return Fraction(*value.as_integer_ratio())
    raise _error(
        "TypeError", f"can't convert type '{session.type_name(value)}' to numerator/denominator"
    )


def _exact_mean(session: _MathSession, items: list[Any], name: str) -> tuple[Fraction, bool]:
    if not items:
        raise MontyExit(StatisticsError(f"{name} requires at least one data point"))
    total = Fraction(0, 1)
    saw_float = False
    for item in items:
        total += _exact_ratio(session, item)
        saw_float = saw_float or isinstance(item, float)
    return total / len(items), saw_float


def _convert_ratio(value: Fraction, saw_float: bool) -> Any:
    if not saw_float and value.denominator == 1:
        return int(value)
    return float(value)


def _st_mean(session: _MathSession, args: Any, kwargs: Any) -> Any:
    items = _statistics_data(session, "mean", args, kwargs)
    mean, saw_float = _exact_mean(session, items, "mean")
    return _convert_ratio(mean, saw_float)


def _st_fmean(session: _MathSession, args: Any, kwargs: Any) -> float:
    items = _statistics_data(session, "fmean", args, kwargs)
    if not items:
        raise MontyExit(StatisticsError("fmean requires at least one data point"))
    total = _fsum(session, ([_float_arg(session, item) for item in items],), {})
    return total / len(items)


def _st_median(session: _MathSession, args: Any, kwargs: Any) -> Any:
    items = _sorted_items(session, _statistics_data(session, "median", args, kwargs))
    if not items:
        raise MontyExit(StatisticsError("no median for empty data"))
    from pymonty.rt.ops import binop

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
    from pymonty.rt.ops import compare

    counts: list[tuple[Any, int]] = []
    for item in items:
        for index, (seen, count) in enumerate(counts):
            if compare(session.interp, "Eq", seen, item):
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


def _variance_of(session: _MathSession, items: list[Any], name: str, ddof: int) -> Any:
    if name == "pvariance" and not items:
        raise MontyExit(StatisticsError("pvariance requires at least one data point"))
    if name == "variance" and len(items) < 2:
        raise MontyExit(StatisticsError("variance requires at least two data points"))
    if name in ("pstdev", "stdev") and len(items) <= ddof:
        raise MontyExit(StatisticsError(f"{name} requires at least {ddof + 1} data points"))
    mean, saw_float = _exact_mean(session, items, name)
    squares = Fraction(0, 1)
    for item in items:
        difference = _exact_ratio(session, item) - mean
        squares += difference * difference
    return _convert_ratio(squares / (len(items) - ddof), saw_float)


def _st_pvariance(session: _MathSession, args: Any, kwargs: Any) -> Any:
    return _variance_of(
        session, _statistics_data(session, "pvariance", args, kwargs), "pvariance", 0
    )


def _st_variance(session: _MathSession, args: Any, kwargs: Any) -> Any:
    return _variance_of(
        session, _statistics_data(session, "variance", args, kwargs), "variance", 1
    )


def _st_pstdev(session: _MathSession, args: Any, kwargs: Any) -> Any:
    value = _variance_of(session, _statistics_data(session, "pstdev", args, kwargs), "pstdev", 0)
    return _libm.sqrt(value)


def _st_stdev(session: _MathSession, args: Any, kwargs: Any) -> Any:
    value = _variance_of(session, _statistics_data(session, "stdev", args, kwargs), "stdev", 1)
    return _libm.sqrt(value)


def _st_quantiles(session: _MathSession, args: Any, kwargs: Any) -> list[Any]:
    extra = dict(kwargs)
    n = extra.pop("n", 4)
    method = extra.pop("method", "exclusive")
    if extra:
        raise _error(
            "TypeError", f"quantiles() got an unexpected keyword argument '{next(iter(extra))}'"
        )
    if len(args) != 1:
        raise _error("TypeError", "quantiles() missing 1 required positional argument: 'data'")
    if isinstance(n, bool) or not isinstance(n, int):
        raise _error(
            "TypeError", f"'{session.type_name(n)}' object cannot be interpreted as an integer"
        )
    if n < 1:
        raise MontyExit(StatisticsError("n must be at least 1"))
    if method not in ("exclusive", "inclusive"):
        raise MontyExit(StatisticsError(f"Unknown method {method!r}"))
    items = _sorted_items(session, _collect(session, args[0]))
    count = len(items)
    if count < 2:
        if count == 1:
            return [items[0]] * (n - 1)
        raise MontyExit(StatisticsError("must have at least one data point"))
    cuts = []
    if method == "inclusive":
        span = count - 1
        for index in range(1, n):
            position, delta = divmod(index * span, n)
            left = _exact_ratio(session, items[position])
            right = _exact_ratio(session, items[position + 1])
            cuts.append(_convert_ratio((left * (n - delta) + right * delta) / n, False))
        return cuts
    span = count + 1
    for index in range(1, n):
        position = index * span // n
        position = 1 if position < 1 else (count - 1 if position > count - 1 else position)
        delta = index * span - position * n
        left = _exact_ratio(session, items[position - 1])
        right = _exact_ratio(session, items[position])
        cuts.append(_convert_ratio((left * (n - delta) + right * delta) / n, False))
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

    __slots__ = ("gauss_next", "mt", "seeded", "type_name")

    VERSION = 3

    def __init__(self, type_name: Any = None) -> None:
        self.mt = _MT19937()
        self.gauss_next: float | None = None
        self.seeded = False
        self.type_name = type_name or (lambda value: type(value).__name__)

    # -- seeding -----------------------------------------------------------------
    def seed(self, value: Any = None, version: int = 2) -> None:
        self.gauss_next = None
        if value is None:
            used = _os_entropy(self)
        elif isinstance(value, bool | int):
            self.mt.seed_integer(int(value))
            used = True
        elif isinstance(value, float):
            self.mt.seed_words(_float_hash(value) & 0xFFFFFFFFFFFFFFFF)
            used = True
        elif isinstance(value, bytearray) and version != 2:
            raise _error("TypeError", "unhashable type: 'bytearray'")
        elif isinstance(value, str | bytes | bytearray):
            if version == 1:
                self.mt.seed_integer(_fold_text_seed(value))
            elif version == 2:
                self.mt.seed_integer(_digest_seed(value))
            else:
                raise _error("TypeError", _SEED_TYPE_MESSAGE)
            used = True
        else:
            raise _error("TypeError", _SEED_TYPE_MESSAGE)
        if used:
            self.seeded = True

    def _ensure_seeded(self) -> None:
        if not self.seeded:
            self.seed(None)

    # -- raw draws ---------------------------------------------------------------
    def random(self) -> float:
        self._ensure_seeded()
        high = self.mt.next_uint32() >> 5
        low = self.mt.next_uint32() >> 6
        return (high * 67108864.0 + low) * (1.0 / 9007199254740992.0)

    def getrandbits(self, bits: int) -> int:
        if bits < 0:
            raise _error("ValueError", "number of bits must be non-negative")
        if bits >= 2**63:
            raise _error("OverflowError", "Python int too large for C uint64_t")
        self._ensure_seeded()
        result = 0
        shift = 0
        remaining = bits
        while remaining > 0:
            word = self.mt.next_uint32()
            if remaining < 32:
                word >>= 32 - remaining
            result |= word << shift
            shift += 32
            remaining -= 32
        return result

    def randbytes(self, count: int) -> bytes:
        if count < 0:
            raise _error("ValueError", "number of bytes must be non-negative")
        if count >= 2**61:
            raise _error("OverflowError", "Python int too large for C uint64_t")
        return self.getrandbits(count * 8).to_bytes(count, "little")

    def _randbelow(self, stop: int) -> int:
        if stop <= 0:
            raise _error("ValueError", "Upper bound for randbelow should be positive")
        bits = stop.bit_length()
        while True:
            candidate = self.getrandbits(bits)
            if candidate < stop:
                return candidate

    # -- integer distributions ---------------------------------------------------
    def randrange(self, start: Any, stop: Any = None, step: Any = 1) -> int:
        self._ensure_seeded()
        istart = _as_size(start, "randrange")
        if stop is None:
            if istart > 0:
                return self._randbelow(istart)
            raise _error("ValueError", f"empty range for randrange() ({istart}, 0, 0)")
        istop = _as_size(stop, "randrange")
        istep = _as_size(step, "randrange")
        width = istop - istart
        if istep == 1:
            if width > 0:
                return istart + self._randbelow(width)
            if width == 0:
                raise _error(
                    "ValueError", f"empty range for randrange() ({istart}, {istop}, {istep})"
                )
            raise _error("ValueError", f"empty range for randrange() ({istart}, {istop}, {istep})")
        if istep > 0:
            count = (width + istep - 1) // istep
        elif istep < 0:
            count = (width + istep + 1) // istep
        else:
            raise _error("ValueError", "zero step for randrange()")
        if count <= 0:
            raise _error("ValueError", f"empty range for randrange() ({istart}, {istop}, {istep})")
        return istart + istep * self._randbelow(count)

    def randint(self, start: Any, stop: Any) -> int:
        return self.randrange(start, stop + 1)

    # -- sequences ---------------------------------------------------------------
    def choice(self, sequence: Any) -> Any:
        length = _sequence_length(sequence, self.type_name)
        if not length:
            raise _error("IndexError", "Cannot choose from an empty sequence")
        return sequence[self._randbelow(length)]

    def choices(
        self, population: Any, weights: Any = None, cum_weights: Any = None, k: int = 1
    ) -> list[Any]:
        length = _sequence_length(population, self.type_name)
        if cum_weights is None:
            if weights is None:
                total = float(length)
                cumulative = None
            else:
                cumulative = []
                total = 0.0
                for weight in weights:
                    total += float(weight)
                    cumulative.append(total)
        else:
            cumulative = [float(weight) for weight in cum_weights]
            if not cumulative:
                raise _error("ValueError", "Total of weights must be greater than zero")
            total = cumulative[-1]
        if not total > 0.0:
            raise _error("ValueError", "Total of weights must be greater than zero")
        result = []
        for _ in range(k):
            if cumulative is None:
                result.append(population[int(self.random() * total)])
            else:
                import bisect as _bisect

                result.append(
                    population[min(_bisect.bisect(cumulative, self.random() * total), length - 1)]
                )
        return result

    def shuffle(self, sequence: Any) -> None:
        for index in range(len(sequence) - 1, 0, -1):
            position = self._randbelow(index + 1)
            sequence[index], sequence[position] = sequence[position], sequence[index]

    def sample(self, population: Any, k: Any, counts: Any = None) -> list[Any]:
        return _sample(self, population, k, counts)

    # -- real distributions ------------------------------------------------------
    def uniform(self, low: float = 0.0, high: float = 1.0) -> float:
        return low + (high - low) * self.random()

    def triangular(self, low: float = 0.0, high: float = 1.0, mode: Any = None) -> float:
        if mode is None:
            mode = (low + high) / 2
        width = high - low
        if not width > 0.0:
            raise _error("ValueError", "empty range for triangular()")
        if mode < low or mode > high or mode != mode:
            raise _error("ValueError", "triangular() requires low <= mode <= high")
        left = mode - low
        if left == 0.0:
            return low + width * _libm.sqrt(self.random())
        right = high - mode
        if right == 0.0:
            return high - width * _libm.sqrt(1.0 - self.random())
        draw = self.random()
        if draw < left / width:
            return low + _libm.sqrt(draw * width * left)
        return high - _libm.sqrt((1.0 - draw) * width * right)

    def normalvariate(self, mu: float = 0.0, sigma: float = 1.0) -> float:
        while True:
            first = self.random()
            second = 1.0 - self.random()
            value = 4.0 * _libm.exp(-0.5) / _libm.sqrt(2.0) * (first - 0.5) / second
            square = value * value / 4.0
            if square <= -_libm.log(second):
                return mu + value * sigma

    def gauss(self, mu: float = 0.0, sigma: float = 1.0) -> float:
        if self.gauss_next is not None:
            cached = self.gauss_next
            self.gauss_next = None
            return cached
        x2pi = self.random() * _libm.tau
        g2rad = _libm.sqrt(-2.0 * _libm.log(1.0 - self.random()))
        z = _libm.cos(x2pi) * g2rad
        self.gauss_next = mu + _libm.sin(x2pi) * g2rad * sigma
        return mu + z * sigma

    def lognormvariate(self, mu: float = 0.0, sigma: float = 1.0) -> float:
        return _libm.exp(self.normalvariate(mu, sigma))

    def expovariate(self, lambd: float = 1.0) -> float:
        return -_libm.log(1.0 - self.random()) / lambd

    def vonmisesvariate(self, mu: float = 0.0, kappa: float = 1.0) -> float:
        if kappa <= 1e-6:
            return _libm.tau * self.random()
        a = 1.0 + _libm.sqrt(1.0 + 4.0 * kappa * kappa)
        b = (a - _libm.sqrt(2.0 * a)) / (2.0 * kappa)
        r = (1.0 + b * b) / (2.0 * b)
        while True:
            u1 = self.random()
            z = _libm.cos(_libm.pi * u1)
            f = (1.0 + r * z) / (r + z)
            c = kappa * (r - f)
            u2 = self.random()
            if u2 < c * (2.0 - c) or u2 <= c * _libm.exp(1.0 - c):
                break
        u3 = self.random()
        base = mu % _libm.tau
        if u3 > 0.5:
            return base + _libm.acos(f)
        return base - _libm.acos(f)

    def gammavariate(self, alpha: float, beta: float) -> float:
        if alpha <= 0.0 or beta <= 0.0:
            raise _error("ValueError", "gammavariate: alpha and beta must be > 0.0")
        magic = 1.0 + _libm.log(4.5)
        if alpha > 1.0:
            inverse = _libm.sqrt(2.0 * alpha - 1.0)
            lower = alpha - _libm.log(4.0)
            upper = alpha + inverse
            while True:
                first = self.random()
                if not 1e-7 < first < 0.9999999:
                    continue
                second = 1.0 - self.random()
                offset = _libm.log(first / (1.0 - first)) / inverse
                value = alpha * _libm.exp(offset)
                z = first * first * second
                residual = lower + upper * offset - value
                if residual + magic - 4.5 * z >= 0.0 or residual >= _libm.log(z):
                    return value * beta
        if alpha == 1.0:
            draw = self.random()
            while draw <= 1e-7:
                draw = self.random()
            return -_libm.log(draw) * beta
        while True:
            first = self.random()
            second = 1.0 - self.random()
            offset = _libm.log(first / (1.0 - first)) / alpha
            value = alpha * _libm.exp(offset)
            z = first * first * second
            residual = -_libm.exp(offset)
            if residual + magic - 4.5 * z >= 0.0 or residual >= _libm.log(z):
                return value * beta

    def betavariate(self, alpha: float, beta: float) -> float:
        y = self.gammavariate(alpha, 1.0)
        if y == 0:
            return 0.0
        return y / (y + self.gammavariate(beta, 1.0))

    def paretovariate(self, alpha: float) -> float:
        if alpha <= 0:
            raise _error("ValueError", "paretovariate: alpha must be > 0")
        return 1.0 / (1.0 - self.random()) ** (1.0 / alpha)

    def weibullvariate(self, alpha: float, beta: float) -> float:
        return alpha * (-_libm.log(1.0 - self.random())) ** (1.0 / beta)


def _wrap_angle(value: float) -> float:
    return value % _libm.tau


def _os_entropy(generator: _Random) -> bool:
    """An unseeded generator takes a fresh state from the OS, as the reference's policy asks."""
    generator.mt.init_genrand(int.from_bytes(_os_urandom(2496), "big"))
    return True


def _os_urandom(count: int) -> bytes:
    from os import urandom

    return urandom(count)


_SEED_TYPE_MESSAGE = (
    "The only supported seed types are: None, int, float, str, bytes, and bytearray."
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


def _as_size(value: Any, name: str) -> int:
    del name
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        if not -(2**63) <= value < 2**63:
            raise _error("OverflowError", "Python int too large to convert to C ssize_t")
        return value
    raise _error(
        "TypeError", f"'{type(value).__name__}' object cannot be interpreted as an integer"
    )


def _sequence_length(sequence: Any, type_name: Any) -> int:
    if isinstance(sequence, list | tuple | str | bytes | bytearray | range):
        return len(sequence)
    name = type_name(sequence) if callable(type_name) else type(sequence).__name__
    raise _error("TypeError", f"'{name}' object cannot be interpreted as a sequence")


def _sample(generator: _Random, population: Any, k: Any, counts: Any = None) -> list[Any]:
    import bisect as _bisect

    length = _sequence_length(population, generator.type_name)
    if counts is not None:
        cumulative: list[int] = []
        total = 0
        for count in counts:
            if isinstance(count, bool) or not isinstance(count, int):
                raise _error("TypeError", "Counts must be integers")
            if count < 0:
                raise _error("ValueError", "Counts must be non-negative")
            total += count
            cumulative.append(total)
        if len(cumulative) != length:
            raise _error("ValueError", "The number of counts does not match the population")
        if total <= 0:
            raise _error("ValueError", "Total of counts must be greater than zero")
        selections = _sample(generator, range(total), k)
        return [population[_bisect.bisect(cumulative, value)] for value in selections]
    if isinstance(k, bool) or not isinstance(k, int):
        raise _error(
            "TypeError", f"'{generator.type_name(k)}' object cannot be interpreted as an integer"
        )
    if k < 0 or k > length:
        raise _error("ValueError", "Sample larger than population or is negative")
    result: list[Any] = [None] * k
    set_size = 21
    if k > 5:
        set_size += 4 ** _libm.ceil(_libm.log(k * 3, 4))
    if length <= set_size:
        pool = list(population)
        for index in range(k):
            position = generator._randbelow(length - index)
            result[index] = pool[position]
            pool[position] = pool[length - index - 1]
    else:
        chosen: set[int] = set()
        for index in range(k):
            position = generator._randbelow(length)
            while position in chosen:
                position = generator._randbelow(length)
            chosen.add(position)
            result[index] = population[position]
    return result


def _getstate(generator: _Random) -> Any:
    generator._ensure_seeded()
    return (3, (*generator.mt.state, generator.mt.index), generator.gauss_next)


def _setstate(generator: _Random, state: Any) -> None:
    if not isinstance(state, tuple) or len(state) != 3:
        raise _error("TypeError", "state must be a 3-tuple")
    version, internal, gauss_next = state
    if version not in (2, 3):
        raise _error(
            "ValueError", f"state with version {version} passed to Random.setstate() of version 3"
        )
    if not isinstance(internal, tuple) or len(internal) < 2:
        raise _error("TypeError", "random state must be a tuple of 625 integers")
    *words, index = internal
    if len(words) != _MT_N:
        raise _error("ValueError", "state vector must be 624 words long")
    for word in words:
        if isinstance(word, bool) or not isinstance(word, int):
            raise _error("TypeError", "state vector must contain integers")
        if not 0 <= word < 2**64:
            raise _error("ValueError", "state vector must contain non-negative integers")
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index <= _MT_N:
        raise _error("ValueError", "state index out of range")
    generator.mt.state = [word & 0xFFFFFFFF for word in words]
    generator.mt.index = index
    if gauss_next is None:
        generator.gauss_next = None
    elif isinstance(gauss_next, bool | int | float):
        generator.gauss_next = float(gauss_next)
    else:
        raise _error("TypeError", "third element of the state tuple must be None or a float")
    generator.seeded = True


class _RandomInstance(SandboxInstance):
    """A sandbox ``random.Random``: the generator lives in a host slot."""

    __slots__ = ("generator",)

    def __init__(self, cls: Any, generator: _Random) -> None:
        super().__init__(cls)
        object.__setattr__(self, "generator", generator)


def _random_methods() -> dict[str, Any]:
    """Names a ``Random`` instance answers, and the arguments each one takes."""
    return {
        "random": lambda generator: generator.random(),
        "seed": lambda generator, *args, **kwargs: generator.seed(*args, **kwargs),
        "getstate": _getstate,
        "setstate": _setstate,
        "getrandbits": lambda generator, k: generator.getrandbits(k),
        "randbytes": lambda generator, n: generator.randbytes(n),
        "randrange": lambda generator, *args: generator.randrange(*args),
        "randint": lambda generator, *args: generator.randint(*args),
        "choice": lambda generator, seq: generator.choice(seq),
        "choices": lambda generator, *args, **kwargs: generator.choices(*args, **kwargs),
        "shuffle": lambda generator, seq: generator.shuffle(seq),
        "sample": lambda generator, *args, **kwargs: generator.sample(*args, **kwargs),
        "uniform": lambda generator, *args: generator.uniform(*args),
        "triangular": lambda generator, *args: generator.triangular(*args),
        "normalvariate": lambda generator, *args: generator.normalvariate(*args),
        "gauss": lambda generator, *args: generator.gauss(*args),
        "lognormvariate": lambda generator, *args: generator.lognormvariate(*args),
        "expovariate": lambda generator, *args: generator.expovariate(*args),
        "vonmisesvariate": lambda generator, *args: generator.vonmisesvariate(*args),
        "gammavariate": lambda generator, *args: generator.gammavariate(*args),
        "betavariate": lambda generator, *args: generator.betavariate(*args),
        "paretovariate": lambda generator, *args: generator.paretovariate(*args),
        "weibullvariate": lambda generator, *args: generator.weibullvariate(*args),
    }


class _RandomSession:
    __slots__ = ("generator", "interp", "random_class")

    def __init__(self, interp: Any) -> None:
        self.interp = interp
        self.generator = _Random(interp.type_name)
        self.random_class: Any = None


def build_random(interp: Any) -> SandboxModule:
    session = _RandomSession(interp)
    methods = _random_methods()

    def lookup(instance: Any, name: Any) -> Any:
        if not isinstance(name, str):
            raise _error("TypeError", "attribute name must be string")
        if name == "VERSION":
            return 3
        method = methods.get(name)
        if method is None:
            raise _error("AttributeError", f"'Random' object has no attribute '{name}'")

        def call(*args: Any, **kwargs: Any) -> Any:
            return method(instance.generator, *args, **kwargs)

        return NativeFunction(name, call)

    def new(cls: Any, *args: Any, **kwargs: Any) -> Any:
        if len(args) > 1:
            raise _error("TypeError", "Random() takes at most 1 argument")
        generator = _Random(interp.type_name)
        if args or kwargs:
            generator.seed(*args, **kwargs)
        return _RandomInstance(cls, generator)

    def init(instance: Any, *args: Any, **kwargs: Any) -> None:
        del instance, args, kwargs

    namespace = {
        "__new__": NativeFunction("__new__", new),
        "__init__": NativeFunction("__init__", init),
        "__getattr__": NativeFunction("__getattr__", lookup),
        "__repr__": NativeFunction(
            "__repr__", lambda instance: f"<random.Random object at {hex(id(instance))}>"
        ),
    }
    random_class = SandboxClass("Random", "Random", (interp.object_class,), namespace, interp)
    session.random_class = random_class

    module_methods = {name: method for name, method in methods.items() if name != "VERSION"}

    attrs: dict[str, Any] = {"Random": random_class, "SEED_DEFAULT": None}
    for name, method in module_methods.items():

        def bound(*args: Any, _method: Any = method, **kwargs: Any) -> Any:
            return _method(session.generator, *args, **kwargs)

        attrs[name] = fn(name, bound)
    return module("random", attrs)
