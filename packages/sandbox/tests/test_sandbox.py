"""Behaviour of the sandbox language, the tool boundary and the budgets."""

from __future__ import annotations

import asyncio

import pytest
from sandbox import (
    Limits,
    Sandbox,
    SandboxLimitError,
    SandboxRuntimeError,
    SandboxSyntaxError,
    run,
)


def evaluate(code: str, **kwargs):
    return asyncio.run(run(code, **kwargs))


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("1 + 2 * 3 - 4 / 2", 5.0),
        ("7 // 2, 7 % 2, 2 ** 10", (3, 1, 1024)),
        ("divmod(7, 2)", (3, 1)),
        ("'a' + 'b' * 2", "abb"),
        ("[1, 2] + [3]", [1, 2, 3]),
        ("{'a': 1} | {'b': 2}", {"a": 1, "b": 2}),
        ("1 < 2 <= 2 < 3", True),
        ("not [], bool(1), bool('')", (True, True, False)),
        ("x = 5\n1 if x > 3 else 2", 1),
        ("a, *rest = [1, 2, 3]\n(a, rest)", (1, [2, 3])),
    ],
)
def test_expressions(code: str, expected) -> None:
    assert evaluate(code) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("[x * 2 for x in range(4) if x]", [2, 4, 6]),
        ("{x for x in 'aab'}", {"a", "b"}),
        ("{k: v * 2 for k, v in {'a': 1}.items()}", {"a": 2}),
        ("[[y for y in range(x)] for x in range(3)]", [[], [0], [0, 1]]),
        ("sum(x * x for x in range(4))", 14),
        ("[(y := x + 1) for x in range(2)]", [1, 2]),
    ],
)
def test_comprehensions(code: str, expected) -> None:
    assert evaluate(code) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("total = 0\nfor i in range(5):\n    total += i\ntotal", 10),
        ("i = 0\nwhile i < 3:\n    i += 1\ni", 3),
        (
            "out = []\nfor i in range(5):\n    if i == 1:\n        continue\n    if i == 3:\n        break\n    out.append(i)\nout",
            [0, 2],
        ),
        ("n = 0\nfor i in range(3):\n    n += i\nelse:\n    n = -1\nn", -1),
        (
            "match_value = 2\nif match_value == 1:\n    r = 'one'\nelif match_value == 2:\n    r = 'two'\nelse:\n    r = 'other'\nr",
            "two",
        ),
    ],
)
def test_control_flow(code: str, expected) -> None:
    assert evaluate(code) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("def f(a, b=2):\n    return a + b\nf(1)", 3),
        (
            "def f(a, b=2, *rest, **kw):\n    return (a, b, rest, kw)\nf(1, 3, 4, x=1)",
            (1, 3, (4,), {"x": 1}),
        ),
        (
            "def outer():\n    n = 0\n    def inner():\n        return n + 1\n    return inner()\nouter()",
            1,
        ),
        ("f = lambda x, y=2: x * y\nf(3)", 6),
        (
            "def deco(fn):\n    def wrap(*args):\n        return fn(*args) * 2\n    return wrap\n@deco\ndef g(x):\n    return x\ng(4)",
            8,
        ),
        ("def f(*, a, b=3):\n    return a + b\nf(a=1)", 4),
    ],
)
def test_functions(code: str, expected) -> None:
    assert evaluate(code) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (
            "class P:\n    def __init__(self, x):\n        self.x = x\n    def double(self):\n        return self.x * 2\nP(21).double()",
            42,
        ),
        (
            "class A:\n    def hi(self):\n        return 'a'\nclass B(A):\n    def hi(self):\n        return super().hi() + 'b'\nB().hi()",
            "ab",
        ),
        (
            "class P:\n    count = 0\n    def __init__(self, x):\n        self.x = x\n        P.count += 1\np = P(1)\nP.count",
            1,
        ),
        (
            "class C:\n    def __enter__(self):\n        return 7\n    def __exit__(self, *a):\n        return False\nwith C() as v:\n    v",
            7,
        ),
        (
            "class P:\n    def __init__(self, x):\n        self.x = x\n    def __eq__(self, other):\n        return self.x == other.x\nP(1) == P(1)",
            True,
        ),
    ],
)
def test_classes(code: str, expected) -> None:
    assert evaluate(code) == expected


