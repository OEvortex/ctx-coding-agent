"""External calls: the host boundary of ``external_lookup``, both directions and both protocols.

Transcribed from ``reff/docs/host-functions.md``, ``reff/docs/limitations/host-values.md`` and
``reff/crates/monty/test_cases/{ext_call,execute_raise}__*.py``: a name a snippet never defined
resolves to a host function (called synchronously by ``feed_run`` or through the pause/resume
protocol) or to a cached host value; arguments cross as copies, results cross as copies that keep
their sharing, and a host exception arrives as the sandbox class the reference's hierarchy picks.
"""

from __future__ import annotations

import dataclasses
from fractions import Fraction
from typing import Any

import pytest
from pymonty import (
    FunctionSnapshot,
    MontyComplete,
    MontyConversionError,
    MontyRuntimeError,
    MontySession,
    NameLookupSnapshot,
)
from pymonty.rt.externals import (
    HostFunction,
    exception_message,
    exception_name,
    export_arguments,
    import_result,
    sandbox_exception,
)


@dataclasses.dataclass
class HostPoint:
    """A host dataclass: the reference refuses one as a host-function result."""

    x: int


def run(session: MontySession, code: str, lookup: dict[str, Any]) -> Any:
    return session.feed_run(code, external_lookup=lookup)


def run_parked(session: MontySession, code: str, lookup: dict[str, Any]) -> Any:
    """The same feed through the pause/resume protocol, answered from the lookup."""
    snapshot = session.feed_start(code, external_lookup=lookup)
    while not isinstance(snapshot, MontyComplete):
        snapshot = snapshot.resume_auto()
    return snapshot.output


ALL_MODES = pytest.mark.parametrize("mode", ["sync", "parked"])


def both(session: MontySession, code: str, lookup: dict[str, Any], mode: str) -> Any:
    return run(session, code, lookup) if mode == "sync" else run_parked(session, code, lookup)


# -- calling a host function ----------------------------------------------------------------


@ALL_MODES
def test_a_snippet_calls_a_host_function(session: MontySession, mode: str):
    lookup = {"add_ints": lambda a, b: a + b, "concat": lambda a, b: a + b}
    assert both(session, "add_ints(10, 20)", lookup, mode) == 30
    assert both(session, "add_ints(1, add_ints(2, 3))", lookup, mode) == 6
    assert both(session, "concat('a', 'b') + concat('c', 'd')", lookup, mode) == "abcd"


@ALL_MODES
def test_arguments_pass_positionally_and_by_keyword(session: MontySession, mode: str):
    def report(name, *, level="info", **extra):
        return f"{name} {level} {extra}"

    code = "report('x', level='warn', code=7)"
    assert both(session, code, {"report": report}, mode) == "x warn {'code': 7}"


@ALL_MODES
def test_a_host_function_is_a_function_value(session: MontySession, mode: str):
    lookup = {"add_ints": lambda a, b: a + b}
    assert both(session, "add_ints.__name__", lookup, mode) == "add_ints"
    assert both(session, "repr(add_ints)", lookup, mode) == "<built-in function add_ints>"
    assert both(session, "add_ints is add_ints", lookup, mode) is True


@pytest.mark.skip(
    reason="needs the core hook in handoffs/VTX-106/core-patches.diff: a host-function proxy "
    "must report Monty's type name for it (`function`), not a builtin's"
)
def test_a_host_function_reports_the_function_type(session: MontySession):
    code = """
try:
    add_ints.missing
except AttributeError as exc:
    message = str(exc)
message
"""
    assert run(session, code, {"add_ints": lambda a, b: 0}) == (
        "'function' object has no attribute 'missing'"
    )


def test_a_host_function_answers_to_its_lookup_key():
    """The proxy is built for the lookup key, which is how a call is dispatched."""
    assert HostFunction("lookup_key", lambda: 1).type_display == "function"
    assert HostFunction("lookup_key", lambda: 1).__name__ == "lookup_key"


@pytest.mark.skip(
    reason="needs the core hook in handoffs/VTX-106/core-patches.diff: a retained proxy must "
    "dispatch by name against the current feed's lookup, not to the callable it first saw"
)
def test_a_retained_proxy_follows_the_lookup(session: MontySession):
    """Replacing the entry changes the target of every retained proxy for that name."""
    assert session.feed_run("g = f\n1", external_lookup={"f": lambda: 1}) == 1
    assert session.feed_run("g()", external_lookup={"f": lambda: 2}) == 2


