"""``typing``'s runtime values, and the annotation model behind ``get_type_hints``.

Three things live here, all of them sandbox values built out of host objects the interpreter
already knows how to name:

* the *forms* — ``typing.List`` and friends, inert markers that record a spelling and, when
  subscripted, build an alias;
* *aliases* and *unions* — ``list[int]`` and ``int | None``, one class each so ``type()``
  reports ``types.GenericAlias`` and ``typing.Union`` exactly as CPython 3.14 does;
* *annotations* — a ``def``'s or class body's annotation expressions, compiled at definition
  time and evaluated on demand (PEP 649), which is what ``__annotations__``,
  ``annotationlib.get_annotations()`` and ``typing.get_type_hints()`` all read.

The reference is ``reff/docs/limitations/typing.md`` with ``reff/crates/monty/src/types/``
(``generic_alias.rs``, ``union.rs``, ``forward_ref.rs``) for each behaviour. The evaluation
algorithm follows CPython 3.14's ``annotationlib`` — the reference ports it into sandbox Python,
and this module ports it onto the interpreter's own IR. Only the algorithm's shape is borrowed
from the PSF's sources (see ``packages/pymonty/NOTICE``).
"""

from __future__ import annotations

import ast
from typing import Any

from pymonty.parser.ir import build as build_ir
from pymonty.rt.classes import (
    BoundMethod,
    ModuleFunction,
    NativeClass,
    NativeFunction,
    SandboxClass,
    SandboxFunction,
    SandboxInstance,
)
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from pymonty.rt.externals import HostFunction
from pymonty.rt.frame import Frame
from pymonty.rt.modules import SandboxModule

#: ``annotationlib.Format`` members, as plain ints (Monty has no ``enum`` module).
VALUE = 1
VALUE_WITH_FAKE_GLOBALS = 2
FORWARDREF = 3
STRING = 4

#: The builtin types whose subscripting builds a ``types.GenericAlias`` (``typing.md``).
_SUBSCRIPTABLE_BUILTINS = ("list", "tuple", "dict", "set", "frozenset", "slice", "type")

#: The same, for the stdlib types the reference parameterizes, by their display name.
_SUBSCRIPTABLE_NAMES = frozenset(
    {
        "collections.Counter",
        "collections.deque",
        "collections.defaultdict",
        "functools.partial",
        "itertools.chain",
        "re.Match",
        "re.Pattern",
    }
)


def _error(exc_type: str, message: str) -> MontyExit:
    return MontyExit(EXCEPTION_CLASSES[exc_type](message))


# -- naming -----------------------------------------------------------------


def type_repr(value: Any) -> str:
    """CPython's ``annotationlib.type_repr``: a type by its name, anything else by its repr."""
    if isinstance(value, SandboxClass):
        return value.bare_name()
    if isinstance(value, NativeClass):
        return value.name
    if isinstance(value, type):
        module = type.__getattribute__(value, "__module__") if hasattr(value, "__module__") else ""
        name = getattr(value, "__qualname__", getattr(value, "__name__", "?"))
        if not module or module == "builtins":
            return name
        return f"{module}.{name}"
    return repr(value)


def arg_repr(value: Any, *, top: bool = True) -> str:
    """How one alias argument prints: bare type names, ``NoneType``, a form's own repr.

    ``Callable[[int], str]``'s parameter list is written element by element (as CPython's
    ``ga_repr`` does for a top-level list only); a list nested deeper takes its own repr, whose
    cycle guard keeps a self-referential list finite.
    """
    if value is None:
        return "NoneType"
    if value is ...:
        return "..."
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, _SpecialForm | _GenericAlias | _Union | _TypeVarForm | _ForwardRef):
        return repr(value)
    if isinstance(value, bool | int | float | complex | bytes):
        return repr(value)
    if isinstance(value, SandboxInstance):
        return f"<{value.cls.bare_name()} instance>"
    name = _type_name_of(value)
    if name is not None:
        return name
    if isinstance(value, list):
        if not top:
            return repr(value)
        return "[" + ", ".join(arg_repr(item, top=False) for item in value) + "]"
    return repr(value)


def _type_name_of(value: Any) -> str | None:
    """A type object's bare name, or the qualified display a native type carries."""
    if isinstance(value, SandboxClass):
        return value.bare_name()
    if isinstance(value, _SpecialForm | _TypeVarForm):
        return value._name
    if _is_metaclass(value):
        return "type"
    if isinstance(value, NativeClass):
        return value.qualified()
    if isinstance(value, type):
        name = getattr(value, "__name__", None)
        if name is None:
            return None
        module = getattr(value, "__module__", "")
        if module and module != "builtins":
            qualname = getattr(value, "__qualname__", name)
            if "." not in qualname:
                return f"{module}.{qualname}"
        return name
    return None


def _kind_is_type(value: Any) -> bool:
    """Whether ``value`` is a type as far as ``|`` is concerned."""
    return (
        value is None
        or isinstance(value, type)
        or _is_metaclass(value)
        or isinstance(
            value, SandboxClass | NativeClass | _GenericAlias | _Union | _SpecialForm | _ForwardRef
        )
    )


def _is_metaclass(value: Any) -> bool:
    """``type`` itself: the port models it as a callable, but it is the metaclass."""
    return isinstance(value, NativeFunction) and value.name == "type"


def _display_name(value: Any) -> str:
    """The *type* an operand reports: a class is ``'type'``, an instance its class's name."""
    if isinstance(value, SandboxInstance):
        return value.cls.bare_name()
    if isinstance(value, SandboxFunction):
        return "function"
    if isinstance(value, SandboxClass | NativeClass | type) or _is_metaclass(value):
        return "type"
    name = _type_name_of(value)
    if name is not None:
        return name
    if _is_metaclass(value):
        return "type"
    if isinstance(value, _GenericAlias):
        return "types.GenericAlias"
    if isinstance(value, _Union):
        return "typing.Union"
    if isinstance(value, _SpecialForm | _TypeVarForm | _ForwardRef):
        return f"typing.{type(value).__name__.lstrip('_')}"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if value is ...:
        return "ellipsis"
    return type(value).__name__


# -- forward references -----------------------------------------------------


#: How deep a ``ForwardRef``'s ``owner=`` chain may nest before it counts as runaway recursion.
_FORWARD_REF_DEPTH = 1000

#: What an evaluation-made reference remembers when it ran with no globals dict at all, so two
#: such references still compare equal and neither equals a constructed one (``globals`` is then
#: ``None``; the reference calls its own case ``Slots``).
_NO_GLOBALS = object()