@pytest.mark.parametrize(
    ("code", "exc_type"),
    [
        ("1 / 0", "ZeroDivisionError"),
        ("[][2]", "IndexError"),
        ("{'a': 1}['b']", "KeyError"),
        ("undefined_name", "NameError"),
        ("int('x')", "ValueError"),
        ("len(1)", "TypeError"),
        ("raise ValueError('boom')", "ValueError"),
        ("assert False, 'nope'", "AssertionError"),
        ("import socket", "ModuleNotFoundError"),
        ("open('x')", "NameError"),
    ],
)
def test_runtime_errors(code: str, exc_type: str) -> None:
    with pytest.raises(SandboxRuntimeError) as caught:
        evaluate(code)
    assert caught.value.exc_type == exc_type


def test_exceptions_are_catchable() -> None:
    code = """
try:
    [][3]
except IndexError as exc:
    'caught ' + str(exc)
"""
    assert evaluate(code) == "caught list index out of range"


def test_syntax_errors_carry_a_line() -> None:
    with pytest.raises(SandboxSyntaxError):
        evaluate("def (broken):\n    pass")


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("import math\nmath.floor(2.7)", 2),
        ("import json\njson.dumps({'a': 1})", '{"a": 1}'),
        ("import re\nre.findall(r'[a-z]+', 'a1b2')", ["a", "b"]),
        ("from collections import Counter\nCounter('aab').most_common(1)", [("a", 2)]),
        ("import hashlib\nhashlib.sha256(b'abc').hexdigest()[:8]", "ba7816bf"),
        ("import base64\nbase64.b64encode(b'hi')", b"aGk="),
        ("import datetime\ndatetime.date(2024, 2, 29).isoformat()", "2024-02-29"),
        ("import functools\nfunctools.reduce(lambda a, b: a + b, [1, 2, 3])", 6),
        ("import itertools\nlist(itertools.islice(itertools.count(5), 3))", [5, 6, 7]),
        ("import statistics\nstatistics.mean([1, 2, 3])", 2),
        ("import textwrap\ntextwrap.fill('a b c', 3)", "a b\nc"),
        ("import string\nstring.digits", "0123456789"),
    ],
)
def test_stdlib_modules(code: str, expected) -> None:
    assert evaluate(code) == expected


def test_prints_are_collected() -> None:
    sandbox = Sandbox()
    asyncio.run(sandbox.run("print('a', 1)\nprint('b', sep='-')"))
    assert sandbox.output == "a 1\nb\n"


async def async_search(query: str) -> list[str]:
    await asyncio.sleep(0)
    return [query, query + "-2"]


def test_sync_tools_are_callable() -> None:
    assert evaluate("add(2, 3)", tools={"add": lambda a, b: a + b}) == 5


def test_async_tools_are_awaited() -> None:
    assert evaluate("len(await search('q'))", tools={"search": async_search}) == 2


def test_await_inside_async_function() -> None:
    code = """
async def gather(x):
    first = await search(x)
    return len(first)

await gather('q')
"""
    assert evaluate(code, tools={"search": async_search}) == 2


def test_host_coroutines_do_not_block_other_work() -> None:
    async def scenario():
        sandbox = Sandbox(tools={"slow": async_search})
        task = asyncio.create_task(sandbox.run("len(await slow('x'))"))
        counter = 0
        while not task.done():
            counter += 1
            await asyncio.sleep(0)
        return await task, counter

    value, ticks = asyncio.run(scenario())
    assert value == 2
    assert ticks > 0


def test_await_on_a_plain_value_is_a_type_error() -> None:
    with pytest.raises(SandboxRuntimeError) as caught:
        evaluate("await 1")
    assert caught.value.exc_type == "TypeError"


def test_step_budget_stops_an_infinite_loop() -> None:
    with pytest.raises(SandboxLimitError):
        evaluate("while True:\n    pass", limits=Limits(max_steps=5_000))


def test_wall_clock_budget_stops_a_slow_run() -> None:
    with pytest.raises(SandboxLimitError):
        evaluate(
            "total = 0\nwhile True:\n    total += 1", limits=Limits(seconds=0.05, max_steps=10**9)
        )