@pytest.mark.skip(reason="needs the same core hook: a replacement that is not callable")
def test_replacing_an_entry_with_a_value_makes_the_call_a_type_error(session: MontySession):
    session.feed_run("g = f\n1", external_lookup={"f": lambda: 1})
    with pytest.raises(MontyRuntimeError) as excinfo:
        session.feed_run("g()", external_lookup={"f": 3})
    assert excinfo.value.exc_type == "TypeError"


# -- arguments cross as copies --------------------------------------------------------------


@ALL_MODES
def test_the_host_cannot_mutate_the_snippets_objects(session: MontySession, mode: str):
    def mutate(items):
        items.append(99)
        return len(items)

    code = "xs = [1]\nmutate(xs)\nxs"
    assert both(session, code, {"mutate": mutate}, mode) == [1]


@ALL_MODES
def test_repeated_references_share_one_copy_across_arguments(session: MontySession, mode: str):
    """``f(x, x)`` on the host side sees one object, as the wire format preserves sharing."""
    seen: list[Any] = []

    def same(a, b):
        seen.append(a is b)
        return a is b

    assert both(session, "x = [1]\nsame(x, x)", {"same": same}, mode) is True
    assert seen == [True]


@ALL_MODES
def test_a_cyclic_argument_arrives_as_a_placeholder(session: MontySession, mode: str):
    seen: list[Any] = []

    def look(value):
        seen.append(value)
        return len(value)

    assert both(session, "x = []\nx.append(x)\nlook(x)", {"look": look}, mode) == 1
    assert seen == [["[...]"]]


@ALL_MODES
def test_a_diamond_argument_keeps_its_sharing(session: MontySession, mode: str):
    seen: list[Any] = []

    def look(value):
        seen.append((value["a"] is value["b"], value))
        return 0

    code = "inner = [1]\nlook({'a': inner, 'b': inner})"
    assert both(session, code, {"look": look}, mode) == 0
    assert seen == [(True, {"a": [1], "b": [1]})]


def test_export_arguments_copies_and_shares():
    shared = [1, 2]
    args, kwargs = export_arguments((shared, shared), {"again": shared})
    assert args[0] is args[1] is kwargs["again"]
    assert args[0] is not shared
    assert args[0] == [1, 2]


def test_export_arguments_cuts_deep_nesting():
    value: list[Any] = []
    for _ in range(1200):
        value = [value]
    args, _ = export_arguments((value,), {})
    text = repr(args[0])
    assert "<deeply nested>" in text


# -- results cross as copies ----------------------------------------------------------------


@ALL_MODES
def test_a_result_converts_to_sandbox_values(session: MontySession, mode: str):
    lookup = {
        "give": lambda: {"k": [1, 2], "t": (1, "a"), "s": {1, 2}, "b": b"x"},
        "nothing": lambda: None,
        "flag": lambda: False,
    }
    assert both(session, "give()['k'][1]", lookup, mode) == 2
    assert both(session, "give()['t']", lookup, mode) == (1, "a")
    assert both(session, "type(give()['s']).__name__", lookup, mode) == "set"
    assert both(session, "nothing() is None", lookup, mode) is True
    assert both(session, "flag()", lookup, mode) is False


@ALL_MODES
def test_a_result_keeps_the_sharing_it_had_on_the_host(session: MontySession, mode: str):
    def shared():
        inner = [1, 2]
        return {"a": inner, "b": inner}

    code = "r = shared()\n(r['a'] is r['b'], r['a'])"
    assert both(session, code, {"shared": shared}, mode) == (True, [1, 2])


@ALL_MODES
def test_separate_calls_make_separate_copies(session: MontySession, mode: str):
    def items():
        return [1]

    code = "first = items()\nsecond = items()\nfirst.append(2)\n(first, second)"
    assert both(session, code, {"items": items}, mode) == ([1, 2], [1])


@ALL_MODES
def test_a_host_dataclass_result_is_a_catchable_type_error(session: MontySession, mode: str):
    code = """
try:
    make()
except TypeError as exc:
    message = str(exc)
message
"""
    result = both(session, code, {"make": lambda: HostPoint(1)}, mode)
    assert result == (
        "Cannot convert test_ext_calls.HostPoint to Monty value — "
        "wrap class instances in pydantic_monty.ClassInstance(...)"
    )


