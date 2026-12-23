"""The evaluator: a suspending tree-walker over the tuple AST.

Every ``eval``/``exec`` method is a generator so that ``await`` can suspend a run without
blocking the host: when a snippet awaits a host coroutine the evaluator yields it, the driver
awaits it on the caller's event loop and sends the result back in.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Generator, Iterable
from typing import Any, cast

from sandbox.errors import Raised, SandboxLimitError, SandboxRuntimeError, SandboxTimeout

MAX_DEPTH = 120


class BreakSignal(Exception):
    pass


class ContinueSignal(Exception):
    pass


class Yielded:
    """A value a guest generator produced, travelling up to whoever resumed it."""

    __slots__ = ("value",)

    def __init__(self, value: object) -> None:
        self.value = value


class ReturnSignal(Exception):
    def __init__(self, value: object) -> None:
        self.value = value


#: A request that asks the driver to let the host's event loop run one turn. The
#: interpreter is single-threaded, so a program that only computes would hold the loop
#: until it finished: no keystroke, no repaint, no stop. Breathing every few thousand
#: statements costs a context switch and keeps the host alive.
BREATH_STEPS = 4096
BREATH = object()


class Env:
    __slots__ = ("comp", "globals", "nonlocals", "parent", "vars")

    def __init__(self, parent: Env | None = None, comp: bool = False) -> None:
        self.vars: dict[str, object] = {}
        self.parent = parent
        self.comp = comp
        self.globals: set[str] = set()
        self.nonlocals: set[str] = set()

    def find(self, name: str) -> Env | None:
        env: Env | None = self
        while env is not None:
            if name in env.vars:
                return env
            env = env.parent
        return None

    def get(self, name: str) -> object:
        env = self.find(name)
        if env is None:
            raise Raised("NameError", f"name '{name}' is not defined")
        return env.vars[name]

    def module(self) -> Env:
        """The outermost environment: the one a `global` declaration writes to."""
        env = self
        while env.parent is not None:
            env = env.parent
        return env

    def set(self, name: str, value: object) -> None:
        if name in self.globals:
            self.module().vars[name] = value
            return
        if name in self.nonlocals:
            env = self.parent
            while env is not None:
                if not env.comp and env.parent is not None:
                    env.vars[name] = value
                    return
                env = env.parent
            self.module().vars[name] = value
            return
        env = self.find(name)
        (env if env is not None else self).vars[name] = value

    def enclosing(self) -> Env:
        """The nearest environment outside a comprehension, where := binds."""
        env = self
        while env.comp and env.parent is not None:
            env = env.parent
        return env


class Function:
    __slots__ = (
        "body",
        "closure",
        "defaults",
        "interp",
        "is_async",
        "is_generator",
        "kwarg",
        "kwonly",
        "name",
        "owner",
        "params",
        "vararg",
    )

    def __init__(self, name, params, vararg, kwonly, kwarg, body, closure, is_async, interp):
        self.name = name
        self.params = params
        self.vararg = vararg
        self.kwonly = kwonly
        self.kwarg = kwarg
        self.body = body
        self.closure = closure
        self.is_async = is_async
        self.interp = interp
        self.defaults: dict[str, object] = {}
        self.owner: Class | None = None
        self.is_generator = False

    def bind(self, args: list, kwargs: dict[str, object]) -> Env:
        env = Env(self.closure)
        params = self.params
        if len(args) > len(params) and self.vararg is None:
            raise Raised(
                "TypeError",
                f"{self.name}() takes {len(params)} positional arguments "
                f"but {len(args)} were given",
            )
        for index, (param, default) in enumerate(params):
            if index < len(args):
                env.vars[param] = args[index]
            elif param in kwargs:
                env.vars[param] = kwargs.pop(param)
            elif default is not None:
                env.vars[param] = self.defaults.get(param)
            else:
                raise Raised("TypeError", f"{self.name}() missing required argument: '{param}'")
        if self.vararg is not None:
            env.vars[self.vararg[0]] = tuple(args[len(params) :])
        for param, default in self.kwonly:
            if param in kwargs:
                env.vars[param] = kwargs.pop(param)
            elif default is not None:
                env.vars[param] = self.defaults.get(param)
            else:
                raise Raised(
                    "TypeError", f"{self.name}() missing required keyword argument: '{param}'"
                )
        if self.kwarg is not None:
            env.vars[self.kwarg[0]] = kwargs
        elif kwargs:
            name = next(iter(kwargs))
            raise Raised("TypeError", f"{self.name}() got an unexpected keyword argument '{name}'")
        return env

    def __repr__(self) -> str:
        return f"<function {self.name}>"


class Class:
    __slots__ = ("attrs", "bases", "mro", "name")

    def __init__(self, name: str, bases: list[Class], attrs: dict[str, object]) -> None:
        self.name = name
        self.bases = bases
        self.attrs = attrs
        self.mro = self._build_mro()

    def _build_mro(self) -> list[Class]:
        order: list[Class] = [self]
        for base in self.bases:
            for klass in base.mro:
                if klass not in order:
                    order.append(klass)
        return order

    def lookup(self, name: str) -> object | None:
        for klass in self.mro:
            if name in klass.attrs:
                return klass.attrs[name]
        return None

    def __repr__(self) -> str:
        return f"<class '{self.name}'>"


class Instance:
    __slots__ = ("attrs", "cls")

    def __init__(self, cls: Class) -> None:
        self.cls = cls
        self.attrs: dict[str, object] = {}

    def __repr__(self) -> str:
        return f"<{self.cls.name} object>"


class BoundMethod:
    __slots__ = ("func", "self_obj")

    def __init__(self, func: Any, self_obj: object) -> None:
        self.func = func
        self.self_obj = self_obj


class SuperProxy:
    __slots__ = ("cls", "obj", "start")

    def __init__(self, start: int, obj: object, cls: Class) -> None:
        self.start = start
        self.obj = obj
        self.cls = cls

    def lookup(self, name: str) -> object | None:
        for klass in self.cls.mro[self.start :]:
            if name in klass.attrs:
                return klass.attrs[name]
        return None


class Module:
    __slots__ = ("attrs", "name")

    def __init__(self, name: str, attrs: dict[str, object]) -> None:
        self.name = name
        self.attrs = attrs

    def __repr__(self) -> str:
        return f"<module '{self.name}'>"


class TypeOf:
    __slots__ = ("name",)

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return f"<class '{self.name}'>"


class GuestGenerator:
    """A guest generator or async generator function's suspended body.

    The function body runs on this interpreter's own generator chain, so resuming it is a
    `yield from` rather than a thread or a coroutine: a tool awaited inside a generator
    still suspends the whole program through the same driver.
    """

    __slots__ = ("args", "body", "done", "func", "is_async", "kwargs", "started")

    def __init__(self, func: Function, args: list, kwargs: dict, is_async: bool = False) -> None:
        self.func = func
        self.args = args
        self.kwargs = kwargs
        self.body = None
        self.started = False
        self.done = False
        self.is_async = is_async

    def __repr__(self) -> str:
        kind = "async_generator" if self.is_async else "generator"
        return f"<{kind} object {self.func.name}>"


class SnipGroup:
    """An exception group, as `raise ExceptionGroup(...)` and `except*` need it."""

    __slots__ = ("exceptions", "message", "name")

    def __init__(self, name: str, message: str, exceptions: tuple) -> None:
        self.name = name
        self.message = message
        self.exceptions = exceptions

    def __repr__(self) -> str:
        return f"{self.name}({self.message!r}, {list(self.exceptions)!r})"


class StaticMethod:
    __slots__ = ("fn",)

    def __init__(self, fn: object) -> None:
        self.fn = fn


class ClassMethod:
    __slots__ = ("fn",)

    def __init__(self, fn: object) -> None:
        self.fn = fn


class Property:
    __slots__ = ("get",)

    def __init__(self, get: object) -> None:
        self.get = get


class BuiltinType(TypeOf):
    """A builtin that is both callable and usable as the second argument of isinstance."""

    __slots__ = ("fn",)

    def __init__(self, name: str, fn) -> None:
        super().__init__(name)
        self.fn = fn


class Pending:
    """A host coroutine that may only be consumed with ``await``."""

    __slots__ = ("awaitable",)

    def __init__(self, awaitable) -> None:
        self.awaitable = awaitable


class Coroutine:
    """A sandbox ``async def`` call awaiting execution."""

    __slots__ = ("args", "func", "kwargs")

    def __init__(self, func: Function, args: list, kwargs: dict[str, object]) -> None:
        self.func = func
        self.args = args
        self.kwargs = kwargs


class AsyncStep:
    """An awaitable over one step of the interpreter's own generator chain."""

    __slots__ = ("make",)

    def __init__(self, make) -> None:
        self.make = make

    def __repr__(self) -> str:
        return "<awaitable>"