def test_tool_budget() -> None:
    code = """
for i in range(10):
    ping()
"""
    with pytest.raises(SandboxLimitError):
        evaluate(code, tools={"ping": lambda: None}, limits=Limits(max_tool_calls=3))


def test_output_budget() -> None:
    with pytest.raises(SandboxLimitError):
        evaluate("for i in range(100):\n    print('x' * 100)", limits=Limits(max_output=500))


def test_recursion_budget() -> None:
    with pytest.raises(SandboxRuntimeError) as caught:
        evaluate("def f(n):\n    return f(n + 1)\nf(0)", limits=Limits(max_depth=25))
    assert caught.value.exc_type == "RecursionError"


@pytest.mark.parametrize(
    "code",
    [
        "().__class__",
        "''.__class__.__mro__",
        "int.__subclasses__()",
        "print.__globals__",
        "import os",
        "import sys",
        "import subprocess",
        "import importlib",
        "exec('1 + 1')",
        "compile('1', '<s>', 'eval')",
        "eval('1')",
        "globals()",
        "vars()",
        "dir()",
        "input()",
        "__import__('os')",
    ],
)
def test_escapes_are_refused(code: str) -> None:
    with pytest.raises((SandboxRuntimeError, SandboxSyntaxError)):
        evaluate(code)


def test_sandbox_instance_attributes_are_not_a_back_door() -> None:
    with pytest.raises(SandboxRuntimeError) as caught:
        evaluate("class A:\n    pass\nA().__class__")
    assert caught.value.exc_type == "AttributeError"


def test_tool_errors_surface_as_runtime_errors() -> None:
    def failing():
        raise ValueError("tool said no")

    with pytest.raises(SandboxRuntimeError) as caught:
        evaluate("fail()", tools={"fail": failing})
    assert caught.value.exc_type == "ValueError"


def test_inputs_are_bound() -> None:
    assert evaluate("x * 2", inputs={"x": 21}) == 42


def test_sandbox_is_reusable_across_runs() -> None:
    sandbox = Sandbox()

    async def scenario():
        first = await sandbox.run("a = 1\na")
        second = await sandbox.run("1 + 2")
        return first, second

    assert asyncio.run(scenario()) == (1, 3)


def test_descriptors_and_type_objects():
    code = """
class Point:
    kind = "point"

    def __init__(self, x):
        self.x = x

    @property
    def double(self):
        return self.x * 2

    @staticmethod
    def origin():
        return "0,0"

    @classmethod
    def make(cls, x):
        return cls(x)

    def __repr__(self):
        return f"Point({self.x})"

p = Point.make(4)
p.double, p.origin(), repr(p), p.kind
"""
    assert evaluate(code) == (8, "0,0", "Point(4)", "point")


def test_isinstance_and_callable_types():
    code = "isinstance(1, int), isinstance(True, int), isinstance('a', (int, str)), isinstance(1.5, int), int('7')"
    assert evaluate(code) == (True, True, True, False, 7)


def test_walrus_binds_in_enclosing_scope():
    assert evaluate("[(last := n) for n in range(4)]\nlast") == 3
    assert evaluate("if (n := 5) > 4:\n    n * 2") == 10


def test_python_grammar_details():
    assert evaluate("'abcdef'[::-2]") == "fdb"
    assert evaluate("{**{'a': 1}, 'b': 2}") == {"a": 1, "b": 2}
    assert evaluate("1 < 2 <= 2") is True
    code = "def f(a, b, c):\n    return a + b + c\nf(*[1, 2], c=3)"
    assert evaluate(code) == 6


@pytest.mark.parametrize(
    "code, phrase",
    [
        ("def f(a, /):\n    pass", "positional-only"),
        ("type X = int", "type aliases"),
        ("from . import x", "relative imports"),
    ],
)
def test_refused_constructs(code, phrase):
    with pytest.raises(SandboxSyntaxError) as exc:
        evaluate(code)
    assert phrase in str(exc.value)


