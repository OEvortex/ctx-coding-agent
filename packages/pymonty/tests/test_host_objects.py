"""Host objects: a host class or instance in front of a snippet (``ClassInstance``/``ClassType``).

Transcribed from ``reff/docs/host-objects.md`` and the divergences
``reff/docs/limitations/classes.md`` pins for ``ClassInstance``: eager attributes are a snapshot,
lazy reads and method calls are host round trips, ``type(x)`` is a stand-in class object, equality
uses the eager attributes only, an instance is never hashable, and sandbox ``setattr`` writes the
sandbox copy while the host object stays untouched. The reference case files these tests answer
to are ``test_cases/dataclass__{basic,call_field_error,get_missing_attr_error}.py`` and
``test_cases/builtin__setattr.py``.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from pymonty import MontyComplete, MontyConversionError, MontyRuntimeError, MontySession
from pymonty.rt.hostobjects import ALL, ClassInstance, ClassType, InstanceStore, _allows, _names


@dataclasses.dataclass
class Point:
    x: int
    y: int

    dimensions = 2

    def sum(self) -> int:
        return self.x + self.y

    def add(self, dx: int, dy: int) -> Point:
        return Point(x=self.x + dx, y=self.y + dy)

    def describe(self, label: str = "point") -> str:
        return f"{label}({self.x}, {self.y})"


@dataclasses.dataclass
class MutablePoint:
    x: int
    y: int

    dimensions = 2

    @property
    def boom(self) -> int:
        raise KeyError("boom")


@dataclasses.dataclass
class User:
    name: str
    active: bool = True

    def greeting(self) -> str:
        return f"Hello, {self.name}!"


@dataclasses.dataclass
class Explosive:
    """A host object whose method raises, so the class mapping of that error is pinned."""

    def explode(self) -> None:
        raise ValueError("host side")


class PointWrapper(ClassInstance):
    """The datatest harness's `FixtureRegistry`: a method result wraps back the same way."""

    def convert_value(self, name: str, value: Any) -> Any:
        if isinstance(value, Point):
            return point_wrapper(value)
        return value


def point_wrapper(value: Point | None = None) -> ClassInstance:
    return PointWrapper(
        Point(1, 2) if value is None else value,
        eager_attrs=("x", "y"),
        lazy_attrs=("dimensions",),
        allowed_methods=("sum", "add", "describe"),
    )


def mutable_point_wrapper() -> ClassInstance:
    return ClassInstance(
        MutablePoint(1, 2),
        eager_attrs=("x", "y"),
        lazy_attrs=("dimensions", "boom"),
        allowed_methods=(),
    )


def user_wrapper(name: str = "Alice") -> ClassInstance:
    return ClassInstance(
        User(name=name),
        eager_attrs=("name", "active"),
        lazy_attrs=(),
        allowed_methods=("greeting",),
    )


LOOKUP = {
    "make_point": point_wrapper,
    "make_mutable_point": mutable_point_wrapper,
    "make_user": user_wrapper,
}


def run(session: MontySession, code: str, lookup: dict[str, Any] | None = None) -> Any:
    return session.feed_run(code, external_lookup=LOOKUP if lookup is None else lookup)


def run_parked(session: MontySession, code: str, lookup: dict[str, Any] | None = None) -> Any:
    snapshot = session.feed_start(code, external_lookup=LOOKUP if lookup is None else lookup)
    while not isinstance(snapshot, MontyComplete):
        snapshot = snapshot.resume_auto()
    return snapshot.output


ALL_MODES = pytest.mark.parametrize("mode", ["sync", "parked"])


def both(session: MontySession, code: str, mode: str, lookup: dict[str, Any] | None = None) -> Any:
    return run(session, code, lookup) if mode == "sync" else run_parked(session, code, lookup)


# -- the values a policy sends --------------------------------------------------------------


def test_a_bare_host_instance_is_refused(session: MontySession):
    """Only a wrapper crosses: a bare dataclass as a lookup value is a conversion failure."""
    with pytest.raises(MontyConversionError, match=r"Cannot convert .*Point"):
        session.feed_run("p", external_lookup={"p": Point(1, 2)})


def test_policy_normalisation():
    assert _names(None) is None
    assert _names(ALL) == ALL
    assert _names(["b", "a", "b"]) == ("b", "a")
    with pytest.raises(TypeError):
        _names("x")
    assert _allows(ALL, "x")
    assert not _allows(ALL, "_x")
    assert _allows(("x",), "x")
    assert not _allows(None, "x")


@ALL_MODES
def test_eager_attributes_and_repr(session: MontySession, mode: str):
    code = """
p = make_point()
(repr(p), str(p), p.x, p.y)
"""
    assert both(session, code, mode) == ("Point(x=1, y=2)", "Point(x=1, y=2)", 1, 2)


@ALL_MODES
def test_an_empty_policy_sends_no_attributes(session: MontySession, mode: str):
    code = """
u = make_user()
(repr(u), u.name)
"""
    assert both(session, code, mode) == ("User(name='Alice', active=True)", "Alice")


