"""Printf-style ``%`` formatting: the directives and every documented refusal.

The contract is ``docs/limitations/format.md`` in the reference repository plus the reference
case files ``str__percent_format.py`` and ``bytes__percent_format.py``. Monty keeps CPython's
*values* and replaces its wording (``format argument: %d requires a real number, not str``
where CPython says ``%d format: a real number is required, not str``), so each error is pinned
here with its exact message.
"""

from __future__ import annotations

import pytest
from conftest import RunMonty
from pymonty import MontyRuntimeError

CONVERSIONS = """
class Indexable:
    def __index__(self):
        return 7


class Shown:
    def __str__(self):
        return 'shown-str'

    def __repr__(self):
        return 'shown-repr'
"""


def error_of(monty_run: RunMonty, code: str) -> tuple[str, str]:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    return exc_info.value.exc_type, str(exc_info.value).split(": ", 1)[1]


def test_every_directive(monty_run: RunMonty):
    """Each conversion, and the flags, width and precision printf gives it."""
    code = (
        CONVERSIONS
        + """
cases = [
    ('%s', 'x'), ('%r', 'x'), ('%a', 'é'), ('%d', 3.9), ('%d', -3.9),
    ('%i', 5), ('%u', 5), ('%x', 255), ('%X', 255), ('%o', 8), ('%x', -255),
    ('%e', 1234.5), ('%E', 1234.5), ('%f', 3.14159), ('%F', float('inf')),
    ('%g', 1e-5), ('%g', 1000000.0), ('%G', 1e20), ('%c', 65), ('%c', 'é'),
    ('%c', Indexable()), ('%5d|', 3), ('%-5d|', 3), ('%05d', -3), ('%+d', 3),
    ('% d', 3), ('%.2d', 3), ('%08.3d', 5), ('%#x', 255), ('%#o', 8),
    ('%#X', 255), ('%05s', 'a'), ('%5.2s|', 'abcdef'), ('%.3r', 'abcdef'),
    ('%*d|', (5, 3)), ('%-*d|', (-5, 3)), ('%*.*f|', (8, 2, 3.14159)),
    ('%s', Shown()), ('%r', Shown()), ('%s', b'x'), ('%s', None), ('%s', True),
    ('%%', ()), ('%d%%', 5), ('abc', ()), ('%s', ((),)), ('%s', [1, 2]),
]
[template % args for template, args in cases]
"""
    )
    assert monty_run(code) == [
        "x",
        "'x'",
        "'\\xe9'",
        "3",
        "-3",
        "5",
        "5",
        "ff",
        "FF",
        "10",
        "-ff",
        "1.234500e+03",
        "1.234500E+03",
        "3.141590",
        "INF",
        "1e-05",
        "1e+06",
        "1E+20",
        "A",
        "é",
        "\x07",
        "    3|",
        "3    |",
        "-0003",
        "+3",
        " 3",
        "03",
        "00000005",
        "0xff",
        "0o10",
        "0XFF",
        "    a",
        "   ab|",
        "'ab",
        "    3|",
        "3    |",
        "    3.14|",
        "shown-str",
        "shown-repr",
        "b'x'",
        "None",
        "True",
        "%",
        "5%",
        "abc",
        "()",
        "[1, 2]",
    ]


def test_bytes_template(monty_run: RunMonty):
    """A bytes template renders bytes, and ``%s``/``%b`` hold the byte payload only."""
    code = (
        CONVERSIONS
        + """
(b'%s|%b|%d|%x|%c|%r' % (b'ab', b'cd', 5, 255, 65, 'é'), bytearray(b'%d') % 7)
"""
    )
    assert monty_run(code) == (b"ab|cd|5|ff|A|'\\xe9'", bytearray(b"7"))


def test_mapping_lookup(monty_run: RunMonty):
    assert monty_run("'%(a)s %(b)d' % {'a': 'x', 'b': 2.5}") == "x 2"
    assert monty_run("'%(a)5.1f|' % {'a': 3.14159}") == "  3.1|"
    assert monty_run("'%((a))s' % {'(a)': 1}") == "1"
    assert monty_run("'%s %(a)s' % {'a': 1}") == "{'a': 1} 1"
    # format.md: only dict, its collections subclasses, list, range and bytes are mappings.
    assert monty_run("'abc' % {'a': 1}") == "abc"


def test_argument_count_errors(monty_run: RunMonty):
    """The reference names how many arguments the template took, and how many it got."""
    assert error_of(monty_run, "'%s %s' % ('a',)") == (
        "TypeError",
        "not enough arguments for format string (got 1)",
    )
    assert error_of(monty_run, "'%s' % ()") == (
        "TypeError",
        "not enough arguments for format string (got 0)",
    )
    assert error_of(monty_run, "'abc' % 'x'") == (
        "TypeError",
        "not all arguments converted during string formatting (required 0, got 1)",
    )
    assert error_of(monty_run, "b'abc' % b'x'") == (
        "TypeError",
        "not all arguments converted during bytes formatting (required 0, got 1)",
    )
    assert error_of(monty_run, "'%%' % 5") == (
        "TypeError",
        "not all arguments converted during string formatting (required 0, got 1)",
    )


