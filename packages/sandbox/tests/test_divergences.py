"""The documented divergences, pinned so they cannot drift silently.

Every case points at the ``docs/limitations/<topic>.md`` page it follows in the reference
repository, named in the test's docstring. Where this port differs from *Monty* rather than from
CPython, that is stated too.
"""

from __future__ import annotations

import pytest
from conftest import RunMonty
from sandbox import MontyRuntimeError


def test_augmented_assignment_is_binary_arithmetic(monty_run: RunMonty):
    """classes.md: augmented assignment uses binary arithmetic, never in-place dunders."""
    code = """
class Counter:
    def __init__(self):
        self.n = 0
    def __iadd__(self, other):
        self.n += other
        return self
counter = Counter()
counter += 1
counter.n
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert exc_info.value.exc_type == "TypeError"


def test_method_argument_errors_omit_the_class_qualifier(monty_run: RunMonty):
    """classes.md: `__init__() missing ...`, where CPython says `Foo.__init__() missing ...`."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class Foo:\n    def __init__(self, a):\n        self.a = a\nFoo()")
    assert (
        str(exc_info.value) == "TypeError: __init__() missing 1 required positional argument: 'a'"
    )


def test_assert_failures_get_pytest_style_messages(monty_run: RunMonty):
    """assert.md: `assert 2 == 5`, not CPython's empty AssertionError."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("assert 2 == 5")
    assert str(exc_info.value) == "AssertionError: assert 2 == 5"


def test_default_repr_uses_the_bare_class_name(monty_run: RunMonty):
    """classes.md: `<Foo object at 0x..>`, where CPython says `<__main__.Foo object at 0x..>`."""
    code = """
class Foo:
    pass
text = repr(Foo())
text.startswith("<Foo object at 0x"), text
"""
    assert monty_run(code)[0] is True


def test_class_repr_and_bound_method_repr(monty_run: RunMonty):
    """classes.md: `<class 'Foo'>` and the bare `<bound method>`."""
    code = """
class Foo:
    def method(self):
        return 1
foo = Foo()
(repr(Foo), repr(foo.method), type(foo.method).__name__)
"""
    assert monty_run(code) == ("<class 'Foo'>", "<bound method>", "function")


def test_the_dict_attribute_is_not_exposed(monty_run: RunMonty):
    """classes.md: `__dict__` raises AttributeError on instances and classes."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class Foo:\n    pass\nFoo().__dict__")
    assert exc_info.value.exc_type == "AttributeError"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class Foo:\n    pass\nFoo.__dict__")
    assert exc_info.value.exc_type == "AttributeError"


