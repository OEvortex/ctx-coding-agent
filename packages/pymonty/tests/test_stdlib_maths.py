"""`math`, `decimal`, `random` and `statistics`: Monty's documented behaviour, module by module.

Each case is transcribed from ``reff/crates/monty/src/modules/`` and the matching
``reff/docs/limitations/<module>.md``: the happy path, every documented refusal, and the error text
Monty's own implementation produces (which is CPython 3.14's, not the host interpreter's).
"""

from __future__ import annotations

import pytest
from conftest import RunMonty
from pymonty import Monty, MontyRuntimeError

# ======================================================================================
# math
# ======================================================================================

#: ``math``'s surface: the functions and constants ``reff/crates/monty/src/modules/math.rs``
#: registers, and nothing else.
MATH_FUNCTIONS = [
    "floor",
    "ceil",
    "trunc",
    "sqrt",
    "isqrt",
    "cbrt",
    "pow",
    "exp",
    "exp2",
    "expm1",
    "log",
    "log1p",
    "log2",
    "log10",
    "fabs",
    "isnan",
    "isinf",
    "isfinite",
    "copysign",
    "isclose",
    "nextafter",
    "ulp",
    "sin",
    "cos",
    "tan",
    "asin",
    "acos",
    "atan",
    "atan2",
    "sinh",
    "cosh",
    "tanh",
    "asinh",
    "acosh",
    "atanh",
    "degrees",
    "radians",
    "factorial",
    "gcd",
    "lcm",
    "comb",
    "perm",
    "fmod",
    "remainder",
    "modf",
    "frexp",
    "ldexp",
    "gamma",
    "lgamma",
    "erf",
    "erfc",
    "hypot",
    "dist",
    "fsum",
    "prod",
    "sumprod",
    "fma",
]

MATH_CONSTANTS = ["pi", "e", "tau", "inf", "nan"]

MATH_VALUES = [
    "math.sqrt(16), math.isqrt(17), math.cbrt(-27)",
    "math.exp(0), math.exp2(3), math.expm1(0)",
    "math.log(math.e), math.log2(8), math.log10(1000), math.log1p(0)",
    "math.sin(0), math.cos(0), math.tan(0)",
    "math.asin(1), math.acos(1), math.atan(1), math.atan2(1, 1)",
    "math.sinh(0), math.cosh(0), math.tanh(0), math.asinh(0), math.acosh(1), math.atanh(0)",
    "math.degrees(math.pi), math.radians(180)",
    "math.fabs(-2), math.isnan(math.nan), math.isinf(math.inf), math.isfinite(1)",
    "math.copysign(3, -1), math.isclose(1, 1.0000001)",
    "round(math.isclose(1, 1.1, rel_tol=0.2), 6)",
    "math.nextafter(1.0, 2.0), math.ulp(1.0)",
    "math.factorial(5), math.gcd(12, 18), math.lcm(4, 6), math.comb(10, 3), math.perm(10, 3)",
    "math.gcd(), math.lcm(), math.perm(5), math.perm(5, None)",
    "math.fmod(-5, 3), math.remainder(7, 3), math.modf(-2.5), math.frexp(8.0)",
    "math.ldexp(0.5, 4), math.gamma(5), round(math.lgamma(5), 6), round(math.erf(1), 6)",
    "math.hypot(3, 4), math.dist((0, 0), (3, 4)), math.hypot(3, 4, 12)",
    "math.fsum([0.1] * 10), math.prod([1, 2, 3]), math.prod([], start=5)",
    "math.sumprod([1, 2], [3, 4])",
    "math.fma(2, 3, 4), math.floor(-2.5), math.ceil(-2.5), math.trunc(-2.5)",
    # a `Decimal` argument converts like `float()`, as the reference documents
    "math.sqrt(decimal.Decimal(4)), math.floor(decimal.Decimal('2.7'))",
    # ints beyond the float range go through `_PyLong_Frexp`, not an overflow
    "round(math.log2(10**400), 9), round(math.log(10**400), 9)",
    # the dunders only `floor`/`ceil`/`trunc` call
    "class F:\n    def __float__(self):\n        return 2.5\nmath.floor(F()), math.ceil(F())",
    "class T:\n    def __trunc__(self):\n        return 7\nmath.trunc(T())",
]

