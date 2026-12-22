"""Pause/resume and snapshots: the phase P3 host boundaries.

Transcribed from ``reff/docs/snapshots.md`` and the reference ``tests/test_feed_start.py``:
``feed_start`` hands control back at every host boundary, ``resume`` answers it, and a dump replays
a suspended feed into a fresh session. Where the reference serialises the worker's heap, this port
replays the feed's journal of host answers (see ``sandbox/snapshots.py``), which is observable only
through the replay cost, so the protocol tests below are the reference's.
"""

from __future__ import annotations

import json
import sys
from typing import Any, cast

import pytest
from conftest import RunMonty
from sandbox import (
    FunctionSnapshot,
    FutureSnapshot,
    Monty,
    MontyComplete,
    MontyRuntimeError,
    MontySession,
    NameLookupSnapshot,
    SourceRange,
)

FORMAT_HEADER = b"SANDBOX1\n"


def snapshot_of(session: MontySession, code: str, **kwargs: object) -> FunctionSnapshot:
    snapshot = session.feed_start(code, **kwargs)
    assert isinstance(snapshot, FunctionSnapshot), snapshot
    return snapshot


# -- the call boundary ----------------------------------------------------------------------


def test_function_call_suspends_then_completes(session: MontySession):
    snap = snapshot_of(session, "x = add(2, 3)\nx * 10")
    assert snap.function_name == "add"
    assert snap.args == (2, 3)
    assert snap.kwargs == {}
    assert snap.is_os_function is False
    assert snap.object_id is None
    assert snap.call_id == 1
    done = snap.resume({"return_value": 5})
    assert isinstance(done, MontyComplete)
    assert done.output == 50


def test_kwargs_surface_unchanged(session: MontySession):
    snap = snapshot_of(session, 'greet(name="ada", times=2)')
    assert snap.function_name == "greet"
    assert snap.args == ()
    assert snap.kwargs == {"name": "ada", "times": 2}


def test_arguments_are_copied_across_the_boundary(session: MontySession):
    """Args reach the host as ordinary host values, so the host cannot mutate the sandbox."""
    snap = snapshot_of(session, "f([1, 2], {'k': [3]})")
    items, mapping = snap.args
    assert items == [1, 2]
    items.append(99)
    mapping["k"].append(4)
    done = snap.resume({"return_value": "ok"})
    assert done.output == "ok"


def test_sequence_of_suspensions_in_one_feed(session: MontySession):
    snap = snapshot_of(session, "a = f()\nb = g(a)\nb * 2")
    assert (snap.function_name, snap.args) == ("f", ())
    second = snap.resume({"return_value": 3})
    assert isinstance(second, FunctionSnapshot)
    assert (second.function_name, second.args) == ("g", (3,))
    assert second.call_id > snap.call_id
    assert second.resume({"return_value": 10}).output == 20


def test_resume_with_a_return_value_of_every_convertible_shape(session: MontySession):
    snap = snapshot_of(session, "f()")
    done = snap.resume({"return_value": {"a": [1, (2, {3})], "b": None}})
    assert done.output == {"a": [1, (2, {3})], "b": None}


def test_resume_with_exception_instance(session: MontySession):
    code = "r = None\ntry:\n    boom()\nexcept ValueError as e:\n    r = str(e)\nr"
    snap = snapshot_of(session, code)
    done = snap.resume({"exception": ValueError("nope")})
    assert done.output == "nope"


def test_resume_with_exc_type_and_message(session: MontySession):
    code = "r = None\ntry:\n    boom()\nexcept ValueError as e:\n    r = str(e)\nr"
    snap = snapshot_of(session, code)
    done = snap.resume({"exc_type": "ValueError", "message": "bad"})
    assert done.output == "bad"


def test_resume_with_unknown_exc_type_is_rejected_without_consuming(session: MontySession):
    snap = snapshot_of(session, "f()")
    with pytest.raises(RuntimeError, match="unknown exception type 'Nope'"):
        snap.resume({"exc_type": "Nope", "message": "x"})
    assert snap.resume({"return_value": 7}).output == 7