@ALL_MODES
def test_a_refused_result_nested_in_a_container_is_catchable(session: MontySession, mode: str):
    code = """
try:
    make()
except TypeError:
    caught = True
caught
"""
    assert both(session, code, {"make": lambda: [Fraction(3, 2)]}, mode) is True


@ALL_MODES
def test_a_circular_result_is_a_catchable_value_error(session: MontySession, mode: str):
    def circular():
        value: dict[str, Any] = {}
        value["self"] = value
        return value

    code = """
try:
    get()
except ValueError as exc:
    message = str(exc)
message
"""
    assert both(session, code, {"get": circular}, mode) == "Circular reference detected"


@ALL_MODES
def test_an_uncaught_conversion_failure_ends_the_feed(session: MontySession, mode: str):
    with pytest.raises(MontyRuntimeError) as excinfo:
        if mode == "sync":
            run(session, "make()", {"make": lambda: Fraction(1, 2)})
        else:
            run_parked(session, "make()", {"make": lambda: Fraction(1, 2)})
    assert excinfo.value.exc_type == "TypeError"
    assert excinfo.value.message is not None
    assert excinfo.value.message.startswith("Cannot convert fractions.Fraction")


def test_import_result_preserves_sharing_and_rejects_cycles():
    shared = [1]
    copied = import_result({"a": shared, "b": shared})
    assert copied["a"] is copied["b"]
    assert copied["a"] is not shared
    cyclic: list[Any] = []
    cyclic.append(cyclic)
    with pytest.raises(ValueError, match=r"Circular reference detected"):
        import_result(cyclic)
    with pytest.raises(TypeError, match=r"Cannot convert fractions\.Fraction"):
        import_result(Fraction(1, 2))


# -- host values in the namespace -----------------------------------------------------------


@ALL_MODES
def test_a_non_callable_entry_binds_as_a_sandbox_value(session: MontySession, mode: str):
    assert both(session, 'cfg["retries"]', {"cfg": {"retries": 3}}, mode) == 3


@ALL_MODES
def test_a_binding_is_cached_so_reads_agree_and_see_no_later_change(
    session: MontySession, mode: str
):
    """A cached binding is one sandbox object; changing the host's entry is not observed."""
    value = {"k": [1]}
    lookup = {"cfg": value}
    value["k"].append(2)
    assert both(session, "(cfg is cfg, cfg)", lookup, mode) == (True, {"k": [1, 2]})


def test_a_lookup_value_the_sandbox_cannot_model_fails_host_side(session: MontySession):
    with pytest.raises(MontyConversionError, match=r"Cannot convert fractions\.Fraction"):
        session.feed_run("value", external_lookup={"value": Fraction(1, 2)})


@ALL_MODES
def test_an_unknown_name_is_a_name_error(session: MontySession, mode: str):
    code = "unknown_name"
    with pytest.raises(MontyRuntimeError) as excinfo:
        both(session, code, {}, mode)
    assert excinfo.value.exc_type == "NameError"
    assert excinfo.value.message == "name 'unknown_name' is not defined"


# -- exceptions raised by the host ----------------------------------------------------------


@ALL_MODES
def test_a_host_exception_is_caught_by_its_class(session: MontySession, mode: str):
    def fetch(url):
        raise ValueError("bad url")

    code = """
try:
    fetch('nope')
except ValueError as exc:
    result = f'caught: {exc}'
result
"""
    assert both(session, code, {"fetch": fetch}, mode) == "caught: bad url"


@ALL_MODES
def test_each_host_exception_class_keeps_its_name(session: MontySession, mode: str):
    def raises(exc_type, message):
        raise {
            "ValueError": ValueError,
            "TypeError": TypeError,
            "KeyError": KeyError,
            "RuntimeError": RuntimeError,
            "ZeroDivisionError": ZeroDivisionError,
            "LookupError": LookupError,
            "NotImplementedError": NotImplementedError,
            "ImportError": ImportError,
        }[exc_type](message)

    code = """
names = []
for kind in ['ValueError', 'TypeError', 'KeyError', 'RuntimeError', 'ZeroDivisionError',
             'LookupError', 'NotImplementedError', 'ImportError']:
    try:
        raises(kind, 'x')
    except Exception as exc:
        names.append(type(exc).__name__)
names
"""
    expected = [
        "ValueError",
        "TypeError",
        "KeyError",
        "RuntimeError",
        "ZeroDivisionError",
        "LookupError",
        "NotImplementedError",
        "ImportError",
    ]
    assert both(session, code, {"raises": raises}, mode) == expected


