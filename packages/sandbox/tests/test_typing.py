"""``typing``, the annotation machinery and the P4 check pass.

The surface assertions mirror what ``reff/crates/monty/test_cases/typing__*.py`` pin; the
diagnostic snapshots are the reference's own, from
``crates/monty-python/tests/test_type_check.py``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from conftest import RunMonty
from sandbox import Monty, MontyRuntimeError, MontySession, MontyTypingError


@pytest.fixture(scope="session")
def pool() -> Iterator[Monty]:
    with Monty() as p:
        yield p


@pytest.fixture
def type_checked(pool: Monty) -> Iterator[MontySession]:
    with pool.checkout(type_check=True) as session:
        yield session


def run_checked(code: str, **options: Any) -> str:
    """The text ``MontyTypingError`` carries for ``code``, or a marker when it is accepted."""
    with Monty() as pool, pool.checkout(type_check=True, **options) as session:
        try:
            session.feed_run(code)
        except MontyTypingError as exc:
            return str(exc)
    return "<clean>"


# -- typing's values (typing.md) --------------------------------------------


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("import typing\nrepr(typing.Optional[int])", "int | None"),
        ("import typing\nrepr(typing.Tuple[int, ...])", "typing.Tuple[int, ...]"),
        ("import typing\nrepr(typing.Callable[..., str])", "typing.Callable[..., str]"),
        ("import typing\nrepr(typing.Callable[[int], str])", "typing.Callable[[int], str]"),
        (
            "import typing\nrepr(typing.Dict[str, typing.List[int]])",
            "typing.Dict[str, typing.List[int]]",
        ),
        ("import typing\ntyping.List[int].__origin__ is list", True),
        ("import typing\ntyping.ClassVar[int].__origin__ is typing.ClassVar", True),
        ("import typing\ntyping.List[int].__args__", (int,)),
        ("import typing\nrepr(typing.Literal[1, 1, 2])", "typing.Literal[1, 2]"),
        (
            "import typing\nrepr(typing.Annotated[typing.Annotated[int, 'a'], 'b'])",
            "typing.Annotated[int, 'a', 'b']",
        ),
        ("import typing\ntyping.Annotated[int, 'm'](5)", 5),
        ("import typing\nrepr(type(typing.Optional))", "<class 'typing._SpecialForm'>"),
        ("import typing\ntyping.TYPE_CHECKING is False", True),
    ],
)
def test_typing_aliases(monty_run: RunMonty, code: str, expected: object) -> None:
    assert repr(monty_run(code)) == repr(expected)


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (
            "import typing\ntyping.List[int]()",
            "Type List cannot be instantiated; use list() instead",
        ),
        ("import typing\ntyping.Literal[1]()", "Cannot instantiate typing.Literal"),
        (
            "import typing\ntyping.Annotated[int]",
            "Annotated[...] should be used with at least two arguments "
            "(a type and an annotation).",
        ),
        ("import typing\ntyping.Any[int]", "type 'Any' is not subscriptable"),
        (
            "import typing\ntyping.Callable[int]",
            "Callable must be used as Callable[[arg, ...], result].",
        ),
        ("import typing\nint | 1", "unsupported operand type(s) for |: 'type' and 'int'"),
        ("import typing\nint | 'x'", "unsupported operand type(s) for |: 'type' and 'str'"),
        ("import typing\ntyping.Union[()]", "Cannot take a Union of no types."),
        (
            "import typing\nlist[int] | 1",
            "unsupported operand type(s) for |: 'types.GenericAlias' and 'int'",
        ),
    ],
)
def test_typing_refusals(monty_run: RunMonty, code: str, message: str) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    # ``str()`` of a runtime error carries the exception type; the message is the assertion.
    assert exc_info.value.message == message


def test_union_semantics(monty_run: RunMonty) -> None:
    assert monty_run("import typing\ntype(int | None) is typing.Union") is True
    assert monty_run("import typing\nrepr(int | str | int)") == "int | str"
    assert monty_run("import typing\nint | int is int") is True
    assert monty_run("import typing\nisinstance(1, int | None)") is True
    assert monty_run("import typing\nisinstance('a', int | None)") is False
    assert monty_run("import typing\n{int | str: 1}[str | int]") == 1


def test_generic_alias_of_a_builtin(monty_run: RunMonty) -> None:
    assert monty_run("repr(list[int])") == "list[int]"
    assert monty_run("type(list[int]).__name__") == "GenericAlias"
    assert monty_run("list[int].__origin__ is list") is True
    assert repr(monty_run("dict[str, int].__args__")) == "(<class 'str'>, <class 'int'>)"
    loop: list[Any] = []
    loop.append(loop)
    assert monty_run("l = []\nl.append(l)\nrepr(list[l])") == "list[[[[...]]]]"


def test_one_wrapper_per_host_type(monty_run: RunMonty) -> None:
    """``type(list[int])``/``type(int | str)`` are single type objects (VTX-93).

    ``types__module.py`` asserts ``types.GenericAlias is type(list[int])`` and
    ``types.UnionType is type(int | str)``, so the engine publishes one wrapper per host type and
    ``build_types`` binds it rather than wrapping a host class of its own. The names and reprs are
    what that module exports, and ``typing__union.py`` pins them: a union type is ``Union`` under
    ``typing.Union``'s qualified name, as CPython 3.14 reports it.
    """
    assert monty_run("type(list[int]).__name__") == "GenericAlias"
    assert monty_run("repr(type(list[int]))") == "<class 'types.GenericAlias'>"
    assert monty_run("import typing\ntype(typing.List[int]) is type(list[int])") is True
    assert monty_run("type(int | str).__name__") == "Union"
    assert monty_run("repr(type(int | str))") == "<class 'typing.Union'>"
    assert monty_run("(int | str).__origin__ is type(int | str)") is True
    assert monty_run("import typing\ntype(int | str) is typing.Union") is True


def test_the_type_objects_are_shared_across_sessions(pool: Monty) -> None:
    """A pooled session sees the same wrapper, so identity never depends on checkout order."""
    with pool.checkout() as first, pool.checkout() as second:
        for session in (first, second):
            session.feed_run("import typing\nu = int | str")
        assert first.feed_run("type(u)") is second.feed_run("type(u)")
        assert first.feed_run("u.__origin__ is type(u)") is True
        assert second.feed_run("u.__origin__ is type(u)") is True
        assert first.feed_run("typing.Union") is second.feed_run("typing.Union")


def test_a_generic_alias_as_a_class_attribute(monty_run: RunMonty) -> None:
    """The class-body descriptor probe reads no ``__set_name__`` off a typing alias."""
    code = "class A:\n    Other = list[str]\nA.Other"
    assert str(monty_run(code)) == "list[str]"


# -- annotations and get_type_hints -----------------------------------------


def test_annotations_are_lazy(monty_run: RunMonty) -> None:
    """``__annotations__`` evaluates when read, so a name defined later still resolves."""
    code = """\
