"""``asyncio``, ``async def``, ``await`` and the scheduler: the phase P4 async seam.

Every expectation here comes from ``reff/docs/limitations/asyncio.md`` and
``reff/docs/limitations/generators.md``, and the conformance block at the bottom runs each of the
reference's case files whole against the fixture functions its harness supplies
(``reff/scripts/test_fixtures.py``). Where this port answers differently from CPython it says so
with the documented reason; Monty wins every conflict.

The host here is the reference's *inline* one — external calls answer at once, sleeps really sleep
— which is what makes ``asyncio.wait``'s timer expire before the wait is awaited and keeps a
gathered pair of sleeps sequential.
"""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
from conftest import RunMonty
from sandbox import (
    FutureSnapshot,
    Monty,
    MontyComplete,
    MontyRuntimeError,
    MontySession,
    MontySyntaxError,
)
from sandbox.rt.stdlib import aio

CASE_DIR = pathlib.Path(
    "/home/vortex/Desktop/CODEBASE/Projects/Agent/VTX/reff/crates/monty/test_cases"
)


# -- the reference harness' external functions ----------------------------------------------


def async_call(value: Any) -> aio.Future:
    """``async_call(x)``: an external future that resolves to ``x`` (already awaited-able)."""
    return aio.external_future(lambda: value)


def async_fail(exc_type: str, message: str) -> aio.Future:
    errors = {
        "ValueError": ValueError,
        "TypeError": TypeError,
        "KeyError": KeyError,
        "RuntimeError": RuntimeError,
    }

    def raise_it() -> Any:
        raise errors[exc_type](message)

    return aio.external_future(raise_it)


EXTERNALS = {"async_call": async_call, "async_fail": async_fail, "add_ints": lambda a, b: a + b}


def run(monty_run: RunMonty, code: str) -> Any:
    return monty_run("import asyncio\n" + code, external_lookup=EXTERNALS)


def error_of(monty_run: RunMonty, code: str) -> MontyRuntimeError:
    with pytest.raises(MontyRuntimeError) as info:
        run(monty_run, code)
    return info.value


# -- async def / await ----------------------------------------------------------------------


def test_await_returns_the_coroutines_value(monty_run: RunMonty) -> None:
    assert run(monty_run, "async def f(x):\n    return x * 2\nawait f(21)") == 42


def test_arguments_bind_at_the_call_not_at_the_await(monty_run: RunMonty) -> None:
    """Monty's coroutine carries a pre-bound namespace: a bad call raises where CPython's does."""
    code = (
        "async def f(a, b):\n    return a + b\n"
        "try:\n    f(1)\nexcept TypeError as exc:\n    message = str(exc)\n"
        "message"
    )
    assert run(monty_run, code).endswith("f() missing 1 required positional argument: 'b'")


def test_a_coroutine_is_single_shot(monty_run: RunMonty) -> None:
    error = error_of(monty_run, "async def f():\n    return 1\ncoro = f()\nawait coro\nawait coro")
    assert str(error) == "RuntimeError: cannot reuse already awaited coroutine"


def test_awaiting_a_non_awaitable_names_its_type(monty_run: RunMonty) -> None:
    error = error_of(monty_run, "await 123")
    assert str(error) == "TypeError: 'int' object can't be awaited"


def test_a_coroutine_keeps_its_closures(monty_run: RunMonty) -> None:
    code = (
        "def make(n):\n"
        "    async def add(x):\n"
        "        return x + n\n"
        "    return add\n"
        "await make(5)(10)"
    )
    assert run(monty_run, code) == 15


def test_async_def_inside_async_def(monty_run: RunMonty) -> None:
    code = (
        "async def inner():\n    return 42\n"
        "async def outer():\n    return (await inner()) + 8\n"
        "await outer()"
    )
    assert run(monty_run, code) == 50


def test_nested_async_frames_appear_in_the_traceback(monty_run: RunMonty) -> None:
    code = "async def boom():\n    raise ValueError('async error')\nawait boom()"
    error = error_of(monty_run, code)
    assert error.exc_type == "ValueError"
    assert [frame.line for frame in error.traceback()] == [4, 3]


