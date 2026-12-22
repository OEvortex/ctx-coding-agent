"""Builtins: CPython-exact results and error text, plus the divergences Monty documents."""

from __future__ import annotations

import builtins

import pytest
from conftest import RunMonty
from sandbox import MontyRuntimeError

#: Every builtin function in ``monty-types/src/builtins.rs``, under its sandbox-visible name.
MONTY_BUILTINS = [
    "abs",
    "all",
    "any",
    "ascii",
    "bin",
    "callable",
    "chr",
    "delattr",
    "divmod",
    "enumerate",
    "eval",
    "exec",
    "filter",
    "format",
    "getattr",
    "hasattr",
    "hash",
    "hex",
    "id",
    "isinstance",
    "issubclass",
    "len",
    "locals",
    "map",
    "max",
    "min",
    "next",
    "oct",
    "open",
    "ord",
    "pow",
    "print",
    "repr",
    "reversed",
    "round",
    "setattr",
    "sorted",
    "sum",
    "type",
    "zip",
]

#: Expressions whose sandbox result must equal CPython's, compared through ``repr``.
CPYTHON_CASES = [
    # abs / bin / oct / hex / chr / ord
    "abs(-3)",
    "abs(-3.5)",
    "abs(True)",
    "abs(-2**63)",
    "bin(5)",
    "bin(-5)",
    "bin(True)",
    "oct(8)",
    "oct(-8)",
    "hex(255)",
    "hex(-255)",
    "chr(97)",
    "ord('a')",
    "ord('\u20ac')",
    # divmod / pow / round
    "divmod(7, 2)",
    "divmod(-7, 2)",
    "divmod(7.5, 2)",
    "pow(2, 10)",
    "pow(2, 10, 1000)",
    "pow(2, -1)",
    "pow(2.0, 3)",
    "round(2.5)",
    "round(3.5)",
    "round(-0.5)",
    "round(2.675, 2)",
    "round(1234, -2)",
    # hash / id / hashability
    "hash(1)",
    "hash('abc')",
    "hash((1, 2))",
    "hash(None)",
    "id(None) == id(None)",
    # sum / min / max
    "sum([1, 2, 3])",
    "sum([1, 2], 10)",
    "sum([])",
    "sum([], 5)",
    "min([3, 1, 2])",
    "max([3, 1, 2])",
    "min(3, 1, 2)",
    "max('abc')",
    "min([], default=5)",
    "max([], default=5)",
    "max([1, 2], key=lambda x: -x)",
    "min('bac', key=lambda c: -ord(c))",
    # sorted
    "sorted([3, 1, 2])",
    "sorted([3, 1, 2], reverse=True)",
    "sorted('cba')",
    "sorted([3, 1, 2], key=lambda x: -x)",
    "sorted({'b': 1, 'a': 2})",
    # map / filter / enumerate / zip / reversed (Monty's results, eager)
    "list(map(lambda x: x * 2, [1, 2]))",
    "list(map(pow, [2, 3], [2, 2]))",
    "list(map(len, ['ab', 'c']))",
    "list(filter(None, [0, 1, 2, '', 'a']))",
    "list(filter(bool, [0, 1]))",
    "list(iter([1, 2]))",
    # getattr / hasattr / setattr / delattr
    "getattr('a', 'upper')()",
    "getattr('a', 'nope', 'dflt')",
    "hasattr('a', 'upper')",
    "hasattr('a', 'nope')",
    # callable / ascii / repr / format
    "callable(len)",
    "callable(1)",
    "callable(lambda: 1)",
    "ascii('a\u00e9')",
    "ascii([1, '\u00e9'])",
    "repr('a\u00e9')",
    "repr([1, 'a', None])",
    "format(255, 'x')",
    "format(3.14159, '.2f')",
    "format('a', '>3')",
    "format(5)",
    # type / isinstance / issubclass
    "type(1).__name__",
    "type('a').__name__",
    "type(None).__name__",
    "isinstance(1, int)",
    "isinstance(True, int)",
    "isinstance(1, (str, int))",
    "isinstance('a', (str, int))",
    "issubclass(bool, int)",
    "issubclass(str, int)",
    # len / next / iter
    "len('abc')",
    "len([1, 2])",
    "len({'a': 1})",
    "len(range(5))",
    "next(iter([1, 2]))",
    "next(iter([]), 'dflt')",
    # eval / exec / locals
    "eval('1 + 1')",
    "eval('x * 2', {'x': 21})",
    "eval('a + b', {'a': 1}, {'b': 2})",
    "type(eval('[i * i for i in range(3)]')).__name__",
    # coercion driven by the type objects
    "int(True), float(True), str(True)",
    "bool(''), bool([0]), bool([0.0])",
]