class ExcClass:
    __slots__ = ("name", "parents")

    def __init__(self, name: str, parents: tuple[str, ...]) -> None:
        self.name = name
        self.parents = parents

    def is_a(self, name: str) -> bool:
        return self.name == name or name in self.parents

    def __repr__(self) -> str:
        return f"<class '{self.name}'>"


class SnipException:
    __slots__ = ("args", "cls", "message")

    def __init__(self, cls: ExcClass, message: str, args: tuple = ()) -> None:
        self.cls = cls
        self.message = message
        self.args = args


_EXC_CLASSES: dict[str, ExcClass] = {}

EXC_TREE: dict[str, tuple[str, ...]] = {
    "Exception": ("BaseException",),
    "BaseException": (),
    "ExceptionGroup": ("Exception",),
    "BaseExceptionGroup": ("BaseException",),
    "SystemExit": ("BaseException",),
    "KeyboardInterrupt": ("BaseException",),
    "StopIteration": ("Exception",),
    "ArithmeticError": ("Exception",),
    "FloatingPointError": ("ArithmeticError",),
    "OverflowError": ("ArithmeticError",),
    "ZeroDivisionError": ("ArithmeticError",),
    "LookupError": ("Exception",),
    "IndexError": ("LookupError",),
    "KeyError": ("LookupError",),
    "NameError": ("Exception",),
    "UnboundLocalError": ("NameError",),
    "AttributeError": ("Exception",),
    "TypeError": ("Exception",),
    "ValueError": ("Exception",),
    "AssertionError": ("Exception",),
    "RuntimeError": ("Exception",),
    "RecursionError": ("RuntimeError",),
    "NotImplementedError": ("RuntimeError",),
    "TimeoutError": ("OSError",),
    "ImportError": ("Exception",),
    "ModuleNotFoundError": ("ImportError",),
    "OSError": ("Exception",),
    "PermissionError": ("OSError",),
    "FileNotFoundError": ("OSError",),
    "MemoryError": ("Exception",),
    "StopAsyncIteration": ("Exception",),
}

_COMPARE_DUNDERS = {
    "==": "__eq__",
    "!=": "__ne__",
    "<": "__lt__",
    "<=": "__le__",
    ">": "__gt__",
    ">=": "__ge__",
}
_MATH_ERRORS = {
    ZeroDivisionError: ("ZeroDivisionError", "division by zero"),
    OverflowError: ("OverflowError", "numeric result out of range"),
    RecursionError: ("RecursionError", "maximum recursion depth exceeded"),
}
_MISSING = object()