def test_min_max_and_sorting_with_keys():
    assert evaluate("min([3, 1, 2]), max([3, 1, 2])") == (1, 3)
    assert evaluate("min(['bb', 'a'], key=len), max(['bb', 'a'], key=len)") == ("a", "bb")
    code = "rows = [{'s': 3}, {'s': 1}]\nrows.sort(key=lambda r: -r['s'])\n[r['s'] for r in rows]"
    assert evaluate(code) == [3, 1]
    code = "def key(item):\n    return item['s']\nrows = [{'s': 2}, {'s': 1}]\nrows.sort(key=key)\nrows"
    assert evaluate(code) == [{"s": 1}, {"s": 2}]


def test_dotted_imports_and_allowlisted_attributes():
    assert evaluate("import html.entities\n'amp;' in html.entities.html5") is True
    assert evaluate("from math import sqrt, pi\nround(sqrt(16) + pi, 3)") == 7.142
    assert evaluate("from collections import Counter\nCounter('aab').most_common(1)") == [("a", 2)]
    with pytest.raises(SandboxRuntimeError) as exc:
        evaluate("import os")
    assert "No module named 'os'" in str(exc.value)


def test_slice_assignment_is_refused():
    with pytest.raises(SandboxSyntaxError) as exc:
        evaluate("x = [1, 2]\nx[0:1] = [9]")
    assert "slice assignment" in str(exc.value)


def test_generator_expressions_evaluate_eagerly_as_lists():
    assert evaluate("list(x for x in [1, 1, 2]), sum(x * x for x in range(4))") == ([1, 1, 2], 14)
    assert evaluate("'-'.join(str(i) for i in [1, 1, 2])") == "1-1-2"


def test_re_flag_aliases():
    assert evaluate("import re\nre.findall(r'a+', 'AAaa', re.I)") == ["AAaa"]
    assert evaluate("import re\nre.findall(r'^b', 'a\\nb\\nc', re.M)") == ["b"]


def test_subscript_assignment_targets_the_right_cell():
    assert evaluate("d = {}\nd['k'] = 1\nd") == {"k": 1}
    assert evaluate("a = [1, 2, 3]\na[1] = 9\na") == [1, 9, 3]
    assert evaluate("m = {'a': {'b': 1}}\nm['a']['b'] = 2\nm") == {"a": {"b": 2}}
    assert evaluate("grid = [[0, 0], [0, 0]]\ngrid[1][0] = 5\ngrid") == [[0, 0], [5, 0]]
    assert evaluate("a = [1, 2]\na[0] += 5\na") == [1 + 5, 2]


def test_mutable_closure_survives_repeated_calls():
    code = (
        "def make():\n"
        "    box = [0]\n"
        "    def bump():\n"
        "        box[0] += 1\n"
        "        return box[0]\n"
        "    return bump\n"
        "f = make()\n"
        "f(), f(), f()"
    )
    assert evaluate(code) == (1, 2, 3)


def test_nested_classes_and_class_body_statements():
    assert evaluate("class A:\n    class B:\n        mark = 7\nA.B().mark") == 7
    assert evaluate("flag = True\nclass C:\n    if flag:\n        n = 1\nC.n") == 1


def test_enumerate_start_keyword():
    assert evaluate("list(enumerate('ab', start=1))") == [(1, "a"), (2, "b")]
    assert evaluate("list(enumerate('ab', 2))") == [(2, "a"), (3, "b")]


def test_except_exception_catches_indirect_subclasses():
    """`except Exception` has to catch a grandchild such as KeyError or PermissionError."""
    assert (
        evaluate("try:\n    {}['k']\nexcept Exception as exc:\n    type(exc).name") == "KeyError"
    )
    assert (
        evaluate("try:\n    raise PermissionError('no')\nexcept Exception:\n    'caught'")
        == "caught"
    )
    assert evaluate("try:\n    raise SystemExit(1)\nexcept BaseException:\n    'exit'") == "exit"
    code = (
        "try:\n    1 / 0\nexcept ValueError:\n    'wrong'\nexcept ZeroDivisionError:\n    'right'"
    )
    assert evaluate(code) == "right"


# -- match, generators, del, global/nonlocal, except* -------------------------------