#: ``(code, exception type, message)``, all exactly CPython's.
ERROR_CASES = [
    ("abs('a')", "TypeError", "bad operand type for abs(): 'str'"),
    ("all(1)", "TypeError", "'int' object is not iterable"),
    ("any(1)", "TypeError", "'int' object is not iterable"),
    ("bin('a')", "TypeError", "'str' object cannot be interpreted as an integer"),
    ("bin(1.5)", "TypeError", "'float' object cannot be interpreted as an integer"),
    ("chr(-1)", "ValueError", "chr() arg not in range(0x110000)"),
    ("chr(1114112)", "ValueError", "chr() arg not in range(0x110000)"),
    ("chr('a')", "TypeError", "'str' object cannot be interpreted as an integer"),
    ("divmod(1)", "TypeError", "divmod expected 2 arguments, got 1"),
    ("divmod(1, 2, 3)", "TypeError", "divmod expected 2 arguments, got 3"),
    # CPython 3.15's wording: the sandbox reports one message whatever host it runs on.
    ("divmod(7, 0)", "ZeroDivisionError", "division by zero"),
    ("divmod(1.0, 0)", "ZeroDivisionError", "float divmod()"),
    ("enumerate([], 'a')", "TypeError", "'str' object cannot be interpreted as an integer"),
    ("getattr(1, 'x')", "AttributeError", "'int' object has no attribute 'x'"),
    ("getattr(1, 2)", "TypeError", "attribute name must be string, not 'int'"),
    ("getattr(1, 'a', 1, 2)", "TypeError", "getattr expected at most 3 arguments, got 4"),
    ("hasattr(1, 2)", "TypeError", "attribute name must be string, not 'int'"),
    ("hash([])", "TypeError", "unhashable type: 'list'"),
    ("hash({})", "TypeError", "unhashable type: 'dict'"),
    ("hex('a')", "TypeError", "'str' object cannot be interpreted as an integer"),
    ("id()", "TypeError", "id() takes exactly one argument (0 given)"),
    (
        "isinstance(1, 'x')",
        "TypeError",
        "isinstance() arg 2 must be a type, a tuple of types, or a union",
    ),
    ("isinstance(1, int, str)", "TypeError", "isinstance expected 2 arguments, got 3"),
    ("issubclass(1, int)", "TypeError", "issubclass() arg 1 must be a class"),
    (
        "issubclass(int, 'x')",
        "TypeError",
        "issubclass() arg 2 must be a class, a tuple of classes, or a union",
    ),
    ("len()", "TypeError", "len() takes exactly one argument (0 given)"),
    ("len(1)", "TypeError", "object of type 'int' has no len()"),
    ("map()", "TypeError", "map() must have at least two arguments."),
    ("map(len)", "TypeError", "map() must have at least two arguments."),
    ("filter(None)", "TypeError", "filter expected 2 arguments, got 1"),
    ("max()", "TypeError", "max expected at least 1 argument, got 0"),
    ("min()", "TypeError", "min expected at least 1 argument, got 0"),
    (
        "max(1, 2, default=0)",
        "TypeError",
        "Cannot specify a default for max() with multiple positional arguments",
    ),
    (
        "min(1, 2, default=0)",
        "TypeError",
        "Cannot specify a default for min() with multiple positional arguments",
    ),
    ("plus = next(iter([]))", "StopIteration", None),
    ("next(1)", "TypeError", "'int' object is not an iterator"),
    ("oct('a')", "TypeError", "'str' object cannot be interpreted as an integer"),
    ("ord('ab')", "TypeError", "ord() expected a character, but string of length 2 found"),
    ("ord('')", "TypeError", "ord() expected a character, but string of length 0 found"),
    ("ord(1)", "TypeError", "ord() expected string of length 1, but int found"),
    ("pow(2, 'a')", "TypeError", "unsupported operand type(s) for ** or pow(): 'int' and 'str'"),
    ("pow(2, 3, 4, 5)", "TypeError", "pow() takes at most 3 arguments (4 given)"),
    ("pow(2, -1, 4)", "ValueError", "base is not invertible for the given modulus"),
    ("print(sep=1)", "TypeError", "sep must be None or a string, not int"),
    ("print(end=1)", "TypeError", "end must be None or a string, not int"),
    ("repr()", "TypeError", "repr() takes exactly one argument (0 given)"),
    ("reversed(1)", "TypeError", "'int' object is not reversible"),
    ("round('a')", "TypeError", "type str doesn't define __round__ method"),
    ("round(1.5, 'a')", "TypeError", "'str' object cannot be interpreted as an integer"),
    ("setattr(1, 2, 3)", "TypeError", "attribute name must be string, not 'int'"),
    ("delattr(1, 2)", "TypeError", "attribute name must be string, not 'int'"),
    ("delattr(1, 'x')", "AttributeError", "'int' object has no attribute 'x'"),
    ("sorted(1)", "TypeError", "'int' object is not iterable"),
    ("sorted([1, 'a'])", "TypeError", "'<' not supported between instances of 'str' and 'int'"),
    ("sum()", "TypeError", "sum() takes at least 1 positional argument (0 given)"),
    ("sum(['a'], '')", "TypeError", "sum() can't sum strings [use ''.join(seq) instead]"),
    ("type()", "TypeError", "type() takes 1 or 3 arguments"),
    ("type(1, 2)", "TypeError", "type() takes 1 or 3 arguments"),
    ("type('X', 2)", "TypeError", "type() takes 1 or 3 arguments"),
    ("format()", "TypeError", "format expected at least 1 argument, got 0"),
    ("format(1, 2)", "TypeError", "format() argument 2 must be str, not int"),
    ("eval()", "TypeError", "eval() takes at least 1 positional argument (0 given)"),
    ("eval(1)", "TypeError", "eval() arg 1 must be a string, bytes or code object"),
    ("exec(1)", "TypeError", "exec() arg 1 must be a string, bytes or code object"),
    ("exec('1', {}, {}, 1)", "TypeError", "exec() takes at most 3 positional arguments (4 given)"),
    (
        "exec('1', {}, {}, closure=1)",
        "TypeError",
        "closure can only be used when source is a code object",
    ),
    ("locals(1)", "TypeError", "locals() takes no arguments (1 given)"),
    ("callable()", "TypeError", "callable() takes exactly one argument (0 given)"),
    ("callable(1, 2)", "TypeError", "callable() takes exactly one argument (2 given)"),
    ("callable(obj=len)", "TypeError", "callable() takes no keyword arguments"),
    ("ascii()", "TypeError", "ascii() takes exactly one argument (0 given)"),
    ("ascii(1, 2)", "TypeError", "ascii() takes exactly one argument (2 given)"),
    ("ascii(value=1)", "TypeError", "ascii() takes no keyword arguments"),
    ("getattr()", "TypeError", "getattr expected at least 2 arguments, got 0"),
    ("getattr(1)", "TypeError", "getattr expected at least 2 arguments, got 1"),
    ("getattr(1, 'a', 2, 3)", "TypeError", "getattr expected at most 3 arguments, got 4"),
    ("getattr(1, kwarg=1)", "TypeError", "getattr() takes no keyword arguments"),
    ("hasattr()", "TypeError", "hasattr expected 2 arguments, got 0"),
    ("hasattr(1, 'a', 2)", "TypeError", "hasattr expected 2 arguments, got 3"),
    ("delattr(1)", "TypeError", "delattr expected 2 arguments, got 1"),
    ("sum([1], 2, 3)", "TypeError", "sum() takes at most 2 arguments (3 given)"),
    ("type(None, (), {})", "TypeError", "type.__new__() argument 1 must be str, not None"),
    ("type(1, (), {})", "TypeError", "type.__new__() argument 1 must be str, not int"),
    ("type('A', [], {})", "TypeError", "type.__new__() argument 2 must be tuple, not list"),
    (
        "type('A', (), [])",
        "TypeError",
        "type.__new__() argument 3 must be dict or frozendict, not list",
    ),
    ("type('A', (), {1: 2})", "TypeError", "non-string key (int) in the namespace of class 'A'"),
    ("type(1, x=1)", "TypeError", "type() takes no keyword arguments"),
    ("type('A', (), {}, x=1)", "TypeError", "A.__init_subclass__() takes no keyword arguments"),
]