MATH_ERRORS = [
    # (snippet, exception, message)
    ("math.sqrt(-1)", "ValueError", "expected a nonnegative input, got -1.0"),
    ("math.sqrt(-1e300)", "ValueError", "expected a nonnegative input, got -1e300"),
    ("math.asin(2)", "ValueError", "expected a number in range from -1 up to 1, got 2.0"),
    ("math.acos(-2)", "ValueError", "expected a number in range from -1 up to 1, got -2.0"),
    ("math.acosh(0.5)", "ValueError", "expected argument value not less than 1, got 0.5"),
    ("math.atanh(1)", "ValueError", "expected a number between -1 and 1, got 1.0"),
    ("math.log1p(-1)", "ValueError", "expected argument value > -1, got -1.0"),
    ("math.gamma(0)", "ValueError", "expected a noninteger or positive integer, got 0.0"),
    ("math.gamma(-math.inf)", "ValueError", "expected a noninteger or positive integer, got -inf"),
    ("math.sin(math.inf)", "ValueError", "expected a finite input, got inf"),
    ("math.cos(-math.inf)", "ValueError", "expected a finite input, got -inf"),
    ("math.log(0)", "ValueError", "expected a positive input"),
    ("math.log(1.0e-400)", "ValueError", "expected a positive input, got 0.0"),
    ("math.log(8, 1)", "ZeroDivisionError", "division by zero"),
    ("math.pow(0, -1)", "ValueError", "math domain error"),
    ("math.pow(-1, 0.5)", "ValueError", "math domain error"),
    ("math.pow(2, 2000)", "OverflowError", "math range error"),
    ("math.exp(1000)", "OverflowError", "math range error"),
    ("math.cosh(1000)", "OverflowError", "math range error"),
    ("math.ldexp(1, 2000)", "OverflowError", "math range error"),
    ("math.fmod(1, 0)", "ValueError", "math domain error"),
    ("math.fmod(math.inf, 3)", "ValueError", "math domain error"),
    ("math.remainder(1, 0)", "ValueError", "math domain error"),
    ("math.isqrt(-1)", "ValueError", "isqrt() argument must be nonnegative"),
    ("math.factorial(-1)", "ValueError", "factorial() not defined for negative values"),
    (
        "math.factorial(2**63)",
        "OverflowError",
        "factorial() argument should not exceed 9223372036854775807",
    ),
    (
        "math.perm(2**63)",
        "OverflowError",
        "factorial() argument should not exceed 9223372036854775807",
    ),
    ("math.perm(2**64, 2**63)", "OverflowError", "k must not exceed 9223372036854775807"),
    (
        "math.comb(2**64, 2**63)",
        "OverflowError",
        "min(n - k, k) must not exceed 9223372036854775807",
    ),
    ("math.comb(-1, 2)", "ValueError", "n must be a non-negative integer"),
    ("math.comb(1, -2)", "ValueError", "k must be a non-negative integer"),
    ("math.fsum([math.inf, -math.inf])", "ValueError", "-inf + inf in fsum"),
    ("math.fsum([1e308, 1e308])", "OverflowError", "intermediate overflow in fsum"),
    (
        "math.dist([1], [1, 2])",
        "ValueError",
        "both points must have the same number of dimensions",
    ),
    ("math.sumprod([1, 2], [3])", "ValueError", "Inputs are not the same length"),
    ("math.isclose(1, 1, rel_tol=-1)", "ValueError", "tolerances must be non-negative"),
    ("math.nextafter(1, 2, steps=-1)", "ValueError", "steps must be a non-negative integer"),
    (
        "math.nextafter(1, 2, steps=1.5)",
        "TypeError",
        "'float' object cannot be interpreted as an integer",
    ),
    ("math.sqrt(10**400)", "OverflowError", "int too large to convert to float"),
    ("math.factorial(1.0)", "TypeError", "'float' object cannot be interpreted as an integer"),
    ("math.gcd(1.5)", "TypeError", "'float' object cannot be interpreted as an integer"),
    ("math.sqrt('4')", "TypeError", "must be real number, not str"),
    # arity and keyword wording, as Monty's own argument layer reports it
    ("math.sqrt()", "TypeError", "math.sqrt() takes exactly one argument (0 given)"),
    ("math.sqrt(1, 2)", "TypeError", "math.sqrt() takes exactly one argument (2 given)"),
    ("math.pow(1)", "TypeError", "math.pow expected 2 arguments, got 1"),
    ("math.log()", "TypeError", "log expected at least 1 argument, got 0"),
    ("math.log(1, 2, 3)", "TypeError", "log expected at most 2 arguments, got 3"),
    ("math.hypot(x=1)", "TypeError", "math.hypot() takes no keyword arguments"),
    ("math.dist([1])", "TypeError", "dist expected 2 arguments, got 1"),
    ("math.fma(1, 2)", "TypeError", "fma expected 3 arguments, got 2"),
    ("math.isclose(1)", "TypeError", "isclose() missing required argument 'b' (pos 2)"),
    (
        "math.nextafter(1)",
        "TypeError",
        "nextafter() takes exactly 2 positional arguments (1 given)",
    ),
    ("math.prod()", "TypeError", "prod() takes exactly 1 positional argument (0 given)"),
    # keyword rejection outranks the arity count and every value conversion
    ("math.fsum(seq=[])", "TypeError", "math.fsum() takes no keyword arguments"),
    ("math.dist(p=[], q=[])", "TypeError", "math.dist() takes no keyword arguments"),
    ("math.sumprod(p=[], q=[])", "TypeError", "math.sumprod() takes no keyword arguments"),
    ("math.fma(x=1, y=2, z=3)", "TypeError", "math.fma() takes no keyword arguments"),
    ("math.fma('bad', 2, 3, x=1)", "TypeError", "math.fma() takes no keyword arguments"),
    ("math.prod([], 2)", "TypeError", "prod() takes exactly 1 positional argument (2 given)"),
    (
        "math.prod(iterable=[])",
        "TypeError",
        "prod() takes exactly 1 positional argument (0 given)",
    ),
    ("math.prod([], bogus=1)", "TypeError", "prod() got an unexpected keyword argument 'bogus'"),
    ("math.prod([], 2, bogus=1)", "TypeError", "prod() takes at most 2 arguments (3 given)"),
    ("math.prod([], start=1, bogus=1)", "TypeError", "prod() takes at most 2 arguments (3 given)"),
    (
        "math.nextafter(1.0, 2.0, x=1.0)",
        "TypeError",
        "nextafter() got an unexpected keyword argument 'x'",
    ),
    (
        "math.nextafter(1.0, 2.0, 3, steps=1)",
        "TypeError",
        "nextafter() takes at most 3 arguments (4 given)",
    ),
    (
        "math.nextafter(1.0, 2.0, steps=1, bogus=1)",
        "TypeError",
        "nextafter() takes at most 3 arguments (4 given)",
    ),
    # `__float__`/`__index__` are not consulted outside floor and ceil
    (
        "class F:\n    def __float__(self):\n        return 2.5\nmath.sqrt(F())",
        "TypeError",
        "must be real number, not F",
    ),
]

#: Values that must equal CPython 3.14's, pinned as literals.
MATH_PINNED = [
    ("math.tau", "6.283185307179586"),
    ("math.hypot()", "0.0"),
    ("math.ulp(0.0)", "5e-324"),
    ("math.nextafter(0.0, -1.0)", "-5e-324"),
    ("math.degrees(math.pi)", "180.0"),
]


def test_every_monty_math_name_resolves(monty_run: RunMonty) -> None:
    for name in MATH_FUNCTIONS + MATH_CONSTANTS:
        monty_run(f"import math\nmath.{name}")


def _host_value(snippet: str) -> object:
    """The same snippet on the host interpreter, which is the oracle for every value."""
    namespace: dict[str, object] = {}
    exec("import decimal, math", namespace)
    lines = snippet.splitlines()
    exec("\n".join(lines[:-1]), namespace)
    return eval(lines[-1], namespace)


@pytest.mark.parametrize("snippet", MATH_VALUES)
def test_math_results_match_the_reference(monty_run: RunMonty, snippet: str) -> None:
    assert repr(monty_run(f"import math, decimal\n{snippet}")) == repr(_host_value(snippet))


@pytest.mark.parametrize(("snippet", "exc_type", "message"), MATH_ERRORS)
def test_math_errors_and_refusals(
    monty_run: RunMonty, snippet: str, exc_type: str, message: str
) -> None:
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run(f"import math\n{snippet}")
    error = caught.value.exception()
    assert type(error).__name__ == exc_type
    assert str(error) == message


@pytest.mark.parametrize(("snippet", "expected"), MATH_PINNED)
def test_math_pinned_values(monty_run: RunMonty, snippet: str, expected: str) -> None:
    assert str(monty_run(f"import math\n{snippet}")) == expected


def test_math_floor_of_a_huge_int_is_exact(monty_run: RunMonty) -> None:
    assert monty_run("import math\nmath.floor(10**400) == 10**400") is True


