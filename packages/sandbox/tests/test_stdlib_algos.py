"""Conformance for the ``algos`` seam: ``collections``, ``itertools``, ``functools``, ``heapq``,
``bisect``, ``copy`` and ``operator``.

Every case is transcribed from the reference implementation
(``reff/crates/monty/src/modules/``, ``reff/crates/monty/stdlib/Lib/{heapq,operator}.py`` and
``reff/crates/monty/test_cases/``) or from the divergence the reference documents in
``reff/docs/limitations/{collections,namedtuple,functools,copy,bisect}.md`` and the ``heapq`` and
``operator`` sections of ``modules.md``. Snippets assert inside the sandbox, so the comparison is
the sandbox's own, not the host's ``repr`` of an exported value.
"""

from __future__ import annotations

import subprocess
import sys

import pytest
from conftest import RunMonty


def run(monty_run: RunMonty, code: str) -> None:
    """Run a snippet whose own ``assert`` statements define the case."""
    monty_run(code)


def raises(monty_run: RunMonty, module: str, body: str, error: str, message: str) -> None:
    """Run ``body`` in ``module`` and hold the exception type and message to the reference's."""
    code = f"""
import {module}
import collections

try:
    {body}
except {error} as exc:
    assert str(exc) == {message!r}, str(exc)
else:
    assert False, 'expected {error}'
"""
    monty_run(code)


# -- bisect --------------------------------------------------------------------------------------