@pytest.mark.parametrize(
    "code, expected",
    [
        (
            "def f(x):\n"
            "    match x:\n"
            "        case 1:\n"
            "            return 'one'\n"
            "        case 2 | 3:\n"
            "            return 'few'\n"
            "        case _:\n"
            "            return 'many'\n"
            "f(1), f(2), f(3), f(9)",
            ("one", "few", "few", "many"),
        ),
        (
            "def f(v):\n"
            "    match v:\n"
            "        case 0:\n"
            "            return 'zero'\n"
            "        case n if n < 0:\n"
            "            return 'negative'\n"
            "        case n:\n"
            "            return f'positive {n}'\n"
            "f(-4), f(4)",
            ("negative", "positive 4"),
        ),
        (
            "def f(v):\n"
            "    match v:\n"
            "        case [a, b]:\n"
            "            return a + b\n"
            "        case [first, *rest]:\n"
            "            return (first, rest)\n"
            "        case _:\n"
            "            return None\n"
            "f([1, 2]), f([1, 2, 3]), f('no')",
            (3, (1, [2, 3]), None),
        ),
        (
            "def f(d):\n"
            "    match d:\n"
            "        case {'kind': k, **rest}:\n"
            "            return (k, rest)\n"
            "        case _:\n"
            "            return 'no kind'\n"
            "f({'kind': 'a', 'x': 1}), f({'x': 1})",
            (("a", {"x": 1}), "no kind"),
        ),
        (
            "class P:\n"
            "    def __init__(self, x, y):\n"
            "        self.x = x\n"
            "        self.y = y\n"
            "def f(p):\n"
            "    match p:\n"
            "        case P(x=0, y=0):\n"
            "            return 'origin'\n"
            "        case P(x=0):\n"
            "            return 'y axis'\n"
            "        case P():\n"
            "            return 'point'\n"
            "f(P(0, 0)), f(P(0, 2)), f(P(3, 2))",
            ("origin", "y axis", "point"),
        ),
        (
            "total = 0\n"
            "match [1, 2, 3]:\n"
            "    case [1, *middle, 3]:\n"
            "        total = middle\n"
            "total",
            [2],
        ),
    ],
)
def test_match_statements(code, expected):
    assert evaluate(code) == expected


def test_match_binds_no_name_on_a_failed_case():
    code = (
        "def f(v):\n"
        "    match v:\n"
        "        case [first, second]:\n"
        "            return first\n"
        "        case _:\n"
        "            return 'nope'\n"
        "f([9, 9]), f([1])"
    )
    assert evaluate(code) == (9, "nope")


def test_generators_yield_and_iterate():
    assert evaluate("def g():\n    yield 1\n    yield 2\nlist(g())") == [1, 2]
    assert evaluate("def sq(n):\n    for i in range(n):\n        yield i * i\nsum(sq(5))") == 30
    assert evaluate("def g():\n    yield 'a'\n    yield 'b'\n[v for v in g()]") == ["a", "b"]
    code = "items = []\ndef g():\n    i = 0\n    while i < 3:\n        items.append(i)\n        yield i\n        i += 1\nsum(g())\nitems"
    assert evaluate(code) == [0, 1, 2]


def test_generator_protocol_next_send_and_return():
    assert evaluate("def g():\n    yield 'a'\n    yield 'b'\nit = g()\nnext(it), next(it)") == (
        "a",
        "b",
    )
    code = (
        "def acc():\n"
        "    total = 0\n"
        "    while True:\n"
        "        total += yield total\n"
        "gen = acc()\n"
        "next(gen)\n"
        "gen.send(5)\n"
        "gen.send(3)"
    )
    assert evaluate(code) == 8
    code = "def g():\n    yield 1\n    return 'done'\nit = g()\nnext(it)\ntry:\n    next(it)\nexcept StopIteration:\n    'stopped'"
    assert evaluate(code) == "stopped"
    assert evaluate(
        "def g():\n    yield 1\nit = g()\nnext(it, 'fallback'), next(it, 'fallback')"
    ) == (1, "fallback")


def test_generator_delegation_and_awaited_tools():
    code = "def inner():\n    yield 1\n    yield 2\ndef outer():\n    yield 0\n    yield from inner()\n    yield 3\nlist(outer())"
    assert evaluate(code) == [0, 1, 2, 3]

    async def fetch(name="x"):
        return f"data-{name}"

    async def run():
        sandbox = Sandbox(tools={"fetch": fetch})
        return await sandbox.run(
            "def gen():\n"
            "    yield 'a'\n"
            "    yield 'b'\n"
            "total = 0\n"
            "for item in gen():\n"
            "    payload = await fetch(item)\n"
            "    total += len(payload)\n"
            "total"
        )

    assert asyncio.run(run()) == 12


