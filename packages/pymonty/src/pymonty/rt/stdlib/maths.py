"""``math``, ``statistics``, ``decimal`` and ``random``: numbers and the distributions over them.

The host computes all of it, so results are bit-identical to CPython. ``random`` gets its own
Mersenne Twister per session rather than the host's global one: seeding behaves like CPython's
while the sandbox cannot disturb the embedding process's random stream.
"""

from __future__ import annotations

import decimal
import math
import random as _host_random
import statistics
from typing import Any

from pymonty.rt.stdlib._facade import SandboxModule, expose, fn, klass, module

_MATH_NAMES = [
    "acos",
    "acosh",
    "asin",
    "asinh",
    "atan",
    "atan2",
    "atanh",
    "cbrt",
    "ceil",
    "comb",
    "copysign",
    "cos",
    "cosh",
    "degrees",
    "dist",
    "e",
    "erf",
    "erfc",
    "exp",
    "exp2",
    "expm1",
    "fabs",
    "factorial",
    "floor",
    "fmod",
    "frexp",
    "fsum",
    "gamma",
    "gcd",
    "hypot",
    "inf",
    "isclose",
    "isfinite",
    "isinf",
    "isnan",
    "isqrt",
    "lcm",
    "ldexp",
    "lgamma",
    "log",
    "log10",
    "log1p",
    "log2",
    "modf",
    "nan",
    "nextafter",
    "perm",
    "pi",
    "pow",
    "prod",
    "radians",
    "remainder",
    "sin",
    "sinh",
    "sqrt",
    "tan",
    "tanh",
    "tau",
    "trunc",
    "ulp",
]

_STATISTICS_NAMES = [
    "geometric_mean",
    "fmean",
    "harmonic_mean",
    "mean",
    "median",
    "median_low",
    "median_high",
    "median_grouped",
    "mode",
    "multimode",
    "pstdev",
    "pvariance",
    "quantiles",
    "stdev",
    "variance",
    "covariance",
    "correlation",
    "linear_regression",
    "NormalDist",
    "StatisticsError",
]

_DECIMAL_NAMES = [
    "Decimal",
    "Context",
    "DecimalException",
    "Clamped",
    "DivisionByZero",
    "Inexact",
    "InvalidOperation",
    "Overflow",
    "Rounded",
    "Subnormal",
    "Underflow",
    "getcontext",
    "localcontext",
    "MAX_PREC",
    "MAX_EMAX",
    "MIN_EMIN",
    "MIN_ETINY",
]

_DECIMAL_CONSTANTS = [
    "ROUND_CEILING",
    "ROUND_DOWN",
    "ROUND_FLOOR",
    "ROUND_HALF_DOWN",
    "ROUND_HALF_EVEN",
    "ROUND_HALF_UP",
    "ROUND_UP",
    "ROUND_05UP",
]

_RANDOM_NAMES = [
    "Random",
    "seed",
    "random",
    "uniform",
    "randint",
    "randrange",
    "choice",
    "choices",
    "shuffle",
    "sample",
    "gauss",
    "normalvariate",
    "expovariate",
    "betavariate",
    "gammavariate",
    "lognormvariate",
    "triangular",
    "vonmisesvariate",
    "paretovariate",
    "weibullvariate",
    "getrandbits",
    "randbytes",
]


def build_math(interp: Any) -> SandboxModule:
    return module("math", expose(interp, math, _MATH_NAMES))


def build_statistics(interp: Any) -> SandboxModule:
    return module("statistics", expose(interp, statistics, _STATISTICS_NAMES))


def build_decimal(interp: Any) -> SandboxModule:
    attrs = expose(interp, decimal, _DECIMAL_NAMES)
    for name in _DECIMAL_CONSTANTS:
        attrs[name] = getattr(decimal, name)
    return module("decimal", attrs)


def build_random(interp: Any) -> SandboxModule:
    generator = _host_random.Random()
    attrs: dict[str, Any] = {
        "Random": klass(interp, "Random", _host_random.Random),
        "SEED_DEFAULT": None,
    }
    for name in _RANDOM_NAMES:
        if name == "Random":
            continue
        attrs[name] = fn(name, getattr(generator, name))
    attrs["seed"] = fn("seed", generator.seed)
    attrs["random"] = fn("random", generator.random)
    return module("random", attrs)
