"""Classes: methods, inheritance, dunders, descriptors and ``@dataclass``."""

from __future__ import annotations

import pytest
from conftest import RunMonty
from pymonty import MontyRuntimeError


def test_basic_class(monty_run: RunMonty):
    code = """
class Foo:
    count = 0

    def __init__(self, a):
        self.a = a

    def bar(self):
        return self.a * 2

    def __repr__(self):
        return f"Foo(a={self.a})"

f = Foo(21)
(f.bar(), repr(f), Foo.count)
"""
    assert monty_run(code) == (42, "Foo(a=21)", 0)


def test_class_variables_are_shared(monty_run: RunMonty):
    code = """
class Counter:
    total = 0
    def bump(self):
        Counter.total += 1

a = Counter()
b = Counter()
a.bump()
b.bump()
Counter.total
"""
    assert monty_run(code) == 2


def test_default_repr_and_str(monty_run: RunMonty):
    code = """
class Point:
    pass
p = Point()
(str(p).startswith("<Point object at 0x"), type(p).__name__, isinstance(p, Point))
"""
    assert monty_run(code) == (True, "Point", True)


def test_str_falls_back_to_repr(monty_run: RunMonty):
    code = """
class Thing:
    def __repr__(self):
        return "R"
str(Thing())
"""
    assert monty_run(code) == "R"


def test_rich_comparisons_and_hash(monty_run: RunMonty):
    code = """
class Version:
    def __init__(self, major):
        self.major = major
    def __eq__(self, other):
        return self.major == other.major
    def __lt__(self, other):
        return self.major < other.major
    def __hash__(self):
        return hash(self.major)
Version(1) == Version(1), Version(1) < Version(2), Version(2) > Version(1)
"""
    assert monty_run(code) == (True, True, True)


def test_instances_sort_through_dunders(monty_run: RunMonty):
    code = """
class Item:
    def __init__(self, weight):
        self.weight = weight
    def __lt__(self, other):
        return self.weight < other.weight
    def __repr__(self):
        return f"Item({self.weight})"
[sorted([Item(3), Item(1), Item(2)])[i].weight for i in range(3)]
"""
    assert monty_run(code) == [1, 2, 3]


def test_arithmetic_dunders(monty_run: RunMonty):
    code = """
class Vec:
    def __init__(self, x):
        self.x = x
    def __add__(self, other):
        return Vec(self.x + other.x)
    def __radd__(self, other):
        return Vec(other + self.x)
    def __mul__(self, scalar):
        return Vec(self.x * scalar)
    def __neg__(self):
        return Vec(-self.x)
    def __eq__(self, other):
        return self.x == other.x
(Vec(1) + Vec(2)).x, (1 + Vec(2)).x, (Vec(2) * 3).x, (-Vec(2)).x
"""
    assert monty_run(code) == (3, 3, 6, -2)