def test_host_type_escape_hatches_are_blocked(monty_run: RunMonty):
    """The sandbox must not reach the host object graph through a type object."""
    for name in ("__subclasses__", "__globals__", "__code__", "__dict__"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(f"class Foo:\n    pass\nFoo.{name}")
        assert exc_info.value.exc_type == "AttributeError"
    assert monty_run("(1).__class__.__name__") == "int"
    # `__bases__` and `__mro__` are readable (classes.md documents them) and only ever expose
    # sandbox classes, whose own dangerous attributes stay blocked.
    assert monty_run("class Foo:\n    pass\nFoo.__mro__[0].__name__") == "Foo"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class Foo(object):\n    pass\nFoo.__mro__[-1].__subclasses__()")
    assert exc_info.value.exc_type == "AttributeError"


def test_user_defined_exception_classes_are_refused(monty_run: RunMonty):
    """exceptions.md: the exception types are a fixed set, so this is a TypeError."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class MyError(Exception):\n    pass")
    assert exc_info.value.exc_type == "TypeError"
    assert "does not support subclassing" in str(exc_info.value)


def test_compile_and_globals_do_not_exist(monty_run: RunMonty):
    """language.md: `compile`, `globals`, `__import__`, `vars` and `dir` raise NameError."""
    for name in ("compile", "globals", "__import__", "vars", "dir", "input", "breakpoint"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(name)
        assert exc_info.value.exc_type == "NameError"


def test_enumerate_zip_and_reversed_are_eager(monty_run: RunMonty):
    """builtins.md: each returns a list, so the results can be indexed and re-iterated."""
    code = """
counts = enumerate(range(1000))
(type(counts).__name__, len(counts), counts[0])
"""
    assert monty_run(code) == ("list", 1000, (0, 0))
    assert monty_run("type(zip([1], [2])).__name__") == "list"
    assert monty_run("type(reversed([1, 2])).__name__") == "list"
    assert monty_run('zip([1, 2], "abc"), zip()') == ([(1, "a"), (2, "b")], [])


def test_generators_have_no_close_or_throw(monty_run: RunMonty):
    """generators.md: `close`, `throw` and the `gi_*` attributes do not exist."""
    code = """
def gen():
    yield 1
g = gen()
for name in ("close", "throw", "gi_frame"):
    try:
        getattr(g, name)
        missing.append(name)
    except AttributeError:
        pass
missing
"""
    assert monty_run("missing = []\n" + code) == []


def test_with_exit_always_receives_none_traceback(monty_run: RunMonty):
    """with.md: the third argument to `__exit__` is always None."""
    code = """
seen = []
class Probe:
    def __enter__(self):
        return self
    def __exit__(self, kind, value, tb):
        seen.append((type(value).__name__, tb))
        return True
with Probe():
    raise ValueError("x")
seen
"""
    assert monty_run(code) == [("ValueError", None)]


def test_native_dunder_surface_is_restricted(monty_run: RunMonty):
    """Only the documented dunders are reachable on host values; the rest raise AttributeError."""
    assert monty_run('"abc".__len__()') == 3
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("(-5).__abs__()")
    assert exc_info.value.exc_type == "AttributeError"


def test_only_expression_statements_produce_the_result(monty_run: RunMonty):
    """A feed returns the value of its last expression statement, like CPython's REPL and Monty."""
    assert monty_run("1 + 1\n2 + 2") == 4
    assert monty_run("value = 5") is None
    assert monty_run("if True:\n    7") is None


def test_multiplication_prefers_a_user_rmul_over_a_builtin_count(monty_run: RunMonty):
    """docs/operators.md: for `sequence * obj`, `obj.__rmul__` runs before `obj.__index__`."""
    code = """
class Count:
    def __rmul__(self, other):
        return 'rmul'
    def __index__(self):
        return 2
[1] * Count(), 'ab' * Count()
"""
    assert monty_run(code) == ("rmul", "rmul")
    declined = """
class Count:
    def __rmul__(self, other):
        return NotImplemented
    def __index__(self):
        return 2
[1] * Count()
"""
    assert monty_run(declined) == [1, 1]


def test_same_class_instances_skip_the_reflected_retry(monty_run: RunMonty):
    """docs/operators.md: a declined `__mul__` is not retried through `__rmul__` on a peer."""
    code = """
class A:
    def __mul__(self, other):
        return NotImplemented
    def __rmul__(self, other):
        return 'reflected'
A() * A()
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert str(exc_info.value) == "TypeError: unsupported operand type(s) for *: 'A' and 'A'"


def test_a_subclass_that_overrides_the_reflected_dunder_runs_first(monty_run: RunMonty):
    """docs/operators.md: the right operand's overriding subclass gets the first attempt."""
    code = """
class A:
    def __add__(self, other):
        return 'A.add'
class B(A):
    def __radd__(self, other):
        return 'B.radd'
A() + B()
"""
    assert monty_run(code) == "B.radd"


def test_inplace_repetition_of_a_mutable_sequence(monty_run: RunMonty):
    """docs/operators.md: `list *= n` mutates in place, an `__rmul__` result replaces the value."""
    code = """
data = [1]
alias = data
data *= 2
(data, alias, data is alias)
"""
    assert monty_run(code) == ([1, 1], [1, 1], True)
    replaced = """
class Count:
    def __rmul__(self, other):
        return 'replaced'
data = [1]
alias = data
data *= Count()
(data, alias)
"""
    assert monty_run(replaced) == ("replaced", [1])


def test_a_refused_repeat_names_the_side_that_is_a_sequence(monty_run: RunMonty):
    """exception_private.rs: `sequence * obj` and `obj * sequence` report differently."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("'a' * 'b'")
    assert str(exc_info.value) == "TypeError: can't multiply sequence by non-int of type 'str'"
    code = """
class A:
    def __mul__(self, other):
        return NotImplemented
A() * [1]
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert str(exc_info.value) == "TypeError: can't multiply sequence by non-int of type 'A'"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("[1] * object()")
    assert str(exc_info.value) == "TypeError: can't multiply sequence by non-int of type 'object'"


def test_multiplication_by_a_non_index_instance_keeps_the_readonly_wording(monty_run: RunMonty):
    """The augmented path reports CPython's `object cannot be interpreted as an integer`."""
    code = """
class Blank:
    pass
data = [1]
data *= Blank()
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert str(exc_info.value) == "TypeError: 'Blank' object cannot be interpreted as an integer"


def test_membership_of_a_non_string_in_a_string(monty_run: RunMonty):
    """limits/format.md keeps CPython's `'in <string>' requires string as left operand`."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("1 in 'abc'")
    assert str(exc_info.value) == (
        "TypeError: 'in <string>' requires string as left operand, not int"
    )


def test_slice_indices_must_be_integers(monty_run: RunMonty):
    """exception_private.rs drops CPython's "None or": a `None` bound never reaches the check."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("[1, 2, 3]['a':'b']")
    assert str(exc_info.value) == (
        "TypeError: slice indices must be integers or have an __index__ method"
    )


def test_notimplemented_is_refused_in_a_boolean_context(monty_run: RunMonty):
    """exceptions.md: CPython only warns, the reference raises, so a predicate cannot hide it."""
    for code in ("not NotImplemented", "if NotImplemented:\n    pass", "NotImplemented and 1"):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(code)
        assert str(exc_info.value) == (
            "TypeError: NotImplemented should not be used in a boolean context"
        )