def test_del_names_items_and_attributes():
    assert evaluate("x = 1\ndel x\ntry:\n    x\nexcept NameError:\n    'gone'") == "gone"
    assert evaluate("d = {'a': 1, 'b': 2}\ndel d['a']\nd") == {"b": 2}
    assert evaluate("items = [1, 2, 3]\ndel items[1]\nitems") == [1, 3]
    code = "class P:\n    pass\np = P()\np.x = 1\ndel p.x\nhasattr(p, 'x')"
    assert evaluate(code) is False


def test_global_and_nonlocal():
    assert (
        evaluate("count = 0\ndef bump():\n    global count\n    count += 1\nbump()\nbump()\ncount")
        == 2
    )
    code = (
        "def outer():\n"
        "    seen = []\n"
        "    def inner():\n"
        "        nonlocal seen\n"
        "        seen.append(len(seen))\n"
        "        return seen\n"
        "    inner()\n"
        "    return inner()\n"
        "outer()"
    )
    assert evaluate(code) == [0, 1]


def test_except_star_splits_a_group():
    code = (
        "seen = []\n"
        "try:\n"
        "    raise ExceptionGroup('g', [ValueError('v'), TypeError('t')])\n"
        "except* ValueError:\n"
        "    seen.append('value')\n"
        "except* TypeError:\n"
        "    seen.append('type')\n"
        "seen"
    )
    assert evaluate(code) == ["value", "type"]
    code = (
        "try:\n"
        "    raise ExceptionGroup('g', [ValueError('v')])\n"
        "except* ValueError as exc:\n"
        "    type(exc).name"
    )
    assert evaluate(code) == "ValueError"


def test_except_star_reraises_what_no_handler_claimed():
    code = (
        "try:\n"
        "    try:\n"
        "        raise ExceptionGroup('g', [ValueError('v'), TypeError('t')])\n"
        "    except* ValueError:\n"
        "        'handled value'\n"
        "except ExceptionGroup as leftover:\n"
        "    str(leftover)"
    )
    assert "TypeError" in evaluate(code)


# -- async generators, async for, async comprehensions, async with ---------------


def test_async_generator_yields_under_async_for():
    code = (
        "async def pages():\n"
        "    yield 1\n"
        "    yield 2\n"
        "async def collect():\n"
        "    out = []\n"
        "    async for page in pages():\n"
        "        out.append(page * 10)\n"
        "    return out\n"
        "await collect()"
    )
    assert evaluate(code) == [10, 20]


def test_async_generator_awaits_tools_between_yields():
    async def fetch(name):
        await asyncio.sleep(0)
        return f"data-{name}"

    code = (
        "async def gen():\n"
        "    for name in ['a', 'b']:\n"
        "        payload = await fetch(name)\n"
        "        yield payload\n"
        "out = []\n"
        "async for item in gen():\n"
        "    out.append(item)\n"
        "out"
    )
    assert evaluate(code, tools={"fetch": fetch}) == ["data-a", "data-b"]


def test_async_for_else_break_and_continue():
    code = (
        "async def nums():\n"
        "    for i in range(5):\n"
        "        yield i\n"
        "async def run():\n"
        "    kept = []\n"
        "    async for i in nums():\n"
        "        if i == 1:\n"
        "            continue\n"
        "        if i == 4:\n"
        "            break\n"
        "        kept.append(i)\n"
        "    else:\n"
        "        kept.append('else')\n"
        "    return kept\n"
        "await run()"
    )
    assert evaluate(code) == [0, 2, 3]


def test_async_for_completes_else_branch():
    code = (
        "async def nums():\n"
        "    yield 1\n"
        "async def run():\n"
        "    seen = []\n"
        "    async for i in nums():\n"
        "        seen.append(i)\n"
        "    else:\n"
        "        seen.append('done')\n"
        "    return seen\n"
        "await run()"
    )
    assert evaluate(code) == [1, "done"]