@ALL_MODES
def test_sandbox_setattr_writes_the_copy_only(session: MontySession, mode: str):
    point = Point(1, 2)
    lookup = {
        "make_point": lambda: ClassInstance(point, eager_attrs=("x", "y"), allowed_methods=())
    }
    code = """
p = make_point()
p.x = 10
p.z = 30
(p.x, p.z, repr(p))
"""
    assert both(session, code, mode, lookup) == (10, 30, "Point(x=10, y=2, z=30)")
    assert (point.x, point.y) == (1, 2)
    assert not hasattr(point, "z")


@ALL_MODES
def test_eager_attributes_are_a_snapshot(session: MontySession, mode: str):
    point = Point(1, 2)
    lookup = {"make_point": lambda: ClassInstance(point, eager_attrs=("x", "y"))}
    code = "p = make_point()\np.x"
    assert both(session, code, mode, lookup) == 1
    point.x = 99
    assert both(session, "p = make_point()\np.x", mode, lookup) == 99


@ALL_MODES
def test_equality_uses_the_eager_attributes(session: MontySession, mode: str):
    code = """
a = make_point()
b = make_point()
c = make_user()
(a == b, a != b, a == c, a != (1, 2), a != {'x': 1, 'y': 2})
"""
    assert both(session, code, mode) == (True, False, False, True, True)


@ALL_MODES
def test_identity_across_feeds_is_false_but_equality_holds(session: MontySession, mode: str):
    assert both(session, "a = make_point()\n1", mode) == 1
    assert both(session, "b = make_point()\n(a is b, a == b)", mode) == (False, True)


@ALL_MODES
def test_a_host_instance_is_unhashable(session: MontySession, mode: str):
    code = """
try:
    hash(make_user())
except TypeError as exc:
    message = str(exc)
message
"""
    assert both(session, code, mode) == "unhashable type: 'User'"


@ALL_MODES
def test_type_is_a_stand_in_class_object(session: MontySession, mode: str):
    code = """
a = make_point()
b = make_point()
m = make_mutable_point()
t = type(a)
(t.__name__, type(a) is type(b), type(a) is not type(m), repr(t), len({type(a), type(b)}))
"""
    assert both(session, code, mode) == ("Point", True, True, "<class 'Point'>", 1)


@pytest.mark.parametrize(
    "code, expected",
    [
        ("p = make_point()\np[0]", "'Point' object is not subscriptable"),
        ("p = make_point()\np[0] = 1", "'Point' object does not support item assignment"),
        ("p = make_point()\nfor _ in p:\n    pass", "'Point' object is not iterable"),
        ("p = make_point()\nnext(p)", "'Point' object is not an iterator"),
        ("p = make_point()\np()", "'Point' object is not callable"),
        ("p = make_point()\np.missing", "'Point' object has no attribute 'missing'"),
        ("p = make_point()\np._private", "'Point' object has no attribute '_private'"),
        (
            "p = make_point()\np.__nonexistent__()",
            "'Point' object has no attribute '__nonexistent__'",
        ),
        ("p = make_point()\np.x()", "'int' object is not callable"),
    ],
)
def test_protocol_and_attribute_errors_name_the_host_class(
    session: MontySession, code: str, expected: str
):
    with pytest.raises(MontyRuntimeError) as excinfo:
        run(session, code)
    assert f"{excinfo.value.exc_type}: {excinfo.value.message}" == (
        "AttributeError: " + expected if "attribute" in expected else "TypeError: " + expected
    )


# -- lazy attributes ---------------------------------------------------------------------


@ALL_MODES
def test_a_lazy_attribute_is_read_from_the_host(session: MontySession, mode: str):
    assert both(session, "p = make_point()\np.dimensions", mode) == 2


@ALL_MODES
def test_a_lazy_read_sees_host_side_changes(session: MontySession, mode: str):
    class Config:
        def __init__(self) -> None:
            self.retries = 3

    config = Config()
    lookup = {"cfg": lambda: ClassInstance(config, lazy_attrs=("retries",))}
    assert both(session, "make().retries", mode, {"make": lookup["cfg"]}) == 3
    config.retries = 7
    assert both(session, "make().retries", mode, {"make": lookup["cfg"]}) == 7


@ALL_MODES
def test_a_name_outside_every_policy_is_absent(session: MontySession, mode: str):
    code = """
try:
    make_user().dimensions
except AttributeError as exc:
    message = str(exc)
message
"""
    assert both(session, code, mode) == "'User' object has no attribute 'dimensions'"


@ALL_MODES
def test_getattr_and_hasattr_consult_the_lazy_policy(session: MontySession, mode: str):
    code = """
u = make_user()
p = make_point()
(hasattr(p, 'dimensions'), getattr(p, 'dimensions'), getattr(p, 'dimensions', 99),
 hasattr(u, 'dimensions'), getattr(u, 'dimensions', 99))
"""
    assert both(session, code, mode) == (True, 2, 2, False, 99)