def test_yield_from_inside_an_async_def_is_a_syntax_error(monty_run: RunMonty) -> None:
    """``generators.md``: ``yield from`` inside ``async def`` keeps CPython's ``SyntaxError``."""
    with pytest.raises(MontySyntaxError) as info:
        run(monty_run, "async def f():\n    yield from []")
    assert "'yield from' inside async function" in str(info.value)


@pytest.mark.parametrize(
    ("code", "exc_type", "message"),
    [
        ("async def f():\n    yield 1", "NotImplementedError", "async generator functions"),
        (
            "async def f():\n    async for x in []:\n        pass",
            "NotImplementedError",
            "async for",
        ),
        ("async def f():\n    async with 1:\n        pass", "NotImplementedError", "async with"),
        (
            "async def f(xs):\n    return [x async for x in xs]",
            "NotImplementedError",
            "async comprehensions",
        ),
    ],
)
def test_async_syntax_the_reference_refuses(
    monty_run: RunMonty, code: str, exc_type: str, message: str
) -> None:
    error = error_of(monty_run, code)
    assert error.exc_type == exc_type
    assert message in str(error)


# -- asyncio.run ----------------------------------------------------------------------------


def test_run_returns_the_value_and_reraises(monty_run: RunMonty) -> None:
    assert run(monty_run, "async def f():\n    return 42\nasyncio.run(f())") == 42
    error = error_of(monty_run, "async def f():\n    raise ValueError('bad')\nasyncio.run(f())")
    assert str(error) == "ValueError: bad"


def test_run_rejects_a_non_awaitable(monty_run: RunMonty) -> None:
    error = error_of(monty_run, "asyncio.run(1)")
    assert str(error) == "TypeError: a coroutine was expected, got 1"


# -- gather ---------------------------------------------------------------------------------


def test_gather_collects_in_argument_order(monty_run: RunMonty) -> None:
    code = "async def f(x):\n    return x\nawait asyncio.gather(f('slow'), f('fast'))"
    assert run(monty_run, code) == ["slow", "fast"]


def test_gather_runs_a_duplicated_coroutine_once(monty_run: RunMonty) -> None:
    code = (
        "runs = [0]\n"
        "async def f():\n    runs[0] += 1\n    return 1\n"
        "coro = f()\n"
        "gathered = await asyncio.gather(coro, coro)\n"
        "(gathered, runs[0])"
    )
    assert run(monty_run, code) == ([1, 1], 1)


def test_gather_caches_its_result_list(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return 7\n"
        "g = asyncio.gather(f(), f())\n"
        "first = await g\n"
        "second = await g\n"
        "(first, first is second)"
    )
    assert run(monty_run, code) == ([7, 7], True)


def test_an_empty_gather_is_a_cached_empty_list(monty_run: RunMonty) -> None:
    assert run(monty_run, "g = asyncio.gather()\na, b = await g, await g\n(a, a is b)") == (
        [],
        True,
    )


def test_a_failed_gather_replays_its_error(monty_run: RunMonty) -> None:
    code = (
        "async def boom():\n    raise ValueError('detonate')\n"
        "g = asyncio.gather(boom())\n"
        "seen = []\n"
        "for _ in range(3):\n"
        "    try:\n        await g\n    except ValueError as exc:\n        seen.append(str(exc))\n"
        "seen"
    )
    assert run(monty_run, code) == ["detonate", "detonate", "detonate"]


def test_gather_starts_nothing_until_it_is_awaited(monty_run: RunMonty) -> None:
    """``asyncio.md``: Monty holds the awaitables and spawns nothing until the await."""
    code = (
        "ran = []\n"
        "async def boom():\n    ran.append('boom ran')\n    raise ValueError('x')\n"
        "asyncio.gather(boom())\n"
        "ran"
    )
    assert run(monty_run, code) == []


def test_gather_rejects_a_non_awaitable_argument(monty_run: RunMonty) -> None:
    error = error_of(monty_run, "await asyncio.gather(123)")
    assert str(error) == "TypeError: An asyncio.Future, a coroutine or an awaitable is required"


