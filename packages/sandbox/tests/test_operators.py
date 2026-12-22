"""Operators: precedence, coercion and the CPython results the subset promises."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from sandbox import MontyRuntimeError


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("1 + 2 * 3", 7),
        ("(1 + 2) * 3", 9),
        ("2 ** 3 ** 2", 512),
        ("-2 ** 2", -4),
        ("7 // 2", 3),
        ("-7 // 2", -4),
        ("7 % 3", 1),
        ("-7 % 3", 2),
        ("7.5 % 2", 1.5),
        ("10 / 4", 2.5),
        ("10 // 4", 2),
        ("divmod(7, 2)", (3, 1)),
        ("1 << 4", 16),
        ("64 >> 3", 8),
        ("0b1010 | 0b0101", 15),
        ("0b1100 & 0b1010", 8),
        ("0b1100 ^ 0b1010", 6),
        ("~5", -6),
        ("+5", 5),
        ("-5.0", -5.0),
        ("abs(-3)", 3),
        ("abs(-3.5)", 3.5),
        ("round(2.675, 2)", 2.67),
        ("round(2.5)", 2),
        ("int(3.9)", 3),
        ("float(3)", 3.0),
        ('int("42")', 42),
        ('float("1.5")', 1.5),
        ("True + True", 2),
        ("1 == 1.0", True),
        ("1 is 1", True),
    ],
)
def test_arithmetic(monty_run: RunMonty, code: str, expected: object):
    assert monty_run(code) == expected


def test_true_division_and_integer_floor(monty_run: RunMonty):
    assert monty_run("7 / 2") == 3.5
    assert monty_run("type(7 / 2) is float") is True
    assert monty_run("type(7 // 2) is int") is True


def test_zero_division(monty_run: RunMonty):
    from sandbox import MontyRuntimeError

    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("1 / 0")
    assert str(exc_info.value) == "ZeroDivisionError: division by zero"
    assert isinstance(exc_info.value.exception(), ZeroDivisionError)


def test_type_error_message(monty_run: RunMonty):
    from sandbox import MontyRuntimeError

    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run('1 + "a"')
    assert str(exc_info.value) == ("TypeError: unsupported operand type(s) for +: 'int' and 'str'")


def test_comparison_chain(monty_run: RunMonty):
    assert monty_run("1 < 2 < 3") is True
    assert monty_run("1 < 2 > 3") is False
    assert monty_run('"a" < "b" < "c"') is True
    assert monty_run("1 <= 1 <= 1") is True


def test_boolean_short_circuit(monty_run: RunMonty):
    assert monty_run("0 and 1 / 0") == 0
    assert monty_run("1 or 1 / 0") == 1
    assert monty_run("[1] and [2]") == [2]
    assert monty_run('None or "x"') == "x"


def test_membership(monty_run: RunMonty):
    assert monty_run("2 in [1, 2, 3]") is True
    assert monty_run("4 not in [1, 2, 3]") is True
    assert monty_run('"ell" in "hello"') is True
    assert monty_run('"k" in {"k": 1}') is True


def test_sequence_operations(monty_run: RunMonty):
    assert monty_run('"ab" * 3') == "ababab"
    assert monty_run("[1] + [2]") == [1, 2]
    assert monty_run("[0] * 3") == [0, 0, 0]
    assert monty_run("(1, 2) + (3,)") == (1, 2, 3)
    assert monty_run('"-".join(["a", "b"])') == "a-b"
    assert monty_run('"a b c".split()') == ["a", "b", "c"]
    assert monty_run('"  x ".strip()') == "x"
    assert monty_run('"abc".upper()') == "ABC"


def test_slicing(monty_run: RunMonty):
    assert monty_run("[0, 1, 2, 3][1:3]") == [1, 2]
    assert monty_run("[0, 1, 2, 3][::-1]") == [3, 2, 1, 0]
    assert monty_run("[0, 1, 2, 3][::2]") == [0, 2]
    assert monty_run('"hello"[1:3]') == "el"
    assert monty_run("[0, 1, 2, 3][-1]") == 3
    assert monty_run("slice(1, 3)") == slice(1, 3)


def test_augmented_assignment(monty_run: RunMonty):
    code = """
x = 1
x += 2
x *= 3
x
"""
    assert monty_run(code) == 9


def test_augmented_assignment_uses_binary_arithmetic(monty_run: RunMonty):
    """A user class's `+=` is `x = x + y` (docs/limitations/classes.md); a list extends itself."""
    code = """
class Box:
    def __init__(self, value):
        self.value = value
    def __add__(self, other):
        return Box(self.value + other)
    def __iadd__(self, other):
        raise AssertionError('an in-place dunder of a user class never runs')

box = Box(1)
box += 2
data = [1]
alias = data
data += [2]
(box.value, alias, data is alias)
"""
    assert monty_run(code) == (3, [1, 2], True)