@pytest.mark.parametrize(
    "result", [{}, {"return_value": 1, "exception": ValueError()}, {"bogus": 1}, "not-a-dict"]
)
def test_resume_argument_shapes_are_validated(session: MontySession, result: object):
    snap = snapshot_of(session, "f()")
    with pytest.raises(TypeError):
        snap.resume(cast(dict[str, Any], result))
    assert snap.resume({"return_value": 1}).output == 1


def test_future_answer_yields_an_awaitable(session: MontySession):
    """``{'future': value}`` answers a call with an awaitable, which the snippet may await."""
    snap = snapshot_of(session, "await f()")
    assert snap.resume({"future": 7}).output == 7


def test_resume_not_handled_is_only_for_os_calls(session: MontySession):
    snap = snapshot_of(session, "f()")
    with pytest.raises(RuntimeError, match="only valid for OS function snapshots"):
        snap.resume_not_handled()
    assert snap.resume({"return_value": 1}).output == 1


def test_double_resume_raises(session: MontySession):
    snap = snapshot_of(session, "f()")
    snap.resume({"return_value": 1})
    with pytest.raises(RuntimeError, match="already been resumed"):
        snap.resume({"return_value": 2})


def test_feed_while_suspended_raises(session: MontySession):
    snapshot_of(session, "f()")
    with pytest.raises(RuntimeError, match="feed called while a suspension is awaiting an answer"):
        session.feed_run("1 + 1")
    with pytest.raises(RuntimeError, match="feed called while a suspension is awaiting an answer"):
        session.feed_start("1 + 1")


def test_prints_before_a_suspension_reach_the_callback(session: MontySession):
    printed: list[tuple[str, str]] = []
    snap = snapshot_of(
        session,
        'print("before")\nf()\nprint("after")',
        print_callback=lambda stream, text: printed.append((stream, text)),
    )
    assert printed == [("stdout", "before\n")]
    snap.resume({"return_value": None})
    assert printed == [("stdout", "before\n"), ("stdout", "after\n")]


def test_external_lookup_values_that_are_not_callable_bind_directly(session: MontySession):
    """A non-callable ``external_lookup`` entry binds in the namespace; no boundary is crossed."""
    assert session.feed_run("n + 1", external_lookup={"n": 41}) == 42
    assert isinstance(session.feed_start("n * 2", external_lookup={"n": 21}), MontyComplete)


# -- the name-lookup boundary ---------------------------------------------------------------------


def test_undefined_name_suspends_as_a_lookup(session: MontySession):
    snap = session.feed_start("missing + 1")
    assert isinstance(snap, NameLookupSnapshot)
    assert snap.variable_name == "missing"
    assert snap.object_id is None
    assert snap.resume(value=41).output == 42


def test_name_lookup_resume_with_explicit_none_binds_none(session: MontySession):
    snap = session.feed_start("x = missing\nx is None")
    assert isinstance(snap, NameLookupSnapshot)
    assert snap.resume(value=None).output is True


def test_name_lookup_without_a_value_raises_name_error(session: MontySession):
    snap = session.feed_start("missing + 1")
    assert isinstance(snap, NameLookupSnapshot)
    with pytest.raises(MontyRuntimeError) as exc_info:
        snap.resume()
    assert str(exc_info.value) == "NameError: name 'missing' is not defined"


def test_calling_an_unknown_name_is_a_function_snapshot_not_a_lookup(session: MontySession):
    """A *called* undefined name is a host-function boundary, exactly as in ``feed_run``."""
    snap = session.feed_start("fetch(1)")
    assert isinstance(snap, FunctionSnapshot)
    assert snap.function_name == "fetch"
    assert snap.args == (1,)


def test_a_called_name_is_answered_as_the_calls_result(session: MontySession):
    """The parked call *is* the boundary, so the answer is the expression's value."""
    snap = session.feed_start("fetch(1) + 1")
    assert isinstance(snap, FunctionSnapshot)
    assert snap.resume({"return_value": 5}).output == 6