def f(a: Defined) -> None: pass
class Defined: pass
f.__annotations__
"""
    assert repr(monty_run(code)) == "{'a': <class 'Defined'>, 'return': None}"


def test_a_string_annotation_stays_a_string(monty_run: RunMonty) -> None:
    """``VALUE`` evaluates the annotation *expression*: a string literal is a string."""
    assert repr(monty_run("def f(a: 'Defined'): pass\nf.__annotations__")) == "{'a': 'Defined'}"


def test_get_type_hints_resolves_forward_references(monty_run: RunMonty) -> None:
    code = """\
import typing
class Foo: pass
def f(a: list['Foo'], b: typing.Optional['Foo']) -> typing.Dict[str, 'Foo']: pass
typing.get_type_hints(f)
"""
    assert repr(monty_run(code)) == (
        "{'a': list[Foo], 'b': Foo | None, 'return': typing.Dict[str, Foo]}"
    )


def test_get_type_hints_reports_a_missing_name(monty_run: RunMonty) -> None:
    with pytest.raises(Exception, match="name 'Nowhere' is not defined"):
        monty_run("import typing\ndef f(a: 'Nowhere'): pass\ntyping.get_type_hints(f)")


def _add_ints(a: int, b: int) -> int:
    return a + b


def _concat_strings(a: str, b: str) -> str:
    return a + b


def _raise_error(exc_type: str, message: str) -> None:
    raise ValueError(message)


def _return_value(x: object) -> object:
    return x


HOST_FIXTURES = {
    "add_ints": _add_ints,
    "concat_strings": _concat_strings,
    "raise_error": _raise_error,
    "return_value": _return_value,
}


def test_host_function_hints_come_from_the_host(monty_run: RunMonty) -> None:
    code = """\
