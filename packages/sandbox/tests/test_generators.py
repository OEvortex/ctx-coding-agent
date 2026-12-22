"""Generators: ``yield``, ``send``, ``yield from`` and their StopIteration values."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from sandbox import MontyRuntimeError


def test_generator_yields_in_order(monty_run: RunMonty):
    code = """
def counter(n):
    for i in range(n):
        yield i
list(counter(3))
"""
    assert monty_run(code) == [0, 1, 2]


def test_generator_is_lazy(monty_run: RunMonty):
    code = """
events = []
def gen():
    events.append("start")
    yield 1
    events.append("end")
    yield 2
g = gen()
first = next(g)
(first, events)
"""
    assert monty_run(code) == (1, ["start"])


def test_generator_send(monty_run: RunMonty):
    code = """
def echo():
    received = None
    while True:
        received = yield received
        if received == "stop":
            return
g = echo()
next(g)
g.send("a")
"""
    assert monty_run(code) == "a"


def test_generator_stop_value(monty_run: RunMonty):
    code = """
def gen():
    yield 1
    return 42
g = gen()
next(g)
try:
    next(g)
except StopIteration as e:
    value = e.value
value
"""
    assert monty_run(code) == 42


def test_generator_accumulates_sent_values(monty_run: RunMonty):
    code = """
def accumulator():
    total = 0
    while True:
        received = yield total
        if received is None:
            return total
        total += received
g = accumulator()
next(g)
g.send(2)
g.send(3)
try:
    g.send(None)
except StopIteration as e:
    final = e.value
final
"""
    assert monty_run(code) == 5


def test_yield_from_delegates(monty_run: RunMonty):
    code = """
def inner():
    yield 1
    yield 2
def outer():
    yield 0
    yield from inner()
    yield 3
list(outer())
"""
    assert monty_run(code) == [0, 1, 2, 3]


def test_yield_from_returns_inner_value(monty_run: RunMonty):
    code = """
def inner():
    yield 1
    return "done"
def outer():
    result = yield from inner()
    yield result
list(outer())
"""
    assert monty_run(code) == [1, "done"]


def test_generator_in_for_loop(monty_run: RunMonty):
    code = """
def squares(n):
    for i in range(n):
        yield i * i
total = 0
for value in squares(4):
    total += value
total
"""
    assert monty_run(code) == 14


def test_generator_inside_comprehension_and_sum(monty_run: RunMonty):
    code = """
def gen():
    for i in range(4):
        yield i
sum(gen()), [x for x in gen()]
"""
    assert monty_run(code) == (6, [0, 1, 2, 3])


def test_nested_generators(monty_run: RunMonty):
    code = """
def inner(n):
    for i in range(n):
        yield i
def outer(n):
    for i in inner(n):
        yield i * 10
list(outer(3))
"""
    assert monty_run(code) == [0, 10, 20]


def test_generator_raising_propagates(monty_run: RunMonty):
    code = """
def gen():
    yield 1
    raise ValueError("boom")
g = gen()
next(g)
try:
    next(g)
except ValueError as exc:
    message = str(exc)
message
"""
    assert monty_run(code) == "boom"


def test_stop_iteration_inside_generator_becomes_runtime_error(monty_run: RunMonty):
    code = """
def gen():
    yield 1
    raise StopIteration
list(gen())
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert exc_info.value.exc_type == "RuntimeError"
    assert "StopIteration" in str(exc_info.value)


def test_generator_finally_runs_on_normal_completion(monty_run: RunMonty):
    code = """
log = []
def gen():
    try:
        yield 1
    finally:
        log.append("cleanup")
g = gen()
next(g)
try:
    next(g)
except StopIteration:
    pass
log
"""
    assert monty_run(code) == ["cleanup"]


def test_generator_expression_inside_function(monty_run: RunMonty):
    code = """
def take(n, stream):
    out = []
    for value in stream:
        if len(out) == n:
            return out
        out.append(value)
    return out
take(2, (x * 2 for x in range(10)))
"""
    assert monty_run(code) == [0, 2]


def test_generator_has_no_throw_or_close(monty_run: RunMonty):
    code = """
def gen():
    yield 1
g = gen()
try:
    g.close
except AttributeError as exc:
    message = str(exc)
message
"""
    assert monty_run(code) == "'generator' object has no attribute 'close'"


def test_generator_repr_names_the_function(monty_run: RunMonty):
    code = """
def generate(start):
    yield start


def outer():
    def inner():
        yield 1

    return inner()


class C:
    def gen(self):
        yield 1


(
    repr(generate(1)).startswith('<generator object generate at 0x'),
    repr(outer()).startswith('<generator object outer.<locals>.inner at 0x'),
    repr(C().gen()).startswith('<generator object C.gen at 0x'),
)
"""
    assert monty_run(code) == (True, True, True)


def test_exhaustion_without_a_return_has_no_arguments(monty_run: RunMonty):
    code = """
def generate(start):
    yield start


def returns_value():
    yield 1
    return 7


g = generate(1)
next(g)
returned = []
try:
    next(g)
except StopIteration as exc:
    returned.append(exc.args)
r = returns_value()
next(r)
try:
    next(r)
except StopIteration as exc:
    returned.append(exc.args)
returned
"""
    assert monty_run(code) == [(), (7,)]