def test_math_lcm_and_gcd_take_any_number_of_arguments(monty_run: RunMonty) -> None:
    assert monty_run("import math\nmath.gcd(), math.lcm()") == (0, 1)
    assert monty_run("import math\nmath.gcd(12, 8, 6), math.lcm(2, 3, 4)") == (2, 12)


# ======================================================================================
# decimal
# ======================================================================================

DECIMAL_VALUES = [
    "str(decimal.Decimal('0.1') + decimal.Decimal('0.2'))",
    "str(decimal.Decimal(1) / decimal.Decimal(3))",
    "str(decimal.Decimal(1) / decimal.Decimal(7))",
    "str(decimal.Decimal('-5') // decimal.Decimal('3'))",
    "str(decimal.Decimal('-5') % decimal.Decimal('3'))",
    "repr(decimal.Decimal('1234567890') / decimal.Decimal(7))",
    "str(decimal.Decimal('1E+3') + decimal.Decimal('1E-3'))",
    "str(decimal.Decimal('2') ** 10)",
    "str(decimal.Decimal('2.5').sqrt())",
    "str(decimal.Decimal('1.500').normalize())",
    "str(decimal.Decimal('123.456').to_integral_value())",
    "str(decimal.Decimal('123.456').to_integral_exact())",
    "str(decimal.Decimal('2.675').quantize(decimal.Decimal('0.01')))",
    "str(decimal.Decimal('1.5').quantize(decimal.Decimal('1.00')))",
    "str(round(decimal.Decimal('2.675'), 2))",
    "str(decimal.Decimal('7').compare_total(decimal.Decimal('7.0')))",
    "str(decimal.Decimal('7').compare_total_mag(decimal.Decimal('-7')))",
    "decimal.Decimal('1') == decimal.Decimal('1.0')",
    "decimal.Decimal('-0') < decimal.Decimal('0')",
    "str(decimal.Decimal('1.5').as_integer_ratio())",
    "str(decimal.Decimal('100').adjusted())",
    "decimal.Decimal('1').is_zero(), decimal.Decimal('-0').is_signed()",
    "decimal.Decimal('-1E-10').number_class()",
    "str(decimal.Decimal('1.2').scaleb(3))",
    "str(decimal.Decimal('12').shift(2))",
    "str(decimal.Decimal('-1').min(decimal.Decimal('-2')))",
    "str(decimal.Decimal('1').min(decimal.Decimal('1.000')))",
    "str(decimal.Decimal('1E+30'))",
    "str(decimal.Decimal('-0'))",
    "format(decimal.Decimal('1234.5678'), ',.2f')",
    "format(decimal.Decimal('1.5'), '.3f')",
    "format(decimal.Decimal('0.5'), '%')",
    "format(decimal.Decimal('1.5'), '.2')",
    "format(decimal.Decimal('1E-30'), 'g')",
    "format(decimal.Decimal('3'), '.4g')",
    "format(decimal.Decimal('1e5'))",
    # a context sets the precision the arithmetic rounds to
    "with decimal.localcontext() as ctx:\n"
    "    ctx.prec = 3\n"
    "    x = str(decimal.Decimal(1) / decimal.Decimal(3))\n"
    "x",
    "decimal.Decimal('1234567890123456789') == 1234567890123456789",
    "hash(decimal.Decimal('1.5')) == hash(1.5), hash(decimal.Decimal(2)) == hash(2)",
    "decimal.Decimal.from_float(0.5)",
    "str(decimal.Decimal((1, (1, 2, 3), -2)))",
    "str(decimal.Decimal('1_000')), str(decimal.Decimal(' -1.5 '))",
    # the correctly rounded transcendentals, which follow `_decimal`'s kernels
    "str(decimal.Decimal(1).exp())",
    "str(decimal.Decimal(2).ln())",
    "str(decimal.Decimal('1e-5').ln())",
    "str(decimal.Decimal(2).log10())",
    "str(decimal.Decimal('0.15').logb())",
    "str(decimal.Decimal('10').logb())",
    "str(decimal.Decimal(-1).exp())",
    # `**` covers an integral exponent, a fractional one and a negative one
    "str(decimal.Decimal(1.1) ** 3)",
    "str(decimal.Decimal('1.1') ** decimal.Decimal('2.5'))",
    "str(decimal.Decimal('2') ** decimal.Decimal('-3'))",
    "str(decimal.Decimal('2') ** 0)",
    # the logical, rotate and next-value family
    "str(decimal.Decimal('1').logical_and(decimal.Decimal('1')))",
    "str(decimal.Decimal('1').logical_or(decimal.Decimal('0')))",
    "str(decimal.Decimal('1').logical_invert())",
    "str(decimal.Decimal('101').rotate(-2))",
    "str(decimal.Decimal('123456789').rotate(2))",
    "str(decimal.Decimal(1).next_plus())",
    "str(decimal.Decimal(1).next_minus())",
    "str(decimal.Decimal(1).next_toward(decimal.Decimal(10)))",
    "str(decimal.Decimal('-1.5').copy_negate())",
    "str(decimal.Decimal('1').max_mag(decimal.Decimal('-2')))",
    "decimal.Decimal(1).same_quantum(decimal.Decimal('1.0'))",
    "decimal.Decimal(1).is_canonical()",
    # format specs: alternate, fill, grouping, `z`, `n` and a long fraction
    "format(decimal.Decimal('1234.5'), '#.1f')",
    "format(decimal.Decimal('1'), '#.0f')",
    "format(decimal.Decimal('-1234.5678'), '_>14,.2f')",
    "format(decimal.Decimal('0.00001234'), '.3e')",
    "format(decimal.Decimal('0.125'), '.1%')",
    "format(decimal.Decimal('1234.5678'), 'n')",
    "format(decimal.Decimal('-0.5'), 'z.2f')",
    "format(decimal.Decimal('1'), '.10f')",
    "format(decimal.Decimal('1E+20'), '.0f')",
    "repr(decimal.Context(prec=5))",
]

DECIMAL_PINNED = [
    ("str(decimal.Decimal('1') / decimal.Decimal('3'))", "0.3333333333333333333333333333"),
    ("str(decimal.Decimal(1) / decimal.Decimal(7))", "0.1428571428571428571428571429"),
    ("str(decimal.Decimal('2.5').sqrt())", "1.581138830084189665999446772"),
    ("str(decimal.Decimal('0.1') + decimal.Decimal('0.2'))", "0.3"),
    ("str(decimal.Decimal('1E+3'))", "1E+3"),
    ("str(decimal.Decimal.from_number(3))", "3"),
    ("str(decimal.Decimal('-0'))", "-0"),
]