def test_directive_errors(monty_run: RunMonty):
    """A malformed directive is a ValueError positioned at the ``%`` it started from."""
    assert error_of(monty_run, "'%z' % 1") == ("ValueError", "unsupported format %z at position 0")
    assert error_of(monty_run, "'%b' % 5") == ("ValueError", "unsupported format %b at position 0")
    assert error_of(monty_run, "'%ll' % 1") == (
        "ValueError",
        "unsupported format %l at position 0",
    )
    assert error_of(monty_run, "'%hhd' % 5") == (
        "ValueError",
        "unsupported format %h at position 0",
    )
    assert error_of(monty_run, "'%' % ()") == ("ValueError", "stray % at position 0")
    assert error_of(monty_run, "'%s %' % 'a'") == ("ValueError", "stray % at position 3")
    assert error_of(monty_run, "'%5%' % 5") == (
        "ValueError",
        "stray % at position 0 or unexpected format character '%' at position 2",
    )
    assert error_of(monty_run, "'%é' % 1") == (
        "ValueError",
        "stray % at position 0 or unexpected format character 'é' (U+00E9) at position 1",
    )
    assert error_of(monty_run, "'%\\x1f' % 1") == (
        "ValueError",
        "stray % at position 0 or unexpected format character U+001F at position 1",
    )
    assert error_of(monty_run, "'%99999999999999999999d' % 1") == (
        "ValueError",
        "width too big at position 0",
    )
    assert error_of(monty_run, "'%.99999999999999999999d' % 1") == (
        "ValueError",
        "precision too big at position 0",
    )


def test_mapping_errors(monty_run: RunMonty):
    assert error_of(monty_run, "'%(a)s' % (1,)") == (
        "TypeError",
        "format requires a mapping, not tuple",
    )
    assert error_of(monty_run, "'%(a)s' % 'x'") == (
        "TypeError",
        "format requires a mapping, not str",
    )
    assert error_of(monty_run, "'%(a' % {'a': 1}") == (
        "ValueError",
        "stray % or incomplete format key at position 0",
    )
    assert error_of(monty_run, "'%(a)' % {'a': 1}") == ("ValueError", "stray % at position 0")
    assert error_of(monty_run, "'%(a)s %s' % {'a': 1}") == (
        "ValueError",
        "format requires a parenthesised mapping key at position 6",
    )
    assert error_of(monty_run, "'%(a)*s' % {'a': 1}") == (
        "ValueError",
        "* cannot be used with a parenthesised mapping key at position 0",
    )
    # reference: a key error's message is the key itself (dict__method_pop_missing_error).
    assert error_of(monty_run, "'%(a)s' % {'b': 1}") == ("KeyError", "a")
    assert error_of(monty_run, "'%(a)s' % [1]") == (
        "TypeError",
        "list indices must be integers or slices, not str",
    )


def test_operand_type_errors(monty_run: RunMonty):
    """A refused operand names the directive and the operand's type, under a prefix."""
    assert error_of(monty_run, "'%d' % 'x'") == (
        "TypeError",
        "format argument: %d requires a real number, not str",
    )
    assert error_of(monty_run, "'%x' % 3.5") == (
        "TypeError",
        "format argument: %x requires an integer, not float",
    )
    assert error_of(monty_run, "'%f' % None") == (
        "TypeError",
        "format argument: %f requires a real number, not NoneType",
    )
    assert error_of(monty_run, "'%c' % 'AB'") == (
        "TypeError",
        "format argument: %c requires an integer or a unicode character, not a string of length 2",
    )
    assert error_of(monty_run, "'%c' % 0x110000") == (
        "OverflowError",
        "format argument: %c argument not in range(0x110000)",
    )
    assert error_of(monty_run, "'%*d' % ('a', 3)") == (
        "TypeError",
        "format argument 1: * requires int, not str",
    )
    assert error_of(monty_run, "'%*d' % (10**30, 3)") == (
        "OverflowError",
        "format argument 1: too big for width",
    )
    # A tuple operand numbers its arguments; a lone operand has no position to name.
    assert error_of(monty_run, "'%s %d' % ('a', 'b')") == (
        "TypeError",
        "format argument 2: %d requires a real number, not str",
    )