def test_gather_rejects_keyword_arguments(monty_run: RunMonty) -> None:
    error = error_of(monty_run, "await asyncio.gather(return_exceptions=True)")
    assert error.exc_type == "NotImplementedError"
    assert "does not yet support keyword arguments" in str(error)


def test_a_reused_coroutine_across_two_gathers_is_refused(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return 1\n"
        "coro = f()\n"
        "g1, g2 = asyncio.gather(coro), asyncio.gather(coro)\n"
        "await asyncio.gather(g1, g2)"
    )
    error = error_of(monty_run, code)
    assert str(error) == "RuntimeError: cannot reuse already awaited coroutine"


def test_a_failing_gather_leaves_its_siblings_running(monty_run: RunMonty) -> None:
    """Siblings only advance when something suspends: ``ticks`` gives the loop its turns."""
    code = (
        "log = []\n"
        "async def tick():\n    pass\n"
        "async def ticks(n):\n"
        "    for _ in range(n):\n        await asyncio.gather(tick())\n"
        "async def step(tag):\n    log.append(tag)\n"
        "async def worker():\n"
        "    for i in range(3):\n        await asyncio.gather(step('step' + str(i)))\n"
        "    log.append('finished')\n"
        "async def boom():\n    raise ValueError('boom')\n"
        "try:\n"
        "    await asyncio.gather(worker(), boom())\n"
        "except ValueError:\n"
        "    pass\n"
        "await ticks(8)\n"
        "sorted(log)"
    )
    assert run(monty_run, code) == ["finished", "step0", "step1", "step2"]


# -- create_task / Task ---------------------------------------------------------------------


def test_create_task_defers_the_body(monty_run: RunMonty) -> None:
    code = (
        "order = []\n"
        "async def child():\n    order.append('child')\n    return 1\n"
        "task = asyncio.create_task(child())\n"
        "order.append('created')\n"
        "before = list(order)\n"
        "value = await task\n"
        "(before, order, value)"
    )
    assert run(monty_run, code) == (["created"], ["created", "child"], 1)


def test_task_names_start_after_the_running_task(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return 1\n"
        "first = asyncio.create_task(f())\n"
        "second = asyncio.create_task(f())\n"
        "named = asyncio.create_task(f(), name='explicit')\n"
        "third = asyncio.create_task(f())\n"
        "(first.get_name(), second.get_name(), named.get_name(), third.get_name())"
    )
    assert run(monty_run, code) == ("Task-2", "Task-3", "explicit", "Task-4")


def test_task_is_reported_as_asyncio_task(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return 1\n"
        "task = asyncio.create_task(f())\n"
        "(type(task).__name__, repr(type(task)), isinstance(task, asyncio.Task),"
        " repr(task)[:20])"
    )
    assert run(monty_run, code) == (
        "Task",
        "<class '_asyncio.Task'>",
        True,
        "<Task pending name='",
    )


def test_task_introspection_and_cached_results(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return [1]\n"
        "task = asyncio.create_task(f())\n"
        "first = await task\n"
        "second = await task\n"
        "(first is second, task.result() is first, asyncio.Task.result(task) is first,"
        " task.cancelled(), task.cancel())"
    )
    assert run(monty_run, code) == (True, True, True, False, False)


def test_a_pending_task_refuses_result_and_exception(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return await async_call('later')\n"
        "task = asyncio.create_task(f())\n"
        "out = []\n"
        "for read in (task.result, task.exception):\n"
        "    try:\n        read()\n    except asyncio.InvalidStateError as exc:\n"
        "        out.append(str(exc))\n"
        "out"
    )
    assert run(monty_run, code) == ["Result is not set.", "Exception is not set."]


def test_a_failed_task_replays_its_exception(monty_run: RunMonty) -> None:
    code = (
        "async def boom():\n    raise ValueError('bad')\n"
        "task = asyncio.create_task(boom())\n"
        "out = []\n"
        "for _ in range(2):\n"
        "    try:\n        await task\n"
        "    except ValueError as exc:\n        out.append(str(exc))\n"
        "(out, repr(task.exception()), task.exception() is task.exception())"
    )
    assert run(monty_run, code) == (["bad", "bad"], "ValueError('bad')", False)


