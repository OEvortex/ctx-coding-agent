"""The public contract: names, zero-dependency imports, sessions and collectors."""

from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest
import sandbox
from sandbox import (
    AsyncFunctionSnapshot,
    AsyncFutureSnapshot,
    AsyncNameLookupSnapshot,
    CollectStreams,
    CollectString,
    Frame,
    FunctionSnapshot,
    FutureSnapshot,
    Monty,
    MontyComplete,
    MontyConfigurationError,
    MontyConnectError,
    MontyConversionError,
    MontyCrashedError,
    MontyDisconnectError,
    MontyError,
    MontyRefusedError,
    MontyRuntimeError,
    MontySession,
    MontyShutdown,
    MontySyntaxError,
    MontyTypingError,
    NameLookupSnapshot,
    SourceRange,
)

STDLIB = frozenset(sys.stdlib_module_names)


def test_end_to_end_contract():
    assert Monty().checkout().feed_run("1 + 2") == 3


def test_context_manager_shape():
    with Monty() as pool, pool.checkout() as session:
        assert isinstance(session, MontySession)
        assert session.feed_run("6 * 7") == 42


def test_public_names_exist():
    expected = {
        "Monty",
        "MontySession",
        "MontyComplete",
        "MontyError",
        "MontySyntaxError",
        "MontyRuntimeError",
        "MontyConversionError",
        "MontyTypingError",
        "MontyConfigurationError",
        "MontyCrashedError",
        "MontyDisconnectError",
        "MontyConnectError",
        "MontyRefusedError",
        "MontyShutdown",
        "FunctionSnapshot",
        "AsyncFunctionSnapshot",
        "NameLookupSnapshot",
        "AsyncNameLookupSnapshot",
        "FutureSnapshot",
        "AsyncFutureSnapshot",
        "CollectStreams",
        "CollectString",
        "Frame",
        "SourceRange",
        "NOT_HANDLED",
        "MountDir",
        "ResourceLimits",
        "ExcType",
        "__version__",
    }
    assert expected <= set(dir(sandbox))


def test_exception_hierarchy():
    for error in (
        MontySyntaxError,
        MontyRuntimeError,
        MontyConversionError,
        MontyTypingError,
        MontyConfigurationError,
        MontyCrashedError,
        MontyDisconnectError,
        MontyConnectError,
        MontyRefusedError,
        MontyShutdown,
    ):
        assert issubclass(error, MontyError)
    assert issubclass(MontyError, Exception)


def test_session_state_persists_between_feeds():
    with Monty().checkout() as session:
        session.feed_run("counter = 0")
        session.feed_run("counter += 1")
        assert session.feed_run("counter") == 1


def test_separate_sessions_are_isolated():
    pool = Monty()
    with pool.checkout() as first, pool.checkout() as second:
        first.feed_run("value = 1")
        with pytest.raises(MontyRuntimeError):
            second.feed_run("value")


def test_print_goes_to_collect_string():
    collector = CollectString()
    with Monty().checkout() as session:
        session.feed_run('print("hello")', print_callback=collector)
    assert collector.output == "hello\n"


def test_print_goes_to_collect_streams():
    collector = CollectStreams()
    with Monty().checkout() as session:
        session.feed_run('print("a")\nprint("b")', print_callback=collector)
    assert collector.output == [("stdout", "a\n"), ("stdout", "b\n")]


def test_print_goes_to_callback():
    seen: list[tuple[str, str]] = []
    with Monty().checkout() as session:
        session.feed_run(
            'print("x", sep="")', print_callback=lambda stream, text: seen.append((stream, text))
        )
    assert seen == [("stdout", "x\n")]


def test_print_rejects_bad_callback():
    with Monty().checkout() as session, pytest.raises(TypeError):
        session.feed_run("print(1)", print_callback=42)


def test_collector_limits_are_configurable():
    collector = CollectString(max_bytes=4)
    with Monty().checkout() as session, pytest.raises(MontyRuntimeError):
        session.feed_run('print("a" * 20)', print_callback=collector)


def test_external_lookup_is_callable_from_the_sandbox():
    with Monty().checkout() as session:
        result = session.feed_run(
            "kcal = nutrition('chocolate bar')['kcal']\n"
            'print(f"a chocolate bar powers a {bulb_watts} W bulb for '
            '{kcal * 4184 / (bulb_watts * 3600):.1f} hours")',
            inputs={"bulb_watts": 10},
            external_lookup={"nutrition": lambda food: {"kcal": 230}},
            print_callback=CollectString(),
        )
        assert result is None


