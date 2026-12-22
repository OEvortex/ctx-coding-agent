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


def blame(pool: Monty, code: str) -> tuple[str, int]:
    """The message and blamed line of the ``MontySyntaxError`` ``code`` raises at parse time."""
    with pytest.raises(MontySyntaxError) as info:
        feed(pool, code)
    frames = info.value.traceback()
    assert frames, "a parse-time rejection carries the line it blames"
    return str(info.value), frames[0].line


PLACEMENT = "from __future__ imports must occur at the beginning of the file"


@pytest.mark.parametrize(
    ("code", "line"),
    [
        ("x = 1\nfrom __future__ import annotations", 2),
        ("from __future__ import annotations\nx = 1\nfrom __future__ import division", 3),
        ("class C:\n    from __future__ import annotations", 2),
        ("def f():\n    from __future__ import teleportation", 2),
        (
            '"""Only a docstring may precede it."""\ndef f():\n'
            "    from __future__ import annotations",
            3,
        ),
    ],
)
def test_a_future_import_must_lead_the_file(pool: Monty, code: str, line: int) -> None:
    assert blame(pool, code) == (PLACEMENT, line)


def test_a_mislaid_future_import_is_refused_before_its_feature_is_checked(pool: Monty) -> None:
    # an unknown feature would be "not defined" in place, but placement wins
    assert blame(pool, "x = 1\nfrom __future__ import teleportation") == (PLACEMENT, 2)


@pytest.mark.parametrize(("feature", "line"), [("teleportation", 1), ("*", 1)])
def test_an_undefined_future_feature_is_refused(pool: Monty, feature: str, line: int) -> None:
    assert blame(pool, f"from __future__ import {feature}") == (
        f"future feature {feature} is not defined",
        line,
    )


@pytest.mark.parametrize(
    "code",
    [
        "from __future__ import annotations",
        '"""A module docstring comes first."""\nfrom __future__ import annotations\nx: int = 1',
        "from __future__ import annotations\nfrom __future__ import division\nx = 1",
        "from __future__ import "
        + ", ".join(
            [
                "nested_scopes",
                "generators",
                "division",
                "absolute_import",
                "with_statement",
                "print_function",
                "unicode_literals",
                "generator_stop",
                "annotations",
            ]
        ),
        "# a comment and a blank line precede it\n\nfrom __future__ import annotations\nx = 1",
    ],
)
def test_a_well_placed_future_import_still_parses(pool: Monty, code: str) -> None:
    feed(pool, code)


STAR = "import * only allowed at module level"


@pytest.mark.parametrize(
    ("code", "line"),
    [
        ("def f():\n    from math import *", 2),
        ("class C:\n    from math import *", 2),
        ("async def f():\n    from math import *", 2),
        ("def f():\n    class C:\n        from math import *", 3),
    ],
)
def test_a_star_import_is_refused_outside_a_module_body(pool: Monty, code: str, line: int) -> None:
    assert blame(pool, code) == (STAR, line)


@pytest.mark.parametrize(
    ("expression", "line"),
    [
        ("exec('def h():\\n    from math import *')", 2),
        ("exec('class C:\\n    from math import *')", 2),
        ("exec('def f():\\n    class C:\\n        from math import *')", 3),
    ],
)
def test_a_star_import_error_names_the_snippet_line(
    pool: Monty, expression: str, line: int
) -> None:
    assert caught(pool, expression) == f"{STAR} (<string>, line {line})"


def test_a_star_import_runs_where_a_module_body_does(pool: Monty) -> None:
    assert feed(pool, "from math import *\nfloor(1.5)") == 1
    assert feed(pool, "exec('from math import *')") is None


@pytest.mark.parametrize(
    ("code", "message", "line"),
    [
        ("def f():\n    lazy import sys", "lazy import not allowed inside functions", 2),
        ("async def f():\n    lazy import sys", "lazy import not allowed inside functions", 2),
        ("class C:\n    lazy import sys", "lazy import not allowed inside classes", 2),
        (
            "try:\n    lazy import sys\nexcept Exception:\n    pass",
            "lazy import not allowed inside try/except blocks",
            2,
        ),
        (
            "try:\n    pass\nfinally:\n    lazy from sys import version",
            "lazy from ... import not allowed inside try/except blocks",
            4,
        ),
        (
            "def f():\n    lazy from sys import version",
            "lazy from ... import not allowed inside functions",
            2,
        ),
        ("lazy from sys import *", "lazy from ... import * is not allowed", 1),
        (
            "lazy from __future__ import annotations",
            "lazy from __future__ import is not allowed",
            1,
        ),
    ],
)
def test_a_lazy_import_is_refused_where_the_reference_refuses_it(
    pool: Monty, code: str, message: str, line: int
) -> None:
    assert blame(pool, code) == (message, line)


@pytest.mark.parametrize(
    "code",
    [
        "lazy import math",
        "lazy import math, math.pi",
        "lazy from math import gcd, isqrt as root",
        "lazy from .child import value",
        "x = 1; lazy import math as m",
    ],
)
def test_a_lazy_import_parses_on_its_own_line(code: str) -> None:
    from pymonty.parser import parse

    parse(code + "\n", "m.py")


def test_a_lazy_import_is_tagged_for_the_binding_pass() -> None:
    from pymonty.parser import parse

    module = parse("lazy import a.b, c\nlazy from pkg import x\nimport html\n", "m.py").module
    kinds = {node["names"][0]["name"]: node.get("lazy") for node in module["body"]}
    assert kinds == {"a.b": True, "x": True, "html": None}


@pytest.mark.parametrize(
    "code",
    [
        "lazy = 1\nassert lazy == 1",
        "class C:\n    lazy = 2\nassert C.lazy == 2",
        "def f(lazy):\n    return lazy\nassert f(3) == 3",
        "assert type('O', (), {'lazy': 4})().lazy == 4",
        "for lazy in [5]:\n    pass\nassert lazy == 5",
        "lazy = type('O', (), {})()\nlazy.attr = 1\nassert lazy.attr == 1",
    ],
)
def test_lazy_is_an_ordinary_name_when_it_does_not_open_an_import(pool: Monty, code: str) -> None:
    feed(pool, code)