def test_unsupported_operand_message(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class A:\n    pass\nA() + 1")
    assert str(exc_info.value) == "TypeError: unsupported operand type(s) for +: 'A' and 'int'"


def test_len_contains_and_iteration(monty_run: RunMonty):
    code = """
class Bag:
    def __init__(self, items):
        self.items = items
    def __len__(self):
        return len(self.items)
    def __contains__(self, item):
        return item in self.items
    def __iter__(self):
        return iter(self.items)
    def __getitem__(self, index):
        return self.items[index]
bag = Bag([1, 2, 3])
(len(bag), 2 in bag, 9 in bag, list(bag), bag[1])
"""
    assert monty_run(code) == (3, True, False, [1, 2, 3], 2)


def test_instances_without_call_are_not_callable(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class A:\n    pass\nA()()")
    assert str(exc_info.value) == "TypeError: 'A' object is not callable"


def test_callable_instances(monty_run: RunMonty):
    code = """
class Adder:
    def __init__(self, n):
        self.n = n
    def __call__(self, value):
        return value + self.n
add2 = Adder(2)
add2(3)
"""
    assert monty_run(code) == 5


def test_property(monty_run: RunMonty):
    code = """
class Circle:
    def __init__(self, radius):
        self.radius = radius
    @property
    def diameter(self):
        return self.radius * 2
    @property
    def name(self):
        return "circle"
c = Circle(3)
(c.diameter, c.name)
"""
    assert monty_run(code) == (6, "circle")


def test_property_setter(monty_run: RunMonty):
    code = """
class Box:
    def __init__(self):
        self._value = 1
    @property
    def value(self):
        return self._value
    @value.setter
    def value(self, new):
        if new < 0:
            raise ValueError("negative")
        self._value = new
box = Box()
box.value = 5
try:
    box.value = -1
except ValueError as exc:
    message = str(exc)
(box.value, message)
"""
    assert monty_run(code) == (5, "negative")


def test_readonly_property(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class A:\n    @property\n    def x(self):\n        return 1\nA().x = 2")
    assert exc_info.value.exc_type == "AttributeError"


def test_classmethod_and_staticmethod(monty_run: RunMonty):
    code = """
class Registry:
    entries = []

    @classmethod
    def register(cls, name):
        cls.entries.append(name)
        return cls

    @staticmethod
    def normalise(name):
        return name.lower()
Registry.register("A")
Registry.normalise("B")
"""
    assert monty_run(code) == "b"


def test_inheritance_and_super(monty_run: RunMonty):
    code = """
class Animal:
    def __init__(self, name):
        self.name = name
    def speak(self):
        return "..."
    def describe(self):
        return self.name + " says " + self.speak()

class Dog(Animal):
    def __init__(self, name, breed):
        super().__init__(name)
        self.breed = breed
    def speak(self):
        return "woof"
d = Dog("rex", "lab")
(d.describe(), super(Dog, d).speak(), Dog.__mro__[1].__name__)
"""
    assert monty_run(code) == ("rex says woof", "...", "Animal")


def test_multiple_inheritance_mro(monty_run: RunMonty):
    code = """
class A:
    def who(self):
        return "A"
class B(A):
    def who(self):
        return "B" + super().who()
class C(A):
    def who(self):
        return "C" + super().who()
class D(B, C):
    def who(self):
        return "D" + super().who()
D().who(), [k.__name__ for k in D.__mro__]
"""
    assert monty_run(code) == ("DBCA", ["D", "B", "C", "A", "object"])


def test_classmethod_super(monty_run: RunMonty):
    code = """
class Base:
    @classmethod
    def label(cls):
        return "base:" + cls.__name__
class Child(Base):
    @classmethod
    def label(cls):
        return "child+" + super().label()
Child.label()
"""
    assert monty_run(code) == "child+base:Child"


def test_super_is_a_type(monty_run: RunMonty):
    """``super`` is the proxy's class, so ``type``, ``isinstance`` and ``repr`` all see a type."""
    code = """
class Base:
    def read(self):
        return 'base'
class Child(Base):
    def read(self):
        return 'child'
proxy = super(Child, Child())
(type(proxy) is super, isinstance(proxy, super), isinstance(super, type),
 repr(super), repr(proxy), super.__name__, [k.__name__ for k in super.__bases__])
"""
    assert monty_run(code) == (
        True,
        True,
        True,
        "<class 'super'>",
        "<super: <class 'Child'>, <Child object>>",
        "super",
        ["object"],
    )


def test_zero_arg_super_nested_and_rebound(monty_run: RunMonty):
    """class__super: ``super()`` reads the frame's first argument, even when it was rebound."""
    code = """
class Root:
    def __init__(self, value):
        self.value = value
    def read(self):
        return self.value
class Left(Root):
    def __init__(self, value):
        super().__init__(value + 1)
    def nested(self):
        def read_parent(receiver):
            return super().read()
        return read_parent(self)
    def captured(self, other, /):
        def capture():
            return self
        self = other
        make = super
        return make().read(), capture().value
one = Left(1)
two = Left(10)
(one.nested(), one.captured(two))
"""
    assert monty_run(code) == (2, (11, 11))


def test_super_argument_errors(monty_run: RunMonty):
    """CPython's messages for a bad class, a mismatched receiver and the zero-arg form."""
    cases = [
        ("super(1, 2)", "TypeError: super() argument 1 must be a type, not int"),
        ("super(1, (), ())", "TypeError: super() expected at most 2 arguments, got 3"),
        ("super(object, x=1)", "TypeError: super() takes no keyword arguments"),
        ("super()", "RuntimeError: super(): no arguments"),
        (
            "class A:\n    pass\nclass B(A):\n    pass\nsuper(B, A())",
            "TypeError: super(type, obj): obj (instance of A) is not an instance or subtype "
            "of type (B).",
        ),
    ]
    for code, message in cases:
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(code)
        assert str(exc_info.value) == message, code


def test_super_proxy_attributes(monty_run: RunMonty):
    """classes.md: the proxy is an instance of ``super`` and answers its own four attributes."""
    code = """
class Base:
    label = 'base'
    def read(self):
        return 'base'
class Child(Base):
    def read(self):
        return 'child'
c = Child()
p = super(Child, c)
(p.__class__ is super, p.__thisclass__ is Child, p.__self__ is c,
 p.__self_class__ is Child, isinstance(p, super), callable(p))
"""
    assert monty_run(code) == (True, True, True, True, True, False)


def test_super_proxy_copies(monty_run: RunMonty):
    """A deep copy rebuilds the proxy around a copied receiver, as the reference's does."""
    code = """
import copy
class Base:
    def __init__(self):
        self.items = [1]
class Child(Base):
    def __init__(self):
        super().__init__()
c = Child()
p = super(Child, c)
q = copy.deepcopy(p)
(type(q) is super, q is not p, q.__thisclass__ is Child, q.__self__ is not c,
 q.__self__.__class__ is Child, q.__self__.items == [1])
"""
    assert monty_run(code) == (True, True, True, True, True, True)


def test_frozen_dataclass_hashes_its_fields(monty_run: RunMonty):
    """dataclasses.md: a frozen dataclass generates ``__hash__`` from its fields."""
    code = """
from dataclasses import dataclass
@dataclass(frozen=True)
class Point:
    x: int
    y: int
@dataclass
class Open:
    x: int
lookup = {Point(1, 2): 'found'}
(hash(Point(1, 2)) == hash(Point(1, 2)), hash(Point(1, 2)) != hash(Point(2, 1)),
 lookup[Point(1, 2)], Point.__hash__ is not None, Open.__hash__ is None)
"""
    assert monty_run(code) == (True, True, "found", True, True)


def test_dataclass_reads_fields_by_attribute(monty_run: RunMonty):
    """A ``__class__`` field reprs the class object; an unset field raises."""
    code = """
from dataclasses import dataclass
@dataclass
class Classy:
    __class__: object
    def __init__(self) -> None:
        pass
@dataclass
class Partial:
    a: int
    b: int
    def __init__(self, a: int) -> None:
        self.a = a
try:
    repr(Partial(1))
except AttributeError as exc:
    missing = str(exc)
repr(Classy()), missing
"""
    assert monty_run(code) == (
        "Classy(__class__=<class 'Classy'>)",
        "'Partial' object has no attribute 'b'",
    )


def test_dataclass_hash_follows_the_body(monty_run: RunMonty):
    """A body ``__eq__`` lets the generated hash win; a lone ``__hash__ = None`` survives."""
    code = """
from dataclasses import dataclass
@dataclass(frozen=True)
class BodyEq:
    x: int
    def __eq__(self, other):
        return True
@dataclass(frozen=True)
class BodyEqNoneHash:
    x: int
    def __eq__(self, other):
        return True
    __hash__ = None
@dataclass(frozen=True)
class NoneHash:
    x: int
    __hash__ = None
try:
    hash(NoneHash(1))
except TypeError as exc:
    lone = str(exc)
(hash(BodyEq(1)) == hash((1,)), hash(BodyEqNoneHash(1)) == hash((1,)), lone)
"""
    assert monty_run(code) == (True, True, "unhashable type: 'NoneHash'")


def test_dataclass_params_and_decorator_wrapper(monty_run: RunMonty):
    """``__dataclass_params__`` names its type, and the returned wrapper takes ``cls``."""
    code = """
from dataclasses import dataclass
@dataclass(frozen=True)
class ByKeyword:
    x: int
frozen = dataclass(frozen=True)
try:
    frozen()
except TypeError as exc:
    missing = str(exc)
class Plain:
    pass
(type(ByKeyword.__dataclass_params__).__name__, frozen(cls=Plain) is Plain, missing)
"""
    assert monty_run(code) == (
        "_DataclassParams",
        True,
        "dataclass.<locals>.wrap() missing 1 required positional argument: 'cls'",
    )


def test_unbound_super_has_no_receiver(monty_run: RunMonty):
    """``super(cls)`` searches nothing, as CPython's unbound proxy does."""
    code = """
class Base:
    label = 'base'
s = super(Base)
(repr(s), isinstance(s, super))
"""
    assert monty_run(code) == ("<super: <class 'Base'>, NULL>", True)
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class Base:\n    label = 1\nsuper(Base).label")
    assert str(exc_info.value) == "AttributeError: 'super' object has no attribute 'label'"


def test_repr_and_str_wording_names_the_class(monty_run: RunMonty):
    """A non-string ``__repr__`` result reports the class, as CPython's message does."""
    code = """
class BadRepr:
    def __repr__(self):
        return 1
repr(BadRepr())
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert str(exc_info.value) == "TypeError: BadRepr.__repr__() must return a str, not int"


def test_a_bound_method_member_takes_no_receiver(monty_run: RunMonty):
    """``__repr__ = other.method`` is already bound, so dispatch must not pass ``self`` again."""
    code = """
class Greeter:
    def greet(self):
        return 'hi'
class Bar:
    __repr__ = Greeter().greet
    __str__ = Greeter().greet
(repr(Bar()), str(Bar()))
"""
    assert monty_run(code) == ("hi", "hi")


def test_len_coerces_the_hook_result(monty_run: RunMonty):
    """A ``__len__`` that returns a bool or an ``__index__`` object answers with an ``int``."""
    code = """
class Truthy:
    def __len__(self):
        return False
class Indexed:
    def __init__(self, value):
        self.value = value
    def __index__(self):
        return self.value
class Wrapped:
    def __len__(self):
        return Indexed(3)
(type(len(Truthy())) is int, len(Truthy()), len(Wrapped()), bool(Truthy()))
"""
    assert monty_run(code) == (True, 0, 3, False)


def test_a_builtin_type_names_itself_in_an_attribute_error(monty_run: RunMonty):
    """attr__class_object_errors: the class is named, never the metaclass."""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("list.nonexistent")
    assert (
        str(exc_info.value) == "AttributeError: type object 'list' has no attribute 'nonexistent'"
    )


def test_missing_attribute_message(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class A:\n    pass\nA().nope")
    assert str(exc_info.value) == "AttributeError: 'A' object has no attribute 'nope'"


def test_class_dunder_attributes(monty_run: RunMonty):
    code = """
class Foo:
    "the doc"
    def method(self):
        return 1
(Foo.__name__, Foo.__doc__, Foo.__module__, Foo().method.__name__)
"""
    assert monty_run(code) == ("Foo", "the doc", "__main__", "method")


def test_dataclass_eq(monty_run: RunMonty):
    code = """
from dataclasses import dataclass

@dataclass
class Point:
    x: int
    y: int

Point(1, 2) == Point(1, 2), Point(1, 2) == Point(1, 3), repr(Point(1, 2))
"""
    assert monty_run(code) == (True, False, "Point(x=1, y=2)")


def test_dataclass_defaults_and_factory(monty_run: RunMonty):
    code = """
from dataclasses import dataclass, field

@dataclass
class Bag:
    name: str
    items: list = field(default_factory=list)
    count: int = 0

bag = Bag("first")
bag.items.append(1)
(Bag("second").items, bag.items, Bag("x", count=3).count)
"""
    assert monty_run(code) == ([], [1], 3)


def test_dataclass_frozen(monty_run: RunMonty):
    code = """
from dataclasses import dataclass

@dataclass(frozen=True)
class Point:
    x: int

p = Point(1)
try:
    p.x = 2
except Exception as exc:
    kind = type(exc).__name__
kind
"""
    assert monty_run(code) == "FrozenInstanceError"


def test_dataclass_post_init(monty_run: RunMonty):
    code = """
from dataclasses import dataclass

@dataclass
class Rectangle:
    width: int
    height: int
    area: int = 0
    def __post_init__(self):
        object.__setattr__(self, "area", self.width * self.height)

Rectangle(3, 4).area
"""
    assert monty_run(code) == 12


def test_dataclass_rejects_unsupported_options(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(
            "from dataclasses import dataclass\n@dataclass(order=True)\nclass A:\n    x: int"
        )
    assert exc_info.value.exc_type == "NotImplementedError"


def test_dataclass_match_args(monty_run: RunMonty):
    code = """
from dataclasses import dataclass

@dataclass
class Point:
    x: int
    y: int

def classify(value):
    match value:
        case Point(0, 0):
            return "origin"
        case Point(x, 0):
            return f"x-axis {x}"
        case Point(0, y):
            return f"y-axis {y}"
        case Point(x, y):
            return f"point {x},{y}"
classify(Point(0, 0)), classify(Point(3, 0)), classify(Point(1, 2))
"""
    assert monty_run(code) == ("origin", "x-axis 3", "point 1,2")


def test_subclassing_native_type_is_rejected(monty_run: RunMonty):
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("class MyInt(int):\n    pass")
    assert exc_info.value.exc_type == "TypeError"


def test_nested_classes(monty_run: RunMonty):
    code = """
class Outer:
    class Inner:
        value = 7
Outer.Inner.value, Outer.Inner.__name__
"""
    assert monty_run(code) == (7, "Inner")


def test_instance_method_identity_repr(monty_run: RunMonty):
    code = """
class Foo:
    def method(self):
        return 1
f = Foo()
type(f.method).__name__, repr(f.method)
"""
    assert monty_run(code) == ("function", "<bound method>")


def test_isinstance_and_issubclass(monty_run: RunMonty):
    code = """
class A:
    pass
class B(A):
    pass
b = B()
(isinstance(b, B), isinstance(b, A), issubclass(B, A), issubclass(B, int))
"""
    assert monty_run(code) == (True, True, True, False)


def test_truth_validates_the_len_answer(monty_run: RunMonty):
    """truthiness.rs: `bool()` reads `__len__` through `__index__` and bounds it like `len()`."""
    code = """
class Sized:
    def __init__(self, result):
        self.result = result
    def __len__(self):
        return self.result

class Index:
    def __init__(self, result):
        self.result = result
    def __index__(self):
        return self.result

def probe(raw):
    try:
        return bool(Sized(raw))
    except Exception as exc:
        return type(exc).__name__ + ': ' + str(exc)

(
    probe(-1), probe(-(10**100)), probe(Index(-1)),
    probe(2**63), probe(Index(10**100)),
    probe('bad'), probe(None), probe(NotImplemented), probe([]),
    probe(Index('bad')),
    probe(0), probe(3), probe(True), probe(False), probe(Index(4)),
)
"""
    assert monty_run(code) == (
        "ValueError: __len__() should return >= 0",
        "ValueError: __len__() should return >= 0",
        "ValueError: __len__() should return >= 0",
        "OverflowError: cannot fit 'int' into an index-sized integer",
        "OverflowError: cannot fit 'int' into an index-sized integer",
        "TypeError: 'str' object cannot be interpreted as an integer",
        "TypeError: 'NoneType' object cannot be interpreted as an integer",
        "TypeError: 'NotImplementedType' object cannot be interpreted as an integer",
        "TypeError: 'list' object cannot be interpreted as an integer",
        "TypeError: Index.__index__() must return an int, not str",
        False,
        True,
        True,
        False,
        True,
    )


def test_type_object_introspection(monty_run: RunMonty):
    """``mro``/``__mro__``/``__bases__`` read the same on sandbox and native type objects."""
    code = """
from collections import defaultdict
from datetime import date, datetime


class A:
    pass


class B(A):
    pass


try:
    B.mro(1)
except TypeError as exc:
    refusal = str(exc)

(
    type.mro(type) == [type, object],
    type.mro(B) == [B, A, object],
    B.__mro__ == (B, A, object),
    A.__bases__ == (object,),
    int.__bases__ == (object,),
    int.mro() == [int, object],
    object.__bases__ == (),
    object.__mro__ == (object,),
    defaultdict.__bases__ == (dict,),
    [klass.__name__ for klass in defaultdict.__mro__],
    datetime.__bases__ == (date,),
    refusal,
)
"""
    assert monty_run(code) == (
        True,
        True,
        True,
        True,
        True,
        True,
        True,
        True,
        True,
        ["defaultdict", "dict", "object"],
        True,
        "B.mro() takes no arguments (1 given)",
    )


def test_truth_hooks_bind_like_cpython(monty_run: RunMonty):
    """truthiness.rs binds a hook before calling it and reads a binding's refusal as absent."""
    code = """
class MissingMethod:
    def __get__(self, obj, owner):
        raise AttributeError('lookup failed')

class MissingLength:
    __len__ = MissingMethod()

class MissingBoth(MissingLength):
    __bool__ = MissingMethod()

class NoLength:
    __len__ = None

class NoBool:
    __bool__ = None
    def __len__(self):
        return 0

class BlockedBool:
    @property
    def __bool__(self):
        return None

def probe(fn):
    try:
        return fn()
    except Exception as exc:
        return type(exc).__name__ + ': ' + str(exc)

(
    bool(MissingBoth()),
    probe(lambda: bool(MissingLength())),
    probe(lambda: len(MissingBoth())),
    probe(lambda: bool(NoLength())),
    probe(lambda: bool(NoBool())),
    probe(lambda: bool(BlockedBool())),
    probe(lambda: len(NoBool())),
)
"""
    assert monty_run(code) == (
        True,
        "AttributeError: lookup failed",
        "AttributeError: lookup failed",
        "TypeError: 'NoneType' object is not callable",
        "TypeError: 'NoBool' cannot be interpreted as a boolean",
        "TypeError: 'BlockedBool' cannot be interpreted as a boolean",
        0,
    )


def test_instance_attributes_never_define_a_hook(monty_run: RunMonty):
    """A special method is looked up on the class only, so `plain.__len__ = ...` is inert."""
    code = """
class Plain:
    pass
plain = Plain()
plain.__len__ = lambda: 0
plain.__bool__ = lambda: False
(bool(plain), type(len(plain)).__name__)
"""
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert str(exc_info.value) == "TypeError: object of type 'Plain' has no len()"
    assert (
        monty_run(
            "class Plain:\n    pass\nplain = Plain()\nplain.__len__ = lambda: 0\nbool(plain)"
        )
        is True
    )


def test_a_class_that_defines_only_eq_is_unhashable(monty_run: RunMonty):
    """classes.md: ``__eq__`` without ``__hash__`` sets ``__hash__`` to None, as CPython does.

    ``class__basic`` pins the three wordings: the bare one from ``hash()`` and the dict/set
    literal ones, which name the container the value could not enter.
    """
    code = """
class EqPoint:
    def __init__(self, x):
        self.x = x
    def __eq__(self, other):
        return self.x == other.x

point = EqPoint(1)
errors = []
try:
    hash(point)
except TypeError as exc:
    errors.append(str(exc))
try:
    {point: 'value'}
except TypeError as exc:
    errors.append(str(exc))
try:
    {point}
except TypeError as exc:
    errors.append(str(exc))
try:
    {point: 'value' for _ in range(1)}
except TypeError as exc:
    errors.append(str(exc))
errors
"""
    assert monty_run(code) == [
        "unhashable type: 'EqPoint'",
        "cannot use 'EqPoint' as a dict key (unhashable type: 'EqPoint')",
        "cannot use 'EqPoint' as a set element (unhashable type: 'EqPoint')",
        "cannot use 'EqPoint' as a dict key (unhashable type: 'EqPoint')",
    ]


def test_an_instance_without_eq_hashes_by_identity(monty_run: RunMonty):
    code = """
class Plain:
    def __init__(self, value):
        self.value = value

class Hashed:
    def __eq__(self, other):
        return True
    def __hash__(self):
        return 7

plain = Plain(1)
table = {plain: 'found'}
(hash(plain) == hash(plain), table[plain], len({plain}), hash(Hashed()))
"""
    assert monty_run(code) == (True, "found", 1, 7)


def test_special_method_descriptor_attribute_error_reaches_the_snippet(monty_run: RunMonty):
    """A ``__get__`` that raises ``AttributeError`` reaches the snippet's own handler."""
    code = """
class MissingMethod:
    def __get__(self, obj, owner):
        raise AttributeError('lookup failed')


class MissingLength:
    __len__ = MissingMethod()


class MissingBoth(MissingLength):
    __bool__ = MissingMethod()


def message(operation, value):
    try:
        operation(value)
    except AttributeError as exc:
        return str(exc)
    return None


(bool(MissingBoth()), message(bool, MissingLength()), message(len, MissingBoth()))
"""
    assert monty_run(code) == (True, "lookup failed", "lookup failed")


def test_dataclass_repr_elides_cycles_and_keeps_a_declared_hash(monty_run: RunMonty):
    """A cycle reprs with ``...``, and a body-declared ``__hash__`` survives the decorator."""
    code = """
from dataclasses import dataclass


@dataclass
class Node:
    child: object = None


direct = Node()
direct.child = direct
through_list = Node()
through_list.child = [through_list]
nested = Node()
nested.child = Node()
nested.child.child = nested


@dataclass(frozen=True)
class Unhashable:
    x: int = 1

    __hash__ = None


(repr(direct), repr(through_list), repr(nested), Unhashable.__hash__ is None)
"""
    assert monty_run(code) == (
        "Node(child=...)",
        "Node(child=[...])",
        "Node(child=Node(child=...))",
        True,
    )


def test_a_cyclic_dataclass_still_compares_with_itself(monty_run: RunMonty):
    """``dataclass__repr_eq``: identity answers a cycle, distinct cycles still recurse.

    3.14 generates direct field comparisons, so the identity guard sits on the instances — two
    distinct instances sharing a field object still run that field's ``__eq__``.
    """
    code = """
from dataclasses import dataclass

@dataclass
class Classy:
    __class__: object
    def __init__(self) -> None:
        pass

@dataclass
class Node:
    x: object = None

@dataclass
class IdentityField:
    value: object

class NeverEqual:
    def __eq__(self, other):
        return False

shared = NeverEqual()
cyc = Node(None)
cyc.x = cyc
left = IdentityField(shared) == IdentityField(shared)
(Classy() == Classy(), cyc == cyc, left)
"""
    assert monty_run(code) == (True, True, False)