def test_an_answered_name_is_cached_in_its_slot(session: MontySession):
    """Monty caches the answer in the name's own slot, so the next read does not ask again.

    ``crates/monty/src/run_progress.rs::resume_lookup``: "a namespace lookup also caches it in its
    slot", which is why a host that changes its ``external_lookup`` entry after a read is not
    observed by later reads (``docs/limitations/host-values.md``).
    """
    snap = session.feed_start("missing + missing")
    assert isinstance(snap, NameLookupSnapshot)
    assert snap.resume(value=1).output == 2


def test_one_write_of_a_name_does_not_answer_another(session: MontySession):
    """Two *different* undefined names are two lookups; the cache is per name."""
    snap = session.feed_start("first + second")
    assert isinstance(snap, NameLookupSnapshot)
    assert snap.variable_name == "first"
    second = snap.resume(value=1)
    assert isinstance(second, NameLookupSnapshot)
    assert second.variable_name == "second"
    assert second.resume(value=2).output == 3


# -- where execution stopped ----------------------------------------------------------------


def test_function_call_position_points_at_the_call(session: MontySession):
    code = "x = 1\ny = add(x, 2) + 1"
    snap = snapshot_of(session, code)
    assert snap.position is not None
    assert snap.position.filename == "<python-input-0>"
    assert code.encode()[snap.position.start : snap.position.end].decode() == "add(x, 2)"
    assert snap.position == SourceRange(filename="<python-input-0>", start=10, end=19)
    assert repr(snap.position) == "SourceRange(filename='<python-input-0>', start=10, end=19)"


def test_position_counts_utf8_bytes(session: MontySession):
    code = "x = 'é'\ny = add(x, 2)"
    snap = snapshot_of(session, code)
    assert snap.position is not None
    assert (snap.position.start, snap.position.end) == (13, 22)
    assert code.encode()[snap.position.start : snap.position.end].decode() == "add(x, 2)"


def test_positions_are_numbered_per_feed(session: MontySession):
    session.feed_run("x = 1")
    snap = snapshot_of(session, "f()")
    assert snap.position is not None
    assert snap.position.filename == "<python-input-1>"


def test_name_lookup_position(session: MontySession):
    code = "total = 1 + missing"
    snap = session.feed_start(code)
    assert isinstance(snap, NameLookupSnapshot)
    assert snap.position is not None
    assert code.encode()[snap.position.start : snap.position.end].decode() == "missing"


def test_position_inside_a_function_from_an_earlier_feed(session: MontySession):
    session.feed_run("def helper(n):\n    return fetch(n)")
    snap = snapshot_of(session, "helper(3)")
    assert snap.position is not None
    assert snap.position.filename == "<python-input-0>"
    assert snap.position.start == 26
    assert snap.position.end == 34


def test_position_inside_eval_indexes_the_eval_string(session: MontySession):
    snap = snapshot_of(session, "eval('1 + fetch()')")
    assert snap.position is not None
    assert snap.position.filename == "<string>"
    assert (snap.position.start, snap.position.end) == (4, 11)


# -- driving automatically ------------------------------------------------------------------


def test_resume_auto_answers_from_external_lookup(session: MontySession):
    snap = snapshot_of(
        session,
        'greet(name) + "!"',
        inputs={"name": "Ada"},
        external_lookup={"greet": lambda name: f"hello {name}"},
    )
    assert snap.resume_auto().output == "hello Ada!"


def test_resume_auto_drives_a_whole_feed(session: MontySession):
    snap = session.feed_start(
        "a = double(2)\nb = double(a)\na + b", external_lookup={"double": lambda n: n * 2}
    )
    steps = 0
    while not isinstance(snap, MontyComplete):
        snap = snap.resume_auto()
        steps += 1
    assert snap.output == 12
    assert steps == 2


def test_resume_auto_raises_host_errors_inside_the_sandbox(session: MontySession):
    def boom() -> None:
        raise ValueError("refused")

    snap = snapshot_of(session, "f()", external_lookup={"f": boom})
    with pytest.raises(MontyRuntimeError) as exc_info:
        snap.resume_auto()
    assert str(exc_info.value) == "ValueError: refused"