from typing import get_type_hints
hints = get_type_hints(add_ints)
assert list(hints) == ['a', 'b', 'return']
assert hints['a'] is int and hints['return'] is int
assert get_type_hints(concat_strings) == {'a': str, 'b': str, 'return': str}
assert get_type_hints(raise_error) == {'exc_type': str, 'message': str, 'return': type(None)}
assert get_type_hints(return_value) == {'x': object, 'return': object}
assert get_type_hints(add_ints, {}, {'unused': str}) == hints
assert get_type_hints(add_ints, include_extras=True) == hints
'ok'
"""
    assert monty_run(code, external_lookup=HOST_FIXTURES) == "ok"


def test_host_hints_ask_again_and_answer_a_fresh_dict(monty_run: RunMonty) -> None:
    code = """\
from typing import get_type_hints
first = get_type_hints(add_ints)
first['extra'] = bytes
assert first.pop('a') is int
assert get_type_hints(add_ints) is not get_type_hints(add_ints)
assert get_type_hints(add_ints) == {'a': int, 'b': int, 'return': int}
'ok'
"""
    assert monty_run(code, external_lookup=HOST_FIXTURES) == "ok"


def test_wrapped_host_functions_keep_their_hints(monty_run: RunMonty) -> None:
    code = """\
import functools
from typing import get_type_hints
assert get_type_hints(functools.lru_cache(add_ints)) == {'a': int, 'b': int, 'return': int}
assert get_type_hints(functools.partial(add_ints, 1)) == {}

@functools.lru_cache(maxsize=4)
def wraps_host(a: int, b: str) -> int:
    return add_ints(a, len(b))

assert get_type_hints(wraps_host) == {'a': int, 'b': str, 'return': int}
assert wraps_host(1, 'abc') == 4
'ok'
"""
    assert monty_run(code, external_lookup=HOST_FIXTURES) == "ok"


class _HostPoint:
    x: int
    y: int


def _host_point() -> Any:
    from sandbox.rt.hostobjects import ClassInstance

    point = _HostPoint()
    point.x, point.y = 1, 2
    return ClassInstance(point, eager_attrs=("x", "y"), lazy_attrs=(), allowed_methods=())


def test_host_class_hints_come_from_the_host(monty_run: RunMonty) -> None:
    code = """\
from typing import get_type_hints
hints = get_type_hints(type(make_point()))
assert hints == {'x': int, 'y': int}
assert list(hints) == ['x', 'y']
assert hints['x'] is int
'ok'
"""
    assert monty_run(code, external_lookup={"make_point": _host_point}) == "ok"


def test_host_module_function_hints_come_from_the_host() -> None:
    from sandbox.rt.hostmodules import ExternalModule

    code = """\
import tools
from typing import get_type_hints
assert get_type_hints(tools.add_ints) == {'a': int, 'b': int, 'return': int}
assert get_type_hints(tools.nested.concat_strings) == {'a': str, 'b': str, 'return': str}
assert get_type_hints(tools) == {}
'ok'
"""
    store = {
        "tools": ExternalModule(
            {"add_ints": _add_ints, "nested": ExternalModule({"concat_strings": _concat_strings})}
        )
    }
    with Monty() as pool, pool.checkout(external_modules=store) as session:
        assert session.feed_run(code) == "ok"


def test_a_generic_alias_forwards_to_its_origin(monty_run: RunMonty) -> None:
    code = """\