DECIMAL_ERRORS = [
    # a modulo power with a negative exponent has no inverse in the ring
    (
        "decimal.Decimal.__pow__(decimal.Decimal(3), decimal.Decimal(-5), decimal.Decimal(7))",
        "InvalidOperation",
        "[<class 'decimal.InvalidOperation'>]",
    ),
    # `logical_xor` needs logical operands, so 2 is refused
    (
        "decimal.Decimal('1').logical_xor(decimal.Decimal('2'))",
        "InvalidOperation",
        "[<class 'decimal.InvalidOperation'>]",
    ),
    # the trapped signal names the class; only the message carries the condition's own name
    ("decimal.Decimal('abc')", "InvalidOperation", "[<class 'decimal.ConversionSyntax'>]"),
    ("decimal.Decimal('')", "InvalidOperation", "[<class 'decimal.ConversionSyntax'>]"),
    ("decimal.Decimal(None)", "TypeError", "conversion from NoneType to Decimal is not supported"),
    ("decimal.Decimal([1])", "ValueError", "argument must be a sequence of length 3"),
    (
        "decimal.Decimal((2, (1,), 0))",
        "ValueError",
        "sign must be an integer with the value 0 or 1",
    ),
    (
        "decimal.Decimal(1) / decimal.Decimal(0)",
        "DivisionByZero",
        "[<class 'decimal.DivisionByZero'>]",
    ),
    (
        "decimal.Decimal(0) / decimal.Decimal(0)",
        "InvalidOperation",
        "[<class 'decimal.DivisionUndefined'>]",
    ),
    (
        "decimal.Decimal(1) % decimal.Decimal(0)",
        "InvalidOperation",
        "[<class 'decimal.InvalidOperation'>]",
    ),
    ("decimal.Decimal('-1').sqrt()", "InvalidOperation", "[<class 'decimal.InvalidOperation'>]"),
    (
        "decimal.Decimal('1') + 0.5",
        "TypeError",
        "unsupported operand type(s) for +: 'decimal.Decimal' and 'float'",
    ),
    (
        "decimal.Decimal('1').quantize('x')",
        "TypeError",
        "conversion from str to Decimal is not supported",
    ),
    ("decimal.Decimal('NaN').is_snan(), decimal.Decimal('sNaN').is_snan()", None, None),
]


@pytest.mark.parametrize("snippet", DECIMAL_VALUES)
def test_decimal_results_match_the_reference(monty_run: RunMonty, snippet: str) -> None:
    assert repr(monty_run(f"import decimal\n{snippet}")) == repr(_host_value(snippet))


@pytest.mark.parametrize(("snippet", "expected"), DECIMAL_PINNED)
def test_decimal_pinned_values(monty_run: RunMonty, snippet: str, expected: str) -> None:
    assert monty_run(f"import decimal\n{snippet}") == expected


@pytest.mark.parametrize(("snippet", "exc_type", "message"), DECIMAL_ERRORS)
def test_decimal_errors(
    monty_run: RunMonty, snippet: str, exc_type: str | None, message: str | None
) -> None:
    if exc_type is None:
        assert monty_run(f"import decimal\n{snippet}") == (False, True)
        return
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run(f"import decimal\n{snippet}")
    error = caught.value.exception()
    assert type(error).__name__ == exc_type
    assert str(error) == message


def test_decimal_coefficient_limit_is_4300_digits(monty_run: RunMonty) -> None:
    """``docs/limitations/decimal.md``: a coefficient past 4300 digits raises ``ValueError``."""
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import decimal\ndecimal.Decimal('1' * 4301)")
    error = caught.value.exception()
    assert type(error).__name__ == "ValueError"
    assert str(error) == (
        "Exceeds the limit (4300 digits) for a Decimal coefficient: value has 4301 digits"
    )


def test_decimal_signal_messages_name_the_condition(monty_run: RunMonty) -> None:
    """A trapped signal carries ``[<class 'decimal.X'>]`` as its string, as ``_decimal`` does."""
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run(
            "import decimal\n"
            "with decimal.localcontext() as ctx:\n"
            "    ctx.traps[decimal.Inexact] = True\n"
            "    decimal.Decimal(1) / 3"
        )
    assert str(caught.value.exception()) == "[<class 'decimal.Inexact'>]"


def test_decimal_context_mappings_are_fresh_views(monty_run: RunMonty) -> None:
    """``ctx.flags`` is a new mapping per access; ``keys()`` is a list of conditions."""
    assert monty_run(
        "import decimal\n"
        "ctx = decimal.getcontext()\n"
        "ctx.flags is ctx.flags, type(ctx.flags).__name__, isinstance(ctx.flags.keys(), list)"
    ) == (False, "SignalDict", True)


def test_decimal_flags_record_conditions(monty_run: RunMonty) -> None:
    assert monty_run(
        "import decimal\n"
        "ctx = decimal.getcontext()\n"
        "ctx.clear_flags()\n"
        "decimal.Decimal(1) / 3\n"
        "ctx.flags[decimal.Inexact], ctx.flags[decimal.Rounded]"
    ) == (True, True)


def test_decimal_localcontext_restores_the_current_context(monty_run: RunMonty) -> None:
    assert monty_run(
        "import decimal\n"
        "with decimal.localcontext() as ctx:\n"
        "    ctx.prec = 3\n"
        "    inner = decimal.getcontext().prec\n"
        "decimal.getcontext().prec, inner"
    ) == (28, 3)


def test_decimal_setcontext_replaces_the_current_context(monty_run: RunMonty) -> None:
    assert (
        monty_run(
            "import decimal\n"
            "ctx = decimal.Context(prec=5)\n"
            "decimal.setcontext(ctx)\n"
            "decimal.getcontext().prec"
        )
        == 5
    )


def test_decimal_as_tuple_exposes_the_three_fields(monty_run: RunMonty) -> None:
    """``docs/limitations/decimal.md``: ``as_tuple()`` returns a plain tuple subclass."""
    assert monty_run(
        "import decimal\nt = decimal.Decimal('1.23').as_tuple()\nt.sign, t.digits, t.exponent"
    ) == (0, (1, 2, 3), -2)


def test_decimal_is_named_qualified_in_messages_but_bare_in_name(monty_run: RunMonty) -> None:
    """``tp_name`` is ``decimal.Decimal`` (messages, ``repr``); ``__name__`` strips the module."""
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import decimal\ndecimal.Decimal('1') + 0.5")
    assert (
        str(caught.value.exception())
        == "unsupported operand type(s) for +: 'decimal.Decimal' and 'float'"
    )
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import decimal\ndecimal.Decimal('1') < 'a'")
    assert (
        str(caught.value.exception())
        == "'<' not supported between instances of 'decimal.Decimal' and 'str'"
    )
    assert monty_run("import decimal\ndecimal.Decimal.__name__") == "Decimal"
    assert monty_run("import decimal\ntype(decimal.Decimal(1)).__name__") == "Decimal"
    assert monty_run("import decimal\nrepr(decimal.Decimal)") == "<class 'decimal.Decimal'>"