def test_async_comprehensions():
    code = (
        "async def nums():\n"
        "    for i in range(4):\n"
        "        yield i\n"
        "[i * 2 async for i in nums() if i % 2]"
    )
    assert evaluate(code) == [2, 6]
    code = (
        "async def nums():\n    for i in range(3):\n        yield i\nsum(x async for x in nums())"
    )
    assert evaluate(code) == 3


def test_aiter_anext_and_stop_async_iteration():
    code = (
        "async def nums():\n"
        "    yield 'a'\n"
        "    yield 'b'\n"
        "it = aiter(nums())\n"
        "(await anext(it)), (await anext(it))"
    )
    assert evaluate(code) == ("a", "b")
    code = (
        "async def one():\n"
        "    yield 1\n"
        "it = one()\n"
        "await anext(it)\n"
        "try:\n"
        "    await anext(it)\n"
        "except StopAsyncIteration:\n"
        "    'ended'"
    )
    assert evaluate(code) == "ended"
    code = "async def one():\n    yield 1\nawait anext(one(), 'fallback')"
    assert evaluate(code) == 1
    code = "async def empty():\n    if False:\n        yield 1\nawait anext(empty(), 'fallback')"
    assert evaluate(code) == "fallback"


def test_async_generator_objects_are_not_sync_iterable_or_awaitable():
    with pytest.raises(SandboxRuntimeError) as exc:
        evaluate("async def one():\n    yield 1\nlist(one())")
    assert exc.value.exc_type == "TypeError"
    with pytest.raises(SandboxRuntimeError) as exc:
        evaluate("async def one():\n    yield 1\nnext(one())")
    assert exc.value.exc_type == "TypeError"
    with pytest.raises(SandboxRuntimeError) as exc:
        evaluate("async def one():\n    yield 1\nawait one()")
    assert exc.value.exc_type == "TypeError"
    with pytest.raises(SandboxRuntimeError) as exc:
        evaluate(
            "def sync():\n    yield 1\nasync def run():\n    async for x in sync():\n        pass\nawait run()"
        )
    assert exc.value.exc_type == "TypeError"


def test_async_for_over_host_async_iterable():
    async def stream():
        for i in range(3):
            await asyncio.sleep(0)
            yield i

    code = (
        "async def collect():\n"
        "    total = 0\n"
        "    async for item in feed:\n"
        "        total += item\n"
        "    return total\n"
        "await collect()"
    )
    assert evaluate(code, inputs={"feed": stream()}) == 3


def test_guest_class_async_iterator_protocol():
    code = (
        "class Counter:\n"
        "    def __init__(self, n):\n"
        "        self.n = n\n"
        "        self.i = 0\n"
        "    def __aiter__(self):\n"
        "        return self\n"
        "    async def __anext__(self):\n"
        "        if self.i >= self.n:\n"
        "            raise StopAsyncIteration\n"
        "        self.i += 1\n"
        "        return self.i\n"
        "async def run():\n"
        "    return [x async for x in Counter(3)]\n"
        "await run()"
    )
    assert evaluate(code) == [1, 2, 3]


def test_async_with_guest_and_host_context_managers():
    code = (
        "log = []\n"
        "class Guard:\n"
        "    async def __aenter__(self):\n"
        "        log.append('enter')\n"
        "        return 'resource'\n"
        "    async def __aexit__(self, *exc):\n"
        "        log.append('exit')\n"
        "        return False\n"
        "async def run():\n"
        "    async with Guard() as value:\n"
        "        log.append(value)\n"
        "    return log\n"
        "await run()"
    )
    assert evaluate(code) == ["enter", "resource", "exit"]

    lock = asyncio.Lock()
    code = "async with guard:\n    inside = guard.locked()\ninside"
    assert evaluate(code, inputs={"guard": lock}) is True
    assert not lock.locked()


def test_async_generator_methods_in_classes():
    code = (
        "class Bag:\n"
        "    def __init__(self, items):\n"
        "        self.items = items\n"
        "    async def stream(self):\n"
        "        for item in self.items:\n"
        "            yield item\n"
        "    def plain(self):\n"
        "        for item in self.items:\n"
        "            yield item\n"
        "async def run():\n"
        "    bag = Bag([1, 2])\n"
        "    out = [x async for x in bag.stream()]\n"
        "    return out, list(bag.plain())\n"
        "await run()"
    )
    assert evaluate(code) == ([1, 2], [1, 2])