class _ForwardRef:
    """``annotationlib.ForwardRef``: an annotation kept as its source text.

    ``node`` is set only while a FORWARDREF evaluation runs (CPython's stringifier), which is
    what lets ``Later | None`` compose the text ``'Later | None'``; a constructed reference
    carries ``text`` alone.
    """

    __slots__ = ("_globals", "_is_argument", "_is_class", "_module", "_node", "_owner", "_text")

    def __init__(
        self,
        arg: Any,
        *,
        module: Any = None,
        owner: Any = None,
        is_argument: bool = True,
        is_class: Any = None,
        _node: ast.expr | None = None,
        _globals: Any = None,
    ) -> None:
        if not isinstance(arg, str):
            raise _error("TypeError", f"Forward reference must be a string -- got {arg!r}")
        self._text = arg
        self._module = module
        self._owner = owner
        self._is_argument = is_argument
        self._is_class = bool(is_class)
        self._node = _node
        self._globals = _globals

    # -- introspection
    @property
    def __forward_arg__(self) -> str:
        return self._text

    @property
    def __resolved_str__(self) -> str:
        return self._text

    @property
    def __forward_module__(self) -> Any:
        return self._module

    @property
    def __forward_is_argument__(self) -> bool:
        return self._is_argument

    @property
    def __forward_is_class__(self) -> bool:
        return self._is_class

    @property
    def __owner__(self) -> Any:
        return self._owner

    def _is_stringifier(self) -> bool:
        """Whether an evaluation made this reference, so it stands for text rather than a value."""
        return self._globals is not None or self._node is not None

    def __format__(self, spec: str) -> str:
        if not self._is_stringifier():
            if not spec:
                return repr(self)
            raise _error("TypeError", "unsupported format string passed to ForwardRef.__format__")
        if spec:
            # ``f'{ref:>10}'`` would have to format a name nothing resolved yet.
            raise _error("TypeError", "Cannot stringify annotation containing string formatting")
        return self._text

    def _check_owner_depth(self) -> None:
        """A reference whose ``owner=`` chain nests past the limit recurses, as CPython's does."""
        depth = 0
        owner = self._owner
        while isinstance(owner, _ForwardRef):
            depth += 1
            if depth > _FORWARD_REF_DEPTH:
                raise _error("RecursionError", "maximum recursion depth exceeded")
            owner = owner._owner

    def __repr__(self) -> str:
        self._check_owner_depth()
        if self._is_stringifier():
            # A reference an evaluation made is its own text: an f-string conversion renders it,
            # and ``_value_node`` embeds it in the expression it composes.
            return self._text
        extra = ""
        if self._module is not None:
            extra += f", module={self._module!r}"
        if self._is_class:
            extra += ", is_class=True"
        if self._owner is not None:
            extra += f", owner={self._owner!r}"
        return f"ForwardRef({self._text!r}{extra})"

    def __eq__(self, other: Any) -> Any:
        if not isinstance(other, _ForwardRef):
            return NotImplemented
        self._check_owner_depth()
        return (
            self._text == other._text
            and self._module == other._module
            and self._is_class == other._is_class
            and self._owner == other._owner
            and self._globals is other._globals
        )

    def __ne__(self, other: Any) -> Any:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __hash__(self) -> int:
        self._check_owner_depth()
        return hash((self._text, self._is_class, self._owner, id(self._globals)))

    def evaluate(
        self, format: Any = VALUE, *, globals: Any = None, locals: Any = None, owner: Any = None
    ) -> Any:
        """The reference as a value, as its text, or as the reference it still is."""
        from pymonty.rt.interpreter import current_interpreter

        interp = current_interpreter()
        code = VALUE if format is None else _format_code(format)
        if code == STRING:
            return self._text
        if code not in (VALUE, FORWARDREF):
            # ``VALUE_WITH_FAKE_GLOBALS`` and anything unknown have no reference answer, and the
            # reference refuses them for this method alone rather than as a ValueError.
            raise _error("NotImplementedError", str(format if code is None else code))
        scope_owner = owner if owner is not None else self._owner
        namespace = self._evaluate_globals(interp, globals, scope_owner)
        request = _HintsRequest(code, namespace, locals, False, "type_hints")
        return _resolve_value(
            interp,
            self,
            _Scopes(namespace, locals),
            request,
            False,
            scope_owner,
            (),
            follow_text=code != VALUE,
        )

    def _evaluate_globals(self, interp: Any, globals_ns: Any, owner: Any) -> dict[str, Any] | None:
        """What ``evaluate()`` reads: its argument, then the composed, owner's and module's."""
        if globals_ns is not None:
            return _namespace(globals_ns, "ForwardRef.evaluate", "globals")
        if self._globals is not None:
            return None if self._globals is _NO_GLOBALS else self._globals
        if owner is not None:
            found = _owner_globals(owner)
            if found is not None:
                return found
        if self._module is not None:
            return _forward_module_globals(interp, self._module)
        return None

    # -- composition, while an evaluation runs
    def _compose(self, node: ast.expr) -> _ForwardRef:
        return _ForwardRef(
            ast.unparse(node),
            owner=self._owner,
            is_argument=self._is_argument,
            is_class=self._is_class,
            _node=node,
            _globals=self._globals,
        )

    def _as_node(self) -> ast.expr:
        if self._node is not None:
            return self._node
        return ast.parse(self._text, mode="eval").body

    def __or__(self, other: Any) -> Any:
        if self._node is None:
            return _union_of([self, other])
        return self._compose(ast.BinOp(self._as_node(), ast.BitOr(), _value_node(other)))

    def __ror__(self, other: Any) -> Any:
        if self._node is None:
            return _union_of([other, self])
        return self._compose(ast.BinOp(_value_node(other), ast.BitOr(), self._as_node()))

    def __getitem__(self, key: Any) -> Any:
        if self._node is None:
            raise _error("TypeError", "'ForwardRef' object is not subscriptable")
        return self._compose(ast.Subscript(self._as_node(), _slice_node(key), ast.Load()))

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        if self._node is None:
            raise _error("AttributeError", f"'ForwardRef' object has no attribute '{name}'")
        return self._compose(ast.Attribute(self._as_node(), name, ast.Load()))

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if self._node is None:
            raise _error("TypeError", "'ForwardRef' object is not callable")
        call = ast.Call(self._as_node(), [_value_node(arg) for arg in args], [])
        call.keywords = [
            ast.keyword(arg=key, value=_value_node(value)) for key, value in kwargs.items()
        ]
        return self._compose(call)

    def _binary(self, op: ast.operator, other: Any, *, reflected: bool = False) -> Any:
        if self._node is None:
            raise _error("TypeError", "unsupported operand type(s) for a ForwardRef")
        left, right = (
            (_value_node(other), self._as_node())
            if reflected
            else (self._as_node(), _value_node(other))
        )
        return self._compose(ast.BinOp(left, op, right))

    def __add__(self, other: Any) -> Any:
        return self._binary(ast.Add(), other)

    def __radd__(self, other: Any) -> Any:
        return self._binary(ast.Add(), other, reflected=True)

    def __sub__(self, other: Any) -> Any:
        return self._binary(ast.Sub(), other)

    def __rsub__(self, other: Any) -> Any:
        return self._binary(ast.Sub(), other, reflected=True)

    def __mul__(self, other: Any) -> Any:
        return self._binary(ast.Mult(), other)

    def __rmul__(self, other: Any) -> Any:
        return self._binary(ast.Mult(), other, reflected=True)

    def __truediv__(self, other: Any) -> Any:
        return self._binary(ast.Div(), other)

    def __mod__(self, other: Any) -> Any:
        return self._binary(ast.Mod(), other)

    def __pow__(self, other: Any) -> Any:
        return self._binary(ast.Pow(), other)

    def __neg__(self) -> Any:
        if self._node is None:
            raise _error("TypeError", "bad operand type for unary -: 'ForwardRef'")
        return self._compose(ast.UnaryOp(ast.USub(), self._as_node()))

    def __pos__(self) -> Any:
        if self._node is None:
            raise _error("TypeError", "bad operand type for unary +: 'ForwardRef'")
        return self._compose(ast.UnaryOp(ast.UAdd(), self._as_node()))


def _value_node(value: Any) -> ast.expr:
    """An AST node unparsing to how ``value`` prints inside composed reference text."""
    if isinstance(value, _ForwardRef):
        if value._node is not None:
            return value._as_node()
        # A reference built by code the annotation *calls* is not part of the composed
        # expression; it is embedded by its repr (``typing.md``).
        return ast.parse(repr(value), mode="eval").body
    if value is None or value is ...:
        return ast.Constant(None if value is None else ...)
    if isinstance(value, bool | int | float | complex | str | bytes):
        return ast.Constant(value)
    if isinstance(value, list):
        return ast.List([_value_node(item) for item in value], ast.Load())
    if isinstance(value, tuple):
        return ast.Tuple([_value_node(item) for item in value], ast.Load())
    if isinstance(value, dict):
        return ast.Dict(
            [_value_node(key) for key in value], [_value_node(item) for item in value.values()]
        )
    if isinstance(value, set | frozenset):
        if not value:
            return ast.Call(ast.Name("set", ast.Load()), [], [])
        return ast.Set([_value_node(item) for item in value])
    if isinstance(value, SandboxClass):
        return ast.parse(value.bare_name(), mode="eval").body
    if isinstance(value, NativeClass | type):
        return ast.parse(_type_name_of(value) or "? ", mode="eval").body
    return ast.parse(repr(value), mode="eval").body


def _slice_node(key: Any) -> ast.expr:
    """The subscript a composed ``Ref[...]`` writes: one item, or a tuple of them."""
    if type(key) is tuple:
        return ast.Tuple([_value_node(item) for item in key], ast.Load())
    if isinstance(key, slice):
        return ast.Slice(
            None if key.start is None else _value_node(key.start),
            None if key.stop is None else _value_node(key.stop),
            None if key.step is None else _value_node(key.step),
        )
    return _value_node(key)


# -- generic aliases --------------------------------------------------------