def test_decimal_format_rejects_a_non_str_spec(monty_run: RunMonty) -> None:
    """A direct ``__format__`` call validates its spec itself; ``format()`` is core's to check."""
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import decimal\ndecimal.Decimal('1.5').__format__(1)")
    error = caught.value.exception()
    assert type(error).__name__ == "TypeError"
    assert str(error) == "__format__() argument 1 must be str, not int"


def test_decimal_context_fields_are_getset_descriptors(monty_run: RunMonty) -> None:
    """``Context.prec`` and friends are writable getset descriptors, not sandbox properties."""
    assert monty_run(
        "import decimal\n"
        "from decimal import ROUND_DOWN, Context\n"
        "prec = Context.prec\n"
        "type(prec).__name__, prec.__objclass__ is Context, repr(prec)"
    ) == ("getset_descriptor", True, "<attribute 'prec' of 'decimal.Context' objects>")
    assert monty_run(
        "import decimal\n"
        "from decimal import Context\n"
        "Context.prec.__qualname__, Context.prec.__doc__"
    ) == ("Context.prec", None)
    assert monty_run(
        "import decimal\n"
        "from decimal import ROUND_DOWN, Context\n"
        "ctx = Context()\n"
        "for name, value in [('prec', 8), ('rounding', ROUND_DOWN), ('Emin', -10),\n"
        "                    ('Emax', 10), ('capitals', 0), ('clamp', 1)]:\n"
        "    descriptor = getattr(Context, name)\n"
        "    descriptor.__set__(ctx, value)\n"
        "    assert descriptor.__get__(ctx) == value\n"
        "    assert getattr(ctx, name) == value\n"
        "ctx.prec, ctx.rounding, ctx.Emin, ctx.Emax, ctx.capitals, ctx.clamp"
    ) == (8, "ROUND_DOWN", -10, 10, 0, 1)
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import decimal\ndecimal.Context.prec.__set__(1, [])")
    error = caught.value.exception()
    assert type(error).__name__ == "TypeError"
    assert (
        str(error)
        == "descriptor 'prec' for 'decimal.Context' objects doesn't apply to a 'int' object"
    )
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import decimal\nctx = decimal.Context()\ndel ctx.prec")
    assert str(caught.value.exception()) == "context attributes cannot be deleted"
    # `flags`/`traps` are instance-only in CPython, so the class does not answer them
    for name in ("flags", "traps"):
        assert monty_run(
            "import decimal\n"
            f"ctx = decimal.Context()\n"
            f"hasattr(decimal.Context, {name!r}), hasattr(ctx, {name!r})"
        ) == (False, True)


def test_decimal_format_checks_its_override(monty_run: RunMonty) -> None:
    """``__format__(spec, override)`` requires a dict and ignores its keys."""
    assert monty_run("import decimal\nformat(decimal.Decimal('1.5'), '.2f')") == "1.50"


def test_decimal_transcendentals_match_the_reference(monty_run: RunMonty) -> None:
    """The correctly rounded kernels answer the reference's own digits."""
    assert monty_run("import decimal\nstr(decimal.Decimal(1).exp())") == (
        "2.718281828459045235360287471"
    )
    assert monty_run("import decimal\nstr(decimal.Decimal(1).ln())") == "0"
    assert monty_run("import decimal\nstr(decimal.Decimal(10).log10())") == "1"
    assert monty_run("import decimal\nstr(decimal.Decimal(8).logb())") == "0"
    assert (
        monty_run("import decimal\nstr(decimal.Decimal(2) ** 100)")
        == "1.267650600228229401496703205E+30"
    )


# ======================================================================================
# random
# ======================================================================================

RANDOM_STREAMS = [
    (
        "random.seed(0); [random.random() for _ in range(3)]",
        [0.8444218515250481, 0.7579544029403025, 0.420571580830845],
    ),
    ("random.seed(42); [random.randint(1, 100) for _ in range(3)]", [82, 15, 4]),
    (
        "random.seed(3); [random.getrandbits(k) for k in (1, 5, 32, 33)]",
        [0, 18, 2337446730, 560161641],
    ),
    ("random.seed(5); random.sample(list(range(20)), 3)", [19, 8, 11]),
    ("random.seed('abc'); round(random.random(), 12)", 0.772024631416),
    ("random.seed(1.5); round(random.random(), 12)", 0.551763726942),
    ("r = random.Random(99); round(r.random(), 12)", 0.403978074944),
]


def test_random_streams_match_cpython(monty_run: RunMonty) -> None:
    for snippet, expected in RANDOM_STREAMS:
        code = "import random\n" + snippet.replace("; ", "\n")
        assert monty_run(code) == expected


def test_random_instance_version_and_hidden_attributes(monty_run: RunMonty) -> None:
    """``random.Random.VERSION`` on the class is an ``AttributeError``; on an instance it is 3."""
    assert monty_run("import random\nrandom.Random(1).VERSION") == 3
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import random\nrandom.Random.VERSION")
    assert type(caught.value.exception()).__name__ == "AttributeError"
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import random\nrandom.Random(1).gauss_next")
    assert "gauss_next" in str(caught.value.exception())


def test_random_bounds_use_cpython_messages(monty_run: RunMonty) -> None:
    for snippet, exc_type, message in [
        ("random.getrandbits(-1)", "ValueError", "number of bits must be non-negative"),
        ("random.getrandbits(2**70)", "OverflowError", "Python int too large for C uint64_t"),
        ("random.randbytes(-1)", "ValueError", "number of bytes must be non-negative"),
        ("random.randbytes(2**61)", "OverflowError", "Python int too large for C uint64_t"),
    ]:
        with pytest.raises(MontyRuntimeError) as caught:
            monty_run(f"import random\nrandom.seed(1)\n{snippet}")
        assert type(caught.value.exception()).__name__ == exc_type
        assert str(caught.value.exception()) == message
    # `randint` bounds are limited to a signed 64-bit integer, unlike `randrange`
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import random\nrandom.seed(1)\nrandom.randint(1, 2**63)")
    assert type(caught.value.exception()).__name__ == "OverflowError"
    assert str(caught.value.exception()) == "Python int too large to convert to C ssize_t"
    assert monty_run("import random\nrandom.seed(1)\nrandom.randrange(2**200) < 2**200") is True


def test_random_seed_types_and_messages(monty_run: RunMonty) -> None:
    message = "The only supported seed types are:\nNone, int, float, str, bytes, and bytearray."
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import random\nrandom.seed(object())")
    assert str(caught.value.exception()) == message
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import random\nrandom.seed(bytearray(b'a'), 1)")
    assert type(caught.value.exception()).__name__ == "TypeError"


