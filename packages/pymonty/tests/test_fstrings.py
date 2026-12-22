"""f-strings, ``str.format`` and ``%`` formatting."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from pymonty import MontyRuntimeError


def test_plain_fstring(monty_run: RunMonty):
    code = """
name = "world"
f"hello {name}"
"""
    assert monty_run(code) == "hello world"


def test_fstring_expressions(monty_run: RunMonty):
    assert monty_run("f\"{1 + 2} and {len('abc')}\"") == "3 and 3"


def test_fstring_format_spec(monty_run: RunMonty):
    assert monty_run('f"{3.14159:.2f}"') == "3.14"
    assert monty_run('f"{42:08d}"') == "00000042"
    assert monty_run("f\"{'x':>5}\"") == "    x"


def test_fstring_nested_spec(monty_run: RunMonty):
    code = """
width = 6
value = 3.14159
f"{value:{width}.2f}"
"""
    assert monty_run(code) == "  3.14"


def test_fstring_conversions(monty_run: RunMonty):
    assert monty_run('f"{[1, 2]!r}"') == "[1, 2]"
    assert monty_run('f"{[1, 2]!s}"') == "[1, 2]"
    assert monty_run("f\"{'é'!a}\"") == "'\\xe9'"


def test_fstring_debug_form(monty_run: RunMonty):
    code = """
value = 41
f"{value=}"
"""
    assert monty_run(code) == "value=41"


def test_fstring_debug_form_with_spec(monty_run: RunMonty):
    code = """
ratio = 0.5
f"{ratio=:.1%}"
"""
    assert monty_run(code) == "ratio=50.0%"


def test_fstring_multiline_and_literal_braces(monty_run: RunMonty):
    assert monty_run('f"{{literal}} {1}"') == "{literal} 1"


def test_str_format_method(monty_run: RunMonty):
    assert monty_run('"{} and {}".format(1, 2)') == "1 and 2"
    assert monty_run('"{name}!".format(name="ada")') == "ada!"
    assert monty_run('"{0:.2f}".format(1.005)') == "1.00"
    assert monty_run('"{:>4}".format("x")') == "   x"


def test_percent_formatting(monty_run: RunMonty):
    assert monty_run('"%d-%s" % (1, "a")') == "1-a"
    assert monty_run('"%.2f" % 1.239') == "1.24"
    assert monty_run('"%s" % [1, 2]') == "[1, 2]"
    assert monty_run('"%(name)s" % {"name": "x"}') == "x"


def test_format_builtin(monty_run: RunMonty):
    assert monty_run('format(3.14159, ".1f")') == "3.1"
    assert monty_run('format("x", "^5")') == "  x  "


def test_format_of_custom_object(monty_run: RunMonty):
    code = """
class Money:
    def __init__(self, amount):
        self.amount = amount
    def __format__(self, spec):
        return f"{self.amount:{spec}} usd"
format(Money(1.5), ".2f")
"""
    assert monty_run(code) == "1.50 usd"


def test_format_of_object_without_format(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run('class A:\n    pass\nformat(A(), ">4")')
    assert exc_info.value.exc_type == "TypeError"


def test_str_and_repr_of_containers_with_instances(monty_run: RunMonty):
    code = """
class Item:
    def __repr__(self):
        return "<item>"
items = [Item(), Item()]
str(items)
"""
    assert monty_run(code) == "[<item>, <item>]"


def test_repr_quotes_strings(monty_run: RunMonty):
    assert monty_run('repr("a" + chr(39))') == '"a\'"'
    assert monty_run('str(["a"])') == "['a']"


def test_int_and_float_format_specs(monty_run: RunMonty):
    assert monty_run('f"{255:x}"') == "ff"
    assert monty_run('f"{1234567:,}"') == "1,234,567"
    assert monty_run('f"{0.5:.0%}"') == "50%"
    assert monty_run('f"{1:+.3e}"') == "+1.000e+00"
