"""Integration pins for the seams every module shares: display names, function repr, imports."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from pymonty import Monty, MontyRuntimeError


@pytest.mark.parametrize(
    ("imports", "expression", "bare", "qualified"),
    [
        ("import collections", "type(collections.deque([1]))", "deque", "collections.deque"),
        # The reference registers ``Counter("Counter", Dict)``, so its display name is bare too.
        ("import collections", "type(collections.Counter())", "Counter", "Counter"),
        ("import datetime", "type(datetime.date(2024, 1, 1))", "date", "datetime.date"),
        ("import datetime", "type(datetime.timedelta())", "timedelta", "datetime.timedelta"),
        ("import io", "type(io.StringIO())", "StringIO", "_io.StringIO"),
        ("import io", "type(io.BytesIO())", "BytesIO", "_io.BytesIO"),
        ("import re", "type(re.compile('a'))", "Pattern", "re.Pattern"),
    ],
)
def test_module_types_display_qualified(
    monty_run: RunMonty, imports: str, expression: str, bare: str, qualified: str
) -> None:
    """``__name__`` stays bare while ``repr(type(x))`` carries the module, as C types do."""
    assert monty_run(f"{imports}\n{expression}.__name__") == bare
    assert monty_run(f"{imports}\nrepr({expression})") == f"<class '{qualified}'>"


def test_qualified_names_appear_in_type_errors(monty_run: RunMonty) -> None:
    for code, name in (
        ("import datetime\ndatetime.date(2024, 1, 1) + 1", "datetime.date"),
        ("import datetime\ndatetime.date(2024, 1, 1) < 1", "datetime.date"),
        ("import io\nio.StringIO() + 1", "_io.StringIO"),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(code)
        assert name in str(exc_info.value), str(exc_info.value)


def test_module_functions_repr_as_functions(monty_run: RunMonty) -> None:
    """bisect.md: a module's functions repr as ``<function name at 0x..>``, not builtins."""
    for code, name in (
        ("import bisect\nbisect.bisect_left", "bisect_left"),
        ("import math\nmath.sqrt", "sqrt"),
        ("import heapq\nheapq.heappush", "heappush"),
        ("import json\njson.dumps", "dumps"),
    ):
        module, _, attribute = code.partition("\n")
        text = monty_run(f"{module}\nrepr({attribute})")
        assert text.startswith(f"<function {name} at 0x"), text
    assert monty_run("import math\ntype(math.sqrt).__name__") == "builtin_function_or_method"