import typing
lst = [1]
list[int].append(lst, 2)
assert lst == [1, 2]
assert list[int].append is list.append
assert typing.List[int].append is list.append
assert list[int].pop is list.pop
'ok'
"""
    assert monty_run(code) == "ok"


def test_a_generic_alias_reports_the_origin_attribute_error(monty_run: RunMonty) -> None:
    with pytest.raises(Exception, match="type object 'list' has no attribute 'missing'"):
        monty_run("list[int].missing")


def test_forward_ref_keywords_render_in_order(monty_run: RunMonty) -> None:
    code = """\
from annotationlib import ForwardRef
assert repr(ForwardRef('a', is_class=True)) == "ForwardRef('a', is_class=True)"
assert repr(ForwardRef('a', module='m')) == "ForwardRef('a', module='m')"
assert repr(ForwardRef('a', module='m', is_class=True)) == (
    "ForwardRef('a', module='m', is_class=True)"
)
assert str(ForwardRef('Later')) == "ForwardRef('Later')"
'ok'
"""
    assert monty_run(code) == "ok"


def test_forward_ref_evaluates(monty_run: RunMonty) -> None:
    code = """\
import math
from annotationlib import Format, ForwardRef
assert ForwardRef('Later').evaluate(globals={'Later': int}) is int
assert ForwardRef('Later').evaluate(locals={'Later': str}) is str
assert ForwardRef('Later').evaluate(globals={'Later': int}, locals={'Later': str}) is str
assert ForwardRef('list[Later]').evaluate(globals={'Later': int}) == list[int]
assert ForwardRef('pi', module='math').evaluate() == math.pi
assert ForwardRef('sqrt(4)', module='math').evaluate() == 2.0
assert ForwardRef('pi', module='math').evaluate(globals={'pi': 1}) == 1
assert ForwardRef('pi', module='math').evaluate(format=Format.STRING) == 'pi'
assert ForwardRef('int').evaluate() is int
assert ForwardRef('None').evaluate() is None
assert ForwardRef('1 + 1').evaluate() == 2
'ok'
"""
    assert monty_run(code) == "ok"


def test_forward_ref_evaluate_names_that_never_resolve(monty_run: RunMonty) -> None:
    code = """\
from annotationlib import Format, ForwardRef
try:
    ForwardRef('Later').evaluate()
    assert False, 'expected NameError'
except NameError as exc:
    assert str(exc) == "name 'Later' is not defined"
try:
    ForwardRef('pi', module='no_such_module').evaluate()
    assert False, 'expected NameError'
except NameError as exc:
    assert str(exc) == "name 'pi' is not defined"
for fmt in [Format.VALUE, Format.FORWARDREF]:
    try:
        ForwardRef('x =').evaluate(format=fmt)
        assert False, 'expected SyntaxError'
    except SyntaxError as exc:
        assert str(exc) == "Forward reference must be an expression -- got 'x ='"
for fmt in [Format.VALUE_WITH_FAKE_GLOBALS, 7]:
    try:
        ForwardRef('Later').evaluate(format=fmt)
        assert False, 'expected NotImplementedError'
    except NotImplementedError as exc:
        assert str(exc) == str(fmt)
'ok'
"""
    assert monty_run(code) == "ok"


def test_forward_ref_owner_supplies_globals(monty_run: RunMonty) -> None:
    code = """\
from annotationlib import Format, ForwardRef

Later = float


def owner():
    pass


assert ForwardRef('Later', owner=owner).evaluate() is float
assert ForwardRef('Later').evaluate(owner=owner) is float
assert ForwardRef('Later', owner=owner).evaluate(globals={'Later': int}) is int
composed = ForwardRef('Missing.attr', owner=owner).evaluate(format=Format.FORWARDREF)
assert composed.__forward_arg__ == 'Missing.attr'
assert composed.__owner__ is owner
assert composed == ForwardRef('Missing.attr', owner=owner).evaluate(format=Format.FORWARDREF)
assert composed != ForwardRef('Missing.attr', owner=owner)
'ok'
"""
    assert monty_run(code) == "ok"


def test_forward_ref_keeps_unresolved_names(monty_run: RunMonty) -> None:
    code = """\
