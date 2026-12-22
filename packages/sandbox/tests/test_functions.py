"""Functions: signatures, closures, decorators and recursion."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from sandbox import MontyRuntimeError


def test_default_arguments(monty_run: RunMonty):
    code = """
def greet(name, greeting="hello"):
    return greeting + " " + name
greet("ada")
"""
    assert monty_run(code) == "hello ada"


def test_default_is_evaluated_once(monty_run: RunMonty):
    code = """
def append(item, target=[]):
    target.append(item)
    return target
append(1)
append(2)
"""
    assert monty_run(code) == [1, 2]


def test_keyword_only_arguments(monty_run: RunMonty):
    code = """
def f(a, *, b, c=3):
    return (a, b, c)
f(1, b=2)
"""
    assert monty_run(code) == (1, 2, 3)


def test_positional_only_arguments(monty_run: RunMonty):
    code = """
def f(a, /, b):
    return (a, b)
f(1, 2)
"""
    assert monty_run(code) == (1, 2)


def test_positional_only_rejects_keyword(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("def f(a, /, b):\n    return a\nf(a=1, b=2)")
    assert exc_info.value.exc_type == "TypeError"


def test_args_and_kwargs(monty_run: RunMonty):
    code = """
def f(a, *args, **kwargs):
    return (a, args, kwargs)
f(1, 2, 3, x=4)
"""
    assert monty_run(code) == (1, (2, 3), {"x": 4})


def test_missing_argument_message(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("def f(a, b):\n    return a\nf(1)")
    assert str(exc_info.value) == "TypeError: f() missing 1 required positional argument: 'b'"


def test_unexpected_keyword_message(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("def f(a):\n    return a\nf(1, b=2)")
    assert str(exc_info.value) == "TypeError: f() got an unexpected keyword argument 'b'"


def test_too_many_positional_message(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("def f(a):\n    return a\nf(1, 2)")
    assert str(exc_info.value) == "TypeError: f() takes 1 positional argument but 2 were given"


def test_closure_captures_by_reference(monty_run: RunMonty):
    code = """
def make():
    counter = 0
    def bump():
        nonlocal counter
        counter += 1
        return counter
    return bump
bump = make()
bump(), bump(), bump()
"""
    assert monty_run(code) == (1, 2, 3)


def test_closure_outlives_enclosing_frame(monty_run: RunMonty):
    code = """
def make_adder(n):
    def add(value):
        return value + n
    return add
add5 = make_adder(5)
add5(10)
"""
    assert monty_run(code) == 15


def test_lambdas_in_a_loop_share_the_frame(monty_run: RunMonty):
    code = """
funcs = []
for i in range(3):
    funcs.append(lambda: i)
[f() for f in funcs]
"""
    assert monty_run(code) == [2, 2, 2]


def test_lambda_default_binds_value(monty_run: RunMonty):
    code = """
funcs = [lambda i=i: i for i in range(3)]
[f() for f in funcs]
"""
    assert monty_run(code) == [0, 1, 2]


def test_simple_decorator(monty_run: RunMonty):
    code = """
def announce(fn):
    def wrapper(*args, **kwargs):
        return "called:" + str(fn(*args, **kwargs))
    return wrapper
@announce
def double(x):
    return x * 2
double(4)
"""
    assert monty_run(code) == "called:8"


def test_decorator_factory(monty_run: RunMonty):
    code = """
def repeat(times):
    def decorate(fn):
        def wrapper(value):
            return [fn(value)] * times
        return wrapper
    return decorate
@repeat(3)
def shout(text):
    return text.upper()
shout("a")
"""
    assert monty_run(code) == ["A", "A", "A"]


def test_stacked_decorators_apply_inside_out(monty_run: RunMonty):
    code = """
def add_outer(fn):
    def wrapper():
        return "outer(" + fn() + ")"
    return wrapper
def add_inner(fn):
    def wrapper():
        return "inner(" + fn() + ")"
    return wrapper
@add_outer
@add_inner
def core():
    return "x"
core()
"""
    assert monty_run(code) == "outer(inner(x))"


def test_recursion(monty_run: RunMonty):
    code = """
def fib(n):
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)
fib(10)
"""
    assert monty_run(code) == 55


def test_recursion_limit_is_a_recursion_error(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("def f(n):\n    return f(n + 1)\nf(0)")
    assert exc_info.value.exc_type == "RecursionError"


def test_global_statement(monty_run: RunMonty):
    code = """
value = 1
def bump():
    global value
    value = value + 1
bump()
value
"""
    assert monty_run(code) == 2


def test_unbound_local_error(monty_run: RunMonty):
    code = """
value = 1
def f():
    seen = value
    value = 2
    return seen
f()
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert exc_info.value.exc_type == "UnboundLocalError"
    assert "local variable 'value'" in str(exc_info.value)


def test_function_attributes_and_docstring(monty_run: RunMonty):
    code = """
def f():
    "the doc"
    return 1
f.description = "extra"
(f.__doc__, f.__name__, f.description)
"""
    assert monty_run(code) == ("the doc", "f", "extra")


def test_function_as_argument(monty_run: RunMonty):
    code = """
def apply(fn, values):
    return [fn(v) for v in values]
apply(lambda v: v + 1, [1, 2])
"""
    assert monty_run(code) == [2, 3]


def test_callable_check(monty_run: RunMonty):
    assert monty_run("def f():\n    return 1\n(callable(f), callable(3))") == (True, False)