def test_resume_auto_leaves_an_unknown_name_undefined(session: MontySession):
    snap = snapshot_of(session, "fetch()", external_lookup={})
    with pytest.raises(MontyRuntimeError) as exc_info:
        snap.resume_auto()
    assert str(exc_info.value) == "NameError: name 'fetch' is not defined"


def test_resume_auto_on_a_name_lookup_uses_external_lookup(session: MontySession):
    session.feed_run("kept = 1")
    snap = session.feed_start("kept_from_host + 1")
    assert isinstance(snap, NameLookupSnapshot)
    with pytest.raises(MontyRuntimeError, match="name 'kept_from_host' is not defined"):
        snap.resume_auto()


def test_an_async_host_function_parks_a_future_snapshot(session: MontySession):
    """An async host call crosses as a future, so the next suspension names its call ids."""

    async def fetch() -> int:
        return 1

    snap = snapshot_of(session, "await fetch()", external_lookup={"fetch": fetch})
    parked = snap.resume_auto()
    assert isinstance(parked, FutureSnapshot)
    assert parked.pending_call_ids
    assert parked.resume_auto().output == 1


# -- the suspension budget ------------------------------------------------------------------


def test_suspension_limit_is_enforced_across_a_suspended_feed(pool: Monty):
    with pool.checkout(limits={"max_suspensions": 2}) as session:
        snap = snapshot_of(session, "f(); f(); f()")
        second = snap.resume({"return_value": 1})
        assert isinstance(second, FunctionSnapshot)
        with pytest.raises(MontyRuntimeError) as exc_info:
            second.resume({"return_value": 2})
        assert str(exc_info.value) == "RuntimeError: suspension limit 2 exceeded"


def test_suspension_limit_raises_on_the_overflowing_call(pool: Monty):
    with pool.checkout(limits={"max_suspensions": 2}) as session:
        snap = session.feed_start("while True:\n    f()")
        assert isinstance(snap, FunctionSnapshot)
        second = snap.resume({"return_value": 1})
        assert isinstance(second, FunctionSnapshot)
        with pytest.raises(MontyRuntimeError) as exc_info:
            second.resume({"return_value": 1})
        assert str(exc_info.value) == "RuntimeError: suspension limit 2 exceeded"


def test_suspension_limit_is_enforced_in_feed_run(pool: Monty):
    with pool.checkout(limits={"max_suspensions": 2}) as session:
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("f(); f(); f()", external_lookup={"f": lambda: None})
        assert str(exc_info.value) == "RuntimeError: suspension limit 2 exceeded"


def test_suspension_limit_defaults_to_one_thousand(pool: Monty):
    with pool.checkout() as session:
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run(
                "n = 0\nwhile True:\n    f()\n    n += 1", external_lookup={"f": lambda: None}
            )
        assert str(exc_info.value) == "RuntimeError: suspension limit 1000 exceeded"


# -- dumping and restoring ------------------------------------------------------------------


def test_dump_at_suspension_then_load_and_resume(pool: Monty):
    with pool.checkout() as session:
        snap = snapshot_of(session, "y = fetch()\ny + 1")
        blob = snap.dump()
    assert blob.startswith(FORMAT_HEADER)

    with pool.checkout() as session:
        loaded = session.load_snapshot(blob)
        assert isinstance(loaded, FunctionSnapshot)
        assert loaded.function_name == "fetch"
        done = loaded.resume({"return_value": 41})
        assert isinstance(done, MontyComplete)
        assert done.output == 42


def test_position_survives_dump_and_load(pool: Monty):
    with pool.checkout() as session:
        snap = snapshot_of(session, "y = fetch()\ny + 1")
        blob = snap.dump()
    with pool.checkout() as session:
        loaded = session.load_snapshot(blob)
        assert loaded.position == SourceRange(filename="<python-input-0>", start=4, end=11)


def test_the_dump_carries_the_script_name(pool: Monty):
    with pool.checkout(script_name="original.py") as session:
        snap = snapshot_of(session, "fetch()")
        assert snap.script_name == "original.py"
        blob = snap.dump()
    with pool.checkout(script_name="different.py") as session:
        loaded = session.load_snapshot(blob)
        assert loaded.script_name == "original.py"