from annotationlib import Format, ForwardRef
unresolved = ForwardRef('Missing')
assert unresolved.evaluate(format=Format.FORWARDREF) is unresolved
assert ForwardRef('Missing').evaluate(format=Format.FORWARDREF, globals={'Missing': int}) is int
nested = ForwardRef('list[Missing]').evaluate(format=Format.FORWARDREF)
assert nested.__origin__ is list
assert nested.__args__[0].__forward_arg__ == 'Missing'
assert nested.__args__[0] != ForwardRef('Missing')
assert (
    ForwardRef('Missing | None').evaluate(format=Format.FORWARDREF).__forward_arg__
    == 'Missing | None'
)
shapes = ForwardRef('(Missing[()], Missing[int,], Missing[int, str])').evaluate(
    format=Format.FORWARDREF
)
assert [ref.__resolved_str__ for ref in shapes] == [
    'Missing[()]',
    'Missing[int,]',
    'Missing[int, str]',
]
call = ForwardRef('Missing([int], (str,), key=dict)').evaluate(format=Format.FORWARDREF)
assert call.__resolved_str__ == 'Missing([int], (str,), key=dict)'
'ok'
"""
    assert monty_run(code) == "ok"


def test_a_deeply_nested_owner_recurses(monty_run: RunMonty) -> None:
    code = """\
from annotationlib import ForwardRef
deep = ForwardRef('x')
for _ in range(2000):
    deep = ForwardRef('x', owner=deep)
for operation in [hash, repr, lambda ref: ref == ForwardRef('x', owner=ref)]:
    try:
        operation(deep)
        assert False, 'expected RecursionError'
    except RecursionError as exc:
        assert str(exc) == 'maximum recursion depth exceeded'
'ok'
"""
    assert monty_run(code) == "ok"


def test_an_fstring_in_an_annotation_stringifies(monty_run: RunMonty) -> None:
    code = """\
from annotationlib import Format, get_annotations

def converted(
    a: f'{Missing!r}',
    b: f'{Missing!s:>10}',
    c: f'{Missing!a}',
    d: repr(Missing),
    e: str(Missing),
):
    pass

assert get_annotations(converted, format=Format.FORWARDREF) == {
    'a': 'Missing',
    'b': '   Missing',
    'c': 'Missing',
    'd': 'Missing',
    'e': 'Missing',
}

def formatted(a: f'{Missing:>10}'):
    pass

try:
    get_annotations(formatted, format=Format.FORWARDREF)
    assert False, 'expected TypeError'
except TypeError as exc:
    assert str(exc) == 'Cannot stringify annotation containing string formatting'
'ok'
"""
    assert monty_run(code) == "ok"


def test_a_builtin_has_no_hints(monty_run: RunMonty) -> None:
    assert monty_run("import typing\ntyping.get_type_hints(len)") == {}


def test_annotated_metadata_survives_include_extras(monty_run: RunMonty) -> None:
    code = """\
import typing
def f(a: typing.Annotated[int, 'meta']): pass
typing.get_type_hints(f, include_extras=True)['a'] == typing.Annotated[int, 'meta']
"""
    assert monty_run(code) is True


def test_class_annotations_are_cached(monty_run: RunMonty) -> None:
    code = """\
class C:
    x: int
C.__annotations__ is C.__annotations__
"""
    assert monty_run(code) is True


def test_annotationlib_string_format(monty_run: RunMonty) -> None:
    code = """\
from annotationlib import Format, get_annotations
def f(a: int, b: 'Later', c: list[int]) -> None: pass
get_annotations(f, format=Format.STRING)
"""
    assert monty_run(code) == {"a": "int", "b": "Later", "c": "list[int]", "return": "None"}


def test_future_annotations_store_strings(monty_run: RunMonty) -> None:
    code = """\
from __future__ import annotations
from annotationlib import get_annotations
def f(a: Later, b: 'Later') -> int: pass
get_annotations(f)
"""
    assert monty_run(code) == {"a": "Later", "b": "'Later'", "return": "int"}


def test_forwardref_format_composes_text(monty_run: RunMonty) -> None:
    code = """\
from annotationlib import Format
from typing import get_type_hints
def f(a: Later | None) -> None: pass
hints = get_type_hints(f, format=Format.FORWARDREF)
(hints['a'].__resolved_str__, hints['a'].__forward_is_class__)
"""
    assert monty_run(code) == ("Later | None", False)


def test_dataclass_keeps_its_fields(monty_run: RunMonty) -> None:
    code = """\