def test_chained_assignment(monty_run: RunMonty):
    code = """
a = b = c = 4
(a, b, c)
"""
    assert monty_run(code) == (4, 4, 4)


def test_unpacking(monty_run: RunMonty):
    assert monty_run("a, b = 1, 2\na + b") == 3
    assert monty_run("a, *rest = [1, 2, 3]\n(a, rest)") == (1, [2, 3])
    assert monty_run("*init, last = [1, 2, 3]\n(init, last)") == ([1, 2], 3)
    assert monty_run("(a, b), c = (1, 2), 3\na + b + c") == 6


def test_unpacking_errors(monty_run: RunMonty):
    from sandbox import MontyRuntimeError

    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("a, b = [1]")
    assert str(exc_info.value) == "ValueError: not enough values to unpack (expected 2, got 1)"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("a, b = [1, 2, 3]")
    # A list knows its length, so the message reports the total, as CPython's does.
    assert str(exc_info.value) == "ValueError: too many values to unpack (expected 2, got 3)"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("a, b = iter([1, 2, 3])")
    # Only list, tuple and dict know their length; any other source stops at the first surplus
    # item, so the message carries no total (CPython 3.13 and ``star__unpack_iterables``).
    assert str(exc_info.value) == "ValueError: too many values to unpack (expected 2)"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("a, b = (1, 2, 3)")
    assert str(exc_info.value) == "ValueError: too many values to unpack (expected 2, got 3)"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("a, b = 3")
    assert str(exc_info.value) == "TypeError: cannot unpack non-iterable int object"


def test_unpacking_a_huge_range_raises_at_once(monty_run: RunMonty):
    """A range too long for an ``ssize_t`` is refused, not walked (a hang would fail here)."""
    import time

    started = time.monotonic()
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import sys\na, b = range(-sys.maxsize - 1, sys.maxsize)")
    assert str(exc_info.value) == "ValueError: too many values to unpack (expected 2)"
    assert time.monotonic() - started < 5


def test_conditional_expression_and_walrus(monty_run: RunMonty):
    assert monty_run('"yes" if 1 else "no"') == "yes"
    assert monty_run("(n := 10) + 1") == 11


def test_walrus_scoping(monty_run: RunMonty):
    code = """
values = [y := 2, y + 1]
(y, values)
"""
    assert monty_run(code) == (2, [2, 3])


def test_ternary_precedence(monty_run: RunMonty):
    assert monty_run("1 if 0 else 2 if 0 else 3") == 3


def test_attribute_and_call_precedence(monty_run: RunMonty):
    assert monty_run('"a,b".split(",")[1]') == "b"


def test_three_argument_pow_reaches_the_reflected_dunder(monty_run: RunMonty):
    """value.rs: ``py_pow`` gives ``__pow__``/``__rpow__`` the modulus and keeps the ** order."""
    code = """
class R:
    def __rpow__(self, other, modulus):
        return ('rpow', other, modulus)

class A:
    def __pow__(self, other, modulus):
        return NotImplemented
    def __rpow__(self, other, modulus):
        return 'peer reflected'

pow(2, R(), 1000)
"""
    assert monty_run(code) == ("rpow", 2, 1000)
    peer = """
class Peer:
    def __pow__(self, other, modulus):
        return NotImplemented
    def __rpow__(self, other, modulus):
        return 'peer reflected'
pow(Peer(), Peer(), 2)
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(peer)
    assert str(exc_info.value) == (
        "TypeError: unsupported operand type(s) for ** or pow(): 'Peer', 'Peer', 'int'"
    )
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("pow(2.0, 3, 5)")
    assert str(exc_info.value) == (
        "TypeError: pow() 3rd argument not allowed unless all arguments are integers"
    )
    # Host ``decimal.Decimal`` keeps CPython's refusal of a non-int modulus.
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("from decimal import Decimal\npow(2, Decimal(10), 1000)")
    assert str(exc_info.value).startswith(
        "TypeError: unsupported operand type(s) for ** or pow(): 'int'"
    )


def test_augmented_assignment_keeps_a_module_subclass_s_own_dunder(monty_run: RunMonty):
    """classes.md keeps the binary answer for the builtin containers, but only for those types.

    ``Counter`` is a ``dict`` subclass with its own ``__ior__``, so ``c |= other`` has to mutate
    the Counter in place instead of taking dict's binary ``|``.
    """
    code = """