def test_a_dump_replays_state_built_before_the_suspension(pool: Monty):
    code = """
def total(values):
    return sum(values) + offset()

items = [1, 2, 3]
answer = total(items)
answer
"""
    with pool.checkout() as session:
        snap = snapshot_of(session, code)
        assert snap.position is not None
        blob = snap.dump()

    with pool.checkout() as session:
        loaded = session.load_snapshot(blob)
        assert loaded.function_name == "offset"
        assert loaded.resume({"return_value": 4}).output == 10


def test_a_multi_stage_feed_dumps_mid_way(pool: Monty):
    with pool.checkout() as session:
        first = snapshot_of(session, "a = f(1)\na + g()")
        second = first.resume({"return_value": 10})
        assert isinstance(second, FunctionSnapshot)
        blob = second.dump()

    with pool.checkout() as session:
        loaded = session.load_snapshot(blob)
        assert loaded.function_name == "g"
        assert loaded.resume({"return_value": 5}).output == 15


def test_load_snapshot_accepts_external_lookup_for_resume_auto(pool: Monty):
    with pool.checkout() as session:
        snap = snapshot_of(session, "fetch() + 1")
        blob = snap.dump()
    with pool.checkout() as session:
        loaded = session.load_snapshot(blob, external_lookup={"fetch": lambda: 41})
        assert loaded.resume_auto().output == 42


def test_dump_after_resume_raises(session: MontySession):
    snap = snapshot_of(session, "f()")
    snap.dump()
    snap.resume({"return_value": 1})
    with pytest.raises(RuntimeError, match="cannot dump a snapshot that has already been resumed"):
        snap.dump()


def test_resumed_dump_copies_the_session_dump(pool: Monty):
    with pool.checkout() as session:
        snap = snapshot_of(session, "f()")
        blob = snap.dump()

    with pool.checkout() as session:
        loaded = session.load_snapshot(blob)
        assert loaded.resume({"return_value": 1}).output == 1
        with pytest.raises(RuntimeError, match="only valid on a fresh session"):
            session.load_snapshot(blob)


def test_a_suspension_holding_bytes_refuses_to_dump(pool: Monty):
    """A dump is JSON: a value it cannot carry refuses, and the suspension stays answerable."""
    with pool.checkout() as session:
        snap = snapshot_of(session, "f(b'bytes')")
        assert snap.args == (b"bytes",)
        with pytest.raises(RuntimeError) as exc_info:
            snap.dump()
        message = str(exc_info.value)
        assert message.startswith("cannot dump the session:")
        assert "bytes" in message
        assert snap.resume({"return_value": "ok"}).output == "ok"

        payload = snapshot_of(session, "kept = b'bytes'\nf()")
        with pytest.raises(RuntimeError, match="cannot dump the session"):
            payload.dump()
        assert payload.resume({"return_value": None}).output is None


def test_load_snapshot_on_a_corrupted_dump_poisones_the_session(pool: Monty):
    with pool.checkout() as session:
        snap = snapshot_of(session, "f()")
        blob = snap.dump()
    body = json.loads(blob[len(FORMAT_HEADER) :])
    body["state"]["feeds"][0]["code"] = "g()"
    broken = FORMAT_HEADER + json.dumps(body).encode()

    with pool.checkout() as session:
        with pytest.raises(RuntimeError, match="cannot be replayed"):
            session.load_snapshot(broken)
        with pytest.raises(RuntimeError, match="discarded after a failed load"):
            session.feed_run("1 + 1")


def test_a_foreign_blob_is_rejected(session: MontySession):
    with pytest.raises(ValueError, match="not a sandbox dump"):
        session.load_snapshot(b"not a dump")


# -- session dumps --------------------------------------------------------------------------


def test_load_restores_an_idle_session(pool: Monty):
    with pool.checkout() as session:
        session.feed_run("kept = 7")
        blob = session.dump()
    with pool.checkout() as session:
        assert session.load_session(blob) is None
        assert session.feed_run("kept + 1") == 8