class Interpreter:
    """One evaluation: state that a single run owns."""

    def __init__(self, sandbox) -> None:
        self.sandbox = sandbox
        self.steps = 0
        self.deadline = 0.0
        self.depth = 0
        self.tool_calls = 0
        self.output: list[str] = []
        self.output_bytes = 0
        self.tools = sandbox.tools
        self.builtins = sandbox.builtin_table(self)
        self.method_stack: list[tuple[Class, object]] = []
        self.last_value: object = None
        #: Steps at which to breathe again, and the depth of a synchronous drive
        #: (``eval_now``/``drive_once``) that cannot carry a breath to the driver.
        self.next_breath = BREATH_STEPS
        self.inline = 0

    # -- driver -----------------------------------------------------------
    def run(self, body: list[tuple], env: Env) -> Generator[object, None, Any]:
        return self.exec_block(body, env)

    # -- helpers ----------------------------------------------------------
    def tick(self) -> None:
        self.steps += 1
        if self.steps & 1023 == 0:
            if self.sandbox.abort:
                raise SandboxRuntimeError("KeyboardInterrupt", "stopped by the host")
            if self.steps > self.sandbox.limits.max_steps:
                raise SandboxLimitError(
                    "RuntimeError", f"step budget exhausted ({self.sandbox.limits.max_steps})"
                )
            if self.deadline and time.monotonic() > self.deadline:
                raise SandboxTimeout(
                    "TimeoutError", f"run exceeded {self.sandbox.limits.seconds:g}s"
                )

    def eval_now(self, node: tuple, env: Env) -> object:
        """Evaluate a definition-time expression (a default, a decorator argument)."""
        gen = self.eval(node, env)
        self.inline += 1
        try:
            return next(gen)
        except StopIteration as stop:
            return stop.value
        finally:
            self.inline -= 1
            gen.close()

    def translate(self, exc: BaseException) -> Raised:
        for python_type, (kind, fallback) in _MATH_ERRORS.items():
            if isinstance(exc, python_type):
                return Raised(kind, str(exc) or fallback)
        if isinstance(exc, RecursionError):
            return Raised("RecursionError", "maximum recursion depth exceeded")
        return Raised(type(exc).__name__, str(exc))

    # -- statements -------------------------------------------------------
    def exec_block(self, body: list[tuple], env: Env):
        for statement in body:
            if not self.inline and self.steps >= self.next_breath:
                self.next_breath = self.steps + BREATH_STEPS
                yield BREATH
            yield from self.exec_statement(statement, env)

    def exec_statement(self, node: tuple, env: Env):
        self.tick()
        kind = node[0]
        if kind == "Expr":
            self.last_value = yield from self.eval(node[1], env)
            return
        if kind == "Assign":
            value = yield from self.eval(node[2], env)
            for target in node[1]:
                yield from self.assign(target, value, env)
            return
        if kind == "AugAssign":
            current = yield from self.eval(node[2], env)
            value = yield from self.eval(node[3], env)
            result = self.binop(node[1], current, value)
            yield from self.assign(node[2], result, env)
            return
        if kind == "If":
            test = yield from self.eval(node[1], env)
            if self.truthy(test):
                yield from self.exec_block(node[2], env)
            else:
                yield from self.exec_block(node[3], env)
            return
        if kind == "While":
            while self.truthy((yield from self.eval(node[1], env))):
                self.tick()
                try:
                    yield from self.exec_block(node[2], env)
                except BreakSignal:
                    return
                except ContinueSignal:
                    continue
            yield from self.exec_block(node[3], env)
            return
        if kind == "For":
            iterable = yield from self.eval(node[2], env)
            broke = False
            for item in self.iterate(iterable):
                self.tick()
                yield from self.assign(node[1], item, env)
                try:
                    yield from self.exec_block(node[3], env)
                except BreakSignal:
                    broke = True
                    break
                except ContinueSignal:
                    continue
            if not broke:
                yield from self.exec_block(node[4], env)
            return
        if kind == "AsyncFor":
            iterable = yield from self.eval(node[2], env)
            iterator = yield from self.async_iterator(iterable)
            broke = False
            while True:
                finished, item = yield from self.async_next(iterator)
                if not finished:
                    break
                self.tick()
                yield from self.assign(node[1], item, env)
                try:
                    yield from self.exec_block(node[3], env)
                except BreakSignal:
                    broke = True
                    break
                except ContinueSignal:
                    continue
            if not broke:
                yield from self.exec_block(node[4], env)
            return
        if kind == "Return":
            value = None if node[1] is None else (yield from self.eval(node[1], env))
            raise ReturnSignal(value)
        if kind == "Break":
            raise BreakSignal()
        if kind == "Continue":
            raise ContinueSignal()
        if kind == "Pass":
            return
        if kind == "Def":
            yield from self.exec_def(node, env)
            return
        if kind == "Class":
            yield from self.exec_class(node, env)
            return
        if kind == "Try":
            yield from self.exec_try(node, env)
            return
        if kind == "Raise":
            yield from self.exec_raise(node, env)
            return
        if kind == "Assert":
            if not self.truthy((yield from self.eval(node[1], env))):
                message = (
                    "" if node[2] is None else self.to_str((yield from self.eval(node[2], env)))
                )
                raise Raised("AssertionError", message or "assertion failed")
            return
        if kind == "Del":
            for target in node[1]:
                self.delete(target, env)
            return
        if kind == "Import":
            for module, alias in node[1]:
                target = self.sandbox.import_module(module)
                if alias == module.split(".")[0] != module:
                    target = self.sandbox.root_module(module)
                env.set(alias, target)
            return
        if kind == "ImportFrom":
            module = self.sandbox.import_module(node[1])
            for name, alias in node[2]:
                env.set(alias, self.module_attr(module, name))
            return
        if kind == "ImportStar":
            module = self.sandbox.import_module(node[1])
            for name in module.attrs:
                if not name.startswith("_"):
                    env.set(name, module.attrs[name])
            return
        if kind == "With":
            yield from self.exec_with(node, env)
            return
        if kind == "AsyncWith":
            yield from self.exec_async_with(node, env)
            return
        if kind == "Global":
            env.globals.update(node[1])
            return
        if kind == "Nonlocal":
            env.nonlocals.update(node[1])
            return
        if kind == "Match":
            yield from self.exec_match(node, env)
            return
        if kind == "TryStar":
            yield from self.exec_try_star(node, env)
            return
        raise Raised("RuntimeError", f"unsupported statement {kind}")

    def exec_def(self, node: tuple, env: Env) -> Generator[object, None, Any]:
        _, name, params, vararg, kwonly, kwarg, body, is_async, decorators, _line = node
        func = Function(name, params, vararg, kwonly, kwarg, body, env, is_async, self)
        func.is_generator = _contains_yield(body)
        for pname, default_node in list(params) + list(kwonly):
            if default_node is not None:
                func.defaults[pname] = self.eval_now(default_node, env)
        value: object = func
        for decorator in reversed(decorators):
            target = yield from self.eval(decorator, env)
            value = yield from self.call(target, [value], {}, None)
        env.set(name, value)

    def exec_class(self, node: tuple, env: Env) -> Generator[object, None, Any]:
        _, name, bases, body, decorators, _line = node
        base_classes: list[Class] = []
        for base_node in bases:
            base = yield from self.eval(base_node, env)
            if not isinstance(base, Class):
                raise Raised("TypeError", "a base class must be a class")
            base_classes.append(base)
        attrs: dict[str, object] = {}
        klass = Class(name, base_classes, attrs)
        class_env = Env(env)
        for statement in body:
            if statement[0] == "Def":
                _, fname, params, vararg, kwonly, kwarg, fbody, is_async, fdec, _l = statement
                method = Function(
                    fname, params, vararg, kwonly, kwarg, fbody, class_env, is_async, self
                )
                method.owner = klass
                method.is_generator = _contains_yield(fbody)
                attrs[fname] = method
                for decorator in reversed(fdec):
                    target = yield from self.eval(decorator, class_env)
                    attrs[fname] = yield from self.call(target, [attrs[fname]], {}, None)
                continue
            if statement[0] == "Assign":
                value = yield from self.eval(statement[2], class_env)
                for target in statement[1]:
                    if target[0] != "Name":
                        raise Raised("SyntaxError", "class bodies may only assign names")
                    attrs[target[1]] = value
                continue
            if statement[0] == "Expr" and statement[1][0] == "Const":
                continue
            yield from self.exec_statement(statement, class_env)
        for key, value in class_env.vars.items():
            attrs.setdefault(key, value)
        klass.mro = klass._build_mro()
        klass.attrs.update({k: v for k, v in attrs.items() if k not in klass.attrs})
        value: object = klass
        for decorator in reversed(decorators):
            target = yield from self.eval(decorator, env)
            value = yield from self.call(target, [value], {}, None)
        env.set(name, value)

    def exec_match(self, node: tuple, env: Env) -> Generator[object, None, Any]:
        _, subject_node, cases, _line = node
        subject = yield from self.eval(subject_node, env)
        for pattern, guard, body in cases:
            bindings: dict[str, object] = {}
            if not (yield from self.match_pattern(pattern, subject, env, bindings)):
                continue
            for name, value in bindings.items():
                env.set(name, value)
            if guard is not None and not self.truthy((yield from self.eval(guard, env))):
                continue
            yield from self.exec_block(body, env)
            return

    def match_pattern(
        self, pattern: tuple, value: object, env: Env, bindings: dict
    ) -> Generator[object, None, bool]:
        """Bind `value` against one pattern; False without binding when it does not fit."""
        kind = pattern[0]
        if kind == "value":
            expected = yield from self.eval(pattern[1], env)
            return bool((yield from self.compare_value("==", value, expected)))
        if kind == "wildcard":
            return True
        if kind == "capture":
            bindings[pattern[1]] = value
            return True
        if kind == "as":
            if not (yield from self.match_pattern(pattern[1], value, env, bindings)):
                return False
            if pattern[2]:
                bindings[pattern[2]] = value
            return True
        if kind == "or":
            for alternative in pattern[1]:
                trial: dict[str, object] = {}
                if (yield from self.match_pattern(alternative, value, env, trial)):
                    bindings.update(trial)
                    return True
            return False
        if kind == "seq":
            if self.type_name(value) not in ("list", "tuple"):
                return False
            items = list(cast("Iterable[object]", value))
            patterns = pattern[1]
            star = next((index for index, item in enumerate(patterns) if item[0] == "star"), None)
            if star is None:
                if len(items) != len(patterns):
                    return False
                for item_pattern, item in zip(patterns, items, strict=True):
                    if not (yield from self.match_pattern(item_pattern, item, env, bindings)):
                        return False
                return True
            head, tail = patterns[:star], patterns[star + 1 :]
            if len(items) < len(head) + len(tail):
                return False
            for item_pattern, item in zip(head, items[: len(head)], strict=True):
                if not (yield from self.match_pattern(item_pattern, item, env, bindings)):
                    return False
            middle = items[len(head) : len(items) - len(tail)]
            if patterns[star][1]:
                bindings[patterns[star][1]] = list(middle)
            for item_pattern, item in zip(tail, items[len(items) - len(tail) :], strict=True):
                if not (yield from self.match_pattern(item_pattern, item, env, bindings)):
                    return False
            return True
        if kind == "map":
            if self.type_name(value) != "dict":
                return False
            mapping = cast("dict", value)
            seen = set()
            for key_node, item_pattern in zip(pattern[1], pattern[2], strict=True):
                key = yield from self.eval(key_node, env)
                if key not in mapping:
                    return False
                seen.add(key)
                if not (yield from self.match_pattern(item_pattern, mapping[key], env, bindings)):
                    return False
            if pattern[3]:
                bindings[pattern[3]] = {k: v for k, v in mapping.items() if k not in seen}
            return True
        if kind == "class":
            cls = yield from self.eval(pattern[1], env)
            if not self.instance_of_class(value, cls):
                return False
            names = self.match_attributes(cls, len(pattern[2]))
            for attr, item_pattern in zip(names, pattern[2], strict=True):
                item = yield from self.get_attr(value, attr)
                if not (yield from self.match_pattern(item_pattern, item, env, bindings)):
                    return False
            for attr, item_pattern in pattern[3]:
                item = yield from self.get_attr(value, attr)
                if not (yield from self.match_pattern(item_pattern, item, env, bindings)):
                    return False
            return True
        raise Raised("TypeError", f"unsupported pattern {kind!r}")

    def instance_of_class(self, value: object, cls: object) -> bool:
        name = getattr(cls, "name", None)
        if isinstance(cls, TypeOf):
            return self.type_name(value) == cls.name
        if not isinstance(cls, Class):
            return False
        if not isinstance(value, Instance):
            return False
        return any(ancestor.name == name for ancestor in (value.cls, *value.cls.mro))

    def match_attributes(self, cls: object, count: int) -> list[str]:
        if not count:
            return []
        marker = cls.lookup("__match_args__") if isinstance(cls, Class) else None
        names = (
            [item for item in marker if isinstance(item, str)] if isinstance(marker, tuple) else []
        )
        if len(names) < count:
            raise Raised("TypeError", "positional patterns need __match_args__ on the class")
        return names[:count]

    def exec_try(self, node: tuple, env: Env) -> Generator[object, None, Any]:
        _, body, handlers, final, _line = node
        try:
            try:
                yield from self.exec_block(body, env)
            except Raised as exc:
                if not handlers:
                    raise
                for exc_node, alias, handler_body in handlers:
                    if exc_node is None or self.matches_exception(
                        exc, (yield from self.eval(exc_node, env)), env
                    ):
                        if alias:
                            if isinstance(exc.value, SnipGroup):
                                env.set(alias, exc.value)
                            else:
                                snip = SnipException(self.exc_class(exc.exc_type), exc.message, ())
                                env.set(alias, snip)
                        frames = exc.frames
                        try:
                            yield from self.exec_block(handler_body, env)
                        finally:
                            exc.frames = frames
                        break
                else:
                    raise
        finally:
            if final:
                yield from self.exec_block(final, env)

    def exec_raise(self, node: tuple, env: Env) -> Generator[object, None, Any]:
        if node[1] is None:
            raise Raised("RuntimeError", "No active exception to reraise")
        value = yield from self.eval(node[1], env)
        if node[3] is not None:
            yield from self.eval(node[3], env)
        if isinstance(value, ExcClass):
            raise Raised(value.name, "")
        if isinstance(value, SnipException):
            raise Raised(value.cls.name, value.message)
        if isinstance(value, SnipGroup):
            raise Raised(value.name, value.message, value=value)
        if isinstance(value, TypeOf):
            raise Raised(value.name, "")
        raise Raised("TypeError", "exceptions must derive from BaseException")

    def exec_try_star(self, node: tuple, env: Env) -> Generator[object, None, Any]:
        """`try`/`except*`: each handler catches the subgroup its type matches."""
        _, body, handlers, final, _line = node
        try:
            try:
                yield from self.exec_block(body, env)
            except Raised as exc:
                pending = self.group_members(exc)
                for exc_node, alias, handler_body in handlers:
                    caught = None if exc_node is None else (yield from self.eval(exc_node, env))
                    matched = [
                        item for item in pending if self.matches_exception(item, caught, env)
                    ]
                    if not matched:
                        continue
                    pending = [item for item in pending if not any(item is hit for hit in matched)]
                    if alias:
                        env.set(alias, self.group_value(matched))
                    yield from self.exec_block(handler_body, env)
                if pending:
                    raise self.raised_group(pending) from None
        finally:
            if final:
                yield from self.exec_block(final, env)

    def group_members(self, exc: Raised) -> list[Raised]:
        group = exc.value if isinstance(exc.value, SnipGroup) else None
        if group is None:
            return [exc]
        members: list[Raised] = []
        for item in group.exceptions:
            if isinstance(item, Raised):
                members.append(item)
            elif isinstance(item, SnipGroup):
                members.extend(self.group_members(Raised(item.name, item.message, value=item)))
        return members

    def group_value(self, members: list[Raised]) -> object:
        if len(members) == 1:
            only = members[0]
            return SnipException(self.exc_class(only.exc_type), only.message, ())
        return SnipGroup("ExceptionGroup", f"{len(members)} exceptions", tuple(members))

    def exception_group(self, name: str, message: object, exceptions: object) -> SnipGroup:
        try:
            items = list(self.iterate(exceptions))
        except Raised:
            raise Raised("TypeError", f"{name}() needs a sequence of exceptions") from None
        members = []
        for item in items:
            if isinstance(item, SnipException):
                members.append(Raised(item.cls.name, item.message))
            elif isinstance(item, SnipGroup):
                members.append(Raised(item.name, item.message, value=item))
            else:
                raise Raised("TypeError", f"{name}() needs exception instances")
        return SnipGroup(name, self.to_str(message), tuple(members))

    def raised_group(self, members: list[Raised]) -> Raised:
        group = SnipGroup("ExceptionGroup", f"{len(members)} exceptions", tuple(members))
        return Raised("ExceptionGroup", group.message, value=group)

    def exec_with(self, node: tuple, env: Env) -> Generator[object, None, Any]:
        _, items, body, _line = node
        entered: list[object] = []
        try:
            for context_node, alias in items:
                context = yield from self.eval(context_node, env)
                try:
                    enter = yield from self.get_attr(context, "__enter__")
                    value = yield from self.call(enter, [], {}, context)
                except Raised as exc:
                    if exc.exc_type != "AttributeError":
                        raise
                    value = context
                entered.append(context)
                if alias is not None:
                    yield from self.assign(("Name", alias), value, env)
            yield from self.exec_block(body, env)
        except Raised:
            for context in reversed(entered):
                try:
                    exit_method = yield from self.get_attr(context, "__exit__")
                    yield from self.call(exit_method, [None, None, None], {}, context)
                except Raised:
                    pass
            raise
        for context in reversed(entered):
            try:
                exit_method = yield from self.get_attr(context, "__exit__")
                yield from self.call(exit_method, [None, None, None], {}, context)
            except Raised:
                pass

    def exec_async_with(self, node: tuple, env: Env) -> Generator[object, None, Any]:
        _, items, body, _line = node
        entered: list[object] = []
        try:
            for context_node, alias in items:
                context = yield from self.eval(context_node, env)
                value = yield from self.async_dunder(context, "__aenter__", [])
                entered.append(context)
                if alias is not None:
                    yield from self.assign(("Name", alias), value, env)
            yield from self.exec_block(body, env)
        except Raised:
            for context in reversed(entered):
                with contextlib.suppress(Raised):
                    yield from self.async_dunder(context, "__aexit__", [None, None, None])
            raise
        for context in reversed(entered):
            with contextlib.suppress(Raised):
                yield from self.async_dunder(context, "__aexit__", [None, None, None])

    def async_dunder(self, context: object, name: str, args: list) -> Generator[object, None, Any]:
        """Call one leg of the async context manager protocol, awaiting its result."""
        if isinstance(context, Instance):
            method = self.find_method(context, name)
            if method is None:
                raise Raised(
                    "TypeError",
                    f"'{context.cls.name}' object does not support the asynchronous "
                    "context manager protocol",
                )
            result = yield from self.call(BoundMethod(method, context), args, {}, None)
        else:
            method = getattr(context, name, None)
            if method is None:
                raise Raised(
                    "TypeError",
                    f"'{self.type_name(context)}' object does not support the asynchronous "
                    "context manager protocol",
                )
            try:
                result = method(*self.host_args(args))
            except BaseException as exc:
                raise self.translate(exc) from None
        if isinstance(result, (Coroutine, Pending)) or hasattr(result, "__await__"):
            return (yield from self.await_value(result))
        return result

    # -- assignment -------------------------------------------------------
    def assign(self, target: tuple, value: object, env: Env) -> Generator[object, None, Any]:
        kind = target[0]
        if kind == "Name":
            name = target[1]
            if name in self.sandbox.readonly:
                raise Raised("NameError", f"cannot assign to '{name}'")
            env.set(name, value)
            return
        if kind == "Tuple" or kind == "List":
            items = target[1]
            values = list(self.iterate(value))
            starred = [index for index, item in enumerate(items) if item[0] == "Starred"]
            if len(starred) > 1:
                raise Raised("SyntaxError", "two starred targets in one assignment")
            if starred:
                index = starred[0]
                head, tail = items[:index], items[index + 1 :]
                if len(values) < len(head) + len(tail):
                    raise Raised("ValueError", "not enough values to unpack")
                for item, item_value in zip(head, values[: len(head)], strict=False):
                    yield from self.assign(item, item_value, env)
                middle = values[len(head) : len(values) - len(tail)]
                yield from self.assign(items[index][1], list(middle), env)
                for item, item_value in zip(tail, values[len(values) - len(tail) :], strict=False):
                    yield from self.assign(item, item_value, env)
                return
            if len(values) != len(items):
                raise Raised(
                    "ValueError", f"expected {len(items)} values to unpack, got {len(values)}"
                )
            for item, item_value in zip(items, values, strict=False):
                yield from self.assign(item, item_value, env)
            return
        if kind == "Attr":
            obj = yield from self.eval(target[1], env)
            self.set_attr(obj, target[2], value)
            return
        if kind == "Subscript":
            obj = yield from self.eval(target[1], env)
            key = yield from self.eval(target[2], env)
            try:
                obj[self.key(key)] = value
            except (KeyError, IndexError, TypeError) as exc:
                raise self.translate(exc) from None
            return
        raise Raised("SyntaxError", "cannot assign to this expression")

    def delete(self, target: tuple, env: Env) -> None:
        kind = target[0]
        if kind == "Name":
            holder = env.find(target[1])
            if holder is None:
                raise Raised("NameError", f"name '{target[1]}' is not defined")
            del holder.vars[target[1]]
            return
        if kind == "Attr":
            obj = self.eval_now(target[1], env)
            if isinstance(obj, Instance):
                if target[2] in obj.attrs:
                    del obj.attrs[target[2]]
                    return
                raise Raised(
                    "AttributeError", f"'{obj.cls.name}' object has no attribute '{target[2]}'"
                )
            raise Raised("AttributeError", f"cannot delete attributes of '{self.type_name(obj)}'")
        if kind == "Subscript":
            obj = self.eval_now(target[1], env)
            key = self.eval_now(target[2], env)
            try:
                del cast("Any", obj)[self.key(key)]
            except (KeyError, IndexError):
                raise Raised("KeyError", repr(key)) from None
            except TypeError as exc:
                raise self.translate(exc) from None
            return
        raise Raised("SyntaxError", "cannot delete this expression")

    # -- expressions ------------------------------------------------------
    def eval(self, node: tuple, env: Env):
        self.tick()
        kind = node[0]
        if kind == "Const":
            return node[1]
        if kind == "Num":
            return node[1]
        if kind == "Name":
            return env.get(node[1])
        if kind == "Tuple":
            items = []
            for item in node[1]:
                items.append((yield from self.eval(item, env)))
            return tuple(items)
        if kind == "List":
            values = []
            for tag, item in node[1]:
                if tag == "star":
                    values.extend(self.iterate((yield from self.eval(item, env))))
                else:
                    values.append((yield from self.eval(item, env)))
            return values
        if kind == "Set":
            values = set()
            for tag, item in node[1]:
                if tag == "star":
                    values.update(self.iterate((yield from self.eval(item, env))))
                else:
                    values.add((yield from self.eval(item, env)))
            return values
        if kind == "Dict":
            result: dict = {}
            for entry in node[1]:
                if entry[0] == "double_star":
                    extra = yield from self.eval(entry[1], env)
                    if not isinstance(extra, dict):
                        raise Raised(
                            "TypeError", f"'{self.type_name(extra)}' object is not a mapping"
                        )
                    result.update(extra)
                else:
                    result[(yield from self.eval(entry[1], env))] = yield from self.eval(
                        entry[2], env
                    )
            return result
        if kind == "Concat":
            parts = []
            for part in node[1]:
                parts.append((yield from self.eval(part, env)))
            if all(isinstance(part, bytes) for part in parts):
                return b"".join(parts)
            return "".join(self.to_str(part) for part in parts)
        if kind == "FString":
            return (yield from self.eval_fstring(node[1], env))
        if kind == "Bool":
            left = yield from self.eval(node[2], env)
            if node[1] == "and":
                return (yield from self.eval(node[3], env)) if self.truthy(left) else left
            return left if self.truthy(left) else (yield from self.eval(node[3], env))
        if kind == "Unary":
            value = yield from self.eval(node[2], env)
            if node[1] == "not":
                return not self.truthy(value)
            try:
                return {"-": lambda v: -v, "+": lambda v: +v, "~": lambda v: ~v}[node[1]](value)
            except (TypeError, ValueError) as exc:
                raise self.translate(exc) from None
        if kind == "Bin":
            left = yield from self.eval(node[2], env)
            right = yield from self.eval(node[3], env)
            return self.binop(node[1], left, right)
        if kind == "Compare":
            left = yield from self.eval(node[1], env)
            for op, right_node in node[2]:
                right = yield from self.eval(right_node, env)
                if not (yield from self.compare_value(op, left, right)):
                    return False
                left = right
            return True
        if kind == "Yield":
            value = None if node[1] is None else (yield from self.eval(node[1], env))
            return (yield Yielded(value))
        if kind == "YieldFrom":
            source = yield from self.eval(node[1], env)
            sent: object = None
            if isinstance(source, GuestGenerator):
                if source.is_async:
                    raise Raised("TypeError", "'async_generator' object is not iterable")
                while True:
                    finished, payload = yield from self.advance_generator(source, sent)
                    if finished == "return":
                        return payload
                    sent = yield Yielded(payload)
            for item in self.iterate(source):
                yield Yielded(item)
            return None
        if kind == "IfExp":
            branch = node[2] if self.truthy((yield from self.eval(node[1], env))) else node[3]
            return (yield from self.eval(branch, env))
        if kind == "Attr":
            obj = yield from self.eval(node[1], env)
            return (yield from self.get_attr(obj, node[2]))
        if kind == "Subscript":
            obj = yield from self.eval(node[1], env)
            key = yield from self.eval(node[2], env)
            try:
                return obj[self.key(key)]
            except (KeyError, IndexError, TypeError) as exc:
                raise self.translate(exc) from None
        if kind == "Slice":
            obj = yield from self.eval(node[1], env)
            low = None if node[2] is None else (yield from self.eval(node[2], env))
            high = None if node[3] is None else (yield from self.eval(node[3], env))
            step = None if node[4] is None else (yield from self.eval(node[4], env))
            try:
                return obj[low:high:step]
            except (KeyError, IndexError, TypeError) as exc:
                raise self.translate(exc) from None
        if kind == "Call":
            func = yield from self.eval(node[1], env)
            args: list[object] = []
            for tag, arg_node in node[2]:
                if tag == "pos":
                    args.append((yield from self.eval(arg_node, env)))
                elif tag == "star":
                    args.extend(self.iterate((yield from self.eval(arg_node, env))))
                else:
                    extra = yield from self.eval(arg_node, env)
                    if not isinstance(extra, dict):
                        raise Raised("TypeError", "argument after ** must be a mapping")
                    args.append(("**", extra))
            kwargs: dict[str, object] = {}
            for name, arg_node in node[3]:
                kwargs[name] = yield from self.eval(arg_node, env)
            for entry in list(args):
                if isinstance(entry, tuple) and entry and entry[0] == "**":
                    args.remove(entry)
                    kwargs.update(entry[1])
            return (yield from self.call(func, args, kwargs, None))
        if kind == "Await":
            value = yield from self.eval(node[1], env)
            return (yield from self.await_value(value))
        if kind == "Walrus":
            value = yield from self.eval(node[2], env)
            env.enclosing().set(node[1], value)
            return value
        if kind == "Lambda":
            func = Function(
                "<lambda>",
                node[1],
                node[2],
                node[3],
                node[4],
                [("Return", node[5], 0)],
                env,
                False,
                self,
            )
            for pname, default_node in list(node[1]) + list(node[3]):
                if default_node is not None:
                    func.defaults[pname] = self.eval_now(default_node, env)
            return func
        if kind == "Comp":
            return (yield from self.eval_comprehension(node, env))
        raise Raised("RuntimeError", f"unsupported expression {kind}")

    def eval_fstring(self, parts: list[tuple], env: Env) -> Generator[object, None, Any]:
        out: list[str] = []
        for part in parts:
            if part[0] == "lit":
                out.append(part[1])
                continue
            value = yield from self.eval(part[1], env)
            conversion = part[2]
            spec = part[3]
            if conversion == "r":
                text = self.repr(value)
            elif conversion == "s":
                text = self.to_str(value)
            elif conversion == "a":
                text = self.repr(value)
            else:
                text = self.to_str(value)
            if spec:
                try:
                    text = format(value if not isinstance(value, SnipException) else text, spec)
                except (ValueError, TypeError) as exc:
                    raise self.translate(exc) from None
            out.append(text)
        return "".join(out)

    def eval_comprehension(self, node: tuple, env: Env) -> Generator[object, None, Any]:
        kind, element, clauses = node[1], node[2], node[3]
        scoped = Env(env, comp=True)
        results: list[object] = []
        if kind == "dict":
            collected: dict = {}
        elif kind == "set":
            collected = set()
        yield from self._comp_clauses(
            clauses, scoped, 0, kind, element, results, collected if kind != "list" else None
        )
        if kind == "list":
            return results
        return collected

    def _comp_clauses(
        self, clauses, env: Env, index: int, kind, element, results, collected
    ) -> Generator[object, None, Any]:
        if index == len(clauses):
            if kind == "dict":
                key = yield from self.eval(element[0], env)
                collected[key] = yield from self.eval(element[1], env)
            elif kind == "set":
                collected.add((yield from self.eval(element, env)))
            else:
                results.append((yield from self.eval(element, env)))
            return
        target, source_node, conditions, is_async = clauses[index]
        source = yield from self.eval(source_node, env)
        if is_async:
            iterator = yield from self.async_iterator(source)
            while True:
                finished, item = yield from self.async_next(iterator)
                if not finished:
                    return
                self.tick()
                yield from self.assign(target, item, env)
                if (yield from self.comp_conditions(conditions, env)):
                    yield from self._comp_clauses(
                        clauses, env, index + 1, kind, element, results, collected
                    )
            return
        for item in self.iterate(source):
            self.tick()
            yield from self.assign(target, item, env)
            if (yield from self.comp_conditions(conditions, env)):
                yield from self._comp_clauses(
                    clauses, env, index + 1, kind, element, results, collected
                )

    def comp_conditions(self, conditions: list, env: Env) -> Generator[object, None, bool]:
        for condition in conditions:
            if not self.truthy((yield from self.eval(condition, env))):
                return False
        return True

    # -- calling ----------------------------------------------------------
    def call(self, func: object, args: list, kwargs: dict, receiver: object):
        if isinstance(func, BoundMethod):
            args = [func.self_obj, *args]
            func = func.func
        if isinstance(func, Function):
            if func.is_generator:
                return GuestGenerator(func, list(args), dict(kwargs), is_async=func.is_async)
            if func.is_async:
                return Coroutine(func, args, kwargs)
            return (yield from self.run_function(func, args, kwargs))
        if isinstance(func, Class):
            instance = Instance(func)
            init = func.lookup("__init__")
            if isinstance(init, Function):
                yield from self.run_function(init, [instance, *args], kwargs)
            elif args:
                raise Raised("TypeError", f"{func.name}() takes no arguments")
            return instance
        if isinstance(func, (Builtin, BuiltinType)):
            produced = func.fn(self, args, kwargs)
            if hasattr(produced, "send"):
                return (yield from produced)
            return produced
        if isinstance(func, Tool):
            return self.call_tool(func, args, kwargs)
        if isinstance(func, ExcClass):
            if func.name in ("ExceptionGroup", "BaseExceptionGroup") and len(args) == 2:
                return self.exception_group(func.name, args[0], args[1])
            if len(args) > 1:
                raise Raised("TypeError", f"{func.name}() takes at most 1 argument")
            message = "" if not args else self.to_str(args[0])
            return SnipException(func, message, tuple(args))
        if callable(func):
            try:
                return func(
                    *self.host_args(args), **{k: self.host_args([v])[0] for k, v in kwargs.items()}
                )
            except Raised:
                raise
            except BaseException as exc:
                raise self.translate(exc) from None
        raise Raised("TypeError", f"'{self.type_name(func)}' object is not callable")

    def host_args(self, values: list) -> list:
        """Wrap guest callables as plain Python callables for host methods such as list.sort."""
        converters = {
            Function: self.host_function,
            BoundMethod: self.host_function,
            Tool: self.host_function,
        }
        out = []
        for value in values:
            convert = converters.get(type(value))
            out.append(convert(value) if convert else value)
        return out

    def host_function(self, fn: object):
        def adapter(*host_args, **host_kwargs):
            return self.drive_once(self.call(fn, list(host_args), dict(host_kwargs), None))

        return adapter

    def run_function(
        self, func: Function, args: list, kwargs: dict
    ) -> Generator[object, None, Any]:
        self.depth += 1
        if self.depth > self.sandbox.limits.max_depth:
            self.depth -= 1
            raise Raised("RecursionError", "maximum recursion depth exceeded")
        owner = func.owner
        pushed = False
        if owner is not None and args and isinstance(args[0], Instance):
            self.method_stack.append((owner, args[0]))
            pushed = True
        try:
            env = func.bind(list(args), dict(kwargs))
            try:
                yield from self.exec_block(func.body, env)
            except ReturnSignal as signal:
                return signal.value
            return None
        finally:
            if pushed:
                self.method_stack.pop()
            self.depth -= 1

    def call_tool(self, tool: Tool, args: list, kwargs: dict) -> object:
        self.tool_calls += 1
        if self.tool_calls > self.sandbox.limits.max_tool_calls:
            raise SandboxLimitError(
                "RuntimeError",
                f"tool call budget exhausted ({self.sandbox.limits.max_tool_calls})",
            )
        try:
            result = tool.fn(*args, **kwargs)
        except Raised:
            raise
        except BaseException as exc:
            raise Raised(type(exc).__name__, str(exc)) from None
        if tool.is_async:
            if not hasattr(result, "__await__"):
                return result
            return Pending(result)
        return result

    def await_value(self, value: object) -> Generator[object, None, Any]:
        if isinstance(value, Coroutine):
            return (yield from self.run_function(value.func, value.args, value.kwargs))
        if isinstance(value, AsyncStep):
            return (yield from value.make())
        if isinstance(value, Pending):
            return (yield value.awaitable)
        if hasattr(value, "__await__"):
            return (yield value)
        raise Raised(
            "TypeError", f"object '{self.type_name(value)}' cannot be used in 'await' expression"
        )

    # -- operators --------------------------------------------------------
    def binop(self, op: str, left: Any, right: Any) -> Any:
        try:
            if op == "+":
                return left + right
            if op == "-":
                return left - right
            if op == "*":
                return left * right
            if op == "/":
                return left / right
            if op == "//":
                return left // right
            if op == "%":
                return left % right
            if op == "**":
                if isinstance(left, int) and isinstance(right, int) and abs(right) > 8192:
                    raise SandboxLimitError("OverflowError", "exponent too large")
                return left**right
            if op == "|":
                return left | right
            if op == "&":
                return left & right
            if op == "^":
                return left ^ right
            if op == "<<":
                return left << right
            if op == ">>":
                return left >> right
            if op == "@":
                return left @ right
        except Raised:
            raise
        except BaseException as exc:
            raise self.translate(exc) from None
        raise Raised("RuntimeError", f"unknown operator {op}")

    def compare_value(self, op: str, left: object, right: object):
        """Comparison, honouring a sandbox class's dunders before the host fallback."""
        dunder = _COMPARE_DUNDERS.get(op)
        if dunder is not None:
            for receiver, other, reflected in ((left, right, None), (right, left, dunder)):
                if isinstance(receiver, Instance):
                    name = reflected or dunder
                    method = receiver.cls.lookup(name)
                    if isinstance(method, Function):
                        result = yield from self.run_function(method, [receiver, other], {})
                        if result is NotImplemented:
                            raise Raised("TypeError", f"'{op}' not supported between instances")
                        return self.truthy(result)
        return self.compare(op, left, right)

    def compare(self, op: str, left: Any, right: Any) -> bool:
        try:
            if op == "==":
                return bool(left == right)
            if op == "!=":
                return bool(left != right)
            if op == "<":
                return bool(left < right)
            if op == "<=":
                return bool(left <= right)
            if op == ">":
                return bool(left > right)
            if op == ">=":
                return bool(left >= right)
            if op == "in":
                return self.contains(right, left)
            if op == "not in":
                return not self.contains(right, left)
            if op == "is":
                return left is right
            if op == "is not":
                return left is not right
        except BaseException as exc:
            raise self.translate(exc) from None
        raise Raised("RuntimeError", f"unknown comparison {op}")

    def contains(self, container: Any, item: Any) -> bool:
        if isinstance(container, Instance):
            method = self.find_method(container, "__contains__")
            if method is None:
                raise Raised(
                    "TypeError", f"argument of type '{container.cls.name}' is not iterable"
                )
            raise Raised("TypeError", f"'{container.cls.name}' does not support membership tests")
        try:
            return item in container
        except TypeError as exc:
            raise self.translate(exc) from None

    def truthy(self, value: object) -> bool:
        if isinstance(value, Instance):
            method = self.find_method(value, "__bool__")
            return bool(method is not None)
        try:
            return bool(value)
        except BaseException:
            return True

    def iterate(self, value: object) -> Generator[object, None, Any]:
        if isinstance(value, GuestGenerator):
            if value.is_async:
                raise Raised("TypeError", "'async_generator' object is not iterable")
            while True:
                finished, payload = yield from self.advance_generator(value, None)
                if finished == "return":
                    return
                yield payload
        if isinstance(value, (list, tuple, str, bytes, dict, set, frozenset, range)):
            for item in value:
                yield item
            return
        if isinstance(value, Instance):
            method = self.find_method(value, "__iter__")
            if method is not None:
                result = yield from self.call(method, [], {}, value)
                for item in self.iterate(result):
                    yield item
                return
            raise Raised("TypeError", f"'{value.cls.name}' object is not iterable")
        try:
            iterator = iter(cast(Iterable[object], value))
        except TypeError:
            raise Raised(
                "TypeError", f"'{self.type_name(value)}' object is not iterable"
            ) from None
        for item in iterator:
            yield item

    def async_iterator(self, value: object) -> Generator[object, None, Any]:
        """Resolve `async for`'s target to an object that ``async_next`` can advance."""
        if isinstance(value, GuestGenerator):
            if not value.is_async:
                raise Raised("TypeError", "'generator' object is not async iterable")
            return value
        if isinstance(value, Instance):
            method = self.find_method(value, "__aiter__")
            if method is None:
                raise Raised("TypeError", f"'{value.cls.name}' object is not async iterable")
            result = yield from self.call(BoundMethod(method, value), [], {}, None)
        else:
            method = getattr(value, "__aiter__", None)
            if method is None:
                raise Raised(
                    "TypeError", f"'{self.type_name(value)}' object is not async iterable"
                )
            try:
                result = method()
            except BaseException as exc:
                raise self.translate(exc) from None
        if isinstance(result, (Coroutine, Pending)) or hasattr(result, "__await__"):
            return (yield from self.await_value(result))
        return result

    def async_next(self, iterator: object) -> Generator[object, None, tuple[bool, object]]:
        """One step of an async iterator: ``(True, value)`` or ``(False, None)`` at the end."""
        if isinstance(iterator, GuestGenerator):
            if not iterator.is_async:
                raise Raised("TypeError", "'generator' object is not an async iterator")
            finished, payload = yield from self.advance_generator(iterator, None)
            return finished == "yield", payload
        if isinstance(iterator, Instance):
            method = self.find_method(iterator, "__anext__")
            if method is None:
                raise Raised("TypeError", f"'{iterator.cls.name}' object is not an async iterator")
            try:
                result = yield from self.call(BoundMethod(method, iterator), [], {}, None)
                if isinstance(result, (Coroutine, Pending)) or hasattr(result, "__await__"):
                    result = yield from self.await_value(result)
            except Raised as exc:
                if exc.exc_type == "StopAsyncIteration":
                    return False, None
                raise
            return True, result
        method = getattr(iterator, "__anext__", None)
        if method is None:
            raise Raised(
                "TypeError", f"'{self.type_name(iterator)}' object is not an async iterator"
            )
        try:
            result = yield from self.await_value(method())
        except Raised as exc:
            if exc.exc_type == "StopAsyncIteration":
                return False, None
            raise
        except StopAsyncIteration:
            return False, None
        except BaseException as exc:
            raise self.translate(exc) from None
        return True, result

    def awaitable(self, make) -> AsyncStep:
        """Wrap a generator factory as an awaitable over the interpreter's chain."""
        return AsyncStep(make)

    def anext_awaitable(self, target: object) -> AsyncStep:
        """An awaitable resolving to the next item of `target`, like ``__anext__()``."""

        def step():
            finished, payload = yield from self.async_next(target)
            if not finished:
                raise Raised("StopAsyncIteration", "")
            return payload

        return AsyncStep(step)

    def key(self, value: object) -> object:
        return value

    # -- attributes -------------------------------------------------------
    def find_method(self, instance: Instance, name: str) -> Function | None:
        found = instance.cls.lookup(name)
        if isinstance(found, Function):
            return found
        return None

    def start_generator(self, gen: GuestGenerator):
        if gen.body is None:
            gen.body = self.run_function(gen.func, gen.args, gen.kwargs)
        return gen.body

    def advance_generator(self, gen: GuestGenerator, sent: object = None):
        """One step of a guest generator: `("yield", value)` or `("return", value)`.

        A tool awaited between two yields surfaces as a suspension this loop forwards to
        the driver and sends straight back into the body, so a generator costs the program
        nothing extra in how it is scheduled.
        """
        if gen.done:
            return "return", None
        body = self.start_generator(gen)
        while True:
            try:
                token = body.send(sent)
            except StopIteration as stop:
                gen.done = True
                return "return", stop.value
            except Raised:
                gen.done = True
                raise
            if isinstance(token, Yielded):
                return "yield", token.value
            sent = yield token

    def get_attr(self, obj: object, name: str) -> Generator[object, None, Any]:
        if name.startswith("__") and name.endswith("__") and name not in _SAFE_DUNDERS:
            raise Raised(
                "AttributeError", f"'{self.type_name(obj)}' object has no attribute '{name}'"
            )
        if isinstance(obj, Instance):
            if name in obj.attrs:
                return obj.attrs[name]
            found = obj.cls.lookup(name)
            if found is None:
                raise Raised(
                    "AttributeError", f"'{obj.cls.name}' object has no attribute '{name}'"
                )
            if isinstance(found, Function):
                return BoundMethod(found, obj)
            if isinstance(found, StaticMethod):
                return found.fn
            if isinstance(found, ClassMethod):
                return BoundMethod(found.fn, obj.cls)
            if isinstance(found, Property):
                return (yield from self.call(BoundMethod(found.get, obj), [], {}, None))
            return found
        if isinstance(obj, SuperProxy):
            if name == "start":
                return obj.start
            found = obj.lookup(name)
            if found is None:
                raise Raised("AttributeError", f"'super' object has no attribute '{name}'")
            if isinstance(found, Function):
                return BoundMethod(found, obj.obj)
            if isinstance(found, StaticMethod):
                return found.fn
            if isinstance(found, ClassMethod):
                return BoundMethod(found.fn, cast("Instance", obj.obj).cls)
            if isinstance(found, Property):
                return (yield from self.call(BoundMethod(found.get, obj.obj), [], {}, None))
            return found
        if isinstance(obj, Class):
            found = obj.lookup(name)
            if found is None:
                raise Raised(
                    "AttributeError", f"type object '{obj.name}' has no attribute '{name}'"
                )
            if isinstance(found, StaticMethod):
                return found.fn
            if isinstance(found, ClassMethod):
                return BoundMethod(found.fn, obj)
            return found
        if isinstance(obj, Module):
            if name in obj.attrs:
                return obj.attrs[name]
            raise Raised("AttributeError", f"module '{obj.name}' has no attribute '{name}'")
        if isinstance(obj, GuestGenerator):
            if not obj.is_async:
                if name == "send":
                    return Builtin("send", _generator_method(obj, True))
                if name == "close":
                    return Builtin("close", _generator_method(obj, False))
            else:
                if name == "__aiter__":
                    return Builtin("__aiter__", lambda _i, _a, _k: obj)
                if name == "__anext__":
                    return Builtin("__anext__", lambda i, _a, _k: i.anext_awaitable(obj))
            kind = "async_generator" if obj.is_async else "generator"
            raise Raised("AttributeError", f"'{kind}' object has no attribute '{name}'")
        if isinstance(obj, SnipException):
            if name == "args":
                return obj.args
            if name == "message":
                return obj.message
            raise Raised("AttributeError", f"'{obj.cls.name}' object has no attribute '{name}'")
        if isinstance(obj, TypeOf):
            if name == "name":
                return obj.name
            raise Raised("AttributeError", f"type object has no attribute '{name}'")
        if name in _SAFE_DUNDERS:
            try:
                return getattr(obj, name)
            except AttributeError:
                raise Raised(
                    "AttributeError", f"'{self.type_name(obj)}' object has no attribute '{name}'"
                ) from None
        if name.startswith("_"):
            raise Raised(
                "AttributeError", f"'{self.type_name(obj)}' object has no attribute '{name}'"
            )
        attrs = self.sandbox.host_members(type(obj))
        if name not in attrs:
            raise Raised(
                "AttributeError", f"'{self.type_name(obj)}' object has no attribute '{name}'"
            )
        try:
            return getattr(obj, name)
        except BaseException as exc:
            raise self.translate(exc) from None

    def module_attr(self, module: Module, name: str) -> object:
        if name.startswith("_"):
            raise Raised("AttributeError", f"module '{module.name}' has no attribute '{name}'")
        try:
            return module.attrs[name]
        except KeyError:
            raise Raised(
                "ImportError", f"cannot import name {name!r} from {module.name!r}"
            ) from None

    def set_attr(self, obj: object, name: str, value: object) -> None:
        if name.startswith("__") and name.endswith("__"):
            raise Raised("AttributeError", f"cannot set '{name}'")
        if isinstance(obj, Instance):
            obj.attrs[name] = value
            return
        if isinstance(obj, Class):
            obj.attrs[name] = value
            obj.mro = obj._build_mro()
            return
        if isinstance(obj, Module):
            raise Raised("AttributeError", f"cannot assign to module '{obj.name}'")
        if hasattr(type(obj), "__dict__") and not type(obj).__module__.startswith("builtins"):
            try:
                setattr(obj, name, value)
            except BaseException as exc:
                raise Raised("AttributeError", f"cannot set attribute '{name}': {exc}") from None
            return
        raise Raised("AttributeError", f"cannot set attribute '{name}' on '{self.type_name(obj)}'")

    # -- exception helpers ------------------------------------------------
    def exc_class(self, name: str) -> ExcClass:
        """Every ancestor, not just the immediate parent, so `except Exception` catches D."""
        cached = _EXC_CLASSES.get(name)
        if cached is not None:
            return cached
        chain: list[str] = []
        pending = list(EXC_TREE.get(name, ("Exception",)))
        while pending:
            parent = pending.pop()
            if parent in chain or parent == name:
                continue
            chain.append(parent)
            pending.extend(EXC_TREE.get(parent, ()))
        klass = ExcClass(name, tuple(chain))
        _EXC_CLASSES[name] = klass
        return klass

    def matches_exception(self, exc: Raised, candidate: object, env: Env) -> bool:
        if isinstance(candidate, ExcClass):
            return self.exc_class(exc.exc_type).is_a(candidate.name)
        if isinstance(candidate, tuple):
            return any(self.matches_exception(exc, item, env) for item in candidate)
        if isinstance(candidate, Class):
            raise Raised("TypeError", "user-defined exception classes are not supported")
        raise Raised(
            "TypeError", "catching classes that do not inherit from BaseException is not allowed"
        )

    # -- presentation -----------------------------------------------------
    def type_name(self, value: object) -> str:
        if isinstance(value, Instance):
            return value.cls.name
        if isinstance(value, AsyncStep):
            return "awaitable"
        if isinstance(value, GuestGenerator):
            return "async_generator" if value.is_async else "generator"
        if isinstance(value, SnipGroup):
            return value.name
        if isinstance(value, Class):
            return "type"
        if isinstance(value, (SnipException, ExcClass)):
            return "type" if isinstance(value, ExcClass) else value.cls.name
        if isinstance(value, Module):
            return "module"
        if isinstance(value, TypeOf):
            return "type"
        if isinstance(value, Function | BoundMethod):
            return "function"
        return type(value).__name__

    def to_str(self, value: object) -> str:
        if isinstance(value, SnipGroup):
            return _group_text(value)
        if isinstance(value, Instance):
            method = value.cls.lookup("__str__")
            if isinstance(method, Function):
                result = self.drive_once(self.run_function(method, [value], {}))
                if isinstance(result, str):
                    return result
            return self.repr(value)
        if isinstance(value, SnipException):
            return value.message
        if isinstance(value, bytes):
            return repr(value)
        return str(value)

    def repr(self, value: object) -> str:
        if isinstance(value, Instance):
            method = value.cls.lookup("__repr__")
            if isinstance(method, Function):
                result = self.drive_once(self.run_function(method, [value], {}))
                if isinstance(result, str):
                    return result
            return f"<{value.cls.name} object>"
        if isinstance(value, str):
            return repr(value)
        if isinstance(value, Function | BoundMethod):
            return (
                f"<function {value.func.name if isinstance(value, BoundMethod) else value.name}>"
            )
        if isinstance(value, Class):
            return f"<class '{value.name}'>"
        if isinstance(value, Module):
            return f"<module '{value.name}'>"
        if isinstance(value, SnipException):
            return f"{value.cls.name}({value.message!r})"
        if isinstance(value, SnipGroup):
            return f"{value.name}({value.message!r}, {list(value.exceptions)!r})"
        if isinstance(value, GuestGenerator):
            return repr(value)
        return repr(value)

    def drive_once(self, gen) -> object:
        self.inline += 1
        try:
            next(gen)
        except StopIteration as stop:
            return stop.value
        finally:
            self.inline -= 1
        raise SandboxRuntimeError(
            "RuntimeError", "await inside __str__/__repr__/__bool__ is not supported"
        )

    def write(self, text: str) -> None:
        self.output_bytes += len(text)
        if self.output_bytes > self.sandbox.limits.max_output:
            raise SandboxLimitError(
                "RuntimeError", f"output budget exhausted ({self.sandbox.limits.max_output} chars)"
            )
        self.output.append(text)
        if self.sandbox.write is not None:
            self.sandbox.write(text)


