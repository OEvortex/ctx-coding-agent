"""Exceptions: raise, catch, finally, tracebacks and the Monty error surface."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from sandbox import Frame, MontyError, MontyRuntimeError, SourceRange


def test_raise_and_catch(monty_run: RunMonty):
    code = """
try:
    raise ValueError("bad input")
except ValueError as exc:
    result = "caught " + str(exc)
result
"""
    assert monty_run(code) == "caught bad input"


def test_exception_args_and_type(monty_run: RunMonty):
    code = """
try:
    raise KeyError("k")
except LookupError as exc:
    captured = (type(exc).__name__, exc.args, isinstance(exc, KeyError))
captured
"""
    assert monty_run(code) == ("KeyError", ("k",), True)


def test_trailing_compound_statement_has_no_value(monty_run: RunMonty):
    """Only a trailing expression statement is the feed's value, as in CPython and Monty."""
    assert monty_run('try:\n    1 / 0\nexcept ZeroDivisionError:\n    "z"') is None
    assert monty_run("if True:\n    1 + 1") is None


def test_else_runs_only_without_exception(monty_run: RunMonty):
    code = """
log = []
for value in [0, 1]:
    try:
        if value == 0:
            raise ValueError("x")
        log.append("body")
    except ValueError:
        log.append("except")
    else:
        log.append("else")
    finally:
        log.append("finally")
log
"""
    assert monty_run(code) == ["except", "finally", "body", "else", "finally"]


def test_finally_runs_on_return(monty_run: RunMonty):
    code = """
log = []
def f():
    try:
        return "value"
    finally:
        log.append("cleanup")
result = f()
(result, log)
"""
    assert monty_run(code) == ("value", ["cleanup"])


def test_finally_overrides_return(monty_run: RunMonty):
    code = """
def f():
    try:
        return 1
    finally:
        return 2
f()
"""
    assert monty_run(code) == 2


def test_reraise(monty_run: RunMonty):
    code = """
def rethrow():
    try:
        raise ValueError("inner")
    except ValueError:
        raise
try:
    rethrow()
except ValueError as exc:
    message = str(exc)
message
"""
    assert monty_run(code) == "inner"


def test_raise_from(monty_run: RunMonty):
    code = """
try:
    try:
        raise ValueError("cause")
    except ValueError as exc:
        raise RuntimeError("effect") from exc
except RuntimeError as exc:
    captured = (str(exc), type(exc.__cause__).__name__)
captured
"""
    assert monty_run(code) == ("effect", "ValueError")


def test_raise_from_none_suppresses_context(monty_run: RunMonty):
    code = """
try:
    try:
        raise ValueError("cause")
    except ValueError:
        raise RuntimeError("effect") from None
except RuntimeError as exc:
    cause = exc.__cause__
cause
"""
    assert monty_run(code) is None


def test_catch_multiple_types(monty_run: RunMonty):
    code = """
def handle(value):
    try:
        if value == 1:
            raise ValueError("v")
        raise TypeError("t")
    except (TypeError, ValueError) as exc:
        return type(exc).__name__
result = (handle(1), handle(2))
result
"""
    assert monty_run(code) == ("ValueError", "TypeError")