class _GenericAlias:
    """``list[int]`` and ``typing.List[int]``: one class, as the reference has one type.

    ``origin`` is what ``__origin__`` reports; ``form`` is the ``typing`` form when the alias
    came from one, which decides the repr prefix and keeps ``List[int] != list[int]``.
    """

    __slots__ = ("args", "form", "interp", "origin")

    def __init__(
        self,
        origin: Any,
        args: tuple[Any, ...],
        form: _SpecialForm | None = None,
        interp: Any = None,
    ) -> None:
        self.origin = origin
        self.args = args
        self.form = form
        #: The session the alias was built in, which is what an origin attribute read needs.
        self.interp = interp

    # -- introspection
    @property
    def __origin__(self) -> Any:
        return self.origin

    @property
    def __args__(self) -> tuple[Any, ...]:
        if self._is_annotated():
            return (self.args[0],)
        return self.args

    @property
    def __parameters__(self) -> tuple[Any, ...]:
        return tuple(arg for arg in self.args if isinstance(arg, _TypeVarForm))

    @property
    def __metadata__(self) -> tuple[Any, ...]:
        if self._is_annotated():
            return self.args[1:]
        raise _error("AttributeError", "__metadata__")

    def _is_annotated(self) -> bool:
        return self.form is not None and self.form._name == "Annotated"

    def _is_literal(self) -> bool:
        return self.form is not None and self.form._name == "Literal"

    def __repr__(self) -> str:
        if self._is_annotated():
            parts = [arg_repr(item) for item in self.args]
            return f"typing.Annotated[{', '.join(parts)}]"
        if self.form is not None:
            prefix = self.form._spelling
        else:
            prefix = _type_name_of(self.origin) or _display_name(self.origin)
        if self.form is not None and self.form._name == "Callable":
            params, result = _callable_parts(self.args)
            if params == (Ellipsis,):
                return f"{prefix}[..., {arg_repr(result)}]"
            joined = ", ".join(arg_repr(item) for item in params)
            return f"{prefix}[[{joined}], {arg_repr(result)}]"
        if not self.args:
            return f"{prefix}[()]"
        return f"{prefix}[{', '.join(arg_repr(item) for item in self.args)}]"

    def __eq__(self, other: Any) -> Any:
        if not isinstance(other, _GenericAlias):
            return NotImplemented
        if self.origin is not other.origin or self.form is not other.form:
            return False
        if self._is_literal():
            return _literal_equal(self.args, other.args)
        return _values_equal(self.args, other.args)

    def __ne__(self, other: Any) -> Any:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __hash__(self) -> int:
        try:
            if self._is_literal():
                return hash((id(self.origin), frozenset(_literal_key(arg) for arg in self.args)))
            return hash((id(self.origin), self.args))
        except TypeError:
            raise _error("TypeError", "unhashable type: 'types.GenericAlias'") from None

    def __getitem__(self, key: Any) -> Any:
        del key
        raise _error("TypeError", f"{self!r} is not a generic class")

    def __or__(self, other: Any) -> Any:
        return union_or(self, other)

    def __ror__(self, other: Any) -> Any:
        return union_or(self, other, reflected=True)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") and name.endswith("__"):
            raise _error("AttributeError", name)
        target = self.origin
        if isinstance(target, _SpecialForm):
            if target._name not in _ABSTRACT_FORM_NAMES:
                # ``ClassVar[int].foo`` names the missing attribute alone, as CPython's special
                # forms do; the ``collections.abc`` ones answer as a type object.
                raise _error("AttributeError", name)
            raise _error(
                "AttributeError", f"type object '{target._name}' has no attribute '{name}'"
            )
        from pymonty.rt.interpreter import current_interpreter

        interp = self.interp if self.interp is not None else current_interpreter()
        if interp is not None:
            return interp.getattr(target, name)
        if isinstance(target, NativeClass):
            # A parameterized builtin answers what its origin answers — ``list[int].append`` is
            # ``list.append`` — as ``types.GenericAlias.__getattr__`` forwards. The origin was
            # subscripted outside a native call, so no session is reachable here and the host
            # member is the value a bare read off the same class returns.
            try:
                return getattr(target.cls, name)
            except AttributeError:
                pass
        raise _error(
            "AttributeError",
            f"type object '{_type_name_of(target) or repr(target)}' has no attribute '{name}'",
        )

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if self._is_annotated():
            return _call_type(self.args[0], args, kwargs)
        form = self.form
        if form is None:
            return _call_type(self.origin, args, kwargs)
        name = form._name
        if name in ("List", "Dict", "Tuple", "Set", "FrozenSet", "Type"):
            builtin = {"List": "list", "Dict": "dict", "Tuple": "tuple", "Set": "set"}.get(
                name, name.lower()
            )
            raise _error(
                "TypeError", f"Type {name} cannot be instantiated; use {builtin}() instead"
            )
        abstract = {
            "Callable": "'__call__'",
            "Sequence": "'__getitem__', '__len__'",
            "Mapping": "'__getitem__', '__iter__', '__len__'",
            "Iterable": "'__iter__'",
            "Iterator": "'__next__'",
            "Generator": "'send', 'throw'",
        }.get(name)
        if abstract is not None:
            noun = "method" if "," not in abstract else "methods"
            raise _error(
                "TypeError",
                f"Can't instantiate abstract class {name} without an implementation "
                f"for abstract {noun} {abstract}",
            )
        raise _error("TypeError", f"Cannot instantiate typing.{name}")


def _callable_parts(args: tuple[Any, ...]) -> tuple[tuple[Any, ...], Any]:
    """``Callable`` stores its parameters then its result, flattened."""
    if not args:
        return (), Any
    return tuple(args[:-1]), args[-1]