def test_precision_bounds(monty_run: RunMonty):
    """The float formatter caps the precision at ``INT_MAX - 1024``, ints at ``INT_MAX - 3``."""
    assert error_of(monty_run, "'%.2147482624g' % 1.0") == ("ValueError", "precision too big")
    assert error_of(monty_run, "'%.*f' % (2147482624, float('inf'))") == (
        "ValueError",
        "precision too big",
    )
    assert error_of(monty_run, "'%.2147483645d' % 1") == ("OverflowError", "precision too large")
    assert monty_run("'%.2147482623g' % 1.0") == "1"


def test_operand_conversions(monty_run: RunMonty):
    """``%d`` takes any real number, ``%x`` only an integer, and both accept ``__index__``."""
    code = (
        CONVERSIONS
        + """
(
    '%d' % 2.9, '%d' % -2.9, '%d' % Indexable(), '%x' % Indexable(),
    '%f' % Indexable(), '%c' % Indexable(), '%d' % True, '%x' % True,
)
"""
    )
    assert monty_run(code) == ("2", "-2", "7", "7", "7.000000", "\x07", "1", "1")


def test_big_integers_pass_through(monty_run: RunMonty):
    assert monty_run("'%d' % 10**30") == "1000000000000000000000000000000"
    assert monty_run("'%x' % 10**30") == "c9f2c9cd04674edea40000000"
    assert monty_run("'%#o' % -(10**30)") == "-0o1447626234640431647336510000000000"
    assert error_of(monty_run, "'%d' % 10**5000") == (
        "ValueError",
        "Exceeds the limit (4300 digits) for integer string conversion; "
        "use sys.set_int_max_str_digits() to increase the limit",
    )


def test_float_conversion_errors_stay_cpython_s_own(monty_run: RunMonty):
    assert error_of(monty_run, "'%d' % float('inf')") == (
        "OverflowError",
        "cannot convert float infinity to integer",
    )
    assert error_of(monty_run, "'%d' % float('nan')") == (
        "ValueError",
        "cannot convert float NaN to integer",
    )
    assert error_of(monty_run, "'%f' % 10**400") == (
        "OverflowError",
        "int too large to convert to float",
    )


def test_a_str_template_never_reaches_a_reflected_dunder(monty_run: RunMonty):
    """``str.__mod__`` always yields a value or raises, so ``__rmod__`` is never consulted."""
    code = """
class R:
    def __rmod__(self, other):
        return 'reflected'
'%d' % R()
"""
    assert error_of(monty_run, code) == (
        "TypeError",
        "format argument: %d requires a real number, not R",
    )
    assert error_of(monty_run, "5 % 'x'") == (
        "TypeError",
        "unsupported operand type(s) for %: 'int' and 'str'",
    )


def test_augmented_assignment_uses_the_same_formatter(monty_run: RunMonty):
    code = """
text = '%d'
text %= 5
text
"""
    assert monty_run(code) == "5"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("text = '%z'\ntext %= 1")
    assert exc_info.value.exc_type == "ValueError"


def test_bytes_operands_are_bytes_and_bytearray_only(monty_run: RunMonty):
    """format.md: no ``__bytes__`` call and no memoryview, so a str operand is a TypeError."""
    assert error_of(monty_run, "b'%s' % 'x'") == (
        "TypeError",
        "format argument: %b requires a bytes-like object, or an object that implements "
        "__bytes__, not str",
    )
    assert monty_run("b'%s' % bytearray(b'xy')") == b"xy"
    assert monty_run("b'%.2s' % b'abcdef'") == b"ab"


def test_percent_c_rejects_surrogate_code_points(monty_run: RunMonty):
    """format.md: Monty strings cannot hold lone surrogates, so ``%c`` reports the range error."""
    assert error_of(monty_run, "'%c' % 0xD800") == (
        "OverflowError",
        "format argument: %c argument not in range(0x110000)",
    )
    assert monty_run("'%c' % 0x1F389") == "🎉"


def test_a_user_class_is_never_a_mapping(monty_run: RunMonty):
    """format.md: only dict and its collections subclasses, list, range and bytes are mappings."""
    code = """
class Mapping:
    def __getitem__(self, key):
        return key
'%(k)s' % Mapping()
"""
    assert error_of(monty_run, code) == ("TypeError", "format requires a mapping, not Mapping")
    assert error_of(monty_run, code.replace("'%(k)s' % Mapping()", "'abc' % Mapping()")) == (
        "TypeError",
        "not all arguments converted during string formatting (required 0, got 1)",
    )


def test_sandbox_str_and_repr_dispatch(monty_run: RunMonty):
    """``%s`` and ``%r`` run the instance's own dunders, not the host's defaults."""
    code = """
class Both:
    def __str__(self):
        return 's'
    def __repr__(self):
        return 'r'
class Neither:
    pass
('%s|%r' % (Both(), Both()), '%s' % Neither())
"""
    text, neither = monty_run(code)
    assert text == "s|r"
    assert neither.startswith("<Neither object at 0x")
