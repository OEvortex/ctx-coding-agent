"""Parse-time rejections: the await context rule, and the location tail on a SyntaxError."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from pymonty import Monty, MontyError, MontySyntaxError


@pytest.fixture(scope="module")
def pool() -> Iterator[Monty]:
    with Monty() as instance:
        yield instance


def feed(pool: Monty, code: str) -> object:
    with pool.checkout() as session:
        return session.feed_run(code)


def caught(pool: Monty, expression: str) -> str:
    """The ``str`` of the SyntaxError ``exec``/``eval`` of ``expression`` raises in the sandbox."""
    code = f"""
try:
    {expression}
except SyntaxError as error:
    result = str(error)
else:
    result = 'no error'
result
"""
    value = feed(pool, code)
    assert isinstance(value, str), value
    return value


@pytest.mark.parametrize(
    ("code", "message"),
    [
        # a class body is never a function, even inside an async def
        ("class C:\n    x = await g()", "'await' outside function"),
        ("async def f():\n    class C:\n        x = await g()", "'await' outside function"),
        # a sync function, a lambda and a sync nested def have no coroutine to await in
        ("def f():\n    await g()", "'await' outside async function"),
        ("f = lambda: await g()", "'await' outside async function"),
        ("async def f():\n    g = lambda: await g()", "'await' outside async function"),
        (
            "async def f():\n    def g():\n        return await g()",
            "'await' outside async function",
        ),
        ("def f():\n    return [await g() for _ in [1]]", "'await' outside async function"),
        ("class C:\n    def m(self):\n        await g()", "'await' outside async function"),
    ],
)
def test_await_needs_an_async_scope(pool: Monty, code: str, message: str) -> None:
    with pytest.raises(MontySyntaxError) as info:
        feed(pool, code)
    assert str(info.value) == message


@pytest.mark.parametrize(
    "code",
    [
        # a feed's module body runs in the VM's scheduler, so its `await` is the main task's
        "await g()",
        "x = await g()",
        "async def f():\n    return await g()",
        "class C:\n    async def m(self):\n        return await g()",
        "import asyncio\nasync def main():\n    await asyncio.sleep(0)\nasyncio.run(main())",
    ],
)
def test_await_parses_where_a_coroutine_exists(pool: Monty, code: str) -> None:
    # `g` is unresolved, but these snippets must get past the parser
    try:
        feed(pool, code)
    except MontySyntaxError as error:  # pragma: no cover - the assertion is the point
        raise AssertionError(f"unexpected parse rejection: {error}") from None
    except MontyError:
        pass


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("exec('await x')", "'await' outside function (<string>, line 1)"),
        (
            "exec('async def value():\\n    return 42\\nclass C:\\n    x = await value()')",
            "'await' outside function (<string>, line 4)",
        ),
        ("exec('def f():\\n    await x')", "'await' outside async function (<string>, line 2)"),
        ("exec('f = lambda: await x')", "'await' outside async function (<string>, line 1)"),
        (
            "exec('async def f():\\n    def g():\\n        await x')",
            "'await' outside async function (<string>, line 3)",
        ),
        (
            "exec('def g():\\n    x = await y\\n    yield x')",
            "'await' outside async function (<string>, line 2)",
        ),
        ("eval('await x')", "'await' outside function (<string>, line 1)"),
        ("eval('lambda: await x')", "'await' outside async function (<string>, line 1)"),
    ],
)
def test_exec_and_eval_compile_a_plain_module(pool: Monty, expression: str, message: str) -> None:
    assert caught(pool, expression) == message


def test_a_syntax_error_keeps_its_location_when_the_offset_is_zero(pool: Monty) -> None:
    # CPython reports offset 0 for an incomplete expression and still prints the tail
    assert caught(pool, "eval('1 +')").endswith("(<string>, line 1)")


def test_a_sourceless_syntax_error_has_no_location(pool: Monty) -> None:
    assert caught(pool, "eval('1\\0')") == "source code string cannot contain null bytes"


@pytest.mark.parametrize(
    ("expression", "expected"),
    [("eval('  \\t 2 + 2')", 4), ("eval('\\n3 * 3')", 9), ("eval('x + 1')", 11)],
)
def test_eval_tolerates_leading_whitespace(pool: Monty, expression: str, expected: int) -> None:
    assert feed(pool, f"x = 10\n{expression}") == expected