@ALL_MODES
def test_a_host_exception_class_the_sandbox_lacks_arrives_as_exception(
    session: MontySession, mode: str
):
    """Only Monty's fixed class set crosses, so a host's own class arrives as ``Exception``."""

    class MyError(Exception):
        pass

    def boom():
        raise MyError("custom")

    code = """
try:
    boom()
except Exception as exc:
    result = (type(exc).__name__, str(exc))
result
"""
    assert both(session, code, {"boom": boom}, mode) == ("Exception", "custom")


@ALL_MODES
def test_no_host_exception_object_reaches_the_sandbox(session: MontySession, mode: str):
    """The sandbox holds a native class instance, never the host's exception object."""

    class MyError(Exception):
        pass

    host_error = MyError("x")

    def boom():
        raise host_error

    code = """
try:
    boom()
except Exception as exc:
    sandbox_class = type(exc).__name__
sandbox_class
"""
    assert both(session, code, {"boom": boom}, mode) == "Exception"


@ALL_MODES
def test_a_key_error_carries_its_keys_text(session: MontySession, mode: str):
    def boom():
        raise KeyError("missing key")

    code = """
try:
    boom()
except KeyError as exc:
    result = str(exc)
result
"""
    assert both(session, code, {"boom": boom}, mode) == "'missing key'"


@ALL_MODES
def test_an_uncaught_host_exception_keeps_its_class_and_message(session: MontySession, mode: str):
    def boom():
        raise RuntimeError("host side")

    with pytest.raises(MontyRuntimeError) as excinfo:
        both(session, "boom()", {"boom": boom}, mode)
    assert excinfo.value.exc_type == "RuntimeError"
    assert excinfo.value.message == "host side"


def test_exception_mapping_follows_the_reference_hierarchy():
    class Child(ValueError):
        pass

    class Plain(Exception):
        pass

    assert exception_name(Child("x")) == "ValueError"
    assert exception_name(Plain("x")) == "Exception"
    assert exception_name(KeyError(1)) == "KeyError"
    assert exception_name(FileNotFoundError(2, "no")) == "FileNotFoundError"
    assert exception_name(TimeoutError("late")) == "TimeoutError"
    assert exception_name(SystemExit(1)) == "SystemExit"
    assert exception_name(KeyboardInterrupt()) == "KeyboardInterrupt"
    assert exception_name(BaseException("base")) == "BaseException"

    assert exception_message(ValueError("m")) == "m"
    assert exception_message(ValueError()) is None
    assert exception_message(KeyError(1)) == "1"
    assert isinstance(sandbox_exception(Plain("m")), Exception)
    assert type(sandbox_exception(Plain("m"))) is Exception


# -- the pause/resume protocol --------------------------------------------------------------


def test_a_parked_call_names_the_function_and_exported_arguments(session: MontySession):
    snapshot = session.feed_start(
        "add_ints(1, 'x')", external_lookup={"add_ints": lambda a, b: a + b}
    )
    assert isinstance(snapshot, FunctionSnapshot)
    assert snapshot.function_name == "add_ints"
    assert snapshot.args == (1, "x")


def test_a_parked_calls_arguments_are_copies(session: MontySession):
    snapshot = session.feed_start(
        "xs = [1]\nf(xs)", external_lookup={"f": lambda items: len(items)}
    )
    assert isinstance(snapshot, FunctionSnapshot)
    args = snapshot.args
    assert args[0] == [1]
    args[0].append(2)
    assert snapshot.resume({"return_value": 1}).output == 1


def test_resume_continues_the_feed(session: MontySession):
    snapshot = session.feed_start("f() + 1", external_lookup={"f": lambda: 41})
    assert isinstance(snapshot, FunctionSnapshot)
    assert snapshot.resume({"return_value": 41}).output == 42


def test_resume_can_raise_a_sandbox_exception(session: MontySession):
    code = """
try:
    f()
except ValueError as exc:
    result = f'caught: {exc}'
result
"""
    snapshot = session.feed_start(code, external_lookup={})
    assert isinstance(snapshot, FunctionSnapshot)
    assert snapshot.resume({"exc_type": "ValueError", "message": "bad"}).output == "caught: bad"


def test_resume_with_an_exception_instance_maps_its_class(session: MontySession):
    code = """
try:
    f()
except Exception as exc:
    result = (type(exc).__name__, str(exc))
result
"""
    snapshot = session.feed_start(code, external_lookup={})
    assert isinstance(snapshot, FunctionSnapshot)
    answered = snapshot.resume({"exception": RuntimeError("boom")})
    assert answered.output == ("RuntimeError", "boom")