def test_a_pending_task_cannot_be_cancelled(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return 1\n"
        "task = asyncio.create_task(f())\n"
        "try:\n    task.cancel()\nexcept NotImplementedError as exc:\n    message = str(exc)\n"
        "message"
    )
    assert run(monty_run, code) == (
        "Task.cancel() is not implemented: Monty does not support cancelling tasks"
    )


def test_a_task_cannot_await_itself(monty_run: RunMonty) -> None:
    code = (
        "holder = []\n"
        "async def f():\n    await holder[0]\n"
        "task = asyncio.create_task(f())\n"
        "holder.append(task)\n"
        "try:\n    await task\nexcept RuntimeError as exc:\n"
        "    message = str(exc).startswith('Task cannot await on itself:')\n"
        "message"
    )
    assert run(monty_run, code) is True


def test_a_coroutine_backs_one_task(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return 5\n"
        "coro = f()\n"
        "first = asyncio.create_task(coro)\n"
        "second = asyncio.create_task(coro)\n"
        "value = await first\n"
        "out = [value, second.done()]\n"
        "try:\n    await second\nexcept RuntimeError as exc:\n    out.append(str(exc))\n"
        "out"
    )
    assert run(monty_run, code) == [5, True, "cannot reuse already awaited coroutine"]


def test_create_task_accepts_a_sleep_and_a_host_future(monty_run: RunMonty) -> None:
    code = (
        "slept = asyncio.create_task(asyncio.sleep(0, 'slept'))\n"
        "adopted = asyncio.create_task(async_call('adopted'))\n"
        "(await slept, await adopted)"
    )
    assert run(monty_run, code) == ("slept", "adopted")


@pytest.mark.parametrize("value", ["42", "None", "'x'"])
def test_create_task_rejects_non_awaitables(monty_run: RunMonty, value: str) -> None:
    error = error_of(monty_run, f"asyncio.create_task({value})")
    shown = {"42": "42", "None": "None", "'x'": "'x'"}[value]
    assert str(error) == f"TypeError: a coroutine was expected, got {shown}"


def test_create_task_takes_only_name(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return 1\n"
        "try:\n    asyncio.create_task(f(), eager_start=True)"
        "\nexcept TypeError as exc:\n    message = str(exc)\n"
        "message"
    )
    assert run(monty_run, code) == (
        "create_task() got an unexpected keyword argument 'eager_start'"
    )


# -- wait -----------------------------------------------------------------------------------


def test_wait_constants_are_strings(monty_run: RunMonty) -> None:
    """``asyncio.md`` keeps these comparable to their own names, unlike CPython's ints."""
    code = (
        "(asyncio.FIRST_COMPLETED, asyncio.FIRST_EXCEPTION, asyncio.ALL_COMPLETED) == "
        "('FIRST_COMPLETED', 'FIRST_EXCEPTION', 'ALL_COMPLETED')"
    )
    assert run(monty_run, code) is True


def test_wait_returns_done_and_pending_sets(monty_run: RunMonty) -> None:
    code = (
        "async def value(x):\n    return await async_call(x)\n"
        "first = asyncio.create_task(value(1))\n"
        "second = asyncio.create_task(value(2))\n"
        "done, pending = await asyncio.wait([first, second])\n"
        "(type(done) is set, done == {first, second}, pending == set())"
    )
    assert run(monty_run, code) == (True, True, True)


def test_a_wait_times_out_with_the_task_still_pending(monty_run: RunMonty) -> None:
    code = (
        "async def slow():\n"
        "    await asyncio.sleep(0)\n    await asyncio.sleep(0.001)\n    return 'slow'\n"
        "task = asyncio.create_task(slow())\n"
        "done, pending = await asyncio.wait([task], timeout=0)\n"
        "(done, pending == {task}, await task)"
    )
    assert run(monty_run, code) == (set(), True, "slow")