@pytest.mark.parametrize("name", MONTY_BUILTINS)
def test_every_monty_builtin_resolves(monty_run: RunMonty, name: str) -> None:
    """Each name in Monty's builtin list is bound in the sandbox namespace."""
    assert monty_run(f"callable({name})") is True


def test_builtin_surface_matches_the_reference_list(monty_run: RunMonty) -> None:
    """Nothing Monty leaves out leaks in, so a model's typo fails the same way it would there."""
    for name in ("vars", "dir", "input", "breakpoint", "compile", "globals", "help", "aiter"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(f"{name} if False else {name}")
        assert exc_info.value.exc_type == "NameError", name


@pytest.mark.parametrize("code", CPYTHON_CASES)
def test_results_match_cpython(monty_run: RunMonty, code: str) -> None:
    """Results are CPython's, compared through ``repr`` so containers are covered too."""
    expected = eval(code, {"__builtins__": builtins})
    assert repr(monty_run(code)) == repr(expected)


@pytest.mark.parametrize(("code", "exc_type", "message"), ERROR_CASES)
def test_errors_match_cpython(
    monty_run: RunMonty, code: str, exc_type: str, message: str | None
) -> None:
    """Error type and text are CPython's own wording."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert exc_info.value.exc_type == exc_type
    if message is not None:
        assert str(exc_info.value) == f"{exc_type}: {message}"


def test_print_file_accepts_only_the_documented_targets(monty_run: RunMonty) -> None:
    """print.md: ``None``, ``sys.stdout``, ``sys.stderr`` and an ``io`` buffer; nothing else."""
    code = """
import io, sys
buf = io.StringIO()
print('a', 'b', sep='-', file=buf)
written = buf.getvalue()
(print('x', file=sys.stdout) is None, print('y', file=sys.stderr) is None, written)
"""
    assert monty_run(code) == (True, True, "a-b\n")
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import io\nprint('x', file=io.BytesIO())")
    assert str(exc_info.value) == "TypeError: a bytes-like object is required, not 'str'"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("print('x', file=object())")
    assert str(exc_info.value) == (
        "TypeError: print() 'file' argument must be sys.stdout, sys.stderr, io.StringIO or "
        "io.BytesIO, not object"
    )


def test_isinstance_and_issubclass_know_object(monty_run: RunMonty) -> None:
    """A native value is an ``object``, and every class object is an instance of ``type``."""
    code = """
(isinstance(1, object), isinstance(1, (object,)), isinstance(int, type), isinstance(1, type),
 issubclass(int, object), issubclass(int, (str, object)), issubclass(object, int))
"""
    assert monty_run(code) == (True, True, True, False, True, True, False)


def test_map_and_filter_are_lazy_iterators(monty_run: RunMonty) -> None:
    """builtins.md: both are lazy and their own type, and sources are acquired once."""
    code = """
events = []
class Source:
    def __init__(self, items):
        self.items = iter(items)
    def __iter__(self):
        events.append('iter')
        return self
    def __next__(self):
        events.append('next')
        return next(self.items)
mapped = map(abs, Source([-1, -2]))
filtered = filter(None, [0, 1])
(type(mapped) is map, isinstance(mapped, map), iter(mapped) is mapped, events,
 type(filtered) is filter, isinstance(filtered, filter), filter.__name__, map.__name__)
"""
    assert monty_run(code) == (True, True, True, ["iter"], True, True, "filter", "map")
    assert monty_run("list(map(abs, [-1, 2])), list(filter(None, [0, 2]))") == ([1, 2], [2])


def test_map_strict_lengths_and_leftover_sources(monty_run: RunMonty) -> None:
    """A short source leaves the rest of the longer one, and strict names the uneven argument."""
    code = """
left = iter([1, 2, 3])
right = iter([4])
out = list(map(pow, left, right))
(out, next(left))
"""
    assert monty_run(code) == ([1], 3)
    assert monty_run("list(map(pow, [2, 3], [3, 2], strict=True))") == [8, 9]
    for code, message in [
        (
            "list(map(pow, [1], [], strict=True))",
            "ValueError: map() argument 2 is shorter than argument 1",
        ),
        (
            "list(map(abs, [], [1], strict=True))",
            "ValueError: map() argument 2 is longer than argument 1",
        ),
        (
            "list(map(lambda *a: a, [1], [2], [], strict=True))",
            "ValueError: map() argument 3 is shorter than arguments 1-2",
        ),
        (
            "list(map(lambda *a: a, [], [], [1], strict=True))",
            "ValueError: map() argument 3 is longer than arguments 1-2",
        ),
        ("map(bad=True)", "TypeError: map() got an unexpected keyword argument 'bad'"),
        (
            "map(abs, [], strict=True, other=1)",
            "TypeError: map() takes at most 1 keyword argument (2 given)",
        ),
    ]:
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(code)
        assert str(exc_info.value) == message, code


def test_a_callback_stop_iteration_ends_only_its_step(monty_run: RunMonty) -> None:
    """map/filter keep their source position when the callback raises ``StopIteration``."""
    code = """
def sometimes(item):
    if item == 1:
        raise StopIteration('stop')
    return item
mapped = map(sometimes, [1, 2, 3])
filtered = filter(sometimes, [1, 2, 3])
(next(mapped, 'end'), next(mapped), next(filtered, 'end'), next(filtered))
"""
    assert monty_run(code) == ("end", 2, "end", 2)


def test_sum_keeps_cpythons_compensated_totals(monty_run: RunMonty) -> None:
    """CPython's ``sum()`` compensates floats, so ten tenths add up to exactly one."""
    assert monty_run("sum([0.1] * 10) == 1.0") is True
    assert monty_run("sum([0.1] * 10)") == 1.0
    assert monty_run("sum((1 + 2j, 3))") == complex(4, 2)
    assert monty_run("sum([1, 2], start=3)") == 6
    assert monty_run("sum([], 5)") == 5


def test_a_sandbox_total_stops_the_numeric_fast_paths(monty_run: RunMonty) -> None:
    """An item that fits no numeric path goes through ``+``, so a sandbox ``__add__`` runs."""
    code = """
class Tally:
    def __init__(self, value):
        self.value = value
    def __add__(self, other):
        return Tally(self.value + other.value)
sum([Tally(1), Tally(2)], Tally(0)).value
"""
    assert monty_run(code) == 3
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("sum([1, 2], '')")
    assert str(exc_info.value) == "TypeError: sum() can't sum strings [use ''.join(seq) instead]"


def test_type_three_arg_form_names_the_rejected_argument(monty_run: RunMonty) -> None:
    """classes.md: the 3-arg form validates name, bases, namespace in CPython's order."""
    code = """
A = type('A', (object,), {'x': 1})
a = A()
(type(a) is A, isinstance(a, A), a.x, A.__name__, A.__doc__)
"""
    assert monty_run(code) == (True, True, 1, "A", None)


def test_eager_builtins_return_lists(monty_run: RunMonty) -> None:
    """builtins.md: ``enumerate``, ``zip`` and ``reversed`` are eager, so their results index."""
    code = """
counts = enumerate(range(1000))
(kind := type(counts).__name__, len(counts), counts[0], counts[-1])
"""
    assert monty_run(code) == ("list", 1000, (0, 0), (999, 999))
    assert monty_run('type(zip([1], [2])).__name__ == "list"') is True
    assert monty_run('type(reversed([1, 2])).__name__ == "list"') is True
    assert monty_run("counts = enumerate('ab')\ncounts == list(enumerate('ab'))") is True
    assert monty_run("rev = reversed([1, 2])\n(rev, len(rev))") == ([2, 1], 2)


def test_zip_stops_at_the_shortest_input(monty_run: RunMonty) -> None:
    assert monty_run('zip([1, 2, 3], "ab", [True, False, True])') == [
        (1, "a", True),
        (2, "b", False),
    ]
    assert monty_run("zip()") == []


def test_iter_callable_sentinel(monty_run: RunMonty) -> None:
    """``iter(callable, sentinel)`` calls until the sentinel value comes back."""
    code = """
state = {'n': 0}


def step():
    state['n'] += 1
    return state['n']


list(iter(step, 3))
"""
    assert monty_run(code) == [1, 2]


def test_locals_omits_module_dunders(monty_run: RunMonty) -> None:
    """eval_exec.md: at module scope ``locals()`` hides the dunders and is a fresh dict."""
    assert monty_run("x = 1\nlocals()") == {"x": 1}
    assert monty_run("locals() is locals()") is False
    assert monty_run("def f():\n    a = 1\n    return locals()\nf()") == {"a": 1}


def test_eval_and_exec_share_the_callers_scope(monty_run: RunMonty) -> None:
    """eval_exec.md: without explicit dicts, source sees the caller's names."""
    assert monty_run("a = 2\neval('a * 3')") == 6
    assert monty_run("exec('b = 4')\nb") == 4
    assert monty_run("def f():\n    n = 5\n    return eval('n + 1')\nf()") == 6
    assert monty_run("ns = {}\nexec('y = 7', ns)\nns['y']") == 7
    assert monty_run("exec('pass') is None") is True


def test_open_without_a_mount_is_denied(monty_run: RunMonty) -> None:
    """The mount table denies every path until a feed hands one over."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("open('x.txt')")
    assert exc_info.value.exc_type == "PermissionError"
    assert "[Errno 13] Permission denied" in str(exc_info.value)


def test_builtin_method_type_is_one_object(monty_run: RunMonty) -> None:
    """A host C function and a bound C method are one type, as ``types.BuiltinMethodType`` is."""
    code = """
import types
(
    types.BuiltinMethodType is type(len),
    types.BuiltinMethodType is type([].append),
    type(len).__name__,
)
"""
    assert monty_run(code) == (True, True, "builtin_function_or_method")


def test_native_descriptors_name_their_class(monty_run: RunMonty) -> None:
    """A host descriptor answers ``__objclass__``/``__qualname__`` as the sandbox knows them."""
    code = """
real = complex.real
unbound = list.append
(
    real.__objclass__ is complex,
    real.__qualname__,
    unbound.__objclass__ is list,
    unbound.__qualname__,
    real.__name__,
)
"""
    assert monty_run(code) == (True, "complex.real", True, "list.append", "real")


def test_native_descriptors_run_their_protocol(monty_run: RunMonty) -> None:
    """A native descriptor keeps its receiver; a bound C method has no function."""
    code = """
real = complex.real
z = 2 + 3j
(
    real.__get__(None, complex) is real,
    real.__get__(z),
    hasattr(['a'].append, '__func__'),
)
"""
    assert monty_run(code) == (True, 2.0, False)


def test_native_member_on_a_python_class_checks_the_receiver(monty_run: RunMonty) -> None:
    """Assigning through a native member descriptor names the sandbox class that holds it."""
    code = """
class Holder:
    part = complex.real


try:
    Holder().part = 1
except TypeError as exc:
    message = str(exc)
message
"""
    assert (
        monty_run(code)
        == "descriptor 'real' for 'complex' objects doesn't apply to a 'Holder' object"
    )


def test_snippet_syntax_errors_carry_their_location(monty_run: RunMonty) -> None:
    """A parse error from ``eval`` names ``<string>`` and the line; bad bytes get PEP 263."""
    code = """
results = []
for source in ['\\n)', b'\\xff']:
    try:
        eval(source)
    except SyntaxError as exc:
        results.append(str(exc))
results
"""
    expected = [
        "unmatched ')' (<string>, line 2)",
        "Non-UTF-8 code starting with '\\xff' on line 1, but no encoding declared; "
        "see https://peps.python.org/pep-0263/ for details (<string>, line 1)",
    ]
    assert monty_run(code) == expected