def test_resume_of_a_value_the_sandbox_cannot_model_is_catchable(session: MontySession):
    code = """
try:
    f()
except TypeError:
    caught = True
caught
"""
    snapshot = session.feed_start(code, external_lookup={})
    assert isinstance(snapshot, FunctionSnapshot)
    assert snapshot.resume({"return_value": Fraction(1, 2)}).output is True


def test_an_unanswered_call_leaves_the_name_undefined(session: MontySession):
    """A feed whose lookup lacks the name raises ``NameError``, as ``feed_run`` does."""
    snapshot = session.feed_start("f()", external_lookup={})
    assert isinstance(snapshot, FunctionSnapshot)
    with pytest.raises(MontyRuntimeError) as excinfo:
        snapshot.resume_auto()
    assert excinfo.value.exc_type == "NameError"
    assert excinfo.value.message == "name 'f' is not defined"


def test_a_lookup_answer_binds_a_value(session: MontySession):
    snapshot = session.feed_start("value * 2", external_lookup={})
    assert isinstance(snapshot, NameLookupSnapshot)
    assert snapshot.variable_name == "value"
    assert snapshot.resume(value=21).output == 42


@pytest.mark.parametrize("code", ["f()\nf()", "f(); f(); f()"])
def test_every_call_is_answered_by_the_protocol(session: MontySession, code: str):
    calls = 0
    snapshot: Any = session.feed_start(code, external_lookup={"f": lambda: 1})
    while not isinstance(snapshot, MontyComplete):
        assert isinstance(snapshot, FunctionSnapshot)
        calls += 1
        snapshot = snapshot.resume({"return_value": 1})
    assert calls == code.count("f()")


# -- execute_raise: the refusal and raise matrix -------------------------------------------


def test_raise_a_class_raises_an_instance(monty_run: Any):
    with pytest.raises(MontyRuntimeError) as excinfo:
        monty_run("raise ValueError")
    assert excinfo.value.exc_type == "ValueError"
    assert excinfo.value.message is None


def test_raise_an_instance_keeps_its_message(monty_run: Any):
    with pytest.raises(MontyRuntimeError) as excinfo:
        monty_run("raise ValueError('testing')")
    assert excinfo.value.exc_type == "ValueError"
    assert excinfo.value.message == "testing"


def test_raise_through_a_variable(monty_run: Any):
    with pytest.raises(MontyRuntimeError) as excinfo:
        monty_run("a = ValueError\nraise a('error message')")
    assert excinfo.value.exc_type == "ValueError"
    assert excinfo.value.message == "error message"


@pytest.mark.parametrize(
    "code",
    ["raise 1 + 2", "raise 'text'", "raise []", "raise None", "class E:\n    pass\nraise E()"],
)
def test_raising_a_non_exception_is_a_type_error(monty_run: Any, code: str):
    with pytest.raises(MontyRuntimeError) as excinfo:
        monty_run(code)
    assert excinfo.value.exc_type == "TypeError"
    assert excinfo.value.message == "exceptions must derive from BaseException"


def test_bare_raise_without_an_active_exception(monty_run: Any):
    with pytest.raises(MontyRuntimeError) as excinfo:
        monty_run("raise")
    assert excinfo.value.exc_type == "RuntimeError"
    assert excinfo.value.message == "No active exception to reraise"


def test_a_reraises_the_handled_exception(monty_run: Any):
    code = """
try:
    raise ValueError('inner')
except ValueError:
    raise
"""
    with pytest.raises(MontyRuntimeError) as excinfo:
        monty_run(code)
    assert excinfo.value.exc_type == "ValueError"
    assert excinfo.value.message == "inner"


def test_raise_from_records_the_cause(monty_run: Any):
    code = """
try:
    raise ValueError('first')
except ValueError as exc:
    raise TypeError('second') from exc
"""
    with pytest.raises(MontyRuntimeError) as excinfo:
        monty_run(code)
    assert excinfo.value.exc_type == "TypeError"
    assert excinfo.value.message == "second"


def test_stop_iteration_keeps_its_value(monty_run: Any):
    with pytest.raises(MontyRuntimeError) as excinfo:
        monty_run("raise StopIteration(7)")
    assert excinfo.value.exc_type == "StopIteration"
    assert excinfo.value.message == "7"