from collections import Counter
c = Counter(a=1)
alias = c
c |= Counter(a=2, b=5)
(dict(c), type(c).__name__, c is alias)
"""
    assert monty_run(code) == ({"a": 2, "b": 5}, "Counter", True)
    # Counter's `__ior__` compares the incoming count with the stored one, which is how the
    # reference tells it apart from dict's binary union (`int` vs `str` the other way round).
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("from collections import Counter\nc = Counter(a=1)\nc |= Counter(a='x')")
    assert (
        str(exc_info.value) == "TypeError: '>' not supported between instances of 'str' and 'int'"
    )
    # A plain dict merges in place, so the alias sees it (reference: dict__update_self).
    plain = """
data = {'a': 1}
alias = data
data |= {'b': 2}
(data, alias, data is alias)
"""
    assert monty_run(plain) == ({"a": 1, "b": 2}, {"a": 1, "b": 2}, True)


def test_a_rich_comparison_returns_the_dunder_s_own_answer(monty_run: RunMonty):
    """CPython hands ``__eq__``'s value back untouched and only test sites coerce it.

    ``comparison_operators.md`` keeps that: ``a == b`` on a class body that answers ``'eq!'`` is
    that string, while ``if``, ``bool()``, ``and``, ``sorted``/``min``/``max`` and ``match`` still
    read it as a truth value.
    """
    code = """
class Raw:
    def __eq__(self, other): return 'eq!'
    def __ne__(self, other): return 'ne!'
    def __lt__(self, other): return 'lt!'
    def __le__(self, other): return 'le!'
    def __gt__(self, other): return 'gt!'
    def __ge__(self, other): return 'ge!'

r = Raw()
o = Raw()
(r == o, r != o, r < o, r <= o, r > o, r >= o)
"""
    assert monty_run(code) == ("eq!", "ne!", "lt!", "le!", "gt!", "ge!")


def test_a_comparison_answer_is_coerced_where_a_condition_is_read(monty_run: RunMonty):
    code = """
class Empty:
    def __init__(self, value=0): self.value = value
    def __eq__(self, other): return ''
    def __lt__(self, other): return '' if self.value >= other.value else 'less'

class Full:
    def __eq__(self, other): return 'yes'
    def __bool__(self): return False

e, f = Empty(), Full()
tests = []
if e == e:
    tests.append('if-empty')
if f == f:
    tests.append('if-full')
tests.append(bool(f == f))
tests.append((f == f) and 'and')
tests.append((e == e) or 'or')
sorted_items = sorted([Empty(2), Empty(1)])
tests.append([item.value for item in sorted_items])
tests.append(min([Empty(3), Empty(1)]).value)
match e:
    case Empty():
        tests.append('match')
tests
"""
    # `e == e` is '' and `f == f` is 'yes', so plain truthiness decides every one of these.
    assert monty_run(code) == ["if-full", True, "and", "or", [1, 2], 1, "match"]


def test_inequality_negates_eq_when_only_eq_is_defined(monty_run: RunMonty):
    """``object.__ne__`` calls ``__eq__`` again and negates it, as ``class__basic`` checks."""
    code = """
class NeverEqual:
    def __init__(self):
        self.calls = 0
    def __eq__(self, other):
        self.calls += 1
        return False

never_equal = NeverEqual()
(never_equal == never_equal, never_equal.calls, never_equal != never_equal,
 never_equal.calls, never_equal in [never_equal], [never_equal].count(never_equal),
 [never_equal].index(never_equal))
"""
    assert monty_run(code) == (False, 1, True, 2, True, 1, 0)


def test_a_builtin_operand_is_named_as_the_snippet_sees_it(monty_run: RunMonty):
    """``builtin__add_type_error``: the port's own objects report the sandbox's type name."""
    for code, message in [
        ("len + 1", "unsupported operand type(s) for +: 'builtin_function_or_method' and 'int'"),
        (
            "len < 1",
            "'<' not supported between instances of 'builtin_function_or_method' and 'int'",
        ),
        ("-len", "bad operand type for unary -: 'builtin_function_or_method'"),
        (
            "abs + abs",
            "unsupported operand type(s) for +: 'builtin_function_or_method' and "
            "'builtin_function_or_method'",
        ),
    ]:
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(code)
        assert str(exc_info.value) == f"TypeError: {message}"
    # A pair the host already spells the way a snippet does keeps the host's own wording.
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("'a' + 1")
    assert str(exc_info.value) == 'TypeError: can only concatenate str (not "int") to str'