def test_uncaught_exception_surfaces_as_monty_runtime_error(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run('raise ValueError("boom")')
    error = exc_info.value
    assert isinstance(error, MontyError)
    assert error.exc_type == "ValueError"
    assert str(error) == "ValueError: boom"
    assert isinstance(error.exception(), ValueError)


def test_error_display_formats(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run('def f():\n    raise ValueError("boom")\nf()')
    error = exc_info.value
    assert error.display(format="msg") == "boom"
    assert error.display(format="type-msg") == "ValueError: boom"
    traceback_text = error.display()
    assert "Traceback (most recent call last):" in traceback_text
    assert "ValueError: boom" in traceback_text
    assert "in f" in traceback_text
    with pytest.raises(ValueError):
        error.display(format="nope")


def test_traceback_frames(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("def outer():\n    return inner()\n\ndef inner():\n    return 1 / 0\n\nouter()")
    frames = exc_info.value.traceback()
    assert all(isinstance(frame, Frame) for frame in frames)
    assert [frame.function_name for frame in frames] == [None, "outer", "inner"]
    assert frames[0].filename == "main.py"
    assert frames[1].line == 2
    assert "inner()" in (frames[1].source_line or "")
    assert isinstance(frames[0].dict(), dict)
    assert frames[0].dict()["function_name"] is None


def test_traceback_is_cached(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("1 / 0")
    error = exc_info.value
    assert error.traceback() == error.traceback()


def test_name_error_message(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("missing_name")
    assert str(exc_info.value) == "NameError: name 'missing_name' is not defined"


def test_index_and_key_errors(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("[1][5]")
    assert exc_info.value.exc_type == "IndexError"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run('{"a": 1}["b"]')
    assert str(exc_info.value) == "KeyError: 'b'"


def test_assert_statement(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("assert 2 == 5")
    # Monty gives pytest-style assertion messages, see docs/limitations/assert.md
    assert str(exc_info.value) == "AssertionError: assert 2 == 5"
    assert monty_run("assert 1 == 1") is None


def test_assert_with_message(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run('assert False, "custom"')
    assert str(exc_info.value) == "AssertionError: custom"


def test_with_suppresses_exception(monty_run: RunMonty):
    code = """
class Suppress:
    def __enter__(self):
        return self
    def __exit__(self, kind, value, tb):
        return True
with Suppress():
    raise ValueError("swallowed")
result = "survived"
result
"""
    assert monty_run(code) == "survived"


def test_keyboard_interrupt_style_base_exceptions(monty_run: RunMonty):
    code = """
try:
    raise SystemExit(3)
except BaseException as exc:
    captured = (type(exc).__name__, exc.args)
captured
"""
    assert monty_run(code) == ("SystemExit", (3,))


def test_exception_hierarchy(monty_run: RunMonty):
    code = """
def classify(exc):
    if isinstance(exc, FileNotFoundError):
        return "missing"
    if isinstance(exc, OSError):
        return "os"
    if isinstance(exc, LookupError):
        return "lookup"
    return "other"
result = (
    classify(FileNotFoundError()),
    classify(OSError()),
    classify(KeyError()),
    classify(ValueError()),
)
result
"""
    assert monty_run(code) == ("missing", "os", "lookup", "other")


def test_source_range_object():
    """``SourceRange`` is constructible by hand, as the snapshot API needs."""
    value = SourceRange(filename="main.py", start=0, end=5)
    assert value.dict() == {"filename": "main.py", "start": 0, "end": 5}
    assert "SourceRange(filename=" in repr(value)


def test_native_exception_from_monty_error():
    error = MontyRuntimeError("ValueError", "bad")
    native = error.exception()
    assert isinstance(native, ValueError)
    assert str(native) == "bad"


def test_oserror_aliases(monty_run: RunMonty):
    assert monty_run("IOError is OSError, EnvironmentError is OSError") == (True, True)


def test_uncaught_user_error_inside_function_carries_frames(monty_run: RunMonty):
    code = """
def level_three():
    raise RuntimeError("deep")

def level_two():
    level_three()

def level_one():
    level_two()

level_one()
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    names = [frame.function_name for frame in exc_info.value.traceback()]
    assert names == [None, "level_one", "level_two", "level_three"]


def test_a_bare_assert_carries_no_message(monty_run: RunMonty):
    """CPython's ``assert <expr>`` raises ``AssertionError`` with no message at all."""
    code = """
try:
    assert False
except AssertionError as exc:
    outcome = (str(exc), exc.args)
outcome
"""
    assert monty_run(code) == ("", ())
    code = """
try:
    assert 1 == 2, 'sides differ'
except AssertionError as exc:
    outcome = str(exc)
outcome
"""
    assert monty_run(code) == "sides differ\nassert 1 == 2"


def test_with_exit_failure_is_blamed_on_the_with_statement(monty_run: RunMonty):
    """A failing ``__exit__`` on the normal path reports the ``with`` line, as CPython does."""
    code = """
class CM:
    def __enter__(self):
        return self

    def __exit__(self, typ, val, tb):
        raise ValueError('fail-exit')

with CM():
    pass
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    frames = exc_info.value.traceback()
    assert [frame.line for frame in frames] == [9, 7]
    assert frames[0].function_name is None
    assert frames[1].function_name == "__exit__"


def test_a_deleted_closure_cell_names_a_free_variable(monty_run: RunMonty):
    """Reading or deleting an emptied cell is CPython's free-variable NameError."""
    code = """
def outer():
    value = 1
    def read():
        return value
    del value
    return read

def delete_twice():
    captured = 1
    def clear():
        nonlocal captured
        del captured
    clear()
    return clear

result = []
for maker in (outer, delete_twice):
    try:
        maker()()
    except NameError as exc:
        result.append(str(exc))
result
"""
    message = (
        "cannot access free variable '{}' where it is not associated with a value "
        "in enclosing scope"
    )
    assert monty_run(code) == [message.format("value"), message.format("captured")]


def test_deleting_an_unbound_local_is_an_unbound_local_error(monty_run: RunMonty):
    code = """
shadow = 10
def f():
    del shadow

try:
    f()
except UnboundLocalError as exc:
    outcome = str(exc)
outcome
"""
    assert monty_run(code) == (
        "cannot access local variable 'shadow' where it is not associated with a value"
    )