from dataclasses import dataclass
from typing import get_type_hints
@dataclass
class Point:
    x: int
    y: int
Point(1, 2).x + Point(3, 4).y, get_type_hints(Point)
"""
    assert repr(monty_run(code)) == "(5, {'x': <class 'int'>, 'y': <class 'int'>})"


# -- the check pass (type_check=True) ---------------------------------------


def test_type_check_off_by_default(monty_run: RunMonty) -> None:
    """Without ``type_check=True`` the same code fails at run time, not before it."""
    with pytest.raises(MontyRuntimeError):
        monty_run('"hello" + 1')


def test_valid_code_still_runs(type_checked: MontySession) -> None:
    assert type_checked.feed_run("1 + 2") == 3
    assert (
        type_checked.feed_run("def add(a: int, b: int) -> int:\n    return a + b\nadd(1, 2)") == 3
    )


def test_unsupported_operator_snapshot(type_checked: MontySession) -> None:
    with pytest.raises(MontyTypingError) as exc_info:
        type_checked.feed_run('"hello" + 1')
    assert str(exc_info.value) == (
        "error[unsupported-operator]: Unsupported `+` operation\n"
        " --> main.py:1:1\n"
        "  |\n"
        '1 | "hello" + 1\n'
        "  | -------^^^-\n"
        "  | |         |\n"
        "  | |         Has type `Literal[1]`\n"
        '  | Has type `Literal["hello"]`\n'
        "\n"
    )


def test_invalid_assignment_snapshot(type_checked: MontySession) -> None:
    type_checked.feed_run("x: int = 1")
    with pytest.raises(MontyTypingError) as exc_info:
        type_checked.feed_run("y: str = x")
    assert str(exc_info.value) == (
        "error[invalid-assignment]: Object of type `int` is not assignable to `str`\n"
        " --> main.py:1:10\n"
        "  |\n"
        "1 | y: str = x\n"
        "  |    ---   ^ Incompatible value of type `int`\n"
        "  |    |\n"
        "  |    Declared type\n"
        "\n"
    )


def test_return_type_snapshot(type_checked: MontySession) -> None:
    with pytest.raises(MontyTypingError) as exc_info:
        type_checked.feed_run('\ndef foo() -> int:\n    return "not an int"\n')
    assert str(exc_info.value) == (
        "error[invalid-explicit-return]: Return type does not match returned value\n"
        " --> main.py:3:12\n"
        "  |\n"
        "2 | def foo() -> int:\n"
        "  |              --- Expected `int` because of return type\n"
        '3 |     return "not an int"\n'
        '  |            ^^^^^^^^^^^^ expected `int`, found `Literal["not an int"]`\n'
        "\n"
    )


def test_unresolved_reference_snapshot(type_checked: MontySession) -> None:
    with pytest.raises(MontyTypingError) as exc_info:
        type_checked.feed_run("print(undefined_var)")
    assert str(exc_info.value) == (
        "error[unresolved-reference]: Name `undefined_var` used when not defined\n"
        " --> main.py:1:7\n"
        "  |\n"
        "1 | print(undefined_var)\n"
        "  |       ^^^^^^^^^^^^^\n"
        "\n"
    )


def test_unsupported_module_is_refused_before_running(type_checked: MontySession) -> None:
    """The docs' promise: surface the sandbox does not have fails the check, not the run."""
    with pytest.raises(MontyTypingError) as exc_info:
        type_checked.feed_run("import subprocess\nsubprocess.run(['ls'])")
    assert "import-not-found" in str(exc_info.value)
    assert "subprocess" in str(exc_info.value)


def test_unsupported_attribute_is_refused(type_checked: MontySession) -> None:
    with pytest.raises(MontyTypingError) as exc_info:
        type_checked.feed_run("import json\njson.nope()")
    assert str(exc_info.value).startswith(
        "error[unresolved-attribute]: Module `json` has no attribute `nope`"
    )