_SAFE_DUNDERS = frozenset(
    {
        "__init__",
        "__enter__",
        "__exit__",
        "__len__",
        "__iter__",
        "__aiter__",
        "__anext__",
        "__aenter__",
        "__aexit__",
    }
)


class Builtin:
    """A builtin or module function the interpreter runs as a generator."""

    __slots__ = ("fn", "name")

    def __init__(self, name: str, fn) -> None:
        self.name = name
        self.fn = fn

    def __repr__(self) -> str:
        return f"<built-in function {self.name}>"


class Tool:
    """A host callable exposed to snippets; async ones must be awaited."""

    __slots__ = ("fn", "is_async", "name")

    def __init__(self, name: str, fn, is_async: bool) -> None:
        self.name = name
        self.fn = fn
        self.is_async = is_async

    def __repr__(self) -> str:
        return f"<tool {self.name}>"


def _group_text(group: SnipGroup) -> str:
    members = []
    for item in group.exceptions:
        if isinstance(item, SnipGroup):
            members.append(_group_text(item))
        else:
            members.append(f"{item.exc_type}({item.message!r})")
    return f"{group.name}({group.message!r}, [{', '.join(members)}])"


def _contains_yield(node: object) -> bool:
    """Whether a function body yields, without descending into nested functions."""
    if isinstance(node, tuple):
        if node and node[0] in ("Yield", "YieldFrom"):
            return True
        if node and node[0] in ("Def", "Class", "Lambda"):
            return False
        return any(_contains_yield(item) for item in node)
    if isinstance(node, list):
        return any(_contains_yield(item) for item in node)
    return False


def _generator_method(gen: GuestGenerator, sends: bool):
    def method(interp, args, kwargs):
        if not sends:
            gen.done = True
            gen.body = None
            return None
        if gen.done:
            raise Raised("StopIteration", "")
        finished, payload = yield from interp.advance_generator(gen, args[0] if args else None)
        if finished == "return":
            raise Raised("StopIteration", "")
        return payload

    return method
