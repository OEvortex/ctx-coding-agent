"""Comprehensions and generator expressions, including their own scope."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from pymonty import MontyRuntimeError


def test_list_comprehension(monty_run: RunMonty):
    assert monty_run("[x * 2 for x in range(4)]") == [0, 2, 4, 6]


def test_condition_in_comprehension(monty_run: RunMonty):
    assert monty_run("[x for x in range(10) if x % 2 == 0]") == [0, 2, 4, 6, 8]


def test_nested_comprehension(monty_run: RunMonty):
    assert monty_run("[(x, y) for x in range(2) for y in range(2) if x != y]") == [(0, 1), (1, 0)]


def test_dict_comprehension(monty_run: RunMonty):
    assert monty_run('{k: v for k, v in [("a", 1), ("b", 2)]}') == {"a": 1, "b": 2}


def test_set_comprehension(monty_run: RunMonty):
    assert monty_run("{x % 3 for x in range(6)}") == {0, 1, 2}


def test_generator_expression_is_lazy(monty_run: RunMonty):
    code = """
gen = (x for x in range(3))
list(gen)
"""
    assert monty_run(code) == [0, 1, 2]


def test_comprehension_scope_does_not_leak(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("squares = [x * x for x in range(3)]\nx")
    assert exc_info.value.exc_type == "NameError"


def test_generator_expression_scope_does_not_leak(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("gen = (x for x in [1, 2])\nlist(gen)\nx")
    assert exc_info.value.exc_type == "NameError"


def test_comprehension_sees_enclosing_names(monty_run: RunMonty):
    code = """
def scale(values, factor):
    return [value * factor for value in values]
scale([1, 2], 3)
"""
    assert monty_run(code) == [3, 6]


def test_walrus_inside_comprehension(monty_run: RunMonty):
    code = """
values = [(y := 2), y + 1]
y
"""
    assert monty_run(code) == 2


def test_comprehension_over_generator(monty_run: RunMonty):
    code = """
def gen():
    for i in range(3):
        yield i
[x * x for x in gen()]
"""
    assert monty_run(code) == [0, 1, 4]


def test_comprehension_with_tuple_targets(monty_run: RunMonty):
    assert monty_run("[a + b for a, b in [(1, 2), (3, 4)]]") == [3, 7]


def test_starred_in_display(monty_run: RunMonty):
    assert monty_run("[*range(3), 3]") == [0, 1, 2, 3]
    assert monty_run('{**{"a": 1}, "b": 2}') == {"a": 1, "b": 2}
    assert monty_run("(*range(2),)") == (0, 1)


def test_unpacking_in_comprehension_result_is_rejected(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("[*(x,) for x in [1, 2]]")
    assert exc_info.value.exc_type == "NotImplementedError"