def test_wait_validation_order_matches_cpython(monty_run: RunMonty) -> None:
    error = error_of(monty_run, "await asyncio.wait([42], return_when='INVALID')")
    assert str(error) == "ValueError: Invalid return_when value: INVALID"


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("await asyncio.wait([])", "ValueError: Set of Tasks/Futures is empty."),
        ("await asyncio.wait(None)", "ValueError: Set of Tasks/Futures is empty."),
        (
            "async def f():\n    return 1\nawait asyncio.wait(f())",
            "TypeError: expect a list of futures, not coroutine",
        ),
        (
            "async def f():\n    return 1\nawait asyncio.wait([f()])",
            "TypeError: Passing coroutines is forbidden, use tasks explicitly.",
        ),
        ("await asyncio.wait(42)", "TypeError: 'int' object is not iterable"),
        (
            "await asyncio.wait([42])",
            "AttributeError: 'int' object has no attribute 'add_done_callback'",
        ),
        (
            "await asyncio.wait([1], bad=1)",
            "TypeError: wait() got an unexpected keyword argument 'bad'",
        ),
        ("await asyncio.wait()", "TypeError: wait() missing 1 required positional argument: 'fs'"),
        (
            "await asyncio.wait([], timeout='x')",
            "TypeError: unsupported operand type(s) for +: 'float' and 'str'",
        ),
    ],
)
def test_wait_refusals(monty_run: RunMonty, code: str, message: str) -> None:
    assert str(error_of(monty_run, code)) == message


def test_a_wait_is_single_use(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return 1\n"
        "task = asyncio.create_task(f())\n"
        "future = asyncio.wait([task])\n"
        "await future\n"
        "try:\n    await future\nexcept RuntimeError as exc:\n    message = str(exc)\n"
        "message"
    )
    assert run(monty_run, code) == "cannot reuse already awaited coroutine"


def test_another_task_cannot_take_over_a_live_wait(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return await async_call('shared')\n"
        "task = asyncio.create_task(f())\n"
        "future = asyncio.wait([task], timeout=0)\n"
        "async def thief():\n"
        "    try:\n        await future\n        return 'stole'\n"
        "    except RuntimeError as exc:\n        return str(exc)\n"
        "robber = asyncio.create_task(thief())\n"
        "await future\n"
        "await robber"
    )
    assert run(monty_run, code) == "coroutine is being awaited already"


def test_duplicate_wait_inputs_are_deduplicated(monty_run: RunMonty) -> None:
    code = (
        "async def value(x):\n    return await async_call(x)\n"
        "task = asyncio.create_task(value('dedup'))\n"
        "done, pending = await asyncio.wait([task, task])\n"
        "(len(done), pending == set())"
    )
    assert run(monty_run, code) == (1, True)


# -- sleep ----------------------------------------------------------------------------------


def test_sleep_yields_its_result(monty_run: RunMonty) -> None:
    code = "(await asyncio.sleep(0), await asyncio.sleep(0, 'done'), await asyncio.sleep(0, [1]))"
    assert run(monty_run, code) == (None, "done", [1])


def test_a_negative_sleep_returns_at_once(monty_run: RunMonty) -> None:
    assert run(monty_run, "await asyncio.sleep(-5, 'negative')") == "negative"


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("await asyncio.sleep(float('nan'))", "ValueError: Invalid delay: NaN (not a number)"),
        (
            "await asyncio.sleep('a')",
            "TypeError: '<=' not supported between instances of 'str' and 'int'",
        ),
        (
            "class Index:\n    def __index__(self):\n        return 0\n"
            "await asyncio.sleep(Index())",
            "TypeError: '<=' not supported between instances of 'Index' and 'int'",
        ),
        ("asyncio.sleep()", "TypeError: sleep() missing 1 required positional argument: 'delay'"),
        (
            "asyncio.sleep(0, 1, 2)",
            "TypeError: sleep() takes from 1 to 2 positional arguments but 3 were given",
        ),
        ("asyncio.sleep(0, bad=1)", "TypeError: sleep() got an unexpected keyword argument 'bad'"),
    ],
)
def test_sleep_refusals_happen_at_the_call(monty_run: RunMonty, code: str, message: str) -> None:
    """``asyncio.md``: the bad delay raises where the sleep starts, not at the ``await``."""
    assert str(error_of(monty_run, code)) == message