def _call_type(target: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    """Call an alias: the subscript is erased, so the call reaches the origin type."""
    from pymonty.rt.interpreter import current_interpreter

    interp = current_interpreter()
    if interp is not None:
        return interp.call(target, args, kwargs, None)
    return target(*args, **kwargs)


def _values_equal(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    if len(left) != len(right):
        return False
    for first, second in zip(left, right, strict=True):
        if first is second:
            continue
        try:
            if not bool(first == second):
                return False
        except MontyExit:
            raise
        except Exception:
            return False
    return True


def _literal_equal(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    """``Literal`` equality ignores order but not type: ``Literal[1] != Literal[True]``."""
    try:
        return frozenset(_literal_key(item) for item in left) == frozenset(
            _literal_key(item) for item in right
        )
    except TypeError:
        unhashable = next((item for item in (*left, *right) if not _is_hashable(item)), None)
        raise _error(
            "TypeError",
            "cannot use 'tuple' as a set element "
            f"(unhashable type: '{type(unhashable).__name__}')",
        ) from None


def _literal_key(value: Any) -> tuple[type, Any]:
    return (type(value), value)


def _is_hashable(value: Any) -> bool:
    try:
        hash(value)
    except TypeError:
        return False
    return True


# -- unions -----------------------------------------------------------------


class _Union:
    """``int | None``: the type ``typing.Union``, holding its members in ``args``."""

    __slots__ = ("args",)

    def __init_subclass__(cls, **kwargs: Any) -> None:
        del kwargs

    def __new__(cls, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise _error("TypeError", "cannot create 'typing.Union' instances")

    # -- introspection
    @property
    def __args__(self) -> tuple[Any, ...]:
        return self.args

    @property
    def __origin__(self) -> Any:
        return self._origin()

    def _origin(self) -> Any:
        return UNION_TYPE

    @property
    def __parameters__(self) -> tuple[Any, ...]:
        return tuple(arg for arg in self.args if isinstance(arg, _TypeVarForm))

    def __repr__(self) -> str:
        return " | ".join(_union_member_repr(member) for member in self.args)

    def __eq__(self, other: Any) -> Any:
        if not isinstance(other, _Union):
            return NotImplemented
        return _set_equal(self.args, other.args)

    def __ne__(self, other: Any) -> Any:
        result = self.__eq__(other)
        return result if result is NotImplemented else not result

    def __hash__(self) -> int:
        try:
            return hash(frozenset(self.args))
        except TypeError:
            raise _error("TypeError", "unhashable type: 'typing.Union'") from None

    def __or__(self, other: Any) -> Any:
        return _union_of([self, other])

    def __ror__(self, other: Any) -> Any:
        return _union_of([other, self])

    def __getitem__(self, key: Any) -> Any:
        del key
        raise _error("TypeError", f"{self!r} is not a generic class")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        raise _error("AttributeError", f"'typing.Union' object has no attribute '{name}'")

    def __setattr__(self, name: str, value: Any) -> None:
        del value
        raise _error(
            "AttributeError",
            f"'typing.Union' object has no attribute '{name}' and no __dict__ for "
            "setting new attributes",
        )

    def __bool__(self) -> bool:
        return True

    def __len__(self) -> int:
        raise _error("TypeError", "object of type 'typing.Union' has no len()")

    def __iter__(self) -> Any:
        raise _error("TypeError", "'typing.Union' object is not iterable")

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise _error("TypeError", "'typing.Union' object is not callable")

    def __lt__(self, other: Any) -> Any:
        raise _error(*_compare_message("<", self, other))

    def __le__(self, other: Any) -> Any:
        raise _error(*_compare_message("<=", self, other))

    def __gt__(self, other: Any) -> Any:
        raise _error(*_compare_message(">", self, other))

    def __ge__(self, other: Any) -> Any:
        raise _error(*_compare_message(">=", self, other))


def _compare_message(op: str, left: Any, right: Any) -> tuple[str, str]:
    return (
        "TypeError",
        f"'{op}' not supported between instances of "
        f"'{_display_name(left)}' and '{_display_name(right)}'",
    )


def _union_member_repr(member: Any) -> str:
    if member is type(None):
        return "None"
    if isinstance(member, SandboxClass | NativeClass):
        return _type_name_of(member) or repr(member)
    if _is_metaclass(member):
        return "type"
    if isinstance(member, SandboxInstance):
        return repr(member)
    if isinstance(member, type):
        return _type_name_of(member) or repr(member)
    if isinstance(member, _SpecialForm | _GenericAlias | _Union | _ForwardRef | _TypeVarForm):
        return repr(member)
    return repr(member)


def _set_equal(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    return len(left) == len(right) and all(
        any(item is other or _safe_eq(item, other) for other in right) for item in left
    )


def _safe_eq(first: Any, second: Any) -> bool:
    try:
        return bool(first == second)
    except MontyExit:
        raise
    except Exception:
        return False


def _union_of(members: list[Any]) -> Any:
    """Flatten nested unions, drop duplicates, unwrap a single member (``typing.md``)."""
    flat: list[Any] = []
    for member in members:
        candidates = list(member.args) if isinstance(member, _Union) else [member]
        for candidate in candidates:
            if candidate is None:
                candidate = type(None)
            if any(candidate is seen or _safe_eq(candidate, seen) for seen in flat):
                continue
            flat.append(candidate)
    if len(flat) == 1:
        return flat[0]
    return _make_union(tuple(flat))


def _make_union(members: tuple[Any, ...]) -> _Union:
    union = object.__new__(_Union)
    object.__setattr__(union, "args", members)
    return union


def union_members(value: Any) -> tuple[Any, ...] | None:
    """The members of a union, for ``isinstance``'s second argument; ``None`` otherwise."""
    return value.args if isinstance(value, _Union) else None


def union_or(left: Any, right: Any, *, reflected: bool = False) -> Any:
    """``left | right`` when either side is unionable; CPython's message otherwise.

    Called from ``NativeClass``/``SandboxClass``'s ``__or__``/``__ror__``, so an operand that
    is not a type, alias or union raises the ``unsupported operand`` error with its own name.
    """
    # A reference composed during a FORWARDREF evaluation builds expression text, so
    # ``int | Later`` is one reference reading ``'int | Later'``, not a union of the two.
    for operand in (left, right):
        if isinstance(operand, _ForwardRef) and operand._node is not None:
            return operand.__ror__(left) if operand is right else operand.__or__(right)
    # A union on either side takes anything (CPython 3.14); otherwise both operands must be
    # types, which is what rejects ``int | 1`` and ``int | Foo()`` with CPython's message.
    unionable = (
        isinstance(left, _Union)
        or isinstance(right, _Union)
        or (_kind_is_type(left) and _kind_is_type(right) and not (left is None and right is None))
    )
    if not unionable:
        first, second = (right, left) if reflected else (left, right)
        raise _error(
            "TypeError",
            f"unsupported operand type(s) for |: '{_display_name(first)}' and "
            f"'{_display_name(second)}'",
        )
    return _union_of([right, left] if reflected else [left, right])


# -- forms ------------------------------------------------------------------


class _SpecialForm:
    """One ``typing`` form: a name, and the alias its subscription builds."""

    __slots__ = ("_name", "_spelling", "_typing")

    def __init__(self, name: str, spelling: str | None = None) -> None:
        self._name = name
        self._spelling = spelling or f"typing.{name}"
        self._typing: _Typing | None = None

    def __repr__(self) -> str:
        return self._spelling

    def __eq__(self, other: Any) -> Any:
        return self is other

    def __hash__(self) -> int:
        return id(self)

    def __or__(self, other: Any) -> Any:
        return union_or(self, other)

    def __ror__(self, other: Any) -> Any:
        return union_or(self, other, reflected=True)

    def __getitem__(self, key: Any) -> Any:
        name = self._name
        if name == "Optional":
            if type(key) is tuple:
                raise _error(
                    "TypeError", f"typing.Optional requires a single type. Got {_repr_items(key)}."
                )
            return _union_of([key, None])
        if name not in _GENERIC_FORMS:
            raise _error("TypeError", f"type '{name}' is not subscriptable")
        items = key if type(key) is tuple else (key,)
        if self._typing is None:  # pragma: no cover - a form always belongs to a session
            raise _error("TypeError", f"type '{name}' is not subscriptable")
        return _subscript_form(self._typing, self, items)


class _AnyMeta(_SpecialForm):
    """``typing.Any``: the form whose type CPython spells ``_AnyMeta``."""


class _CallableType(_SpecialForm):
    """``typing.Callable``: the form whose type CPython spells ``_CallableType``."""


class _TypeVarForm:
    """``typing.TypeVar('T')``: an inert name that is not subscriptable."""

    __slots__ = ("_name",)

    def __init__(self, name: Any, *constraints: Any, **kwargs: Any) -> None:
        del constraints, kwargs
        if not isinstance(name, str):
            raise _error(
                "TypeError", f"TypeVar() argument 'name' must be str, not {_display_name(name)}"
            )
        self._name = name

    def __getitem__(self, item: Any) -> Any:
        del item
        raise _error("TypeError", "'typing.TypeVar' object is not subscriptable")

    def __repr__(self) -> str:
        return f"~{self._name}"

    def __eq__(self, other: Any) -> Any:
        return self is other

    def __hash__(self) -> int:
        return id(self)

    def __or__(self, other: Any) -> Any:
        return _union_of([self, other])

    def __ror__(self, other: Any) -> Any:
        return _union_of([other, self])


def _repr_items(items: tuple[Any, ...]) -> str:
    return "(" + ", ".join(repr(item) for item in items) + ")"


#: The forms that are subscriptable, and what ``__origin__`` reports for each.
_GENERIC_FORMS: dict[str, str | None] = {
    "Annotated": None,
    "Callable": None,
    "ClassVar": None,
    "Dict": "dict",
    "Final": None,
    "FrozenSet": "frozenset",
    "Generator": None,
    "Iterable": None,
    "Iterator": None,
    "List": "list",
    "Literal": None,
    "Mapping": None,
    "Sequence": None,
    "Set": "set",
    "Tuple": "tuple",
    "Type": "type",
}

#: The forms whose alias answers as a ``collections.abc`` type object would.
_ABSTRACT_FORM_NAMES = frozenset(
    {"Callable", "Generator", "Iterable", "Iterator", "Mapping", "Sequence"}
)

#: The forms ``typing`` exports; the rest of the names are inert markers.
_FORM_NAMES = (
    "Annotated",
    "Any",
    "Callable",
    "ClassVar",
    "Dict",
    "Final",
    "FrozenSet",
    "Generic",
    "Generator",
    "Iterable",
    "Iterator",
    "List",
    "Literal",
    "Mapping",
    "Never",
    "NoReturn",
    "Optional",
    "Protocol",
    "Self",
    "Sequence",
    "Set",
    "Tuple",
    "Type",
)


class _Typing:
    """One session's ``typing`` module: its forms, its alias origins and its helpers.

    The forms are per session because ``__origin__`` must answer with the *sandbox's* ``list``,
    the same object a snippet reads from ``builtins``, so ``List[int].__origin__ is list``.
    """

    def __init__(self, interp: Any) -> None:
        self.interp = interp
        self.forms: dict[str, _SpecialForm] = {}
        for name in _FORM_NAMES:
            cls: type[_SpecialForm] = _SpecialForm
            if name == "Any":
                cls = _AnyMeta
            elif name == "Callable":
                cls = _CallableType
            form = cls(name)
            form._typing = self
            self.forms[name] = form

    def builtin(self, name: str) -> Any:
        value = self.interp.builtins.get(name)
        return value if value is not None else _HOST_BUILTINS[name]

    def form(self, name: str) -> _SpecialForm:
        return self.forms[name]


_HOST_BUILTINS: dict[str, Any] = {
    "list": list,
    "dict": dict,
    "tuple": tuple,
    "set": set,
    "frozenset": frozenset,
    "type": type,
}


def _subscript_form(typing: _Typing, form: _SpecialForm, items: tuple[Any, ...]) -> Any:
    name = form._name
    if name == "Annotated":
        if len(items) < 2:
            raise _error(
                "TypeError",
                "Annotated[...] should be used with at least two arguments "
                "(a type and an annotation).",
            )
        return _flatten_annotated(typing, items)
    if name == "Literal":
        return _GenericAlias(form, _literal_params(items), form, typing.interp)
    if name in ("ClassVar", "Final"):
        if len(items) != 1:
            raise _error(
                "TypeError", f"typing.{name} accepts only single type. Got {_tuple_repr(items)}."
            )
        return _GenericAlias(form, _none_to_none_type(items), form, typing.interp)
    if name == "Callable":
        if len(items) != 2:
            raise _error("TypeError", "Callable must be used as Callable[[arg, ...], result].")
        return _GenericAlias(form, _callable_args(items), form, typing.interp)
    builtin = _GENERIC_FORMS[name]
    origin: Any = form if builtin is None else typing.builtin(builtin)
    return _GenericAlias(origin, _none_to_none_type(items), form, typing.interp)


def _tuple_repr(items: tuple[Any, ...]) -> str:
    if len(items) == 1:
        return f"({_class_item_repr(items[0])},)"
    return "(" + ", ".join(_class_item_repr(item) for item in items) + ")"


def _class_item_repr(item: Any) -> str:
    if isinstance(item, SandboxClass | NativeClass | type):
        return repr(item)
    return repr(item)


def _none_to_none_type(items: tuple[Any, ...]) -> tuple[Any, ...]:
    return tuple(type(None) if item is None else item for item in items)


def _callable_args(items: tuple[Any, ...]) -> tuple[Any, ...]:
    params, result = items
    if isinstance(params, list):
        return (*params, result)
    return (params, result)


def _literal_params(items: tuple[Any, ...]) -> tuple[Any, ...]:
    """``Literal``'s values: nested forms flatten, duplicates collapse by value and type."""
    flat: list[Any] = []
    for item in items:
        nested = item.args if isinstance(item, _GenericAlias) and item._is_literal() else (item,)
        for candidate in nested:
            if any(
                candidate is seen or (type(candidate) is type(seen) and _safe_eq(candidate, seen))
                for seen in flat
            ):
                continue
            flat.append(candidate)
    return tuple(flat)


def _flatten_annotated(typing: _Typing, items: tuple[Any, ...]) -> _GenericAlias:
    head = items[0]
    metadata = list(items[1:])
    if isinstance(head, _GenericAlias) and head._is_annotated():
        metadata = [*head.args[1:], *metadata]
        head = head.args[0]
    return _GenericAlias(head, (head, *metadata), typing.form("Annotated"), typing.interp)


def subscript_type(interp: Any, type_object: Any, key: Any) -> Any:
    """``SomeType[key]``: a generic alias for the types the reference parameterizes."""
    if _is_metaclass(type_object):
        return _GenericAlias(
            interp.builtins["type"], key if type(key) is tuple else (key,), interp=interp
        )
    if isinstance(type_object, NativeClass) and type_object.cls is _Union:
        # ``typing.Union[int, str]``: a tuple key supplies the members, anything else is one.
        members = list(key) if type(key) is tuple else [key]
        if not members:
            raise _error("TypeError", "Cannot take a Union of no types.")
        return _union_of(members)
    name = _type_name_of(type_object) or ""
    bare = name.rsplit(".", 1)[-1]
    if (bare in _SUBSCRIPTABLE_BUILTINS and "." not in name) or name in _SUBSCRIPTABLE_NAMES:
        return _GenericAlias(type_object, key if type(key) is tuple else (key,), interp=interp)
    del interp
    raise _error("TypeError", f"type '{bare}' is not subscriptable")


# -- annotations ------------------------------------------------------------

#: How an unresolved name answers while an annotation evaluates.
_RAISE = "raise"
_STRINGIFY = "stringify"
_STRINGIFY_ALL = "stringify_all"


class _AnnotationFrame(Frame):
    """A frame whose names resolve through an annotation's namespaces, not a snippet's."""

    __slots__ = ("ann_globals", "ann_locals", "globals_first", "is_class", "missing", "owner")

    def __init__(
        self,
        interp: Any,
        program: Any,
        globals_ns: dict[str, Any] | None,
        locals_ns: dict[str, Any] | None,
        *,
        globals_first: bool = False,
        missing: str = _RAISE,
        owner: Any = None,
        is_class: bool = False,
    ) -> None:
        module_globals = globals_ns if globals_ns is not None else {}
        super().__init__(
            "<annotations>", program.scope, module_globals, module_globals, None, interp
        )
        self.program = program
        self.ann_globals = globals_ns
        self.ann_locals = locals_ns
        self.globals_first = globals_first
        self.missing = missing
        self.owner = owner
        self.is_class = is_class

    def _search(self) -> tuple[dict[str, Any] | None, ...]:
        if self.globals_first:
            return (self.ann_globals, self.ann_locals)
        return (self.ann_locals, self.ann_globals)

    def _from_globals(self, name: str) -> Any:
        if self.missing == _STRINGIFY_ALL:
            # CPython's ``_StringifierDict``: every name becomes a reference, resolved or not.
            return _ForwardRef(
                name, owner=self.owner, is_class=self.is_class, _node=ast.Name(name, ast.Load())
            )
        for namespace in self._search():
            if namespace is not None and name in namespace:
                return namespace[name]
        builtins = self.interp.builtins
        if name in builtins:
            return builtins[name]
        if self.missing == _RAISE:
            raise self._error("NameError", f"name '{name}' is not defined")
        reference_globals: Any = None if self.missing == _STRINGIFY_ALL else self.ann_globals
        if reference_globals is None:
            reference_globals = _NO_GLOBALS
        return _ForwardRef(
            name,
            owner=self.owner,
            is_class=self.is_class,
            _node=ast.Name(name, ast.Load()),
            _globals=reference_globals,
        )


class _AnnotationSpec:
    """A ``def``'s or class body's annotations, compiled and evaluated on demand.

    ``entries`` keeps declaration order and one entry per name — a name annotated twice keeps
    its first position and its last annotation, as CPython's ``__annotations__`` does.
    """

    __slots__ = (
        "entries",
        "future",
        "globals",
        "interp",
        "is_class",
        "namespace",
        "owner",
        "program",
    )

    def __init__(
        self,
        interp: Any,
        program: Any,
        globals_ns: dict[str, Any],
        namespace: dict[str, Any] | None = None,
        *,
        is_class: bool = False,
        future: bool = False,
    ) -> None:
        self.interp = interp
        self.program = program
        self.globals = globals_ns
        self.namespace = namespace
        self.is_class = is_class
        self.future = future
        self.owner: Any = None
        self.entries: dict[str, tuple[Any, str]] = {}

    def record(self, name: str, node: Any) -> None:
        text = node.get("__text__") if node is not None else None
        self.entries[name] = (node, text if isinstance(text, str) else "")

    def __len__(self) -> int:
        return len(self.entries)

    # -- evaluation
    def _frame(self, missing: str, owner: Any) -> _AnnotationFrame:
        return _AnnotationFrame(
            self.interp,
            self.program,
            self.globals,
            self.namespace,
            globals_first=False,
            missing=missing,
            owner=owner if owner is not None else self.owner,
            is_class=self.is_class,
        )

    def evaluate(self, format: int, owner: Any = None) -> dict[str, Any]:
        """The annotations in ``format``, evaluated in the namespaces they were written in."""
        if self.future:
            # PEP 563 stores the source text, so every format reports the strings; only
            # ``get_type_hints``' second pass evaluates them.
            return {
                name: (text if text else _unparse_node(node))
                for name, (node, text) in self.entries.items()
            }
        if format == STRING:
            return {name: _string_entry(node, text) for name, (node, text) in self.entries.items()}
        result: dict[str, Any] = {}
        for name, (node, text) in self.entries.items():
            result[name] = self._value(node, text, format, owner)
        return result

    def _value(self, node: Any, text: str, format: int, owner: Any) -> Any:
        if not self.future and node is not None:
            return _evaluate(self._frame(_RAISE, owner), node, self)
        return _evaluate_text(self, text, self._frame(_RAISE, owner))

    def value_with_fallback(self, format: int, owner: Any = None) -> dict[str, Any]:
        """FORWARDREF evaluations, falling back to stringified names per annotation."""
        if self.future:
            return self.evaluate(format, owner)
        result: dict[str, Any] = {}
        for name, (node, text) in self.entries.items():
            result[name] = self._value_with_fallback(node, text, owner)
        return result

    def _value_with_fallback(self, node: Any, text: str, owner: Any) -> Any:
        try:
            if not self.future and node is not None:
                return _evaluate(self._frame(_RAISE, owner), node, self)
            return _evaluate_text(self, text, self._frame(_RAISE, owner))
        except MontyExit as exc:
            if not _stringifiable(exc):
                raise
        try:
            if not self.future and node is not None:
                return _evaluate(self._frame(_STRINGIFY, owner), node, self)
            return _evaluate_text(self, text, self._frame(_STRINGIFY, owner))
        except MontyExit as exc:
            if not _stringifiable(exc):
                raise
        if not self.future and node is not None:
            return _evaluate(self._frame(_STRINGIFY_ALL, owner), node, self)
        return _evaluate_text(self, text, self._frame(_STRINGIFY_ALL, owner))


def _string_entry(node: Any, text: str) -> str:
    """One ``STRING``-format annotation: the source text, or a string literal's value."""
    if node is not None and node.kind == "Constant" and isinstance(node["value"], str):
        # ``b: 'Later'`` reports ``Later``: the annotation *is* a string, not a reference to
        # one (``typing.md``'s STRING format is the stringizer's output, not the source).
        return node["value"]
    return text if text else _unparse_node(node)


#: The failures a FORWARDREF evaluation tolerates by stringifying the annotation instead.
_STRINGIFIABLE = frozenset(
    {"AttributeError", "IndexError", "KeyError", "NameError", "TypeError", "UnboundLocalError"}
)


def _stringifiable(exc: MontyExit) -> bool:
    return exc.exc_type in _STRINGIFIABLE


def _unparse_node(node: Any) -> str:
    """The source text of an annotation whose text was not recorded at parse time."""
    text = node.get("__text__") if node is not None else None
    return text if isinstance(text, str) else ""


def _evaluate(frame: _AnnotationFrame, node: Any, spec: _AnnotationSpec) -> Any:
    del spec
    return frame.interp.eval(node, frame)


def _evaluate_text(spec: _AnnotationSpec, text: str, frame: _AnnotationFrame) -> Any:
    """Evaluate one annotation's source text as an expression."""
    tree = _forward_ref_tree(text)
    node = build_ir(tree.body)
    del spec
    return frame.interp.eval(node, frame)


def make_spec(
    interp: Any,
    program: Any,
    globals_ns: dict[str, Any],
    namespace: dict[str, Any] | None = None,
    *,
    is_class: bool = False,
) -> _AnnotationSpec:
    """A fresh spec, with the future-import flag of the feed that is defining it."""
    return _AnnotationSpec(
        interp,
        program,
        globals_ns,
        namespace,
        is_class=is_class,
        future=getattr(interp, "future_annotations", False),
    )


def class_annotations(interp: Any, cls: Any) -> Any:
    """``C.__annotations__``: the stored dict, or a plain evaluation cached on the class."""
    namespace = cls.namespace
    stored = namespace.get("__annotations_cache__")
    if stored is not None:
        return stored
    spec = namespace.get("__annotations__")
    if isinstance(spec, _AnnotationSpec):
        spec.owner = cls
        values = spec.evaluate(VALUE, cls)
        namespace["__annotations_cache__"] = values
        return values
    if isinstance(spec, dict):
        return spec
    annotate = namespace.get("__annotate__")
    if annotate is not None:
        result = _call_annotate(interp, cls, annotate, VALUE, namespace, as_annotations=True)
        namespace["__annotations_cache__"] = result
        return result
    return {}


def function_annotations(interp: Any, function: Any) -> dict[str, Any]:
    """``f.__annotations__``: re-evaluated on every access (``typing.md``)."""
    spec = function.annotations
    if isinstance(spec, _AnnotationSpec):
        return spec.evaluate(VALUE, function)
    del interp
    return {}


def _call_annotate(
    interp: Any,
    owner: Any,
    annotate: Any,
    format: int,
    classdict: dict[str, Any] | None,
    *,
    as_annotations: bool = False,
) -> dict[str, Any]:
    """Run a hand-written ``__annotate__(format)``, as CPython's ``call_annotate_function``.

    ``as_annotations`` is the ``C.__annotations__`` read, whose non-dict answer is the
    ``TypeError`` CPython's ``type.__annotations__`` raises; the hint functions report a
    ``ValueError`` instead.
    """
    del classdict
    if isinstance(annotate, _AnnotationSpec):
        return annotate.evaluate(format, owner)
    result = interp.call(annotate, (format,), {}, None)
    if not isinstance(result, dict):
        if as_annotations:
            raise _error(
                "TypeError", f"__annotate__() must return a dict, not {_display_name(result)}"
            )
        raise _value_error(f"{owner!r}.__annotate__ returned a non-dict")
    return result


# -- get_annotations / get_type_hints ---------------------------------------


class _Scopes:
    """Where a forward reference evaluates: two dicts and which of them comes first."""

    __slots__ = ("globalns", "globals_first", "localns")

    def __init__(
        self,
        globalns: dict[str, Any] | None,
        localns: dict[str, Any] | None,
        globals_first: bool = False,
    ) -> None:
        self.globalns = globalns
        self.localns = localns
        self.globals_first = globals_first


def _owner_globals(owner: Any) -> dict[str, Any] | None:
    """The module namespace an owner evaluates annotations in, when it has one."""
    if isinstance(owner, SandboxFunction):
        annotations = owner.annotations
        if isinstance(annotations, _AnnotationSpec):
            return annotations.globals
    return None


def _module_globals(interp: Any, name: Any) -> dict[str, Any]:
    """The namespace a ``module=`` reference evaluates in; an unknown module is empty."""
    from pymonty.rt.modules import import_module

    if not isinstance(name, str):
        return {}
    try:
        module = import_module(interp, name)
    except MontyExit:
        return {}
    return dict(module.attrs)


def _format_code(value: Any) -> int | None:
    """The ``Format`` member an int, bool or integral float names; ``None`` otherwise."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _parse_format(value: Any, *, none_is_value: bool) -> int:
    code = _format_code(value)
    if value is None and none_is_value:
        return VALUE
    if code == VALUE:
        return VALUE
    if code == VALUE_WITH_FAKE_GLOBALS:
        raise _value_error("The VALUE_WITH_FAKE_GLOBALS format is for internal use only")
    if code == FORWARDREF:
        return FORWARDREF
    if code == STRING:
        return STRING
    raise _value_error(f"Unsupported format {value!r}")


def _value_error(message: str) -> MontyExit:
    return _error("ValueError", message)


def _forward_module_globals(interp: Any, module: Any) -> Any:
    """The globals a ``ForwardRef(..., module=...)`` evaluates against, or ``None``.

    A module the sandbox implements is built on the spot, so a native module resolves before it is
    imported; a module from a file must already be imported, and a host module is never found —
    which is what ``annotationlib.md`` documents.
    """
    if not isinstance(module, str) or not module:
        return None
    from pymonty.rt.modules import available, import_module

    store = getattr(interp, "host_modules", None)
    files = {} if store is None else store.file_modules
    loaded = interp._modules.get(module) or files.get(module)
    if loaded is not None:
        return getattr(loaded, "attrs", None)
    if module not in available():
        # A module from a file or from the host is found only once it is imported.
        return None
    try:
        built = import_module(interp, module)
    except MontyExit:
        return None
    return getattr(built, "attrs", None)


def _namespace(value: Any, function: str, param: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    raise _error("TypeError", f"{function}() {param} must be a dict, not {_display_name(value)}")


class _NoAnnotations:
    """The classification of an object whose hints are not reachable here."""


def _hint_source(interp: Any, obj: Any) -> tuple[str, Any]:
    """Classify ``obj``: ``("function"|"class"|"empty"|"host"|"none", value)``."""
    current = obj
    while True:
        if isinstance(current, SandboxFunction):
            return ("function", current)
        if isinstance(current, SandboxClass):
            return ("class", current)
        if isinstance(current, BoundMethod):
            current = current.func
            continue
        wrapped = _wrapped_of(interp, current)
        if wrapped is not None:
            current = wrapped
            continue
        if isinstance(current, HostFunction) or _host_module_function(current):
            # A callable the embedder passed in through ``external_lookup`` or read off a host
            # module: its annotations live on the host, so the host evaluates them.
            return ("host", current)
        if isinstance(current, NativeClass) and _host_class_of(interp, current) is not None:
            # ``type(host_instance)``: the sandbox class object stands for a host class.
            return ("host_class", current)
        if isinstance(current, SandboxModule | NativeClass | NativeFunction):
            return ("empty", current)
        if _is_callable(interp, current):
            return ("empty", current)
        return ("none", current)


def _wrapped_of(interp: Any, value: Any) -> Any:
    cls = getattr(type(value), "__name__", "")
    if cls != "_lru_cache_wrapper":
        return None
    try:
        return interp.getattr(value, "__wrapped__")
    except MontyExit:
        return None


def _is_callable(interp: Any, value: Any) -> bool:
    if isinstance(value, SandboxInstance):
        found, _ = value.cls.lookup("__call__")
        return found
    return isinstance(value, SandboxFunction | NativeClass | type) or callable(value)


def get_type_hints(
    obj: Any,
    globalns: Any = None,
    localns: Any = None,
    include_extras: Any = False,
    *,
    format: Any = None,
) -> dict[str, Any]:
    """``typing.get_type_hints``: evaluate the annotations and resolve forward references."""
    interp = _active()
    kind, target = _hint_source(interp, obj)
    if kind == "class" and _class_attr_truthy(interp, target, "__no_type_check__"):
        return {}
    code = _parse_format(format, none_is_value=True)
    globals_ns = _namespace(globalns, "get_type_hints", "globalns")
    locals_ns = _namespace(localns, "get_type_hints", "localns")
    return _collect(
        interp,
        obj,
        kind,
        target,
        _HintsRequest(code, globals_ns, locals_ns, bool(include_extras), "type_hints"),
    )


def get_annotations(
    obj: Any,
    *,
    globals: Any = None,
    locals: Any = None,
    eval_str: Any = False,
    format: Any = VALUE,
) -> dict[str, Any]:
    """``annotationlib.get_annotations``: the annotations as written, unresolved."""
    interp = _active()
    eval_strings = bool(_truthy(interp, eval_str))
    if eval_strings and _format_code(format) != VALUE:
        raise _value_error("eval_str=True is only supported with format=Format.VALUE")
    code = _parse_format(format, none_is_value=False)
    globals_ns = _namespace(globals, "get_annotations", "globals")
    locals_ns = _namespace(locals, "get_annotations", "locals")
    kind, target = _hint_source(interp, obj)
    task = "annotations_eval_str" if eval_strings else "annotations"
    return _collect(
        interp, obj, kind, target, _HintsRequest(code, globals_ns, locals_ns, True, task)
    )


class _HintsRequest:
    __slots__ = ("code", "globalns", "include_extras", "localns", "task")

    def __init__(
        self,
        code: int,
        globalns: dict[str, Any] | None,
        localns: dict[str, Any] | None,
        include_extras: bool,
        task: str,
    ) -> None:
        self.code = code
        self.globalns = globalns
        self.localns = localns
        self.include_extras = include_extras
        self.task = task


def _truthy(interp: Any, value: Any) -> bool:
    from pymonty.rt import ops

    return ops.truth(interp, value)


def _class_attr_truthy(interp: Any, cls: Any, name: str) -> bool:
    found, value = cls.lookup(name)
    if not found:
        return False
    return ops_truth(interp, value)


def ops_truth(interp: Any, value: Any) -> bool:
    from pymonty.rt import ops

    return ops.truth(interp, value)


#: The host types whose annotation spells a snippet-known builtin, by their builtin name.
_HOST_HINT_TYPES = {
    int: "int",
    float: "float",
    complex: "complex",
    str: "str",
    bytes: "bytes",
    bytearray: "bytearray",
    bool: "bool",
    list: "list",
    tuple: "tuple",
    dict: "dict",
    set: "set",
    frozenset: "frozenset",
    range: "range",
    slice: "slice",
}


def _host_hints(interp: Any, target: Any, request: _HintsRequest) -> dict[str, Any]:
    """A host callable's hints, evaluated and converted on the host side.

    The embedder owns the function, so its annotations resolve against the host's globals. The
    proxy resolves its name again, as a call does; the entry it names must still be callable.
    """
    func = _host_callable(interp, target)
    if not callable(func):
        raise _error("NameError", f"name '{target.name}' is not defined")
    interp.note_host_interaction()
    return _host_annotations(interp, func, request)


def _host_module_function(value: Any) -> bool:
    """A function attribute read off a host module (``tools.add_ints``), not a port module's."""
    from pymonty.rt.hostmodules import ModuleAttribute

    return isinstance(value, ModuleFunction) and isinstance(value.func, ModuleAttribute)


def _host_callable(interp: Any, target: Any) -> Any:
    """The host callable a snippet's proxy stands for: a lookup entry or a module attribute."""
    from pymonty.rt.hostmodules import ModuleAttribute

    body = target.func
    if isinstance(body, ModuleAttribute):
        try:
            return body.store.attribute(body.path, body.name)
        except KeyError:
            raise _error(
                "AttributeError", f"module '{body.path}' has no attribute '{body.name}'"
            ) from None
    lookup = interp.external_lookup or {}
    return lookup.get(target.name)


def _host_annotations(interp: Any, host_object: Any, request: _HintsRequest) -> dict[str, Any]:
    """``typing.get_type_hints`` on the host object, converted for the snippet."""
    import typing as host_typing

    try:
        hints = host_typing.get_type_hints(host_object, include_extras=request.include_extras)
    except NameError as exc:
        raise _error("NameError", str(exc)) from None
    except TypeError as exc:
        raise _error("TypeError", str(exc)) from None
    return {name: _host_hint(interp, value) for name, value in hints.items()}


def _host_class_of(interp: Any, native: Any) -> Any:
    """The host class a sandbox class object stands for, or ``None`` for a sandbox class."""
    store = getattr(interp, "host_objects", None)
    if store is None:
        return None
    state = store.class_by_name(native.name)
    if state is None or state.native is not native:
        return None
    return state.hclass


def _host_hint(interp: Any, value: Any) -> Any:
    """One host annotation value, as the snippet knows the same type."""
    if value is None or value is type(None):
        # ``get_type_hints`` reports a bare ``None`` annotation as ``NoneType``.
        return type(None)
    if isinstance(value, type):
        builtin = _HOST_HINT_TYPES.get(value)
        if builtin is not None:
            return interp.builtins[builtin]
        if value is object:
            return interp.object_class
        if value is type:
            return interp.builtins["type"]
    raise _error("TypeError", f"Cannot convert annotation {value!r} to a Monty value")


def _collect(
    interp: Any, obj: Any, kind: str, target: Any, request: _HintsRequest
) -> dict[str, Any]:
    if kind == "empty":
        return {}
    if kind == "host_class":
        if request.code == STRING:
            name = (
                "get_annotations" if request.task.startswith("annotations") else "get_type_hints"
            )
            raise _error(
                "NotImplementedError",
                f"{name}() format=Format.STRING is not supported for host functions and classes",
            )
        if request.task == "type_hints":
            host_class = _host_class_of(interp, target)
            if host_class is None:  # pragma: no cover - the classification found it
                return {}
            return _host_annotations(interp, host_class, request)
        raise _error("NotImplementedError", f"{request.task} for a host class is not supported")
    if kind == "host":
        if request.code == STRING:
            name = (
                "get_annotations" if request.task.startswith("annotations") else "get_type_hints"
            )
            raise _error(
                "NotImplementedError",
                f"{name}() format=Format.STRING is not supported for host functions and classes",
            )
        if request.task == "type_hints":
            return _host_hints(interp, target, request)
        raise _error("NotImplementedError", f"{request.task} for a host function is not supported")
    if kind == "none":
        raise _error("TypeError", f"{obj!r} does not have annotations")
    spec: _AnnotationSpec | None = None
    scopes: _Scopes
    if kind == "function":
        annotations = target.annotations
        if not isinstance(annotations, _AnnotationSpec):
            return {}
        spec = annotations
        spec.owner = target
        scopes = _Scopes(
            spec.globals if request.globalns is None else request.globalns, request.localns
        )
    else:
        namespace = target.namespace
        stored = namespace.get("__annotations__")
        annotate = namespace.get("__annotate__")
        if "__annotations__" in namespace and not isinstance(stored, _AnnotationSpec | dict):
            # CPython's ``annotationlib`` rejects a binding that is neither a dict nor unset.
            raise _value_error(f"{target!r}.__annotations__ is neither a dict nor None")
        classdict = dict(namespace)
        if isinstance(stored, _AnnotationSpec):
            spec = stored
            spec.owner = target
        elif isinstance(stored, dict) or annotate is not None:
            spec = None
        else:
            return {}
        if request.task == "type_hints":
            if request.globalns is None and request.localns is None:
                scopes = _Scopes(spec.globals if spec is not None else None, classdict, True)
            else:
                scopes = _Scopes(request.globalns, request.localns or classdict)
        else:
            scopes = _Scopes(request.globalns, request.localns or classdict)
    if spec is not None:
        values = _spec_values(spec, request)
    else:
        values = _stored_values(interp, target, request, scopes)
    return _resolve_hints(interp, values, scopes, request, kind == "class", target)


def _spec_values(spec: _AnnotationSpec, request: _HintsRequest) -> dict[str, Any]:
    if request.code == VALUE:
        return spec.evaluate(VALUE, spec.owner)
    if request.code == FORWARDREF:
        return spec.value_with_fallback(FORWARDREF, spec.owner)
    if request.code == STRING:
        return spec.evaluate(STRING, spec.owner)
    return spec.evaluate(VALUE, spec.owner)


def _stored_values(
    interp: Any, owner: Any, request: _HintsRequest, scopes: _Scopes
) -> dict[str, Any]:
    """A hand-written ``__annotate__`` or a namespace handed to ``type()``."""
    if isinstance(owner, SandboxClass):
        namespace = owner.namespace
        annotate = namespace.get("__annotate__")
        stored = namespace.get("__annotations__")
        classdict = dict(namespace)
        if request.code == STRING:
            if annotate is None:
                values = stored if isinstance(stored, dict) else {}
            else:
                try:
                    values = _call_annotate(interp, owner, annotate, STRING, classdict)
                except MontyExit as exc:
                    if not isinstance(exc.value, NotImplementedError):
                        raise
                    values = _call_annotate(interp, owner, annotate, VALUE, classdict)
            if not isinstance(values, dict):
                raise _value_error(f"{owner!r}.__annotate__ returned a non-dict")
            return {name: _string_of(value) for name, value in values.items()}
        if stored is not None:
            values = stored
        elif annotate is not None:
            if request.code == FORWARDREF:
                values = _forwardref_stored(interp, owner, annotate, classdict)
            else:
                values = _call_annotate(interp, owner, annotate, request.code, classdict)
                if request.code == VALUE and request.task == "type_hints":
                    namespace["__annotations_cache__"] = values
        else:
            return {}
        if not isinstance(values, dict):
            raise _value_error(f"{owner!r}.__annotate__ returned a non-dict")
        return dict(values)
    return {}


def _forwardref_stored(
    interp: Any, owner: Any, annotate: Any, classdict: dict[str, Any]
) -> dict[str, Any]:
    try:
        return _call_annotate(interp, owner, annotate, FORWARDREF, classdict)
    except MontyExit as exc:
        if not isinstance(exc.value, NotImplementedError):
            raise
        return _call_annotate(interp, owner, annotate, VALUE, classdict)


def _string_of(value: Any) -> str:
    """``STRING`` format's value: a reference's text, ``...``, or a ``type_repr``."""
    if isinstance(value, _ForwardRef):
        return value.__forward_arg__
    if value is ...:
        return "..."
    if isinstance(value, str):
        return value
    return type_repr(value)


def _resolve_hints(
    interp: Any,
    values: dict[str, Any],
    scopes: _Scopes,
    request: _HintsRequest,
    is_class: bool,
    owner: Any,
) -> dict[str, Any]:
    """The second pass: resolve forward references and report ``None`` as ``NoneType``."""
    if request.task == "annotations" or request.code == STRING:
        # ``STRING`` reports the source text: nothing is resolved.
        return dict(values)
    if request.task == "annotations_eval_str":
        return {
            name: (_eval_str(interp, value, scopes) if isinstance(value, str) else value)
            for name, value in values.items()
        }
    return {
        name: _resolve_value(interp, value, scopes, request, is_class, owner, (), top=True)
        for name, value in values.items()
    }


def _eval_str(interp: Any, text: str, scopes: _Scopes) -> Any:
    frame = _AnnotationFrame(
        interp,
        _program_of(interp),
        scopes.globalns,
        scopes.localns,
        globals_first=scopes.globals_first,
    )
    return _evaluate_text_plain(text, frame)


def _program_of(interp: Any) -> Any:
    program = getattr(interp, "program", None)
    if program is None:  # pragma: no cover - a session always has a program while running
        from pymonty.parser.ir import Node, Program

        module = Node("Module", {"body": []}, 1, 0, 1, 0)
        return Program("", "<string>", module)
    return program


def _evaluate_text_plain(text: str, frame: _AnnotationFrame) -> Any:
    tree = _forward_ref_tree(text)
    return frame.interp.eval(build_ir(tree.body), frame)


def _forward_ref_tree(text: str) -> ast.Expression:
    """Parse a forward reference, refusing what CPython's ``compile`` refuses."""
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        raise _error(
            "SyntaxError", f"Forward reference must be an expression -- got {text!r}"
        ) from None
    if any(isinstance(node, ast.Await) for node in ast.walk(tree)):
        # ``await x`` parses but only compiles inside an async function.
        raise _error("SyntaxError", f"Forward reference must be an expression -- got {text!r}")
    return tree


def _resolve_value(
    interp: Any,
    value: Any,
    scopes: _Scopes,
    request: _HintsRequest,
    is_class: bool,
    owner: Any,
    seen: tuple[str, ...],
    *,
    top: bool = False,
    follow_text: bool = True,
) -> Any:
    """CPython's ``_eval_type``: follow references, then resolve an alias's arguments."""
    if isinstance(value, str):
        value = _ForwardRef(value, is_argument=not is_class, is_class=is_class)
    while isinstance(value, _ForwardRef):
        text = value.__forward_arg__
        if text in seen:
            break
        if request.code == FORWARDREF:
            try:
                evaluated = _eval_text_scoped(interp, text, scopes, _STRINGIFY, owner, value)
            except MontyExit as exc:
                if isinstance(exc.value, SyntaxError):
                    raise
                break
            if isinstance(evaluated, _ForwardRef):
                # A bare name that is still unresolved keeps the reference it came from; a
                # composed expression keeps the reference the evaluation produced.
                if not text.isidentifier():
                    value = evaluated
                break
        else:
            evaluated = _eval_text_scoped(interp, text, scopes, _RAISE, owner, value)
        seen = (*seen, text)
        if isinstance(evaluated, str):
            if not follow_text:
                # ``annotationlib.ForwardRef.evaluate`` hands resolved text back as it is;
                # ``typing`` treats it as another reference and keeps following it.
                return evaluated
            evaluated = _ForwardRef(
                evaluated,
                module=value.__forward_module__,
                owner=owner,
                is_argument=value.__forward_is_argument__,
                is_class=value.__forward_is_class__,
            )
        value = evaluated
    if isinstance(value, _GenericAlias):
        if value._is_literal():
            # A ``Literal`` holds values, not types: its strings stay strings.
            return value
        if value._is_annotated():
            head = _resolve_value(interp, value.args[0], scopes, request, is_class, owner, seen)
            if not request.include_extras:
                return head
            return _GenericAlias(head, (head, *value.args[1:]), value.form, interp)
        args = tuple(
            _resolve_arg(interp, arg, scopes, request, is_class, owner, seen) for arg in value.args
        )
        return _alias_with(value, args, request.include_extras, interp)
    if isinstance(value, _Union):
        members = [
            _resolve_arg(interp, arg, scopes, request, is_class, owner, seen) for arg in value.args
        ]
        return _union_of(members)
    if value is None and top:
        # ``get_type_hints`` reports a bare ``None`` annotation as ``NoneType``; inside an
        # alias the ``None`` argument stays as written.
        return type(None)
    return value


def _resolve_arg(
    interp: Any,
    arg: Any,
    scopes: _Scopes,
    request: _HintsRequest,
    is_class: bool,
    owner: Any,
    seen: tuple[str, ...],
) -> Any:
    """An alias or union argument: its strings make plain references, with no owner."""
    if isinstance(arg, str):
        arg = _ForwardRef(arg)
    return _resolve_value(interp, arg, scopes, request, is_class, owner, seen)


def _eval_text_scoped(
    interp: Any, text: str, scopes: _Scopes, missing: str, owner: Any, reference: _ForwardRef
) -> Any:
    frame = _AnnotationFrame(
        interp,
        _program_of(interp),
        scopes.globalns,
        scopes.localns,
        globals_first=scopes.globals_first,
        missing=missing,
        owner=owner,
        is_class=reference.__forward_is_class__,
    )
    return _evaluate_text_plain(text, frame)


def _alias_with(
    alias: _GenericAlias, args: tuple[Any, ...], include_extras: bool, interp: Any = None
) -> Any:
    """An alias rebuilt from resolved arguments; ``Annotated`` strips unless asked to keep."""
    if interp is None:
        interp = alias.interp
    if alias._is_annotated():
        if include_extras:
            return _GenericAlias(alias.origin, args, alias.form, interp)
        return args[0]
    if alias.args == args:
        return alias
    return _GenericAlias(alias.origin, args, alias.form, interp)


# -- the session's typing module -------------------------------------------


def build_typing(interp: Any) -> dict[str, Any]:
    """``typing``'s attributes, as the reference's ``modules/typing.rs`` defines them."""
    typing = _Typing(interp)
    interp.typing = typing
    attrs: dict[str, Any] = {
        "TYPE_CHECKING": False,
        "Union": _Union,
        "ForwardRef": _ForwardRef,
        "TypeVar": _TypeVarForm,
        "cast": cast,
        "assert_type": assert_type,
        "assert_never": assert_never,
        "get_type_hints": get_type_hints,
    }
    attrs.update(typing.forms)
    return attrs


def build_annotationlib(interp: Any) -> dict[str, Any]:
    """``annotationlib``: ``Format``, ``ForwardRef`` and ``get_annotations``."""
    return {"Format": _Format, "ForwardRef": _ForwardRef, "get_annotations": get_annotations}


class _Format:
    """``annotationlib.Format``: the members as plain ints, so ``format=4`` agrees."""

    VALUE = VALUE
    VALUE_WITH_FAKE_GLOBALS = VALUE_WITH_FAKE_GLOBALS
    FORWARDREF = FORWARDREF
    STRING = STRING
    __module__ = "annotationlib"
    __doc__ = None


# -- the module functions ---------------------------------------------------


def cast(typ: Any, val: Any) -> Any:
    """``typing.cast``: a no-op at runtime, so the value passes through unchanged."""
    del typ
    return val


def assert_type(val: Any, typ: Any, /) -> Any:
    """``typing.assert_type``: only a static checker looks at ``typ``."""
    del typ
    return val


def assert_never(arg: Any, /) -> Any:
    """``typing.assert_never``: always raises, quoting a bounded ``repr``."""
    text = repr(arg)
    shown = text[:100] + "..." if len(text) > 100 else text
    raise _error("AssertionError", f"Expected code to be unreachable, but got: {shown}")


def _active() -> Any:
    """The interpreter whose module function is running.

    ``typing``'s module functions are shared host callables, so the session they were built for
    is found through the call stack the interpreter installs while a native call runs.
    """
    from pymonty.rt.interpreter import current_interpreter

    return current_interpreter()


#: ``types.GenericAlias`` and ``types.UnionType``: the one wrapper each host type gets, for the
#: whole process, so ``type(list[int]) is types.GenericAlias`` holds in every session and a
#: union's ``__origin__`` answers without being told which session is asking. Neither carries an
#: ``interp``: they are the port's own value classes, never a class a module builder resolves
#: through. A union type's ``__name__`` is ``Union``, as CPython 3.14 reports it once
#: ``typing.Union is types.UnionType``, and ``typing__union.py`` pins both that and the
#: ``typing.Union`` repr.
GENERIC_ALIAS_TYPE = NativeClass("GenericAlias", _GenericAlias, "types.GenericAlias")
UNION_TYPE = NativeClass("Union", _Union, "typing.Union")


def generic_alias_type() -> Any:
    """``types.GenericAlias``, the type of both ``list[int]`` and ``typing.List[int]``."""
    return GENERIC_ALIAS_TYPE


def union_type() -> Any:
    """``types.UnionType``, which is also ``typing.Union`` and the type of ``int | None``."""
    return UNION_TYPE


def register_types(interp: Any) -> None:
    """Name the typing value types for a session, whether or not ``typing`` was imported.

    The alias and union types are the process-wide wrappers above, so a session's
    ``type(list[int])`` is the very object ``types.GenericAlias`` binds (``VTX-93``).
    """
    for name, display, cls in (
        ("_SpecialForm", "typing._SpecialForm", _SpecialForm),
        ("_AnyMeta", "typing._AnyMeta", _AnyMeta),
        ("_CallableType", "typing._CallableType", _CallableType),
        ("TypeVar", "typing.TypeVar", _TypeVarForm),
        ("ForwardRef", "typing.ForwardRef", _ForwardRef),
        ("_AnnotationSpec", "typing._AnnotationSpec", _AnnotationSpec),
    ):
        if cls in interp.native_classes:
            continue
        interp.native_classes[cls] = NativeClass(name, cls, display, interp)
    interp.native_classes[_GenericAlias] = GENERIC_ALIAS_TYPE
    interp.native_classes[_Union] = UNION_TYPE