@ALL_MODES
def test_a_raising_property_propagates(session: MontySession, mode: str):
    """Only ``AttributeError`` reads as absent, so a host ``KeyError`` is not swallowed."""
    for code in (
        "m = make_mutable_point()\nm.boom",
        "m = make_mutable_point()\nhasattr(m, 'boom')",
    ):
        with pytest.raises(MontyRuntimeError) as excinfo:
            both(session, code, mode)
        assert excinfo.value.exc_type == "KeyError"
        # reference: a key error's message is the key itself.
        assert excinfo.value.message == "boom"


@ALL_MODES
@pytest.mark.skip(
    reason="needs the core hook in handoffs/VTX-106/host-objects-core-patches.diff: "
    "getattr(obj, name, default) must fall back only for AttributeError"
)
def test_getattr_default_does_not_swallow_a_raising_property(session: MontySession, mode: str):
    with pytest.raises(MontyRuntimeError) as excinfo:
        both(session, "m = make_mutable_point()\ngetattr(m, 'boom', 1)", mode)
    assert excinfo.value.exc_type == "KeyError"
    # reference: a key error's message is the key itself.
    assert excinfo.value.message == "boom"


# -- methods ----------------------------------------------------------------------------


@ALL_MODES
def test_a_host_method_is_called(session: MontySession, mode: str):
    code = """
p = make_point()
(p.sum(), p.add(10, 20).x, p.describe('pt'), p.describe(label='custom'))
"""
    assert both(session, code, mode) == (3, 11, "pt(1, 2)", "custom(1, 2)")


@ALL_MODES
def test_a_method_that_is_not_allowed_is_absent(session: MontySession, mode: str):
    code = """
try:
    make_mutable_point().sum()
except AttributeError as exc:
    message = str(exc)
message
"""
    assert both(session, code, mode) == "'MutablePoint' object has no attribute 'sum'"


@ALL_MODES
def test_a_host_method_raising_crosses_as_its_sandbox_class(session: MontySession, mode: str):
    lookup = {"make": lambda: ClassInstance(Explosive(), allowed_methods={"explode"})}
    code = """
try:
    make().explode()
except ValueError as exc:
    message = str(exc)
message
"""
    assert both(session, code, mode, lookup) == "host side"


def test_each_call_and_lazy_read_is_a_host_round_trip(session: MontySession):
    """Methods and lazy reads spend ``max_suspensions`` like any other host boundary."""
    calls: list[str] = []

    class _FakeInterp:
        def __init__(self) -> None:
            self.native_classes: dict[str, object] = {}

        def note_host_interaction(self) -> None:
            calls.append("tick")

    fake_interp = _FakeInterp()
    store = InstanceStore(interp=fake_interp)
    wrapper = point_wrapper()
    instance = store.import_instance(wrapper)
    assert store.instance_call(instance, "sum", (), {}) == 3
    assert store.instance_getattr(instance, "dimensions") == 2
    assert calls == ["tick", "tick"]


# -- the grant surface: ClassType ---------------------------------------------------------


@ALL_MODES
def test_construction_is_refused_without_init(session: MontySession, mode: str):
    lookup = {"Point": ClassType(Point, instance_eager_attrs=("x", "y"))}
    with pytest.raises(MontyRuntimeError) as excinfo:
        both(session, "p = Point(1, 2)", mode, lookup)
    assert excinfo.value.exc_type == "TypeError"
    assert excinfo.value.message == "cannot instantiate host class 'Point'"


@ALL_MODES
def test_construction_with_init_builds_on_the_host(session: MontySession, mode: str):
    lookup = {
        "Point": ClassType(
            Point, init=True, instance_eager_attrs=("x", "y"), instance_allowed_methods=("sum",)
        )
    }
    code = """
p = Point(1, 2)
(type(p).__name__, p.x, p.sum(), repr(p))
"""
    assert both(session, code, mode, lookup) == ("Point", 1, 3, "Point(x=1, y=2)")


@ALL_MODES
def test_a_class_type_names_itself(session: MontySession, mode: str):
    lookup = {"Point": ClassType(Point, eager_attrs=("dimensions",))}
    code = "(type_name := Point.__name__, repr(Point), Point.dimensions)"
    assert both(session, code, mode, lookup) == ("Point", "<class 'Point'>", 2)


def test_class_ids_are_per_class_and_shared(session: MontySession):
    """``type(a) is type(b)`` for one host class, and instances of it compare equal."""
    code = """
a = make_point()
p = Point(5, 6)
(type(p) is type(a), p == a, repr(p))
"""
    lookup = {
        "make_point": point_wrapper,
        "Point": ClassType(Point, init=True, instance_eager_attrs=("x", "y")),
    }
    assert run(session, code, lookup) == (True, False, "Point(x=5, y=6)")


def test_a_method_result_can_be_wrapped_or_refused(session: MontySession):
    """Nothing is wrapped automatically; the wrapper's ``convert_value`` decides."""
    bare = ClassInstance(Point(1, 2), eager_attrs=("x", "y"), allowed_methods=("add",))
    with pytest.raises(MontyRuntimeError) as excinfo:
        run(session, "p = make_point()\np.add(1, 1)", {"make_point": lambda: bare})
    assert excinfo.value.exc_type == "TypeError"
    assert str(excinfo.value.message).startswith("Cannot convert ")