def test_a_created_task_runs_while_its_creator_sleeps(monty_run: RunMonty) -> None:
    code = (
        "seen = []\n"
        "async def background():\n    seen.append('ran')\n"
        "async def creator():\n"
        "    asyncio.create_task(background())\n"
        "    await asyncio.sleep(0.001)\n"
        "    return seen\n"
        "await creator()"
    )
    assert run(monty_run, code) == ["ran"]


# -- the surface the reference refuses ------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "wait_for",
        "shield",
        "to_thread",
        "new_event_loop",
        "get_event_loop",
        "get_running_loop",
        "current_task",
        "all_tasks",
        "Queue",
        "Lock",
        "Semaphore",
        "Event",
        "Future",
        "TaskGroup",
        "timeout",
        "timeout_at",
        "Timeout",
        "as_completed",
        "iscoroutine",
        "ensure_future",
    ],
)
def test_the_documented_refusals_are_absent(monty_run: RunMonty, name: str) -> None:
    error = error_of(monty_run, f"asyncio.{name}")
    assert error.exc_type == "AttributeError"


def test_task_is_not_subscriptable(monty_run: RunMonty) -> None:
    error = error_of(monty_run, "asyncio.Task[int]")
    assert error.exc_type == "TypeError"


# -- values, not host objects ---------------------------------------------------------------


def test_awaitables_are_sandbox_values(monty_run: RunMonty) -> None:
    code = (
        "async def f():\n    return 1\n"
        "coro = f()\n"
        "task = asyncio.create_task(f())\n"
        "future = asyncio.wait([])\n"
        "leaks = []\n"
        "for value in (coro, task, future):\n"
        "    for name in ('__dict__', '__spec__', '__loader__', '__class__'):\n"
        "        if name == '__class__':\n"
        "            continue\n"
        "        try:\n"
        "            getattr(value, name)\n"
        "            leaks.append(name)\n"
        "        except AttributeError:\n"
        "            pass\n"
        "(leaks, type(coro).__name__, type(future).__name__)"
    )
    assert run(monty_run, code) == ([], "coroutine", "coroutine")


def test_a_coroutine_and_a_wait_are_unhashable(monty_run: RunMonty) -> None:
    """``asyncio.md``: ``hash(asyncio.wait(...))`` names the type ``coroutine``."""
    code = (
        "async def f():\n    return 1\n"
        "out = []\n"
        "for value in (f(), asyncio.wait([])):\n"
        "    try:\n        hash(value)\n        out.append('hashable')\n"
        "    except TypeError as exc:\n        out.append(str(exc))\n"
        "out"
    )
    assert run(monty_run, code) == ["unhashable type: 'coroutine'"] * 2


def test_recursion_depth_is_per_task(monty_run: RunMonty) -> None:
    """Two gathered tasks each recurse deep without spending the other's budget."""
    code = (
        "async def recurse(n):\n"
        "    if n == 0:\n        return await async_call('done')\n"
        "    return await recurse(n - 1)\n"
        "await asyncio.gather(recurse(40), recurse(40))"
    )
    assert run(monty_run, code) == ["done", "done"]


def test_a_discarded_gather_holds_nothing_alive(monty_run: RunMonty) -> None:
    """None of these start a task, so a session that drops them makes no host call."""
    code = (
        "async def f():\n    return await async_call('x')\n"
        "asyncio.gather(f(), f())\n"
        "asyncio.create_task(f())\n"
        "'quiet'"
    )
    assert run(monty_run, code) == "quiet"


# -- pause/resume: the batched host-future suspension ---------------------------------------


def park_futures(session: MontySession, code: str, answers: int = 6) -> FutureSnapshot:
    """Answer the host's calls until every task is blocked on a future, as an async host does."""
    snapshot = session.feed_start(code, external_lookup=EXTERNALS)
    for _ in range(answers):
        if isinstance(snapshot, FutureSnapshot):
            return snapshot
        snapshot = snapshot.resume_auto()
    raise AssertionError("the feed never parked on a set of host futures")


GATHERED = "import asyncio\nawait asyncio.gather(async_call('a'), async_call('b'))"


