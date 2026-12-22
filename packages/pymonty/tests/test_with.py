"""``with`` statements and the context-manager protocol."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from pymonty import MontyRuntimeError


def test_context_manager_enter_and_exit(monty_run: RunMonty):
    code = """
log = []
class Managed:
    def __init__(self, name):
        self.name = name
    def __enter__(self):
        log.append("enter " + self.name)
        return self.name
    def __exit__(self, kind, value, tb):
        log.append("exit " + self.name)
with Managed("a") as name:
    log.append("body " + name)
(log, name)
"""
    assert monty_run(code) == (["enter a", "body a", "exit a"], "a")


def test_exit_runs_on_exception_and_reraises(monty_run: RunMonty):
    code = """
log = []
class Guard:
    def __enter__(self):
        return self
    def __exit__(self, kind, value, tb):
        log.append(type(value).__name__)
        return False
try:
    with Guard():
        raise ValueError("boom")
except ValueError as exc:
    log.append("caught " + str(exc))
log
"""
    assert monty_run(code) == ["ValueError", "caught boom"]


def test_multiple_context_managers(monty_run: RunMonty):
    code = """
log = []
class Mark:
    def __init__(self, name):
        self.name = name
    def __enter__(self):
        log.append("enter " + self.name)
        return self
    def __exit__(self, kind, value, tb):
        log.append("exit " + self.name)
with Mark("outer") as outer, Mark("inner") as inner:
    log.append("body")
log
"""
    assert monty_run(code) == ["enter outer", "enter inner", "body", "exit inner", "exit outer"]


def test_exit_receives_none_traceback(monty_run: RunMonty):
    code = """
seen = []
class Probe:
    def __enter__(self):
        return self
    def __exit__(self, kind, value, tb):
        seen.append(tb)
        return True
with Probe():
    raise ValueError("x")
seen
"""
    # docs/limitations/with.md: the third argument is always None
    assert monty_run(code) == [None]


def test_with_supports_return_inside_block(monty_run: RunMonty):
    code = """
class Ctx:
    def __enter__(self):
        return 1
    def __exit__(self, kind, value, tb):
        return False
def f():
    with Ctx():
        return "done"
f()
"""
    assert monty_run(code) == "done"


def test_missing_exit_is_the_protocol_type_error(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(
            "class Broken:\n    def __enter__(self):\n        return 1\nwith Broken():\n    pass"
        )
    assert exc_info.value.exc_type == "TypeError"
    assert str(exc_info.value) == (
        "TypeError: 'Broken' object does not support the context manager protocol "
        "(missed __exit__ method)"
    )