def test_session_dump_records_host_answers(pool: Monty):
    with pool.checkout() as session:
        assert (
            session.feed_run("answer = f() + 1\nanswer", external_lookup={"f": lambda: 41}) == 42
        )
        blob = session.dump()
    with pool.checkout() as session:
        session.load_session(blob)
        assert session.feed_run("answer") == 42


def test_session_dump_restores_definitions(pool: Monty):
    with pool.checkout() as session:
        session.feed_run("def twice(n):\n    return n * 2")
        blob = session.dump()
    with pool.checkout() as session:
        session.load_session(blob)
        assert session.feed_run("twice(21)") == 42


def test_session_dump_survives_a_failed_feed(pool: Monty):
    with pool.checkout() as session:
        session.feed_run("kept = 1")
        with pytest.raises(MontyRuntimeError):
            session.feed_run("1 / 0")
        blob = session.dump()
    with pool.checkout() as session:
        session.load_session(blob)
        assert session.feed_run("kept") == 1


def test_session_dump_while_suspended_is_rejected(session: MontySession):
    snapshot_of(session, "f()")
    with pytest.raises(RuntimeError, match="dump its snapshot"):
        session.dump()


def test_loaders_are_only_valid_on_a_fresh_session(pool: Monty):
    with pool.checkout() as session:
        session.feed_run("kept = 1")
        blob = session.dump()
    with pool.checkout() as session:
        session.feed_run("other = 2")
        with pytest.raises(RuntimeError, match="only valid on a fresh session"):
            session.load_session(blob)


def test_wrong_loader_is_named(pool: Monty):
    with pool.checkout() as session:
        session.feed_run("kept = 1")
        idle = session.dump()
    with pool.checkout() as session:
        snap = snapshot_of(session, "f()")
        suspended = snap.dump()

    with pool.checkout() as session, pytest.raises(RuntimeError, match="is an idle session"):
        session.load_snapshot(idle)
    with pool.checkout() as session, pytest.raises(RuntimeError, match="is a suspended snapshot"):
        session.load_session(suspended)


def test_a_detached_snapshot_record_cannot_be_resumed(session: MontySession):
    snap = snapshot_of(session, "f()")
    record = FunctionSnapshot.load(snap.dump())
    assert record.function_name == "f"
    with pytest.raises(RuntimeError, match="detached record"):
        record.resume({"return_value": 1})


# -- the feed_run side ----------------------------------------------------------------------


def test_feed_run_still_answers_host_calls_directly(monty_run: RunMonty):
    assert monty_run("add(1, 2)", external_lookup={"add": lambda a, b: a + b}) == 3


def test_session_is_reusable_after_a_completed_feed(session: MontySession):
    snap = snapshot_of(session, "x = f()\nx + 1")
    snap.resume({"return_value": 1})
    assert session.feed_run("2 + 2") == 4


def test_closing_a_suspended_session_does_not_wedge(pool: Monty):
    session = pool.checkout()
    snapshot_of(session, "f()")
    session.close()
    assert session.feed_run("1 + 1") == 2


def test_a_host_call_inside_a_generator_is_refused_not_deadlocked(session: MontySession):
    """The generator's own thread cannot reach the feed's resumer; P4 unifies the two hand-offs."""
    code = "def g():\n    yield f()\n\nnext(g())"
    assert session.feed_run(code, external_lookup={"f": lambda: 1}) == 1
    with pytest.raises(MontyRuntimeError, match="inside a generator cannot suspend"):
        session.feed_start(code, external_lookup={"f": lambda: 1})


def test_a_dump_replays_an_unhandled_call_as_a_name_error(pool: Monty):
    """An automatic answer that leaves the name undefined is journaled as such, not as ``None``."""
    code = "try:\n    fetch()\nexcept NameError:\n    done()\nmarker = 1\nmarker"
    with pool.checkout() as session:
        snap = snapshot_of(session, code)
        second = snap.resume_auto()
        assert isinstance(second, FunctionSnapshot)
        assert second.function_name == "done"
        blob = second.dump()

    with pool.checkout() as session:
        loaded = session.load_snapshot(blob)
        assert loaded.resume({"return_value": None}).output == 1