def test_external_lookup_returns_convertible_values():
    with Monty().checkout() as session:
        result = session.feed_run("add(1, 2)", external_lookup={"add": lambda a, b: a + b})
    assert result == 3


def test_syntax_error_is_monty_syntax_error():
    with pytest.raises(MontySyntaxError) as exc_info:
        Monty().checkout().feed_run("def (")
    assert isinstance(exc_info.value, MontyError)
    assert exc_info.value.traceback()


def test_not_implemented_phases_say_which_phase():
    with Monty().checkout() as session:
        # feed_start and dump() are live with phase P3's pause/resume protocol; mounts are live
        # too, so an unmounted path is denied, and only the os= handler still names its phase.
        assert session.feed_start("1 + 1").output == 2
        dumped = session.dump()
        with Monty().checkout() as restored:
            restored.load_session(dumped)
            assert restored.feed_run("2 + 2") == 4
        with pytest.raises(MontyRuntimeError, match="Permission denied"):
            session.feed_run('open("x")')
        assert session.feed_run("import math\nmath.pi > 3.14") is True
        with pytest.raises(MontyRuntimeError, match="No module named 'socket'"):
            session.feed_run("import socket")


def test_snapshot_dumps_round_trip():
    position = SourceRange(filename="main.py", start=4, end=9)
    snapshot = FunctionSnapshot(
        call_id=1, function_name="nutrition", args=("bar",), position=position
    )
    restored = FunctionSnapshot.load(snapshot.dump())
    assert restored == snapshot
    with pytest.raises(RuntimeError, match="detached record"):
        snapshot.resume({})
    for other in (NameLookupSnapshot(variable_name="x"), FutureSnapshot(pending_call_ids=(1, 2))):
        assert type(other).load(other.dump()) == other
    async_function = AsyncFunctionSnapshot(call_id=2, function_name="f", args=(1,))
    assert AsyncFunctionSnapshot.load(async_function.dump()) == async_function
    assert AsyncNameLookupSnapshot.load(AsyncNameLookupSnapshot(variable_name="y").dump())
    assert AsyncFutureSnapshot.load(AsyncFutureSnapshot(pending_call_ids=(3,)).dump())


def test_monty_complete_repr():
    complete = MontyComplete(5)
    assert complete.output == 5
    assert repr(complete) == "MontyComplete(output=5)"


def test_limits_are_validated():
    with pytest.raises(ValueError):
        Monty().checkout(limits={"nope": 1})
    with pytest.raises(TypeError):
        Monty().checkout(limits={"max_memory": "big"})
    assert Monty().checkout(limits={"max_memory": 1024}).feed_run("1") == 1


def test_recursion_limit_is_honoured():
    session = Monty().checkout(limits={"max_recursion_depth": 20})
    with pytest.raises(MontyRuntimeError) as exc_info:
        session.feed_run("def f(n):\n    return f(n + 1)\nf(0)")
    assert exc_info.value.exc_type == "RecursionError"


def test_type_check_checks_each_snippet():
    """P4 lands the checker: a clean snippet runs, a broken one raises before it does."""
    session = Monty().checkout(type_check=True)
    assert session.feed_run("x: int = 1\nx + 1") == 2
    with pytest.raises(MontyTypingError):
        session.feed_run("y: int = 'text'")


def test_unexpected_pool_kwargs_are_rejected():
    with pytest.raises(TypeError):
        Monty(nope=1)


def test_importing_sandbox_pulls_in_nothing_third_party():
    """The package must import and run on a bare interpreter: stdlib and sandbox only."""
    script = textwrap.dedent(
        """
        import sys

        before = set(sys.modules)
        import sandbox

        assert sandbox.Monty().checkout().feed_run('1 + 2') == 3
        added = set(sys.modules) - before
        stdlib = set(sys.stdlib_module_names)
        third_party = sorted(
            name
            for name in added
            if name.split('.')[0] not in stdlib
            and not name.startswith('sandbox')
            and name != '_distutils_hack'
        )
        print(third_party)
        """
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "[]", completed.stdout


def test_distribution_declares_no_dependencies():
    metadata = subprocess.run(
        [
            sys.executable,
            "-c",
            "from importlib.metadata import requires; import json; "
            "print(json.dumps(requires('ctx-sandbox')))",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert metadata.stdout.strip() in ("None", "[]", "null")


def test_frame_dict_and_repr():
    frame = Frame(
        filename="main.py",
        line=3,
        column=1,
        end_line=3,
        end_column=9,
        function_name="f",
        source_line="1 / 0",
    )
    assert frame.dict()["line"] == 3
    assert repr(frame) == "Frame(filename='main.py', line=3, column=1, function_name='f')"