def test_random_seed_nan_starts_from_zero(monty_run: RunMonty) -> None:
    """``docs/limitations/random.md``: ``seed(float('nan'))`` seeds from 0."""
    assert (
        monty_run("import random\nrandom.seed(float('nan'))\nround(random.random(), 12)")
        == 0.844421851525
    )


def test_random_sample_accepts_only_sequences(monty_run: RunMonty) -> None:
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import random\nrandom.seed(1)\nrandom.sample({1, 2, 3}, 1)")
    assert type(caught.value.exception()).__name__ == "TypeError"
    assert monty_run("import random\nrandom.seed(1)\nlen(random.sample('abcd', 2))") == 2


def test_random_state_round_trip(monty_run: RunMonty) -> None:
    assert monty_run(
        "import random\n"
        "random.seed(101)\n"
        "state = random.getstate()\n"
        "first = random.random()\n"
        "random.setstate(state)\n"
        "first == random.random(), len(state[1])"
    ) == (True, 625)


def test_random_setstate_rejects_unknown_versions(monty_run: RunMonty) -> None:
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import random\nrandom.setstate((9, (0,) * 625, None))")
    assert type(caught.value.exception()).__name__ == "ValueError"


def test_random_distributions_match_cpython(monty_run: RunMonty) -> None:
    """Every draw below is CPython 3.14's value for the same seed."""
    assert monty_run(
        "import random\n[random.Random(s).binomialvariate(20, 0.3) for s in (1, 2, 3)]"
    ) == [8, 6, 5]
    assert monty_run("import random\nrandom.Random(1).binomialvariate(1, 0.5) in (0, 1)") is True
    assert monty_run("import random\nrandom.Random(1).binomialvariate(5, 0)") == 0
    assert monty_run("import random\nrandom.Random(1).binomialvariate(5, 1)") == 5
    assert monty_run("import random\nrandom.Random(4).choices('abc', weights=[1, 2, 3], k=4)") == [
        "b",
        "a",
        "b",
        "a",
    ]
    assert monty_run(
        "import random\nrandom.Random(0).sample(['red', 'blue'], 2, counts=[2**40, 2**40])"
    ) == ["blue", "red"]


def test_random_reads_a_length_twice_like_cpython(monty_run: RunMonty) -> None:
    """``choice`` reads ``len()`` twice, so a user class can answer differently each time."""
    assert (
        monty_run(
            "import random\n"
            "class ChangingLength:\n"
            "    def __init__(self, next_length):\n"
            "        self.calls = 0\n"
            "        self.next_length = next_length\n"
            "    def __len__(self):\n"
            "        self.calls += 1\n"
            "        if self.calls == 1:\n"
            "            return 1\n"
            "        if self.next_length is None:\n"
            "            raise ValueError('second length failed')\n"
            "        return self.next_length\n"
            "    def __getitem__(self, index):\n"
            "        return index\n"
            "random.Random(0).choice(ChangingLength(2))"
        )
        == 1
    )


def test_random_error_messages_name_the_reference(monty_run: RunMonty) -> None:
    cases = [
        ("random.randrange(0)", "ValueError", "empty range for randrange()"),
        ("random.randrange(5, 5)", "ValueError", "empty range in randrange(5, 5)"),
        ("random.randrange(0, 10, 0)", "ValueError", "zero step for randrange()"),
        ("random.randrange(10, 0, 2)", "ValueError", "empty range in randrange(10, 0, 2)"),
        ("random.randrange(10, None, 2)", "TypeError", "Missing a non-None stop argument"),
        ("random.randint(5, 1)", "ValueError", "empty range in randint(5, 1)"),
        ("random.choice([])", "IndexError", "Cannot choose from an empty sequence"),
        ("random.choice(5)", "TypeError", "object of type 'int' has no len()"),
        (
            "random.shuffle((1, 2, 3))",
            "TypeError",
            "'tuple' object does not support item assignment",
        ),
        ("random.sample([1, 2], 3)", "ValueError", "Sample larger than population or is negative"),
        (
            "random.sample([1, 2], counts=[1], k=1)",
            "ValueError",
            "The number of counts does not match the population",
        ),
        ("random.sample([1, 2], counts=[1.5, 2], k=1)", "TypeError", "Counts must be integers"),
        (
            "random.choices([1, 2], weights=[1])",
            "ValueError",
            "The number of weights does not match the population",
        ),
        (
            "random.choices([1, 2], weights=[0, 0])",
            "ValueError",
            "Total of weights must be greater than zero",
        ),
        (
            "random.choices([1, 2], weights=[1, float('inf')])",
            "ValueError",
            "Total of weights must be finite",
        ),
        (
            "random.choices([1, 2], weights=[1, 1], cum_weights=[1, 2])",
            "TypeError",
            "Cannot specify both weights and cumulative weights",
        ),
        (
            "random.getrandbits(k=1)",
            "TypeError",
            "Random.getrandbits() takes no keyword arguments",
        ),
        (
            "random.gauss(unknown=1)",
            "TypeError",
            "Random.gauss() got an unexpected keyword argument 'unknown'",
        ),
        ("random.setstate(1)", "TypeError", "'int' object is not subscriptable"),
        (
            "random.setstate((1, (), None))",
            "ValueError",
            "state with version 1 passed to Random.setstate() of version 3",
        ),
        ("random.setstate((3,))", "ValueError", "not enough values to unpack (expected 3, got 1)"),
        ("random.setstate((3, [1] * 625, None))", "TypeError", "state vector must be a tuple"),
        ("random.setstate((3, (1, 2), None))", "ValueError", "state vector is the wrong size"),
        (
            "random.setstate((3, (-1,) * 624 + (0,), None))",
            "OverflowError",
            "can't convert negative value to unsigned int",
        ),
        ("random.setstate((3, ('a',) * 624 + (0,), None))", "TypeError", "an integer is required"),
        ("random.setstate((3, (1,) * 624 + (700,), None))", "ValueError", "invalid state"),
        (
            "random.setstate((3, (1,) * 624 + ('x',), None))",
            "TypeError",
            "'str' object cannot be interpreted as an integer",
        ),
        (
            "random.setstate((3, (2**70,) * 624 + (0,), None))",
            "OverflowError",
            "Python int too large to convert to C unsigned long",
        ),
    ]
    for call, exc_type, message in cases:
        with pytest.raises(MontyRuntimeError) as caught:
            monty_run(f"import random\nrandom.seed(1)\n{call}")
        error = caught.value.exception()
        assert type(error).__name__ == exc_type, call
        assert str(error) == message, call


