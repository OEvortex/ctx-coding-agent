"""``match`` statements: every PEP 634 pattern kind, plus guards."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from sandbox import MontyRuntimeError


def test_literal_and_singleton_patterns(monty_run: RunMonty):
    code = """
def classify(value):
    match value:
        case 0:
            return "zero"
        case -1:
            return "minus one"
        case "text":
            return "text"
        case True:
            return "true"
        case None:
            return "none"
        case _:
            return "other"
classify(0), classify(-1), classify("text"), classify(True), classify(None), classify(5)
"""
    assert monty_run(code) == ("zero", "minus one", "text", "true", "none", "other")


def test_or_pattern(monty_run: RunMonty):
    code = """
def kind(value):
    match value:
        case 1 | 2 | 3:
            return "small"
        case [1, 2] | (1, 3):
            return "pair"
        case _:
            return "other"
kind(2), kind([1, 2]), kind(9)
"""
    assert monty_run(code) == ("small", "pair", "other")


def test_capture_pattern_binds(monty_run: RunMonty):
    code = """
def first(values):
    match values:
        case [head, *tail]:
            return head, tail
        case other:
            return other
first([1, 2, 3]), first(5)
"""
    assert monty_run(code) == ((1, [2, 3]), 5)


def test_sequence_patterns(monty_run: RunMonty):
    code = """
def shape(value):
    match value:
        case []:
            return "empty"
        case [x]:
            return f"one:{x}"
        case [x, y]:
            return f"two:{x},{y}"
        case [first, *middle, last]:
            return f"many:{first},{len(middle)},{last}"
        case _:
            return "not a sequence"
shape([]), shape([1]), shape([1, 2]), shape([1, 2, 3, 4]), shape("ab")
"""
    assert monty_run(code) == ("empty", "one:1", "two:1,2", "many:1,2,4", "not a sequence")


def test_mapping_patterns(monty_run: RunMonty):
    code = """
def route(request):
    match request:
        case {"method": "GET", "path": path}:
            return "get " + path
        case {"method": "POST", **rest}:
            return "post keys=" + ",".join(sorted(rest))
        case {}:
            return "empty"
        case _:
            return "not a request"
route({"method": "GET", "path": "/x"}), route({"method": "POST", "body": 1}), route({}), route(5)
"""
    assert monty_run(code) == ("get /x", "post keys=body", "empty", "not a request")


def test_class_patterns(monty_run: RunMonty):
    code = """
class Point:
    __match_args__ = ("x", "y")
    def __init__(self, x, y):
        self.x = x
        self.y = y

def describe(value):
    match value:
        case Point(0, 0):
            return "origin"
        case Point(x=0, y=y):
            return f"y axis {y}"
        case Point(x, y):
            return f"point {x},{y}"
        case _:
            return "other"
describe(Point(0, 0)), describe(Point(0, 4)), describe(Point(1, 2)), describe(3)
"""
    assert monty_run(code) == ("origin", "y axis 4", "point 1,2", "other")


def test_class_pattern_arity_without_match_args(monty_run: RunMonty):
    """A class with no ``__match_args__`` accepts no positional sub-patterns."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class Plain:\n    pass\nmatch Plain():\n    case Plain(x):\n        pass")
    assert str(exc_info.value) == "TypeError: Plain() accepts 0 positional sub-patterns (1 given)"
    assert (
        monty_run(
            "class Plain:\n    pass\nmatch Plain():\n    case Plain():\n        ok = True\nok"
        )
        is True
    )


def test_sequence_pattern_takes_the_length_first(monty_run: RunMonty):
    """An empty sequence pattern asks for the length, so a huge ``range`` overflows."""
    code = """
import sys
try:
    match range(-sys.maxsize - 1, sys.maxsize):
        case []:
            result = 'empty'
except OverflowError as exc:
    result = str(exc)
result
"""
    import time

    started = time.monotonic()
    assert monty_run(code) == "Python int too large to convert to C ssize_t"
    assert time.monotonic() - started < 5
    assert monty_run("match range(3):\n    case [a, b, c]:\n        ok = (a, b, c)\nok") == (
        0,
        1,
        2,
    )


def test_guard(monty_run: RunMonty):
    code = """
def classify(value):
    match value:
        case [x] if x > 10:
            return "big"
        case [x]:
            return "small"
        case _:
            return "other"
classify([11]), classify([1]), classify("x")
"""
    assert monty_run(code) == ("big", "small", "other")


def test_capture_with_inner_pattern(monty_run: RunMonty):
    code = """
def unwrap(value):
    match value:
        case {"payload": [x, *rest]} as message:
            return x, rest, sorted(message)
        case _:
            return None
unwrap({"payload": [1, 2, 3]})
"""
    assert monty_run(code) == (1, [2, 3], ["payload"])


def test_match_runs_only_the_first_matching_case(monty_run: RunMonty):
    code = """
log = []
match 5:
    case 5:
        log.append("first")
    case 5:
        log.append("second")
    case _:
        log.append("fallback")
log
"""
    assert monty_run(code) == ["first"]


def test_no_case_matches_does_nothing(monty_run: RunMonty):
    code = """
log = []
match "x":
    case 1:
        log.append("one")
log
"""
    assert monty_run(code) == []


def test_value_pattern_uses_a_dotted_constant(monty_run: RunMonty):
    code = """
class Limits:
    MAX = 3

def check(value):
    match value:
        case Limits.MAX:
            return "at limit"
        case _:
            return "under"
check(3), check(4)
"""
    assert monty_run(code) == ("at limit", "under")


def test_bare_name_pattern_captures(monty_run: RunMonty):
    """A bare name is a capture pattern, not a value pattern, exactly as in CPython."""
    code = """
VALUE = 3
match 99:
    case VALUE:
        captured = VALUE
captured
"""
    assert monty_run(code) == 99


def test_star_capture_name(monty_run: RunMonty):
    code = """
match [1, 2, 3]:
    case [first, *rest]:
        pass
(first, rest)
"""
    assert monty_run(code) == (1, [2, 3])