def test_import_error_matches_the_runtime_registry(type_checked: MontySession) -> None:
    """``import json`` checks clean because the sandbox really has ``json``."""
    assert type_checked.feed_run("import json\njson.dumps({'a': 1})") == '{"a": 1}'


def test_a_rejected_snippet_never_runs(type_checked: MontySession) -> None:
    with pytest.raises(MontyTypingError):
        type_checked.feed_run("x: int = 'boom'")
    assert type_checked.feed_run("x = 1\nx + 1") == 2


def test_skip_type_check_bypasses_the_pass(type_checked: MontySession) -> None:
    with pytest.raises(MontyRuntimeError):
        type_checked.feed_run('"hello" + 1', skip_type_check=True)


def test_accumulated_context_is_checked(type_checked: MontySession) -> None:
    type_checked.feed_run("def double(n: int) -> int:\n    return n * 2")
    with pytest.raises(MontyTypingError) as exc_info:
        type_checked.feed_run("double('three')")
    assert "invalid-argument-type" in str(exc_info.value)


def test_monty_typing_error_shape(type_checked: MontySession) -> None:
    with pytest.raises(MontyTypingError) as exc_info:
        type_checked.feed_run('"hello" + 1')
    error = exc_info.value
    assert isinstance(error, Exception)
    assert error.display() == str(error)
    assert repr(error).startswith("MontyTypingError(error[unsupported-operator]")


@pytest.mark.parametrize(
    ("format", "expected"),
    [
        (
            "concise",
            "main.py:1:1: error[unsupported-operator] Operator `+` is not supported between "
            'objects of type `Literal["hello"]` and `Literal[1]`\n',
        ),
        (
            "pylint",
            "main.py:1: [unsupported-operator] Operator `+` is not supported between objects of "
            'type `Literal["hello"]` and `Literal[1]`\n',
        ),
    ],
)
def test_type_check_format(format: str, expected: str) -> None:
    assert run_checked('"hello" + 1', type_check_format=format) == expected


def test_type_check_format_json() -> None:
    [diagnostic] = json.loads(run_checked('"hello" + 1', type_check_format="json"))
    assert diagnostic["name"] == "unsupported-operator"
    assert diagnostic["location"] == {"column": 1, "row": 1}
    assert diagnostic["filename"] == "main.py"


def test_type_check_color_wraps_the_header() -> None:
    assert run_checked(
        '"hello" + 1', type_check_format="concise", type_check_color=True
    ).startswith("\x1b[")


@pytest.mark.parametrize(
    ("options", "error", "message"),
    [
        (
            {"type_check_format": "nonsense"},
            ValueError,
            "unknown type check format 'nonsense', expected one of: "
            "full, concise, azure, json, jsonlines, rdjson, pylint, gitlab, github",
        ),
        ({"type_check_format": 123}, TypeError, "type_check_format must be a str"),
    ],
)
def test_type_check_options_are_validated(
    pool: Monty, options: dict[str, Any], error: type[Exception], message: str
) -> None:
    with pytest.raises(error) as exc_info:
        pool.checkout(type_check=True, **options)
    assert str(exc_info.value) == message


def test_type_check_options_need_type_check(pool: Monty) -> None:
    with pytest.raises(TypeError, match="require type_check=True"):
        pool.checkout(type_check_format="concise")


def test_stubs_declare_a_host_name(pool: Monty) -> None:
    stubs = "def fetch(url: str) -> str: ...\n"
    with pool.checkout(type_check=True, type_check_stubs=stubs) as session:
        assert session.feed_run("result = 1\nresult + 1") == 2


def test_clean_code_returns_no_diagnostics() -> None:
    from sandbox.checking import TypeChecker

    checker = TypeChecker()
    assert checker.check("x = 1\ny = x + 1") == []
    checker.remember("x = 1")
    assert checker.check("x + 1") == []


def test_diagnostics_shrink_to_one_snippet() -> None:
    from sandbox.checking import TypeChecker

    checker = TypeChecker()
    checker.remember("def f(a: int) -> int:\n    return a")
    [diagnostic] = checker.check("\nf('x')")
    assert diagnostic.span.row == 2
    assert diagnostic.name == "invalid-argument-type"