# ======================================================================================
# statistics
# ======================================================================================

#: Exactly the names ``docs/limitations/statistics.md`` says Monty provides.
STATISTICS_AVAILABLE = [
    "mean",
    "fmean",
    "median",
    "median_low",
    "median_high",
    "mode",
    "multimode",
    "pstdev",
    "pvariance",
    "stdev",
    "variance",
    "quantiles",
    "StatisticsError",
]

#: ``docs/limitations/statistics.md``: not provided at all.
STATISTICS_MISSING = [
    "NormalDist",
    "kde",
    "kde_random",
    "geometric_mean",
    "harmonic_mean",
    "median_grouped",
    "covariance",
    "correlation",
    "linear_regression",
]

STATISTICS_VALUES = [
    ("statistics.mean([1, 2, 3]), statistics.mean([1, 2])", (2, 1.5)),
    ("statistics.fmean([1, 2, 3])", 2.0),
    ("statistics.median([3, 1, 2]), statistics.median([1, 2])", (2, 1.5)),
    ("statistics.median_low([1, 2, 3]), statistics.median_high([1, 2, 3])", (2, 2)),
    ("statistics.mode(['a', 'b', 'b']), statistics.multimode('aab')", ("b", ["a"])),
    ("statistics.variance([1, 2, 3, 4]), statistics.pvariance([1, 2, 3, 4])", (5 / 3, 1.25)),
    (
        "round(statistics.stdev([1, 2, 3, 4]), 9), round(statistics.pstdev([1, 2, 3, 4]), 9)",
        (1.290994449, 1.118033989),
    ),
    ("statistics.quantiles([1, 2, 3, 4])", [1.25, 2.5, 3.75]),
    ("statistics.quantiles([1, 2, 3, 4], n=3, method='inclusive')", [2.0, 3.0]),
    ("statistics.quantiles([1])", [1, 1, 1]),
    ("statistics.mean([True, False])", 0.5),
    ("statistics.multimode([])", []),
    # the exact ratio sum: `mean([0.1, 0.2, 0.3])` is exactly 0.2, not `fsum(...) / 3`
    ("statistics.mean([0.1, 0.2, 0.3])", 0.2),
    ("statistics.mean([0.1] * 10)", 0.1),
    ("statistics.mean([1e100, 1.0, -1e100])", 0.3333333333333333),
    ("statistics.mean([1e308, 1e308])", 1e308),
    ("statistics.mean([1.0, float('inf')])", float("inf")),
    ("statistics.mean([1.0, -float('inf')])", float("-inf")),
    ("statistics.mean([float('inf'), float('inf')])", float("inf")),
    ("type(statistics.mean([1, 2, 3])) is int", True),
    ("type(statistics.mean([1, 2])) is float", True),
    ("type(statistics.mean([1, 2.0, 3])) is float", True),
    ("statistics.mean([10**40, 10**40 + 2])", 10**40 + 1),
    ("statistics.variance([1.0, float('inf'), 2.0])", float("inf")),
    ("statistics.pvariance([1e8 + 0.1, 1e8 + 0.2, 1e8 + 0.3])", 0.00666666686534883),
    ("type(statistics.variance([1, 3])) is int, statistics.variance([1, 3])", (True, 2)),
    ("statistics.stdev([1.5, 2.5, 2.5, 2.75, 3.25, 4.75])", 1.0810874155219827),
    ("statistics.pstdev([5])", 0.0),
    ("statistics.stdev([1, 2, 3, 4], xbar=0)", 3.1622776601683795),
    ("statistics.variance([1, 2, 3, 4], xbar=2)", 2),
    ("statistics.pvariance([1, 3], 2)", 1),
    ("statistics.variance(iter([1, 2, 3, 4]), None) == statistics.variance([1, 2, 3, 4])", True),
    # `fmean` is the one float-only average, and it takes weights
    ("statistics.fmean([1, 2], weights=[1, 1])", 1.5),
    ("statistics.fmean([1, 2], weights=[0.5, 2])", 1.8),
    ("statistics.fmean([1, 2], [1, 1])", 1.5),
    # `quantiles` interpolates with the data's own operators
    (
        "statistics.quantiles([0.1, 0.2, 0.3, 0.4], n=3, method='inclusive')",
        [0.20000000000000004, 0.3],
    ),
    ("statistics.quantiles([7], n=3, method='bad')", [7, 7]),
    ("statistics.quantiles([1, 2], n=True)", []),
    ("statistics.quantiles(iter([4, 1, 3, 2]), n=4, method='inclusive')", [1.75, 2.5, 3.25]),
]


@pytest.mark.parametrize(("snippet", "expected"), STATISTICS_VALUES)
def test_statistics_results(monty_run: RunMonty, snippet: str, expected: object) -> None:
    assert monty_run(f"import statistics\n{snippet}") == expected


def test_statistics_surface_is_the_documented_one(monty_run: RunMonty) -> None:
    for name in STATISTICS_AVAILABLE:
        monty_run(f"import statistics\nstatistics.{name}")
    for name in STATISTICS_MISSING:
        with pytest.raises(MontyRuntimeError) as caught:
            monty_run(f"import statistics\nstatistics.{name}")
        assert "has no attribute" in str(caught.value.exception())


def test_statistics_refuses_decimal_and_fraction_data(monty_run: RunMonty) -> None:
    """``docs/limitations/statistics.md``: only ``int``/``float`` data is supported."""
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run(
            "import statistics, decimal\nstatistics.mean([decimal.Decimal(1), decimal.Decimal(2)])"
        )
    error = caught.value.exception()
    assert type(error).__name__ == "TypeError"
    assert str(error) == "can't convert type 'decimal.Decimal' to numerator/denominator"


def test_statistics_empty_data_messages(monty_run: RunMonty) -> None:
    cases = [
        ("statistics.mean([])", "mean requires at least one data point"),
        ("statistics.fmean([])", "fmean requires at least one data point"),
        ("statistics.median([])", "no median for empty data"),
        ("statistics.median_low([])", "no median for empty data"),
        ("statistics.mode([])", "no mode for empty data"),
        ("statistics.pvariance([])", "pvariance requires at least one data point"),
        ("statistics.variance([1])", "variance requires at least two data points"),
        ("statistics.variance([1], 1)", "variance requires at least two data points"),
        ("statistics.pstdev([])", "pstdev requires at least one data point"),
        ("statistics.stdev([1.5])", "stdev requires at least two data points"),
        ("statistics.quantiles([])", "must have at least one data point"),
        ("statistics.quantiles([1, 2, 3], n=0)", "n must be at least 1"),
        ("statistics.fmean([1, 2], weights=[1])", "data and weights must be the same length"),
        ("statistics.fmean([1, 2], weights=[0, 0])", "sum of weights must be non-zero"),
        ("statistics.fmean([1, 2], weights=[1, -1])", "sum of weights must be non-zero"),
    ]
    for call, message in cases:
        with pytest.raises(MontyRuntimeError) as caught:
            monty_run(f"import statistics\n{call}")
        assert str(caught.value.exception()) == message