def test_feed_start_parks_one_snapshot_for_a_gathered_await(pool: Monty) -> None:
    """Every task blocked on a host future is one ``FutureSnapshot`` naming all of its calls."""
    with pool.checkout() as session:
        parked = park_futures(session, GATHERED)
        assert len(parked.pending_call_ids) == 2
        results = dict(zip(parked.pending_call_ids, ["a", "b"], strict=True))
        assert parked.resume(results).output == ["a", "b"]


def test_a_future_snapshot_maps_results_by_call_id(pool: Monty) -> None:
    """The answers carry call ids, so a host may resolve them in any order it likes."""
    with pool.checkout() as session:
        parked = park_futures(session, GATHERED)
        first, second = parked.pending_call_ids
        assert parked.resume({second: "b", first: "a"}).output == ["a", "b"]


def test_a_future_snapshot_can_fail_a_call(pool: Monty) -> None:
    with pool.checkout() as session:
        parked = park_futures(session, "await async_fail('ValueError', 'host said no')")
        call_id = parked.pending_call_ids[0]
        with pytest.raises(MontyRuntimeError) as info:
            parked.resume({call_id: ValueError("host said no")})
        assert str(info.value) == "ValueError: host said no"


def test_future_snapshot_auto_settles_from_the_host(pool: Monty) -> None:
    with pool.checkout() as session:
        parked = park_futures(session, GATHERED)
        assert parked.resume_auto().output == ["a", "b"]


def test_a_future_snapshot_survives_a_dump_round_trip(pool: Monty) -> None:
    with pool.checkout() as session:
        parked = park_futures(session, GATHERED)
        blob = parked.dump()
        call_ids = parked.pending_call_ids
    assert FutureSnapshot.load(blob).pending_call_ids == call_ids
    with pool.checkout() as fresh:
        live = fresh.load_snapshot(blob)
        assert isinstance(live, FutureSnapshot)
        assert live.pending_call_ids == call_ids
        assert isinstance(live.resume_auto(), MontyComplete)


def test_a_restored_future_snapshot_accepts_explicit_results(pool: Monty) -> None:
    with pool.checkout() as session:
        parked = park_futures(session, "await async_call('restored')")
        blob = parked.dump()
    with pool.checkout() as fresh:
        live = fresh.load_snapshot(blob)
        results = {call_id: "restored" for call_id in live.pending_call_ids}
        assert live.resume(results).output == "restored"


# -- conformance: the reference's own case files --------------------------------------------


def _expectation(source: str) -> tuple[str, str] | None:
    """The reference's expected error, from its ``TRACEBACK:`` block or a ``# Raise=`` line."""
    if "TRACEBACK:" in source:
        block = source[source.index("TRACEBACK:") + len("TRACEBACK:") :].split('"""')[0]
        lines = [line for line in block.splitlines() if line.strip()]
        if lines:
            kind, _, message = lines[-1].strip().partition(": ")
            return kind, message
    for line in source.splitlines():
        if line.startswith("# Raise="):
            text = line[len("# Raise=") :].strip()
            kind, _, rest = text.partition("(")
            return kind, rest.rstrip(")").strip("'\"")
    return None


ASYNC_CASES = (
    sorted(path.stem for path in CASE_DIR.glob("async__*.py")) if CASE_DIR.exists() else []
)


@pytest.mark.skipif(not ASYNC_CASES, reason="the reference case files are not checked out")
@pytest.mark.parametrize("name", ASYNC_CASES)
def test_reference_async_case_file_runs_whole(pool: Monty, name: str) -> None:
    """Monty's own fixture, run as one feed with the external functions its harness supplies."""
    source = (CASE_DIR / f"{name}.py").read_text(encoding="utf-8")
    expected = _expectation(source)
    with pool.checkout() as session:
        if expected is None:
            session.feed_run(source, external_lookup=EXTERNALS)
            return
        kind, message = expected
        with pytest.raises(MontyRuntimeError) as info:
            session.feed_run(source, external_lookup=EXTERNALS)
        assert info.value.exc_type == kind
        assert message in str(info.value)