@pytest.mark.parametrize(
    ("code", "missing", "module"),
    [
        ("from collections import OrderedDict", "OrderedDict", "collections"),
        ("from collections import ChainMap", "ChainMap", "collections"),
        ("from math import nope", "nope", "math"),
        ("from json import nope", "nope", "json"),
    ],
)
def test_missing_from_import_is_an_import_error(
    monty_run: RunMonty, code: str, missing: str, module: str
) -> None:
    """collections.md: a name a module does not export is an ImportError, not an AttributeError."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert exc_info.value.exc_type == "ImportError"
    assert str(exc_info.value) == (
        f"ImportError: cannot import name {missing!r} from {module!r} (unknown location)"
    )


def test_module_exceptions_keep_their_own_names(monty_run: RunMonty) -> None:
    """A module's signal keeps its name instead of being flattened to the base it inherits."""
    for code, name in (
        ("import statistics\nstatistics.mean([])", "StatisticsError"),
        (
            "import decimal\nDecimal = decimal.Decimal\ndecimal.Decimal(1) / decimal.Decimal(0)",
            "DivisionByZero",
        ),
        # a trapped operation raises its signal, and only the message names the condition
        ("import decimal\ndecimal.Decimal('x')", "InvalidOperation"),
        ("import tomllib\ntomllib.loads('=')", "TOMLDecodeError"),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(code)
        assert exc_info.value.exc_type == name, str(exc_info.value)


def test_named_tuples_keep_their_repr(monty_run: RunMonty) -> None:
    """decimal.md: ``as_tuple()`` prints as ``DecimalTuple(...)``, not as a bare tuple."""
    text = monty_run("import decimal\nrepr(decimal.Decimal('1.5').as_tuple())")
    assert text == "DecimalTuple(sign=0, digits=(1, 5), exponent=-1)"
    assert monty_run("import decimal\ndecimal.Decimal('1.5').as_tuple().sign") == 0
    assert monty_run("import decimal\nrepr([decimal.Decimal('1').as_tuple()])") == (
        "[DecimalTuple(sign=0, digits=(1,), exponent=0)]"
    )


def test_module_functions_keep_self_when_bound(monty_run: RunMonty) -> None:
    """A module function taken off an instance binds like a method, so ``self`` is passed."""
    code = "get = decimal.Decimal('1.5').as_tuple\nget().as_tuple if False else get()"
    assert monty_run(f"import decimal\n{code}") == (0, (1, 5), -1)
    assert (
        monty_run("import decimal\ntype(decimal.Decimal('1').as_tuple).__name__")
        == "builtin_function_or_method"
    )


def test_self_returning_iter_is_its_own_iterator(monty_run: RunMonty) -> None:
    """A ``__iter__`` that returns ``self`` makes the instance its iterator, as CPython's do."""
    code = """
class Rows:
    def __init__(self, rows):
        self.rows = rows
        self.index = 0

    def __iter__(self):
        return self

    def __next__(self):
        if self.index >= len(self.rows):
            raise StopIteration
        value = self.rows[self.index]
        self.index += 1
        return value

r = Rows([1, 2])
(iter(r) is r, list(r), list(r))
"""
    assert monty_run(code) == (True, [1, 2], [])
    # CPython refuses to treat it as an iterator when there is no ``__next__``.
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class C:\n    def __iter__(self):\n        return self\n\nnext(iter(C()))")
    assert str(exc_info.value) == "TypeError: 'C' object is not an iterator"


def test_bytes_hex_clamps_the_group_width(monty_run: RunMonty) -> None:
    """binascii.md: ``bytes_per_sep`` saturates where CPython's C ``int`` would overflow."""
    assert monty_run("b'abcd'.hex('-', 2)") == "6162-6364"
    assert monty_run("b'abcd'.hex('-', 2**31)") == "61626364"
    assert monty_run("b'abcd'.hex('-', -(2**63))") == "61626364"
    assert monty_run("b'abcde'.hex('-', -2)") == "6162-6364-65"


def test_module_type_names_are_bare_but_qualified_in_repr(monty_run: RunMonty) -> None:
    """csv.md: a module type answers to its bare name while its class repr stays qualified."""
    assert monty_run("import csv\ncsv.Dialect.__name__") == "Dialect"
    assert monty_run("import asyncio\nasyncio.Task.__name__, repr(asyncio.Task)") == (
        "Task",
        "<class '_asyncio.Task'>",
    )


def test_refused_comparisons_name_the_operator(monty_run: RunMonty) -> None:
    """A refused comparison names CPython's operator symbol, not the bytecode's own name."""
    for code, symbol in (
        ("1 < 'a'", "<"),
        ("1 <= 'a'", "<="),
        ("'a' > 1", ">"),
        ("'a' >= 1", ">="),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(code)
        assert str(exc_info.value).startswith(f"TypeError: '{symbol}' not supported"), str(
            exc_info.value
        )
    # A class's own ``__lt__`` is consulted first, and only its NotImplemented reaches the error.
    code = "class A:\n    def __lt__(self, other):\n        return NotImplemented\nA() < 1"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert str(exc_info.value) == "TypeError: '<' not supported between instances of 'A' and 'int'"


def test_buffer_exports_block_resizing(monty_run: RunMonty) -> None:
    """A live export keeps a bytearray from being resized, as CPython's own tracking does."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("ba = bytearray(b'ab')\nm = memoryview(ba)\nba.append(1)")
    assert exc_info.value.exc_type == "BufferError"
    assert (
        str(exc_info.value) == "BufferError: Existing exports of data: object cannot be re-sized"
    )
    # Without an export the same buffer resizes normally.
    assert monty_run("ba = bytearray(b'ab')\nba.append(1)\nbytes(ba)") == b"ab\x01"


RECURSE = """
def f(n):
    return 0 if n == 0 else 1 + f(n - 1)
"""


def test_recursion_ceiling_is_session_scoped() -> None:
    """sys.setrecursionlimit lowers the ceiling for the session, not for a single feed."""
    from pymonty import Monty

    with Monty() as pool, pool.checkout() as session:
        assert session.feed_run("import sys\nsys.setrecursionlimit(20)") is None
        for _ in range(2):
            with pytest.raises(MontyRuntimeError) as exc_info:
                session.feed_run(f"{RECURSE}\nf(30)")
            assert exc_info.value.exc_type == "RecursionError"
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("import sys\nsys.setrecursionlimit(100000)")
        assert exc_info.value.exc_type == "ValueError"
        assert "cannot raise above current limit 20" in str(exc_info.value)


def test_host_stack_carries_the_sandbox_ceiling(monty_run: RunMonty) -> None:
    """A deep call chain reaches the sandbox ceiling; the host's own stack must not trip first."""
    # 900 nested calls is far past CPython's default 1000-frame limit for this walker's frames.
    assert monty_run(f"{RECURSE}\nf(900)") == 900
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(f"{RECURSE}\nf(1500)")
    assert exc_info.value.exc_type == "RecursionError"


def test_recursion_error_is_catchable_in_the_sandbox(monty_run: RunMonty) -> None:
    """A snippet past the ceiling sees its own RecursionError, as the reference's does."""
    code = (
        RECURSE
        + """
try:
    f(1500)
    result = 'no error'
except RecursionError:
    result = 'caught'
result
"""
    )
    assert monty_run(code) == "caught"


def test_type_of_a_class_is_type(monty_run: RunMonty) -> None:
    """``type(SomeClass)`` is the metaclass, which a snippet only knows as ``type``."""
    code = """class A:
    pass
(type(A).__name__, type(A) is type, type(type) is type)"""
    assert monty_run(code) == ("type", True, True)


def test_generator_expression_is_a_generator(monty_run: RunMonty) -> None:
    """A genexpr answers ``types.GeneratorType`` and ``type()`` as a generator function's does."""
    code = """import types
def g():
    yield 1
expr = (x for x in [1])
(type(expr) is types.GeneratorType, isinstance(expr, types.GeneratorType),
 type(g()) is types.GeneratorType, repr(expr).startswith("<generator object <genexpr> at 0x"))"""
    assert monty_run(code) == (True, True, True, True)


def test_checkout_timezone_sets_the_session_zone() -> None:
    """``checkout(timezone=...)`` is the public route to the zone ``datetime`` reads."""
    code = (
        "import datetime\n"
        "(repr(datetime.datetime(2024, 6, 15, 12).astimezone().utcoffset()),\n"
        " datetime.datetime(2024, 6, 15, 12).astimezone().tzname())"
    )
    with Monty() as pool:
        with pool.checkout(timezone="Asia/Kathmandu") as session:
            assert session.feed_run(code) == ("datetime.timedelta(seconds=20700)", "+0545")
        with pool.checkout(
            os_policy={"timezone": {"offset_seconds": -5 * 3600, "name": "EST"}}
        ) as session:
            assert session.feed_run(code) == ("datetime.timedelta(days=-1, seconds=68400)", "EST")
        with pool.checkout() as session:
            assert session.feed_run(code) == ("datetime.timedelta(0)", "UTC")


def test_checkout_refuses_an_unknown_timezone() -> None:
    """``datetime.md``: an unknown IANA name is refused when the session is checked out."""
    with Monty() as pool:
        with pytest.raises(ValueError) as exc_info:
            pool.checkout(timezone="Mars/Olympus")
        assert "unknown timezone 'Mars/Olympus'" in str(exc_info.value)
        with pytest.raises(TypeError):
            pool.checkout(timezone=5)
        with pytest.raises(NotImplementedError):
            pool.checkout(os_policy={"datetime": "system"})


def test_checkout_grants_the_session_environment() -> None:
    """`os.environ` reads the `os_policy['environ']` grant the reference asks the host for."""
    with Monty() as pool:
        with pool.checkout(
            os_policy={"environ": {"VIRTUAL_HOME": "/virtual/home", "VIRTUAL_EMPTY": ""}}
        ) as session:
            assert session.feed_run("import os\ndict(os.environ)") == {
                "VIRTUAL_HOME": "/virtual/home",
                "VIRTUAL_EMPTY": "",
            }
            assert session.feed_run("import os\nos.getenv('VIRTUAL_HOME')") == "/virtual/home"
        with pool.checkout() as session:
            assert session.feed_run("import os\ndict(os.environ)") == {}


def test_feed_run_grants_one_feeds_environment() -> None:
    """`feed_run(os=…)` is the per-feed twin: it applies to that feed and then reverts."""
    with Monty() as pool, pool.checkout(os_policy={"environ": {"A": "session"}}) as session:
        assert session.feed_run("import os\ndict(os.environ)") == {"A": "session"}
        assert session.feed_run("import os\ndict(os.environ)", os={"environ": {"A": "feed"}}) == {
            "A": "feed"
        }
        assert session.feed_run("import os\ndict(os.environ)") == {"A": "session"}


def test_environment_grants_refuse_what_they_cannot_honour() -> None:
    with Monty() as pool:
        with pytest.raises(NotImplementedError) as exc_info:
            pool.checkout(os_policy={"clock": 1})
        assert "only 'environ' and 'timezone' are honoured so far" in str(exc_info.value)
        with pytest.raises(TypeError):
            pool.checkout(os_policy={"environ": ["A"]})
        with pool.checkout() as session:
            with pytest.raises(NotImplementedError) as exc_info:
                session.feed_run("pass", os={"clock": 1})
            assert "arrives in phase P3" in str(exc_info.value)
            with pytest.raises(TypeError):
                session.feed_run("pass", os=5)


def test_two_sessions_on_one_thread_keep_their_zones() -> None:
    """Each feed re-installs its own session's zone, so interleaved sessions stay exact."""
    code = "import datetime\ndatetime.datetime(2024, 6, 15, 12).astimezone().tzname()"
    with Monty() as pool:
        west = pool.checkout(timezone="America/New_York")
        east = pool.checkout(timezone="Asia/Tokyo")
        try:
            assert west.feed_run(code) == "EDT"
            east.feed_run("import datetime")
            assert west.feed_run(code) == "EDT"
            assert east.feed_run(code) == "JST"
        finally:
            west.close()
            east.close()


def test_vendored_classes_name_their_module(monty_run: RunMonty) -> None:
    """A class the sandbox compiles from a vendored module reports that module."""
    code = "import difflib\n(difflib.SequenceMatcher.__module__, repr(difflib.SequenceMatcher))"
    assert monty_run(code) == ("difflib", "<class 'difflib.SequenceMatcher'>")