def test_a_restore_lands_on_the_same_park_as_the_original(pool: Monty):
    """The replay stops on the recorded suspension, so the position is the original one."""
    code = "def scale(n):\n    return factor(n) * 2\n\nscale(3)"
    with pool.checkout() as session:
        snap = snapshot_of(session, code)
        assert snap.function_name == "factor"
        original = snap.position
        blob = snap.dump()
        assert snap.resume({"return_value": 1}).output == 2

    with pool.checkout() as session:
        loaded = session.load_snapshot(blob)
        assert loaded.function_name == "factor"
        assert loaded.position == original
        assert loaded.position is not None
        assert code.encode()[loaded.position.start : loaded.position.end] == b"factor(n)"


def test_a_restore_lands_on_the_second_park_of_a_feed(pool: Monty):
    """Journal replay walks the answered parks and stops on the one the dump was taken at."""
    with pool.checkout() as session:
        first = snapshot_of(session, "a = f(1)\nb = g(a + 1)\nb")
        second = first.resume({"return_value": 10})
        assert isinstance(second, FunctionSnapshot)
        blob = second.dump()

    with pool.checkout() as session:
        loaded = session.load_snapshot(blob)
        assert (loaded.function_name, loaded.args) == ("g", (11,))
        assert loaded.position == second.position
        assert loaded.call_id == second.call_id
        assert loaded.resume({"return_value": 5}).output == 5


# -- parity with feed_run -------------------------------------------------------------------------


FILTER_CODE = "list(filter(keep, [1, 2, 3, 4]))"


def test_a_filter_with_a_host_callback_agrees_between_entry_points(pool: Monty):
    """A builtin that calls the host once per item parks per item and agrees with feed_run."""
    keep = lambda n: n % 2 == 0  # noqa: E731 - the reference passes a plain callable
    with pool.checkout() as session:
        expected = session.feed_run(FILTER_CODE, external_lookup={"keep": keep})
    assert expected == [2, 4]

    with pool.checkout() as session:
        snap = snapshot_of(session, FILTER_CODE, external_lookup={"keep": keep})
        asked = []
        while isinstance(snap, FunctionSnapshot):
            assert snap.function_name == "keep"
            asked.append(snap.args[0])
            snap = snap.resume_auto()
        assert snap.output == expected
        assert asked == [1, 2, 3, 4]


def test_a_filter_with_a_hand_answered_callback_agrees_between_entry_points(pool: Monty):
    """Answering each predicate by hand reaches the same result as ``feed_run``."""
    with pool.checkout() as session:
        expected = session.feed_run(
            "list(filter(keep, [1, 2, 3]))", external_lookup={"keep": bool}
        )
    assert expected == [1, 2, 3]

    with pool.checkout() as session:
        # The callback is in the lookup, so its *name* is a proxy and each call parks.
        snap = snapshot_of(
            session, "list(filter(keep, [1, 2, 3]))", external_lookup={"keep": bool}
        )
        while isinstance(snap, FunctionSnapshot):
            snap = snap.resume({"return_value": bool(snap.args[0])})
        assert snap.output == expected


def test_a_deep_iterator_chain_matches_feed_run(pool: Monty):
    """A parked body gets the host stack its own ceiling needs, as ``feed_run``'s does."""
    code = (
        "nested = filter(None, [0, 1])\n"
        "for _ in range(1000):\n"
        "    nested = filter(None, nested)\n"
        "list(nested)"
    )
    with pool.checkout() as session:
        assert session.feed_run(code) == [1]
    with pool.checkout() as session:
        assert session.feed_start(code).output == [1]


def test_a_parked_body_still_raises_the_sandbox_recursion_error(pool: Monty):
    """Raising the host limit must not lose the sandbox ceiling, or leak past the feed."""
    before = sys.getrecursionlimit()
    with pool.checkout() as session:
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_start("def f(n):\n    return f(n + 1)\n\nf(0)")
        assert str(exc_info.value) == "RecursionError: maximum recursion depth exceeded"
    assert sys.getrecursionlimit() == before