def test_statistics_non_finite_and_argument_errors(monty_run: RunMonty) -> None:
    """``stdev`` refuses a non-finite sum of squares; ``pvariance`` propagates it."""
    nan_pvariance = "statistics.pvariance([float('nan'), 1.0])"
    assert monty_run(f"import statistics\n{nan_pvariance} != {nan_pvariance}") is True
    for call in (
        "statistics.stdev([1.0, float('inf')])",
        "statistics.pstdev([float('nan'), 1.0])",
    ):
        with pytest.raises(MontyRuntimeError) as caught:
            monty_run(f"import statistics\n{call}")
        error = caught.value.exception()
        assert type(error).__name__ == "ValueError"
        assert str(error) == "inf or nan encountered in data"
    message = "mean() takes 1 positional argument but 2 were given"
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import statistics\nstatistics.mean([1], [2])")
    assert str(caught.value.exception()) == message
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import statistics\nstatistics.mean([1], x=1)")
    assert str(caught.value.exception()) == "mean() got an unexpected keyword argument 'x'"
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run("import statistics\nstatistics.quantiles([1, 2, 3], method='linear')")
    assert str(caught.value.exception()) == "Unknown method: 'linear'"


# ======================================================================================
# sandbox hygiene
# ======================================================================================


def test_no_host_objects_reach_the_sandbox(monty_run: RunMonty) -> None:
    """Nothing host-side is reachable through the four modules' values."""
    assert monty_run(
        "import decimal, random\n"
        "d = decimal.Decimal('1.5')\n"
        "r = random.Random(1)\n"
        "type(d).__name__, type(r).__name__, type(decimal.getcontext()).__name__"
    ) == ("Decimal", "Random", "Context")
    # The reference names the module a snippet imports the class from (``decimal.Decimal``,
    # ``class__type_introspection``), not the file this port builds it in.
    assert monty_run("import decimal\nd = decimal.Decimal('1.5')\ntype(d).__module__") == "decimal"


def test_every_module_answers_with_sandbox_values(monty_run: RunMonty) -> None:
    """libm is a kernel, not a door: each module's answers are sandbox values, not host objects."""
    assert monty_run(
        "import math\n"
        "type(math.sqrt(2)) is float, type(math.inf) is float, type(math.factorial(10)) is int,"
        " type(math.gcd(4, 6)) is int"
    ) == (True, True, True, True)
    assert monty_run(
        "import decimal\n"
        "d = decimal.Decimal('1.5')\n"
        "type(d) is decimal.Decimal, isinstance(d, decimal.Decimal), d.__class__.__name__,"
        " hasattr(d, '_int'), hasattr(d, '_exp'), hasattr(d, '__dict__')"
    ) == (True, True, "Decimal", False, False, False)
    assert monty_run(
        "import random\n"
        "r = random.Random(3)\n"
        "type(r) is random.Random, isinstance(r, random.Random), hasattr(r, '_state'),"
        " hasattr(r, 'getstate')"
    ) == (True, True, False, True)
    assert monty_run(
        "import statistics\n"
        "type(statistics.mean([1.5, 2.5])).__name__,"
        " type(statistics.variance([1, 2, 3])).__name__,"
        " [type(value).__name__ for value in statistics.quantiles([1, 2, 3, 4])]"
    ) == ("float", "int", ["float", "float", "float"])
    assert (
        monty_run(
            "import decimal, math, random, statistics\n"
            "[(hasattr(m, '__dict__'), hasattr(m, '__loader__'), hasattr(m, '__spec__'),"
            " hasattr(m, '__file__'), hasattr(m, '__builtins__'))"
            " for m in (math, decimal, random, statistics)]"
        )
        == [(False,) * 5] * 4
    )


def test_importing_the_maths_seam_pulls_nothing_third_party() -> None:
    """The seam runs on a bare interpreter: only the stdlib and ``pymonty`` are imported."""
    import sys

    before = set(sys.modules)
    import importlib

    module = importlib.import_module("pymonty.rt.stdlib.maths")
    exported = [
        module.build_math,
        module.build_decimal,
        module.build_random,
        module.build_statistics,
    ]
    added = {
        name.split(".")[0] for name in set(sys.modules) - before if not name.startswith("pymonty")
    }
    third_party = {
        name for name in added if name not in sys.stdlib_module_names and not name.startswith("_")
    }
    assert third_party == set()
    assert len(exported) == 4


def test_decimal_quiet_nans_and_float_operations(monty_run: RunMonty) -> None:
    """An sNaN quiets through arithmetic and flags `InvalidOperation`."""
    assert monty_run(
        "import decimal\n"
        "with decimal.localcontext() as c:\n"
        "    c.traps[decimal.InvalidOperation] = False\n"
        "    c.clear_flags()\n"
        "    quiet = decimal.Decimal('sNaN') + decimal.Decimal(1)\n"
        "    quiet_nan = quiet.is_qnan()\n"
        "    invalid = c.flags[decimal.InvalidOperation]\n"
        "quiet_nan, invalid"
    ) == (True, True)
    assert monty_run(
        "import decimal\n"
        "with decimal.localcontext() as c:\n"
        "    c.clear_flags()\n"
        "    decimal.Decimal(1.5)\n"
        "    flagged = c.flags[decimal.FloatOperation]\n"
        "    equal = decimal.Decimal(1.5) == 1.5\n"
        "    ordering = c.flags[decimal.FloatOperation]\n"
        "flagged, equal, ordering"
    ) == (True, True, True)
    with pytest.raises(MontyRuntimeError) as caught:
        monty_run(
            "import decimal\n"
            "with decimal.localcontext() as c:\n"
            "    c.traps[decimal.FloatOperation] = True\n"
            "    decimal.Decimal(1.5) < 2.5"
        )
    assert type(caught.value.exception()).__name__ == "FloatOperation"


def test_decimal_and_random_state_is_per_session(pool: Monty) -> None:
    """A seed and a context in one session never reach the next."""
    with pool.checkout() as first:
        first.feed_run("import decimal, random\ndecimal.getcontext().prec = 3\nrandom.seed(5)")
        first_draw = first.feed_run("import random\nrandom.random()")
    with pool.checkout() as second:
        assert second.feed_run("import decimal\ndecimal.getcontext().prec") == 28
        assert second.feed_run("import random\nrandom.seed(5)\nrandom.random()") == first_draw