def test_bisect_exhaustive_small_inputs(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import bisect

for size in range(12):
    a = [i // 3 for i in range(size)]
    for x in range(-1, 6):
        for lo in range(size + 2):
            for hi in range(-3, size + 1):
                upper = size if hi == -1 else hi
                expected_left = lo
                expected_right = lo
                for i in range(lo, upper):
                    if a[i] < x:
                        expected_left += 1
                    if not x < a[i]:
                        expected_right += 1
                assert bisect.bisect_left(a, x, lo, hi) == expected_left
                assert bisect.bisect_right(a, x, lo, hi) == expected_right
""",
    )


def test_bisect_aliases_share_the_function(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import bisect

assert bisect.bisect is bisect.bisect_right
assert bisect.insort is bisect.insort_right
for function, name in [
    (bisect.bisect_left, 'bisect_left'),
    (bisect.bisect_right, 'bisect_right'),
    (bisect.insort_left, 'insort_left'),
    (bisect.insort_right, 'insort_right'),
    (bisect.bisect, 'bisect_right'),
    (bisect.insort, 'insort_right'),
]:
    assert name in repr(function), repr(function)
assert bisect.__name__ == 'bisect'
""",
    )


def test_bisect_container_surface(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import bisect
import collections

for a, x, left, right in [
    ((1, 2, 2, 4), 2, 1, 3),
    (range(0, 10, 2), 4, 2, 3),
    ('abbc', 'b', 1, 3),
    (b'abbc', 98, 1, 3),
    (collections.deque([1, 2, 2, 4]), 2, 1, 3),
    (collections.Counter({0: 1, 1: 3, 2: 5}), 3, 1, 2),
]:
    assert bisect.bisect_left(a, x) == left
    assert bisect.bisect_right(a, x) == right
assert bisect.bisect_left(collections.Counter(), 3) == 0
""",
    )


def test_bisect_key_and_insertion_order(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import bisect

rows = [(1, 'a'), (2, 'b'), (2, 'c'), (4, 'd')]
assert bisect.bisect_left(rows, 2, key=lambda row: row[0]) == 1
assert bisect.bisect_right(rows, 2, key=lambda row: row[0]) == 3

calls = []

def key(row):
    calls.append(row)
    return row[0]

for insert, expected in [(bisect.insort_left, 1), (bisect.insort_right, 3)]:
    a = rows.copy()
    x = (2, 'new')
    calls.clear()
    assert insert(a, x, key=key) is None
    assert a[expected] is x
    assert calls[0] is x
    assert calls.count(x) == 1
    assert len(a) == 5

a = [1, 3, 5]
assert bisect.insort(a, 4) is None
assert a == [1, 3, 4, 5]
bisect.insort(a, 0, 1, 1)
assert a == [1, 0, 3, 4, 5]
d = __import__('collections').deque([1, 3]) if False else None
""",
    )


def test_bisect_insertion_into_a_deque(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import bisect
import collections

d = collections.deque([1, 3])
bisect.insort_left(d, 2)
assert list(d) == [1, 2, 3]
""",
    )


def test_bisect_ordering_follows_python_comparisons(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import bisect

nan = float('nan')
assert bisect.bisect_left([1.0, 2.0], nan) == 0
assert bisect.bisect_right([1.0, 2.0], nan) == 2
assert bisect.bisect_left([nan, nan], 1) == 0
assert bisect.bisect_right([nan, nan], 1) == 2
assert bisect.bisect_left([False, True], True) == 1
assert bisect.bisect_right([False, True], True) == 2
assert bisect.bisect_left([10**50, 10**60], 10**55) == 1
assert bisect.bisect_left([1, 2], 2, False, True) == 1
assert bisect.bisect_left([], 1, 2**63 - 1, 0) == 2**63 - 1

# Lexicographic comparison checks equality before ordering each element.
for seq, target in [
    ([(nan, 1), (nan, 2)], (nan, 1)),
    ([[nan, 1], [nan, 2]], [nan, 1]),
]:
    assert bisect.bisect_left(seq, target) == 0
    assert bisect.bisect_right(seq, target) == 1

for seq, target in [([[[1]]], [['a']]), ([(1,)], ('a',))]:
    try:
        bisect.bisect_left(seq, target)
        assert False, 'expected TypeError'
    except TypeError as exc:
        assert str(exc) == "'<' not supported between instances of 'int' and 'str'", str(exc)

big = range(2**40)
assert bisect.bisect_left(big, 2**39) == 2**39
assert bisect.bisect_right(big, 2**39) == 2**39 + 1
assert bisect.bisect_left(range(-(2**62), 2**62 - 1), 0) == 2**62
""",
    )


@pytest.mark.parametrize(
    ("call", "error", "message"),
    [
        ("bisect_left([], 1, -1)", "ValueError", "lo cannot be negative"),
        (
            "bisect_left([], 1, lo=None)",
            "TypeError",
            "'NoneType' object cannot be interpreted as an integer",
        ),
        (
            "bisect_left([], 1, lo=1.5)",
            "TypeError",
            "'float' object cannot be interpreted as an integer",
        ),
        (
            "bisect_left([], 1, hi=1.5, lo=0.5)",
            "TypeError",
            "'float' object cannot be interpreted as an integer",
        ),
        (
            "bisect_right([], 1, lo=10**50)",
            "OverflowError",
            "Python int too large to convert to C ssize_t",
        ),
        (
            "bisect_right([], 1, hi=10**50)",
            "OverflowError",
            "cannot fit 'int' into an index-sized integer",
        ),
        ("bisect_left([], 1, lo=-1, hi=1.5)", "ValueError", "lo cannot be negative"),
        ("bisect_left(1, 1)", "TypeError", "object of type 'int' has no len()"),
        ("bisect_left(1, 1, hi=0)", "TypeError", "'int' object does not support indexing"),
        ("bisect_left({}, 1)", "TypeError", "dict is not a sequence"),
        (
            "bisect_left(collections.defaultdict(int), 1)",
            "TypeError",
            "collections.defaultdict is not a sequence",
        ),
        ("bisect_left(set(), 1)", "TypeError", "'set' object does not support indexing"),
        ("bisect_left([1], 2, hi=99)", "IndexError", "list index out of range"),
        ("insort_left((1, 2), 1)", "AttributeError", "'tuple' object has no attribute 'insert'"),
        ("insort_left('abc', 'b')", "AttributeError", "'str' object has no attribute 'insert'"),
        ("insort_left(b'abc', 98)", "AttributeError", "'bytes' object has no attribute 'insert'"),
        (
            "insort_left(collections.Counter(), 3)",
            "AttributeError",
            "'Counter' object has no attribute 'insert'",
        ),
        ("insort_left([], 0, key=42)", "TypeError", "'int' object is not callable"),
        (
            "bisect_left(['a'], 1)",
            "TypeError",
            "'<' not supported between instances of 'str' and 'int'",
        ),
        (
            "bisect_right(['a'], 1)",
            "TypeError",
            "'<' not supported between instances of 'int' and 'str'",
        ),
        ("insort_left([], 0, lo=-1, key=lambda x: 1 / 0)", "ValueError", "lo cannot be negative"),
    ],
)
def test_bisect_refusals(monty_run: RunMonty, call: str, error: str, message: str) -> None:
    raises(monty_run, "bisect", f"bisect.{call}", error, message)


def test_bisect_key_errors_propagate_and_leave_the_list_alone(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import bisect

for function in [bisect.bisect_left, bisect.bisect_right, bisect.insort_left, bisect.insort_right]:
    a = [1, 2]
    try:
        function(a, 1, key=lambda x: 1 / 0)
        assert False, 'expected ZeroDivisionError'
    except ZeroDivisionError as exc:
        assert str(exc) == 'division by zero'
    assert a == [1, 2]

# Search evaluates no keys for empty intervals; insertion evaluates x first.
assert bisect.bisect_left([], 0, key=42) == 0
""",
    )


def test_bisect_bounds_use_the_index_protocol(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import bisect

class Index:
    def __init__(self, value):
        self.value = value

    def __index__(self):
        return self.value

class Boom:
    def __index__(self):
        raise ValueError('index failed')

class Bad:
    def __index__(self):
        return 'bad'

for f in [bisect.bisect_left, bisect.bisect_right]:
    assert f([1, 2, 3], 2, Index(3), Index(3)) == 3
    assert f([1, 2, 3], 4, hi=Index(1)) == 1
    assert f([1, 2, 3], 4, hi=Index(-1)) == 3
    for kwargs, error, message in [
        ({'lo': Boom()}, ValueError, 'index failed'),
        ({'hi': Boom()}, ValueError, 'index failed'),
        ({'lo': Bad()}, TypeError, 'Bad.__index__() must return an int, not str'),
        ({'hi': Bad()}, TypeError, 'Bad.__index__() must return an int, not str'),
        ({'lo': Index(10**30)}, OverflowError, 'Python int too large to convert to C ssize_t'),
        ({'hi': Index(10**30)}, OverflowError, "cannot fit 'Index' into an index-sized integer"),
        ({'lo': Index(-1)}, ValueError, 'lo cannot be negative'),
    ]:
        try:
            f([1, 2], 1, **kwargs)
            assert False, 'expected failure'
        except error as exc:
            assert str(exc) == message, str(exc)

items = [1, 2, 3]
bisect.insort_left(items, 0, Index(2), Index(3))
assert items == [1, 2, 0, 3]
""",
    )


def test_bisect_rejects_user_sequences(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import bisect

class Seq:
    def __len__(self):
        return 2

    def __getitem__(self, index):
        return index

try:
    bisect.bisect_left(Seq(), 1)
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == "'Seq' object does not support indexing", str(exc)
""",
    )


# -- heapq ---------------------------------------------------------------------------------------


def test_heapq_module_surface(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import heapq
import heapq as again

assert heapq is again
assert heapq.__name__ == 'heapq'
assert heapq.__all__ == [
    'heappush',
    'heappop',
    'heapify',
    'heapreplace',
    'heappushpop',
    'heappush_max',
    'heappop_max',
    'heapify_max',
    'heapreplace_max',
    'heappushpop_max',
    'nlargest',
    'nsmallest',
    'merge',
]
for name in ['_siftdown', '_siftup', '_siftdown_max', '_siftup_max', '_heapify_max']:
    assert hasattr(heapq, name), name
assert heapq.__about__.startswith('Heap queues')
""",
    )


def test_heapq_min_heap(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import heapq

h = []
for x in [5, 1, 8, 3, 9, 2, 7]:
    heapq.heappush(h, x)
assert h[0] == 1
assert [heapq.heappop(h) for _ in range(len(h))] == [1, 2, 3, 5, 7, 8, 9]
assert h == []

data = [9, 4, 7, 1, 8, 2, 6, 3, 5, 0]
heapq.heapify(data)
assert data == [0, 1, 2, 3, 4, 7, 6, 9, 5, 8]
assert heapq.heapreplace(data, 10) == 0
assert data[0] == 1
assert heapq.heappushpop(data, -1) == -1
assert heapq.heappushpop(data, 3) == 1
assert sorted(data) == [2, 3, 3, 4, 5, 6, 7, 8, 9, 10]

tasks = []
heapq.heappush(tasks, (2, 'write'))
heapq.heappush(tasks, (1, 'plan'))
heapq.heappush(tasks, (3, 'ship'))
assert [heapq.heappop(tasks)[1] for _ in range(3)] == ['plan', 'write', 'ship']

# Keyword arguments work, as the reference's pure-Python functions accept them.
heap = []
heapq.heappush(heap=heap, item=1)
assert heap == [1]
""",
    )


def test_heapq_max_heap(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import heapq

m = [3, 1, 4, 1, 5, 9, 2, 6]
heapq.heapify_max(m)
assert m[0] == 9
heapq.heappush_max(m, 7)
assert heapq.heappop_max(m) == 9
assert heapq.heapreplace_max(m, 0) == 7
assert heapq.heappushpop_max(m, 8) == 8
assert [heapq.heappop_max(m) for _ in range(len(m))] == [6, 5, 4, 3, 2, 1, 1, 0]
""",
    )


def test_heapq_merge(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import heapq

assert list(heapq.merge([1, 4, 7], [2, 5, 8], [3, 6, 9])) == [1, 2, 3, 4, 5, 6, 7, 8, 9]
assert list(heapq.merge([], [1], [])) == [1]
assert list(heapq.merge(['a', 'cc'], ['bbb'], key=len)) == ['a', 'cc', 'bbb']
assert list(heapq.merge([9, 5, 1], [8, 2], reverse=True)) == [9, 8, 5, 2, 1]
assert list(heapq.merge([1, 2, 3], [])) == [1, 2, 3]
assert list(heapq.merge()) == []

class OverriddenNext:
    def __init__(self):
        self.items = iter([1, 3])
        self.__next__ = self.advance

    def __iter__(self):
        return self

    def __next__(self):
        raise AssertionError('merge used the class method')

    def advance(self):
        return next(self.items)

assert list(heapq.merge(OverriddenNext(), [2, 4])) == [1, 2, 3, 4]

for key in (None, lambda value: value):
    tail = heapq.merge(OverriddenNext(), key=key)
    assert next(tail) == 1
    try:
        next(tail)
        assert False, 'merge did not delegate to the last iterator'
    except AssertionError as exc:
        assert str(exc) == 'merge used the class method'

lazy = heapq.merge(iter([1, 3, 5]), iter([2, 4]))
assert next(lazy) == 1
assert next(lazy) == 2
assert list(lazy) == [3, 4, 5]
""",
    )


def test_heapq_extremes(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import heapq

nums = [1, 8, 2, 23, 7, -4, 18, 23, 42, 37, 2]
assert heapq.nlargest(3, nums) == [42, 37, 23]
assert heapq.nsmallest(3, nums) == [-4, 1, 2]
assert heapq.nlargest(1, nums) == [42]
assert heapq.nsmallest(0, nums) == []
assert heapq.nlargest(20, nums) == sorted(nums, reverse=True)
words = ['pear', 'fig', 'banana', 'kiwi']
assert heapq.nsmallest(2, words, key=len) == ['fig', 'pear']
assert heapq.nlargest(2, words, key=len) == ['banana', 'pear']
assert heapq.nsmallest(2, iter([5, 3, 9])) == [3, 5]
assert heapq.nlargest(1, []) == []
assert heapq.nsmallest(1, [], key=abs) == []
assert heapq.nsmallest(1, [3, -1, 2], key=abs) == [-1]
assert heapq.nlargest(3, [1, 2, 3, 4], key=lambda value: value) == [4, 3, 2]
""",
    )


@pytest.mark.parametrize(
    ("call", "error", "message"),
    [
        ("heappush((1,), 2)", "AttributeError", "'tuple' object has no attribute 'append'"),
        ("heappop([])", "IndexError", "pop from empty list"),
        ("heapreplace([], 1)", "IndexError", "list index out of range"),
        ("heapify((1, 2))", "TypeError", "'tuple' object does not support item assignment"),
        ("nlargest(2, 1)", "TypeError", "'int' object is not iterable"),
    ],
)
def test_heapq_refusals(monty_run: RunMonty, call: str, error: str, message: str) -> None:
    raises(monty_run, "heapq", f"heapq.{call}", error, message)


def test_heapq_sifts_a_sandbox_sequence(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import heapq

class Box:
    def __init__(self):
        self.items = []

    def __len__(self):
        return len(self.items)

    def __getitem__(self, index):
        return self.items[index]

    def __setitem__(self, index, value):
        self.items[index] = value

    def append(self, item):
        self.items.append(item)

    def pop(self):
        return self.items.pop()

class Priority:
    def __init__(self, value):
        self.value = value

    def __lt__(self, other):
        return self.value < other.value

    def __repr__(self):
        return f'Priority({self.value})'

box = Box()
for value in [3, 1, 2]:
    heapq.heappush(box, Priority(value))
assert [heapq.heappop(box).value for _ in range(3)] == [1, 2, 3]
""",
    )


# -- collections: deque --------------------------------------------------------------------------


def test_deque_surface(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

assert repr(c.deque([1, 2], maxlen=3)) == 'deque([1, 2], maxlen=3)'
assert repr(c.deque()) == 'deque([])'
d = c.deque([1, 2, 3])
d.rotate(1)
assert list(d) == [3, 1, 2]
d.rotate(-1)
assert list(d) == [1, 2, 3]
d.rotate(1)
d.rotate(1)
d.rotate(1)
assert list(d) == [1, 2, 3]
d.appendleft(0)
d.append(4)
assert list(d) == [0, 1, 2, 3, 4]
assert d.pop() == 4
assert d.popleft() == 0
d = c.deque([1, 3])
d.insert(1, 2)
assert list(d) == [1, 2, 3]
d = c.deque([1, 2], maxlen=3)
d.insert(0, 9)
assert list(d) == [9, 1, 2]
try:
    c.deque([1, 2, 3], maxlen=3).insert(0, 9)
    assert False, 'expected IndexError'
except IndexError as exc:
    assert str(exc) == 'deque already at its maximum size', str(exc)
d = c.deque([1, 2, 3])
d.remove(2)
assert list(d) == [1, 3]
d = c.deque([1, 2, 1])
assert d.count(1) == 2
assert d.index(2) == 1
d.reverse()
assert list(d) == [1, 2, 1]
assert d.copy() == d
assert d.copy() is not d
assert type(d.copy()) is c.deque
assert c.deque([1, 2, 3])[1] == 2
try:
    c.deque([1, 2, 3])[1:]
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == "sequence index must be integer, not 'slice'", str(exc)
d = c.deque([1, 2, 3])
d[1] = 9
assert list(d) == [1, 9, 3]
del d[0]
assert list(d) == [9, 3]
assert c.deque([1, 2]) == c.deque([1, 2])
assert not (c.deque([1, 2]) == [1, 2])
assert c.deque([1, 2]) != c.deque([2, 1])
assert c.deque([1, 2], maxlen=2).maxlen == 2
assert c.deque().maxlen is None
assert len(c.deque([1, 2])) == 2
assert 2 in c.deque([1, 2])
d = c.deque([1, 2], maxlen=0)
d.append(1)
assert len(d) == 0
""",
    )


def test_deque_arithmetic(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

assert list(c.deque([1, 2]) + c.deque([3])) == [1, 2, 3]
d = c.deque([1, 2])
d += c.deque([3])
assert list(d) == [1, 2, 3]
assert list(c.deque([1, 2]) * 2) == [1, 2, 1, 2]
assert list(2 * c.deque([1, 2])) == [1, 2, 1, 2]
assert list(c.deque([1, 2]) * 0) == []
assert list(c.deque([1, 2]) * -1) == []
d = c.deque([1, 2])
d *= 2
assert list(d) == [1, 2, 1, 2]
# the repeat count is a C ssize_t, checked before the operand's emptiness
bounded = c.deque([1, 2], maxlen=2)
assert list(bounded * (2**62)) == [1, 2]
for too_big in (2**63, 2**64):
    try:
        bounded * too_big
        assert False, 'expected OverflowError'
    except OverflowError as exc:
        assert str(exc) == "cannot fit 'int' into an index-sized integer", str(exc)
""",
    )


def test_deque_refusals(monty_run: RunMonty) -> None:
    raises(
        monty_run,
        "collections",
        "collections.deque([1, 2]) * 1.5",
        "TypeError",
        "unsupported operand type(s) for *: 'collections.deque' and 'float'",
    )
    raises(
        monty_run,
        "collections",
        "collections.deque().pop()",
        "IndexError",
        "pop from an empty deque",
    )
    raises(
        monty_run,
        "collections",
        "collections.deque([]).popleft()",
        "IndexError",
        "pop from an empty deque",
    )
    raises(
        monty_run,
        "collections",
        "collections.deque([1]).remove(5)",
        "ValueError",
        "deque.remove(x): x not in deque",
    )
    raises(
        monty_run,
        "collections",
        "collections.deque(maxlen=1.5)",
        "TypeError",
        "an integer is required",
    )
    raises(
        monty_run,
        "collections",
        "collections.deque(maxlen=-1)",
        "ValueError",
        "maxlen must be non-negative",
    )
    run(
        monty_run,
        """
import collections as c

try:
    hash(c.deque())
    assert False, 'expected TypeError'
except TypeError as exc:
    # CPython names the type by its qualified spelling too: unhashable type: 'collections.deque'
    assert str(exc) == "unhashable type: 'collections.deque'", str(exc)

try:
    class Q(c.deque):
        pass
    assert False, 'expected TypeError'
except TypeError as exc:
    assert 'does not support subclassing' in str(exc), str(exc)

d = c.deque([1, 2])
it = iter(d)
next(it)
d.append(3)
try:
    next(it)
    assert False, 'expected RuntimeError'
except RuntimeError as exc:
    assert str(exc) == 'deque mutated during iteration', str(exc)
""",
    )


def test_deque_index_error_message(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

try:
    c.deque([1, 2]).index(5)
    assert False, 'expected ValueError'
except ValueError as exc:
    assert str(exc) == 'deque.index(x): x not in deque', str(exc)
""",
    )


# -- collections: Counter ------------------------------------------------------------------------


def test_counter_surface(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

counter = c.Counter('aab')
assert repr(counter) == "Counter({'a': 2, 'b': 1})"
assert counter['a'] == 2
assert counter['z'] == 0
assert counter.elements() == ['a', 'a', 'b']
assert type(counter.elements()) is list
assert counter.most_common(1) == [('a', 2)]
assert counter.most_common() == [('a', 2), ('b', 1)]
assert counter.total() == 3
assert c.Counter(a=2, b=1) == counter
assert c.Counter({'a': 2, 'b': 1}) == counter
assert type(c.Counter()) is c.Counter
assert isinstance(c.Counter(), c.Counter)
assert c.Counter('aab') + c.Counter('abb') == c.Counter({'a': 3, 'b': 3})
assert c.Counter('aab') - c.Counter('ab') == c.Counter({'a': 1})
assert c.Counter('aab') & c.Counter('abb') == c.Counter({'a': 1, 'b': 1})
assert c.Counter('aab') | c.Counter('abb') == c.Counter({'a': 2, 'b': 2})
assert (+c.Counter(a=1, b=-1)) == c.Counter({'a': 1})
assert (-c.Counter(a=1, b=-1)) == c.Counter({'b': 1})
updated = c.Counter('aab')
updated.update('ab')
assert updated == c.Counter({'a': 3, 'b': 2})
updated.subtract('aaa')
assert updated == c.Counter({'a': 0, 'b': 2})
assert type(updated.copy()) is c.Counter
del updated['a']
assert 'a' not in updated
# CPython's Counter.__delitem__ ignores an element it does not hold.
del updated['nope']
assert updated == c.Counter({'b': 2})
""",
    )


def test_counter_refusals(monty_run: RunMonty) -> None:
    raises(
        monty_run,
        "collections",
        "collections.Counter([[1]])",
        "TypeError",
        "cannot use 'list' as a dict key (unhashable type: 'list')",
    )
    raises(
        monty_run,
        "collections",
        "collections.Counter().update([[1]])",
        "TypeError",
        "cannot use 'list' as a dict key (unhashable type: 'list')",
    )
    raises(
        monty_run,
        "collections",
        "collections.Counter('ab').most_common(1.5)",
        "TypeError",
        "'float' object cannot be interpreted as an integer",
    )


def test_counter_multiset_equality_and_most_common(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

nan = float('nan')
# a zero count is indistinguishable from an absent key, but only between Counters
assert c.Counter(a=1, b=0) == c.Counter(a=1)
assert c.Counter(a=1, b=0) != {'a': 1}
assert (c.Counter(a=nan) <= c.Counter(a=nan)) is False
assert (c.Counter(a=nan) < c.Counter(a=nan)) is False
assert (c.Counter(a=3) >= c.Counter(a=1, b=1)) is False
assert (c.Counter(a=2) > c.Counter(a=1)) is True
# | and & compute `count < other` first, so a NaN count falls to the strict branch
assert dict(c.Counter(a=1) | c.Counter(a=nan)) == {'a': 1}
assert dict(c.Counter(a=nan) | c.Counter(a=1)) == {}
assert dict(c.Counter(a=1) & c.Counter(a=nan)) == {}
assert dict(c.Counter(a=nan) & c.Counter(a=1)) == {'a': 1}
assert dict(+c.Counter(a=nan)) == {}
# most_common sorts a snapshot with no `n`, and compares while iterating otherwise
target = c.Counter({'a': 1, 'b': 2, 'c': 3})


class Shrinker:
    def __eq__(self, other):
        target.clear()
        return True


target = c.Counter({'a': (Shrinker(),), 'b': (Shrinker(),), 'c': (Shrinker(),)})
assert [key for key, _ in target.most_common()] == ['a', 'b', 'c']
assert target == c.Counter()
target = c.Counter({'a': (Shrinker(),), 'b': (Shrinker(),), 'c': (Shrinker(),)})
try:
    target.most_common(1)
    assert False, 'expected RuntimeError'
except RuntimeError as exc:
    assert str(exc) == 'dictionary changed size during iteration', str(exc)
""",
    )


def test_counter_refuses_disabled_and_bad_counts(monty_run: RunMonty) -> None:
    raises(
        monty_run,
        "collections",
        "collections.Counter.fromkeys('ab')",
        "NotImplementedError",
        "Counter.fromkeys() is undefined.  Use Counter(iterable) instead.",
    )
    raises(
        monty_run,
        "collections",
        "collections.Counter(['a'], ['b'], extra=[])",
        "TypeError",
        "Counter.__init__() takes from 1 to 2 positional arguments but 3 were given",
    )
    raises(
        monty_run,
        "collections",
        "collections.Counter().update(1, 2)",
        "TypeError",
        "Counter.update() takes from 1 to 2 positional arguments but 3 were given",
    )
    raises(
        monty_run,
        "collections",
        "collections.Counter({'a': 2**63}).elements()",
        "OverflowError",
        "Python int too large to convert to C ssize_t",
    )


def test_defaultdict_or_keeps_the_left_factory(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

left = c.defaultdict(int)
right = c.defaultdict(list)
merged = left | right
assert type(merged) is c.defaultdict
assert merged.default_factory is int
assert (right | left).default_factory is list
assert ({'a': 1} | right).default_factory is list
assert repr(c.defaultdict(int)) == "defaultdict(<class 'int'>, {})"
assert repr(type(c.defaultdict(int))) == "<class 'collections.defaultdict'>"
""",
    )


def test_deque_mutation_counter_and_cycles(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

# only a structural change invalidates a live iterator
d = c.deque([1, 2, 3])
for _item in d:
    d.reverse()
assert list(d) == [3, 2, 1]
d = c.deque([1, 2, 3])
for _item in d:
    d[0] = 9
assert d[0] == 9
d = c.deque([1, 2, 3])
for _item in d:
    d.extend([])
try:
    d = c.deque([1, 2, 3])
    for _item in d:
        d.rotate(0)
    assert False, 'expected RuntimeError'
except RuntimeError as exc:
    assert str(exc) == 'deque mutated during iteration', str(exc)
# a self-extension walks the original items, not its own tail
s = c.deque([1, 2])
s += s
assert list(s) == [1, 2, 1, 2]
bounded = c.deque([1, 2, 3], maxlen=4)
bounded.extend(bounded)
assert list(bounded) == [3, 1, 2, 3]
# repr renders a cycle the way a list does
cyclic = c.deque()
cyclic.append(cyclic)
assert repr(cyclic) == 'deque([[...]])'
""",
    )


def test_deque_extend_keeps_a_partial_run(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c


class Raiser:
    def __init__(self, stop):
        self.n = 0
        self.stop = stop

    def __iter__(self):
        return self

    def __next__(self):
        self.n += 1
        if self.n > self.stop:
            raise ValueError('boom')
        return self.n


d = c.deque([0])
try:
    d.extend(Raiser(2))
    assert False, 'expected ValueError'
except ValueError:
    pass
assert list(d) == [0, 1, 2]
d = c.deque([0])
try:
    d.extendleft(Raiser(2))
    assert False, 'expected ValueError'
except ValueError:
    pass
assert list(d) == [2, 1, 0]
bounded = c.deque([9], maxlen=2)
try:
    bounded.extend(Raiser(3))
    assert False, 'expected ValueError'
except ValueError:
    pass
assert list(bounded) == [2, 3]
""",
    )


# -- collections: namedtuple ---------------------------------------------------------------------


def test_namedtuple_surface(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

P = c.namedtuple('P', 'x y')
assert repr(P) == "<class 'P'>"
p = P(1, 2)
assert repr(p) == 'P(x=1, y=2)'
assert (p.x, p.y) == (1, 2)
assert tuple(p) == (1, 2)
assert p[0] == 1
assert p[0:1] == (1,)
assert P._fields == ('x', 'y')
assert P._field_defaults == {}
assert p._asdict() == {'x': 1, 'y': 2}
assert repr(p._replace(y=3)) == 'P(x=1, y=3)'
assert repr(P._make([3, 4])) == 'P(x=3, y=4)'
assert p == (1, 2)
assert hash(p) == hash((1, 2))
assert isinstance(p, tuple)
assert type(p).__name__ == 'P'
assert len(p) == 2
assert list(p) == [1, 2]
Q = c.namedtuple('Q', ['a', 'b'], defaults=[7])
assert repr(Q(1)) == 'Q(a=1, b=7)'
assert Q._field_defaults == {'b': 7}
R = c.namedtuple('R', ['x', 'class', 'x'], rename=True)
assert R._fields == ('x', '_1', '_2')
""",
    )


def test_namedtuple_match_args(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
from collections import namedtuple

Coord = namedtuple('Coord', 'lat lon')
# CPython's namedtuple sets __match_args__ to its field tuple, on the class and through an
# instance, so a class pattern can destructure positionally.
assert Coord.__match_args__ == ('lat', 'lon')
assert Coord(1, 2).__match_args__ == ('lat', 'lon')

match Coord(1.0, 2.0):
    case Coord(lat, lon):
        pass
assert (lat, lon) == (1.0, 2.0)

match Coord(1.0, 2.0):
    case Coord(lon=lon):
        pass
assert lon == 2.0

match Coord(1.0, 2.0):
    case [lat, lon]:
        kind = 'namedtuple is a sequence'
assert kind == 'namedtuple is a sequence'
assert namedtuple('One', 'a').__match_args__ == ('a',)
""",
    )


def test_namedtuple_generated_helpers(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
from collections import namedtuple

Tri = namedtuple('Tri', 'a b c')
tri = Tri(1, 2, 3)
assert tri.__getnewargs__() == (1, 2, 3)
assert type(tri.__getnewargs__()) is tuple
assert namedtuple('One', 'a')(7).__getnewargs__() == (7,)
try:
    Tri._make([1, 2])
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == 'Expected 3 arguments, got 2', str(exc)
try:
    tri._replace(**{'unknown_field': 1})
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == "Got unexpected field names: ['unknown_field']", str(exc)
# `str()` coerces the typename before it is validated
class Named:
    def __str__(self):
        return 'Weird'


assert namedtuple(Named(), ['a']).__name__ == 'Weird'
for typename in ('1bad', 'class'):
    try:
        namedtuple(typename, ['a'])
        assert False, typename
    except ValueError as exc:
        assert 'Type names and field names' in str(exc), str(exc)
try:
    namedtuple(123, ['a'])
    assert False, 'expected ValueError'
except ValueError as exc:
    assert str(exc) == "Type names and field names must be valid identifiers: '123'", str(exc)
try:
    namedtuple('E', 5)
    assert False, 'expected TypeError'
except TypeError:
    pass
# a namedtuple unpacks as a sequence, so the size error names both counts
try:
    (only,) = tri
    assert False, 'expected ValueError'
except ValueError as exc:
    assert str(exc) == 'too many values to unpack (expected 1, got 3)', str(exc)
""",
    )


def test_namedtuple_refusals(monty_run: RunMonty) -> None:
    raises(
        monty_run,
        "collections",
        "collections.namedtuple('P', 'x _y')",
        "ValueError",
        "Field names cannot start with an underscore: '_y'",
    )
    raises(
        monty_run,
        "collections",
        "collections.namedtuple('P', 'x x')",
        "ValueError",
        "Encountered duplicate field name: 'x'",
    )
    run(
        monty_run,
        """
import collections as c

P = c.namedtuple('P', 'x y')
try:
    P[0]
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == "type 'P' is not subscriptable", str(exc)
try:
    P(1)
    assert False, 'expected TypeError'
except TypeError as exc:
    assert "missing 1 required positional argument: 'y'" in str(exc), str(exc)
""",
    )


# -- collections: defaultdict --------------------------------------------------------------------


def test_defaultdict_surface(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

d = c.defaultdict(list)
assert repr(d) == "defaultdict(<class 'list'>, {})"
assert type(d) is c.defaultdict
assert isinstance(d, dict)
d['a'].append(1)
assert d == {'a': [1]}
counts = c.defaultdict(int)
assert counts['k'] == 0
assert repr(counts) == "defaultdict(<class 'int'>, {'k': 0})"
assert type(counts.copy()) is c.defaultdict
assert counts.copy().default_factory is int
plain = c.defaultdict(None)
try:
    plain['missing']
    assert False, 'expected KeyError'
except KeyError:
    pass
""",
    )


def test_collections_omits_the_unimplemented_names(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import collections as c

for name in ['OrderedDict', 'ChainMap', 'UserDict', 'UserList', 'UserString']:
    try:
        getattr(c, name)
        assert False, name
    except AttributeError:
        pass
""",
    )


# -- functools -----------------------------------------------------------------------------------


def test_functools_reduce(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import functools

assert functools.reduce(lambda a, b: a + b, [1, 2, 3]) == 6
assert functools.reduce(pow, [2, 3]) == 8
assert functools.reduce(lambda a, b: a + b, [], 10) == 10
try:
    functools.reduce(lambda a, b: a + b, [])
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == 'reduce() of empty iterable with no initial value', str(exc)
""",
    )


def test_functools_partial_binds_as_a_descriptor(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import functools


def target(a, b=1, *args, **kwargs):
    return (a, b, args, kwargs)


class Holder:
    prefixed = functools.partial(target, 'p')


holder = Holder()
assert holder.prefixed() == ('p', holder, (), {})
assert holder.prefixed(9) == ('p', holder, (9,), {})
assert getattr(holder, 'prefixed')() == ('p', holder, (), {})
assert Holder.prefixed() == ('p', 1, (), {})
assert Holder.prefixed.args == ('p',)
# a chain of bound partials spends the native re-entry budget instead of the host stack
def chain(depth):
    def count(*args):
        return len(args)

    cur = count
    for _ in range(depth):
        class Level:
            bound = functools.partial(cur)

        cur = Level().bound
    return cur


assert chain(5)() == 5
try:
    chain(30)()
    assert False, 'expected RecursionError'
except RecursionError as exc:
    assert str(exc) == 'maximum recursion depth exceeded', str(exc)
""",
    )


def test_functools_cache_binds_self_into_the_key(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import functools


def _describe(self, k):
    return (self.tag, k)


class Tagged:
    describe = functools.cache(_describe)

    def __init__(self, tag):
        self.tag = tag


first = Tagged('a')
second = Tagged('b')
assert first.describe(1) == ('a', 1)
assert second.describe(1) == ('b', 1)
assert first.describe(1) == ('a', 1)
""",
    )


def test_functools_reduce_refusals(monty_run: RunMonty) -> None:
    raises(
        monty_run,
        "functools",
        "functools.reduce(lambda a, b: a)",
        "TypeError",
        "reduce() takes at least 2 positional arguments (1 given)",
    )
    raises(
        monty_run,
        "functools",
        "functools.reduce(function=lambda a, b: a, iterable=[1])",
        "TypeError",
        "reduce() takes at least 2 positional arguments (0 given)",
    )
    raises(
        monty_run,
        "functools",
        "functools.reduce(lambda a, b: a, [1], 2, 3)",
        "TypeError",
        "reduce() takes at most 3 arguments (4 given)",
    )
    raises(
        monty_run,
        "functools",
        "functools.reduce(lambda a, b: a, [1], bogus=1)",
        "TypeError",
        "reduce() got an unexpected keyword argument 'bogus'",
    )


def test_functools_caching(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import functools

calls = []

@functools.cache
def inc(x):
    calls.append(x)
    return x + 1

assert inc(1) == 2
assert inc(1) == 2
assert calls == [1]
info = inc.cache_info()
assert repr(info) == 'CacheInfo(hits=1, misses=1, maxsize=None, currsize=1)', repr(info)
assert (info.hits, info.misses, info.maxsize, info.currsize) == (1, 1, None, 1)
assert inc.cache_parameters() == {'maxsize': None, 'typed': False}
inc.cache_clear()
assert inc.cache_info().currsize == 0

bounded = functools.lru_cache(maxsize=2)(lambda x: x * 2)
assert (bounded(1), bounded(2), bounded(3)) == (2, 4, 6)
assert bounded.cache_info().currsize == 2
assert bounded.cache_parameters() == {'maxsize': 2, 'typed': False}

zero = functools.lru_cache(maxsize=0)(lambda x: x)
zero(1)
zero(1)
assert zero.cache_info().misses == 2
""",
    )


def test_functools_partial(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import functools

p = functools.partial(pow, 2)
assert p(3) == 8
assert repr(p) == 'functools.partial(<built-in function pow>, 2)', repr(p)
assert p.args == (2,)
assert p.keywords == {}
assert p.args is p.args
assert p.func is pow
assert type(p) is functools.partial
assert type(p).__name__ == 'partial'
q = functools.partial(int, base=2)
assert q('1010') == 10
assert q.keywords == {'base': 2}
try:
    p.x = 1
    assert False, 'expected AttributeError'
except AttributeError:
    pass
""",
    )


def test_functools_omits_the_unimplemented_names(monty_run: RunMonty) -> None:
    """``functools.md`` keeps only ``reduce``, ``partial``, ``lru_cache`` and ``cache``."""
    run(
        monty_run,
        """
import functools

for name in [
    'wraps',
    'update_wrapper',
    'partialmethod',
    'total_ordering',
    'singledispatch',
    'singledispatchmethod',
    'cmp_to_key',
    'get_cache_token',
    'WRAPPER_ASSIGNMENTS',
    'WRAPPER_UPDATES',
    'cached_property',
    'Placeholder',
]:
    try:
        getattr(functools, name)
        assert False, name
    except AttributeError:
        pass
""",
    )


def test_functools_refuses_an_oversized_maxsize(monty_run: RunMonty) -> None:
    raises(
        monty_run,
        "functools",
        "functools.lru_cache(maxsize=2**70)",
        "TypeError",
        "maxsize must be a 64-bit integer",
    )


# -- copy ----------------------------------------------------------------------------------------


def test_copy_surface(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import copy
import collections

class C:
    pass

c = C()
c.x = [1]
shallow = copy.copy(c)
assert shallow is not c
assert shallow.x is c.x
deep = copy.deepcopy(c)
assert deep is not c
assert deep.x is not c.x
assert type(deep) is C

assert copy.copy([1, 2]) == [1, 2]
assert copy.deepcopy({'a': [1]}) == {'a': [1]}

class Hooked:
    def __copy__(self):
        return 'copied'

    def __deepcopy__(self, memo):
        return 'deep'

assert copy.copy(Hooked()) == 'copied'
assert copy.deepcopy(Hooked()) == 'deep'

Point = collections.namedtuple('Point', 'x y')
point = Point(1, [2])
clone = copy.copy(point)
assert clone is not point
assert clone[1] is point[1]
assert type(clone) is Point

deque = collections.deque([1, 2])
copied = copy.deepcopy(deque)
assert type(copied) is collections.deque
assert list(copied) == [1, 2]
counter = collections.Counter('ab')
copied_counter = copy.deepcopy(counter)
assert type(copied_counter) is collections.Counter
assert copied_counter == counter
""",
    )


def test_copy_tuple_cycle_closes_on_one_object(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import copy

# the tuple is memoized only once its items are done, so the walk back through
# the list finds that copy and `deepcopy` hands it back instead of building another
items = []
loop = (items,)
items.append(loop)
copied = copy.deepcopy(loop)
assert copied[0][0] is copied
assert copied is not loop
assert copied[0] is not items
""",
    )


def test_copy_super_proxy_is_shallow_shared(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import copy


class Base:
    def get(self):
        return self.items


class Child(Base):
    def __init__(self):
        self.items = [1]


receiver = Child()
proxy = super(Child, receiver)
# the reference marks `super` ShallowShared, so a shallow copy hands the proxy back
assert copy.copy(proxy) is proxy
copied = copy.deepcopy(proxy)
assert type(copied) is super
assert copied is not proxy
assert copied.__thisclass__ is Child
assert copied.__self_class__ is Child
assert copied.__self__ is not receiver
assert copied.get() is not receiver.items
assert copied.get() == [1]
for other in (super(Child), super(Child, Child)):
    assert copy.copy(other) is other
    other_copy = copy.deepcopy(other)
    assert other_copy is not other
    assert other_copy.__thisclass__ is Child
    assert other_copy.__self__ is other.__self__
# a receiver pointing back at its proxy gives that inner rebuild a copy of its own
receiver.proxy = proxy
memo = {}
first, again = copy.deepcopy([proxy, proxy], memo)
assert first is again
assert memo[id(proxy)] is first
assert first.__self__.proxy is not first
assert first.__self__.proxy.__self__ is first.__self__
""",
    )


def test_copy_refuses_a_value_that_cannot_be_pickled(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import copy
import decimal

flags = decimal.Context().flags
for copier in (copy.copy, copy.deepcopy):
    try:
        copier(flags)
        assert False, 'expected TypeError'
    except TypeError as exc:
        assert str(exc) == "cannot pickle 'SignalDict' object", str(exc)
""",
    )


def test_copy_spends_the_recursion_budget(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import copy

nested = []
for _ in range(50):
    nested = [nested]
assert isinstance(copy.deepcopy(nested), list)

deep = []
for _ in range(2000):
    deep = [deep]
try:
    copy.deepcopy(deep)
    assert False, 'expected RecursionError'
except RecursionError as exc:
    assert str(exc) == 'maximum recursion depth exceeded', str(exc)
""",
    )


def test_copy_refusals(monty_run: RunMonty) -> None:
    raises(
        monty_run, "copy", "copy.Error", "AttributeError", "module 'copy' has no attribute 'Error'"
    )
    run(
        monty_run,
        """
import copy

try:
    copy.deepcopy(iter([1]))
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc).startswith("cannot pickle '"), str(exc)
try:
    copy.deepcopy([1], 5)
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == 'deepcopy() memo must be a dict or None, not int', str(exc)
""",
    )


# -- operator ------------------------------------------------------------------------------------


def test_operator_functions(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import operator as o

assert o.add(1, 2) == 3
assert o.add(a=1, b=2) == 3
assert o.sub(3, 1) == 2
assert o.mul(2, 3) == 6
assert o.truediv(6, 4) == 1.5
assert o.floordiv(7, 2) == 3
assert o.mod(7, 2) == 1
assert o.pow(2, 3) == 8
assert o.and_(6, 3) == 2
assert o.or_(4, 1) == 5
assert o.xor(6, 3) == 5
assert o.lshift(1, 3) == 8
assert o.rshift(8, 3) == 1
assert o.neg(3) == -3
assert o.pos(-3) == -3
assert o.abs(-3) == 3
assert o.inv(2) == -3
assert o.invert is o.inv
assert o.not_(0) is True
assert o.truth(1) is True
assert o.is_(None, None) is True
assert o.is_not(None, 1) is True
assert o.is_none(None) is True
assert o.is_not_none(1) is True
assert o.lt(1, 2) is True
assert o.le(2, 2) is True
assert o.eq(2, 2) is True
assert o.ne(2, 3) is True
assert o.gt(3, 2) is True
assert o.ge(2, 2) is True
assert o.contains([1, 2], 2) is True
assert o.countOf('aab', 'a') == 2
assert o.indexOf([5, 6], 6) == 1
assert o.length_hint([1, 2]) == 2
assert o.length_hint(iter([1, 2, 3])) == 0
assert o.length_hint(iter([1]), 4) == 4
assert o.index(True) == 1
assert o.index(3) == 3
assert o.getitem([1, 2], 1) == 2
assert o.call(len, [1, 2]) == 2
assert o.concat('a', 'b') == 'ab'
assert o.iconcat([1], [2]) == [1, 2]
assert o.__lt__ is o.lt
assert o.__inv__ is o.inv
assert o.__all__[:3] == ['abs', 'add', 'and_']


class Seq:
    def __init__(self, items):
        self.items = items

    def __getitem__(self, index):
        return self.items[index]

    def __add__(self, other):
        return 'added'


assert o.concat(Seq([1]), 1) == 'added'


class Counter:
    def __init__(self):
        self.count = 0

    def __iadd__(self, other):
        self.count += 1
        return self

    def __add__(self, other):
        return 'added'


target = Counter()
assert o.iadd(target, 1) == 'added'
assert target.count == 0


class Hint:
    def __length_hint__(self):
        return 3


assert o.length_hint(Hint()) == 3
""",
    )


def test_operator_getters(monty_run: RunMonty) -> None:
    run(
        monty_run,
        """
import operator as o

assert o.itemgetter(2)([1, 2, 3]) == 3
assert o.itemgetter(0, 1)([4, 5]) == (4, 5)
assert repr(o.itemgetter(2)) == 'operator.itemgetter(2)'
assert repr(o.methodcaller('upper')) == "operator.methodcaller('upper')"
assert o.methodcaller('upper')('ab') == 'AB'
assert o.methodcaller('replace', 'a', 'b')('aa') == 'bb'


class T:
    pass

t = T()
t.x = 1
assert o.attrgetter('x')(t) == 1
assert o.attrgetter('x', 'x')(t) == (1, 1)
assert repr(o.attrgetter('x')) == "operator.attrgetter('x')"
""",
    )


def test_operator_refusals(monty_run: RunMonty) -> None:
    raises(
        monty_run,
        "operator",
        "operator.add(1)",
        "TypeError",
        "add() missing 1 required positional argument: 'b'",
    )
    raises(
        monty_run,
        "operator",
        "operator.index(1.5)",
        "AttributeError",
        "'float' object has no attribute '__index__'",
    )
    raises(
        monty_run,
        "operator",
        "operator.indexOf([5], 6)",
        "ValueError",
        "sequence.index(x): x not in sequence",
    )
    run(
        monty_run,
        """
import operator as o
import collections

try:
    o.concat(collections.deque([1]), collections.deque([2]))
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == "'collections.deque' object can't be concatenated", str(exc)

class BadHint:
    def __length_hint__(self):
        return 'x'

try:
    o.length_hint(BadHint())
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == '__length_hint__ must be integer, not str', str(exc)

class NegativeHint:
    def __length_hint__(self):
        return -1

try:
    o.length_hint(NegativeHint())
    assert False, 'expected ValueError'
except ValueError as exc:
    assert str(exc) == '__length_hint__() should return >= 0', str(exc)
""",
    )


# -- the seam stays inside the standard library --------------------------------------------------


def test_algos_imports_stay_within_the_standard_library() -> None:
    """Importing the seam pulls in nothing outside the standard library and ``sandbox``."""
    code = """
import sys
before = set(sys.modules)
import sandbox.rt.stdlib.algos
fresh = {name for name in set(sys.modules) - before}
def outside(name):
    return not name.startswith('sandbox') and name.split('.')[0] not in sys.stdlib_module_names

print('\\n'.join(sorted(name for name in fresh if outside(name))))
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == ""
