"""``reff/crates/monty-python/tests/test_basic.py``, ported verbatim.

Inline snapshots are inlined as literals (``inline_snapshot`` is a third-party dependency).
Everything else — the fixture shape, the snippets, the expected values — is the reference suite
unchanged.
"""

from __future__ import annotations

from conftest import RunMonty


def test_simple_expression(monty_run: RunMonty):
    assert monty_run("1 + 2") == 3


def test_arithmetic(monty_run: RunMonty):
    assert monty_run("10 * 5 - 3") == 47


def test_string_concatenation(monty_run: RunMonty):
    assert monty_run('"hello" + " " + "world"') == "hello world"


def test_multiple_runs_same_code(monty_run: RunMonty):
    assert monty_run("x * 2", inputs={"x": 5}) == 10
    assert monty_run("x * 2", inputs={"x": 10}) == 20
    assert monty_run("x * 2", inputs={"x": -3}) == -6


def test_multiline_code(monty_run: RunMonty):
    code = """
x = 1
y = 2
x + y
"""
    assert monty_run(code) == 3


def test_function_definition_and_call(monty_run: RunMonty):
    code = """
def add(a, b):
    return a + b

add(3, 4)
"""
    assert monty_run(code) == 7
