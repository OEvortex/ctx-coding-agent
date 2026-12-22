"""The evaluator: a tree-walking interpreter over :class:`pymonty.parser.ir.Node`.

Design notes that matter for later phases:
* Every call creates an explicit :class:`~pymonty.rt.frame.Frame`; the frame chain *is* the closure
environment and the traceback, so a bytecode backend can keep the same objects and simply replace
the walker. * ``exec``/``eval``/``compile`` are never used: statements are interpreted one by one,
expressions node by node. * Control flow inside the walker uses signals (``ReturnSignal``,
``BreakSignal``, ...) and sandbox exceptions travel inside
:class:`~pymonty.rt.exceptions.MontyExit`; native exception types from host operations are bridged
as they are raised, so ``try/except`` behaves like CPython's. * Generators are the one place a
plain recursive walk cannot suspend, so a generator body runs on a hand-off thread (see
:mod:`pymonty.rt.generators`).
"""

from __future__ import annotations

import threading
import weakref
from types import (
    BuiltinMethodType,
    ClassMethodDescriptorType,
    GetSetDescriptorType,
    MemberDescriptorType,
    MethodDescriptorType,
    MethodType,
    MethodWrapperType,
    WrapperDescriptorType,
)
from typing import Any

from pymonty.errors import MontySyntaxError
from pymonty.parser.ir import Node
from pymonty.rt import hashing, ops
from pymonty.rt.classes import (
    BoundMethod,
    BoundNativeCall,
    NativeClass,
    NativeFunction,
    SandboxClass,
    SandboxFunction,
    SandboxInstance,
    SuperProxy,
    TypeObject,
    bare_type_name,
    make_object_class,
    sandbox_type_value,
    type_attribute_error,
    type_object_member,
)
from pymonty.rt.exceptions import (
    EXCEPTION_CLASSES,
    BreakSignal,
    ContinueSignal,
    GeneratorExitSignal,
    MontyExit,
    ReturnSignal,
)
from pymonty.rt.externals import HostCallable, HostFunction
from pymonty.rt.formatting import format_of, repr_of, str_of
from pymonty.rt.frame import Frame
from pymonty.rt.generators import SandboxGenerator
from pymonty.rt.hostmodules import FileModule, HostModule
from pymonty.rt.modules import SandboxModule
from pymonty.rt.ops import _NOT_IMPLEMENTED
from pymonty.rt.resources import LOOP_CHECK_INTERVAL, ResourceError, ResourceTracker
from pymonty.rt.suspension import (
    DeferredName,
    Suspension,
    deferred_call,
    deferred_name,
    unresolved_name,
)

DeniedAttributeError = AttributeError

#: The interpreter a native module function is running under, so a shared host callable
#: (``typing.get_type_hints``) can reach the session that is calling it.
_CURRENT = threading.local()


def current_interpreter() -> Any:
    """The interpreter whose call stack is running, or ``None`` outside a feed."""
    return getattr(_CURRENT, "interp", None)


_DUMPER = frozenset(
    {
        "__subclasses__",
        "__bases__",
        "__base__",
        "__mro__",
        "__dict__",
        "__globals__",
        "__code__",
        "__closure__",
        "__defaults__",
        "__kwdefaults__",
        "__func__",
        "__self__",
        "__init_subclass__",
        "__subclasshook__",
        "__build_class__",
        "__loader__",
        "__spec__",
        "__reduce__",
        "__reduce_ex__",
        "__getstate__",
        "__setstate__",
        "__mro_entries__",
        "__prepare__",
        "__objclass__",
        "__annotations__",
        "__text_signature__",
    }
)
#: What a snippet may read from a class object, on a sandbox class or a native one.
_CLASS_ATTRIBUTES = frozenset(
    {
        "__bases__",
        "__base__",
        "__mro__",
        "__qualname__",
        "__module__",
        "__name__",
        "__annotations__",
        "__match_args__",
        "_asdict",
        "_field_defaults",
        "_fields",
        "_make",
        "_replace",
    }
)

_ALLOWED_DUNDERS = frozenset(
    {
        "__class__",
        "__name__",
        # A native callable names its own place: ``'abc'.maketrans.__qualname__`` is
        # ``str.maketrans``.
        "__qualname__",
        "__doc__",
        "__len__",
        "__contains__",
        "__iter__",
        "__next__",
        "__enter__",
        "__exit__",
        "__getitem__",
        "__getnewargs__",
        "__fspath__",
        "__setitem__",
        "__delitem__",
        "__str__",
        "__repr__",
        "__hash__",
        "__eq__",
        "__ne__",
        "__lt__",
        "__le__",
        "__gt__",
        "__ge__",
        "__format__",
        "__match_args__",
        "__missing__",
        "__bool__",
        "__cause__",
        "__context__",
        "__suppress_context__",
        "__wrapped__",
    }
)

#: Namedtuple attributes CPython documents; the private-name rule must not hide them.
_ALLOWED_PRIVATE = frozenset(
    {
        "_fields",
        "_field_defaults",
        "_make",
        "_asdict",
        "_replace",
        # ``typing``'s introspection (``typing.md``): an alias reports its origin and args, a
        # reference its text and owner.
        "__args__",
        "__forward_arg__",
        "__forward_is_argument__",
        "__forward_is_class__",
        "__forward_module__",
        "__metadata__",
        "__origin__",
        "__owner__",
        "__parameters__",
        "__resolved_str__",
    }
)

#: The descriptor protocol a `property`/`classmethod`/`staticmethod` exposes for explicit calls.
_DESCRIPTOR_SPECIALS = frozenset({"__get__", "__set__", "__delete__", "__set_name__"})
_DESCRIPTOR_TYPES = (
    property,
    classmethod,
    staticmethod,
    # The native descriptors a snippet reaches through a class: ``list.append``,
    # ``complex.real``, ``decimal.Context.prec``.
    MemberDescriptorType,
    GetSetDescriptorType,
    MethodDescriptorType,
    WrapperDescriptorType,
    ClassMethodDescriptorType,
)

#: Messages a host older than the targeted CPython 3.15 words differently, and their 3.15 text.
#: The sandbox promises one wording whatever interpreter it happens to run on.
_LEGACY_MESSAGES = {
    "integer division or modulo by zero": "division by zero",
    "integer modulo by zero": "division by zero",
}


def _host_type(cls: Any) -> Any:
    return cls.cls if isinstance(cls, NativeClass | TypeObject) else cls


def _decode_snippet(source: bytes, filename: str) -> str:
    """Decode snippet bytes, wording a bad start byte as CPython's tokenizer does."""
    try:
        return source.decode("utf-8")
    except UnicodeDecodeError as exc:
        line = source.count(b"\n", 0, exc.start) + 1
        octet = f"\\x{source[exc.start]:02x}"
        raise MontyExit(
            EXCEPTION_CLASSES["SyntaxError"](
                f"Non-UTF-8 code starting with '{octet}' on line {line}, but no encoding "
                "declared; see https://peps.python.org/pep-0263/ for details",
                (filename, line, 1, None),
            )
        ) from None


def _modernise(exc: BaseException) -> BaseException:
    """Rewrite an older host's message for the same failure into the 3.15 wording."""
    newer = _LEGACY_MESSAGES.get(str(exc))
    if newer is None:
        return exc
    try:
        return type(exc)(newer)
    except (TypeError, ValueError):
        return exc


class Interpreter:
    """One sandboxed session's evaluator."""

    def __init__(
        self,
        program: Any,
        sink: Any,
        external_lookup: dict[str, Any],
        limits: Any = None,
        session_zone: Any = None,
    ) -> None:
        self.program = program
        # ``from __future__ import annotations``: annotations of every later ``def`` and class
        # body are stored as text (PEP 563), as CPython's compiler does.
        self.future_annotations = False
        self.typing: Any = None
        self.sink = sink
        self.external_lookup = external_lookup
        # The checkout's ``timezone=``: ``None`` is UTC, an IANA name, or ``(offset, name)``.
        # ``session_zone_installer`` is set by the ``datetime``/``time`` builders, which read it.
        self.session_zone = session_zone
        self.session_zone_installer: Any = None
        self.builtins: dict[str, Any] = {}
        self.object_class = make_object_class()
        self._modules: dict[str, Any] = {}
        # The class-body frame of every sandbox class, for PEP 649 annotation evaluation.
        self._class_frames: Any = weakref.WeakKeyDictionary()
        self._max_depth = 1000
        self.max_iterations: int | None = None
        # Budgets: one tracker per session, built from the checkout's ``limits=`` when they are
        # known and from the reference defaults otherwise.
        self.resources = _tracker_for(limits)
        self._resource_ticks = 0
        self._execution_depth = 0
        self._local = threading.local()
        from pymonty.rt.builtins import (
            _GENERATOR_TYPE,
            CALLABLE_ITERATOR_TYPE,
            _CallUntil,
            make_builtins,
        )

        self.builtins = make_builtins(self)
        self.native_classes: dict[type, NativeClass] = {
            value.cls: value for value in self.builtins.values() if isinstance(value, NativeClass)
        }
        #: The module a native class reports as ``__module__``, filled in as modules are built.
        self.native_modules: dict[Any, str] = {}
        # ``typing``'s value types exist before the module is imported: ``list[int]`` builds a
        # ``types.GenericAlias`` and ``int | None`` a ``typing.Union`` either way.
        from pymonty.rt.typing_rt import register_types

        register_types(self)
        # A generator expression is a generator to a snippet: it answers ``types.GeneratorType``
        # and ``type()`` the way a generator function's does, though it runs without a thread.
        self.native_classes.setdefault(_GeneratedExpression, _GENERATOR_TYPE)
        self.native_classes.setdefault(_SequenceIterator, _ITERATOR_TYPE)
        self.native_classes.setdefault(_CallUntil, CALLABLE_ITERATOR_TYPE)
        self._externals: dict[str, Any] = {}
        self._generators: weakref.WeakSet[Any] = weakref.WeakSet()
        # Phase P3 captures: when on, every park records a Suspension on this list.
        self.capture_suspensions = False
        # The C types whose members replay ``readonly attribute`` when a snippet writes them.
        self.readonly_types: set[type] = {range, slice, complex}
        self._buffer_exports: dict[int, list[Any]] = {}
        self.suspensions: list[Suspension] = []
        # Phase P3 host boundaries: a parking feed installs its driver here, which turns the host
        # hooks in ``rt.suspension`` on; ``feed_run`` instead records host calls in
        # ``host_journal`` and charges them against ``max_suspensions``.
        self.park_on_host: Any = None
        # ``eval``/``exec`` with an explicit namespace binds names only from that namespace,
        # so host-name resolution is off while its body runs.
        self._externals_off = 0
        self.host_journal: list[dict[str, Any]] | None = None
        self.suspensions_allowed: int | None = None
        self.suspension_count = 0

    # -- entry points
    def run_module(self, frame: Frame) -> Any:
        """Execute the module body, returning the last expression statement's value.

        One feed: both execution-time budgets start here, and the clock runs only while the body
        does — ``eval``/``exec`` re-enter this method, and their time is the feed's only once.
        """
        self._local.frame = frame
        body = self.program.module["body"]
        outer = self._execution_depth == 0
        if outer:
            self.sync_session_zone()
            self.resources.on_feed_start()
            self.resources.on_execution_start()
        self._execution_depth += 1
        try:
            return self._exec_module(body, frame)
        finally:
            self._execution_depth -= 1
            if outer:
                self.resources.on_execution_stop()

    def sync_session_zone(self) -> None:
        """Let the stdlib put this session's ``timezone=`` in force before sandbox code runs.

        The ``datetime``/``time`` builders read one thread-wide zone, so each session installs
        its own at every entry point: two sessions interleaved on one thread then each read the
        zone their checkout named rather than whichever imported the module last.
        """
        installer = self.session_zone_installer
        if installer is not None:
            installer(self)

    def _exec_module(self, body: list[Node], frame: Frame) -> Any:
        # Monty's REPL feeds return the value of the snippet's last expression statement and
        # nothing else: a trailing `if`, `try` or `for` yields None, as it does in CPython.
        result = None
        for stmt in body:
            frame.pos = stmt.span
            value = self.exec_stmt(stmt, frame)
            result = value if stmt.kind == "Expr" else None
        return result

    def park(self, kind: str, payload: Any) -> Suspension | None:
        """Record a suspension before the body parks (only when a caller asked to capture them)."""
        if not self.capture_suspensions:
            return None
        frame = self.current_frame
        suspension = Suspension(
            kind,
            payload,
            None if frame is None else frame.pos,
            None if frame is None else frame.name,
        )
        self.suspensions.append(suspension)
        return suspension

    def resume_suspension(self) -> None:
        """Mark the suspension a resumer just answered as no longer live."""
        if self.suspensions:
            self.suspensions[-1].close()

    def track_generator(self, generator: Any) -> None:
        """Remember a live generator so a closing session can unpark its thread."""
        self._generators.add(generator)

    def close_generators(self) -> None:
        """Close every live generator and task: each hand-off thread then finishes and exits."""
        for generator in list(self._generators):
            generator.close_from_outside()
        from pymonty.rt.stdlib.aio import close_loop

        close_loop(self)

    @property
    def current_frame(self) -> Frame | None:
        return getattr(self._local, "frame", None)

    @property
    def depth(self) -> int:
        """The live call depth of *this* execution thread.

        Each asyncio task runs on its own thread, and ``docs/limitations/asyncio.md`` makes the
        recursion budget per task: one task recursing deep must not spend another's headroom.
        """
        return getattr(self._local, "depth", 0)

    @depth.setter
    def depth(self, value: int) -> None:
        self._local.depth = value

    # -- resource budgets
    @property
    def max_depth(self) -> int:
        """The live recursion ceiling: the tracker's ``max_recursion_depth``, never relaxed.

        The checkout also writes this attribute with the session's recursion limit, so taking the
        lower of the two keeps a ``limits=`` ceiling in force however it reached the interpreter.
        """
        ceiling = self.resources.max_recursion_depth
        return self._max_depth if self._max_depth <= ceiling else ceiling

    @max_depth.setter
    def max_depth(self, value: int) -> None:
        self._max_depth = value

    def configure_resources(self, tracker: ResourceTracker) -> ResourceTracker:
        """Install a session's budgets; the recursion ceiling follows the tracker's own."""
        self.resources = tracker
        self._max_depth = tracker.max_recursion_depth
        self._resource_ticks = 0
        return tracker

    def resource_exit(self, error: ResourceError) -> MontyExit:
        """A tripped budget as the sandbox exception it stands for, pinned to the current frame."""
        exit_ = error.to_exit()
        frame = self.current_frame
        if frame is not None:
            exit_.entries.append(frame.entry())
        return exit_

    def _resource_checkpoint(self) -> None:
        """Poll the budgets, one clock read per :data:`LOOP_CHECK_INTERVAL` checkpoints.

        Called from the evaluator's statement, call and iteration points, so a snippet that loops,
        recurses, or walks item after item is stopped with the documented error instead of running
        to the host's own limit. Everything else is a counter bump, so the common node stays cheap.
        """
        self._resource_ticks += 1
        if self._resource_ticks < LOOP_CHECK_INTERVAL:
            return
        self._resource_ticks = 0
        try:
            self.resources.check_memory_time()
        except ResourceError as error:
            raise self.resource_exit(error) from None

    def charge_memory(self, size: int) -> None:
        """Count a value the sandbox just created against ``max_memory`` (see rt.resources)."""
        try:
            self.resources.charge(size)
        except ResourceError as error:
            raise self.resource_exit(error) from None

    def check_list_growth(self, length: int) -> None:
        """Preflight the next doubling of a list this call is building (see ``rt.resources``)."""
        try:
            self.resources.check_growth(length, length, _LIST_ITEM_BYTES)
        except ResourceError as error:
            raise self.resource_exit(error) from None

    def note_binding(self, container: dict[str, Any], name: str, value: Any) -> None:
        """The bytes one name holds changed: charge the difference to ``max_memory``."""
        try:
            self.resources.note_binding(container.get(name), value)
        except ResourceError as error:
            raise self.resource_exit(error) from None

    def note_host_interaction(self) -> None:
        """Count one host round trip against ``max_suspensions``."""
        try:
            self.resources.check_suspension()
        except ResourceError as error:
            raise self.resource_exit(error) from None

    # -- statements
    def exec_block(self, body: list[Node], frame: Frame) -> Any:
        result: Any = _NO_VALUE
        for stmt in body:
            frame.pos = stmt.span
            value = self.exec_stmt(stmt, frame)
            if value is not _NO_VALUE:
                result = value
        return result

    def exec_stmt(self, node: Node, frame: Frame) -> Any:
        self._resource_checkpoint()
        handler = _STATEMENTS.get(node.kind)
        if handler is None:
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    f"{node.kind} statements are not supported by the Monty subset"
                ),
                [frame.entry()],
            )
        try:
            return handler(self, node, frame)
        except MontyExit as exc:
            if not exc.entries:
                exc.entries.append(frame.entry())
            raise
        except RecursionError as exc:
            # The host stack can run out before the sandbox ceiling trips on a very deep call
            # chain; the snippet must still see (and be able to catch) its own RecursionError.
            raise MontyExit(
                EXCEPTION_CLASSES["RecursionError"](str(exc)), [frame.entry()]
            ) from None

    def exec_Expr(self, node: Node, frame: Frame) -> Any:
        return self.eval(node["value"], frame)

    def exec_Pass(self, node: Node, frame: Frame) -> None:
        del node, frame

    def exec_Assign(self, node: Node, frame: Frame) -> None:
        value = self.eval(node["value"], frame)
        for target in node["targets"]:
            self.assign(target, value, frame)

    def exec_AugAssign(self, node: Node, frame: Frame) -> None:
        target = node["target"]
        if target.kind == "Subscript":
            # The object and index are evaluated once, as CPython's own aug-assign does.
            obj = self.eval(target["value"], frame)
            key = self.eval_slice(target["slice"], frame)
            current = ops.getitem(self, obj, key)
            value = ops.augassign(self, node["op"], current, self.eval(node["value"], frame))
            ops.setitem(self, obj, key, value)
            return
        current = self.eval(target, frame)
        value = ops.augassign(self, node["op"], current, self.eval(node["value"], frame))
        self.assign(target, value, frame)

    def exec_AnnAssign(self, node: Node, frame: Frame) -> None:
        target = node["target"]
        annotation = node.get("annotation")
        if target.kind == "Name" and frame.scope.kind == "class":
            # A class body's annotations live in its spec; a module's are checked and dropped
            # (``typing.md``), and a non-name target contributes nothing on either side.
            from pymonty.rt import typing_rt

            owner = frame.owner_class
            spec = frame.locals.get("__annotations__")
            if not isinstance(spec, typing_rt._AnnotationSpec):
                spec = typing_rt.make_spec(
                    self, self.program, frame.globals, frame.locals, is_class=True
                )
                spec.owner = owner
                frame.locals["__annotations__"] = spec
            if annotation is not None:
                spec.record(target["id"], annotation)
        if node.get("value") is not None:
            self.assign(target, self.eval(node["value"], frame), frame)

    def exec_If(self, node: Node, frame: Frame) -> Any:
        if ops.truth(self, self.eval(node["test"], frame)):
            return self.exec_block(node["body"], frame)
        return self.exec_block(node["orelse"], frame)

    def exec_While(self, node: Node, frame: Frame) -> None:
        broke = False
        while ops.truth(self, self.eval(node["test"], frame)):
            try:
                self.exec_block(node["body"], frame)
            except BreakSignal:
                broke = True
                break
            except ContinueSignal:
                continue
        if not broke:
            self.exec_block(node["orelse"], frame)

    def exec_For(self, node: Node, frame: Frame) -> None:
        iterable = self.iterate(self.eval(node["iter"], frame))
        broke = False
        while True:
            ok, value = self.next_item(iterable)
            if not ok:
                break
            self.assign(node["target"], value, frame)
            try:
                self.exec_block(node["body"], frame)
            except BreakSignal:
                broke = True
                break
            except ContinueSignal:
                continue
        if not broke:
            self.exec_block(node["orelse"], frame)

    def exec_Break(self, node: Node, frame: Frame) -> None:
        del node, frame
        raise BreakSignal

    def exec_Continue(self, node: Node, frame: Frame) -> None:
        del node, frame
        raise ContinueSignal

    def exec_Return(self, node: Node, frame: Frame) -> None:
        value = node.get("value")
        raise ReturnSignal(None if value is None else self.eval(value, frame))

    def exec_Raise(self, node: Node, frame: Frame) -> None:
        exc_node = node.get("exc")
        if exc_node is None:
            current = frame.current_exc
            if current is None:
                raise MontyExit(
                    EXCEPTION_CLASSES["RuntimeError"]("No active exception to reraise"),
                    [frame.entry()],
                )
            raise current
        value = self.eval(exc_node, frame)
        value = self._coerce_exception(value)
        handled = self.handled_exception(frame)
        if handled is not None and handled is not value:
            _break_context_cycle(value, handled)
            value.__context__ = handled
        cause_node = node.get("cause")
        cause = None
        if cause_node is not None:
            if cause_node.kind == "Constant" and cause_node["value"] is None:
                value.__cause__ = None
                value.__suppress_context__ = True
            else:
                cause_value = self._coerce_exception(self.eval(cause_node, frame), cause=True)
                value.__cause__ = cause_value
                cause = MontyExit(cause_value, [])
        raise MontyExit(value, [frame.entry()], cause=cause)

    def _coerce_exception(self, value: Any, *, cause: bool = False) -> BaseException:
        if isinstance(value, type) and issubclass(value, BaseException):
            return value()
        if isinstance(value, BaseException):
            return value
        message = (
            "exception causes must derive from BaseException"
            if cause
            else "exceptions must derive from BaseException"
        )
        raise MontyExit(EXCEPTION_CLASSES["TypeError"](message))

    def exec_Try(self, node: Node, frame: Frame) -> Any:
        handlers = node["handlers"]
        result: Any = _NO_VALUE
        try:
            try:
                result = self.exec_block(node["body"], frame)
            except MontyExit as exc:
                if exc.uncatchable:
                    raise
                # An exception a native raised without going through ``fail`` still chains to
                # the one being handled, as CPython records the context when it propagates.
                self.stamp_context(exc.value, frame)
                handler = self._matching_handler(handlers, exc, frame)
                if handler is None:
                    raise
                name = handler.get("name")
                previous = frame.current_exc
                frame.current_exc = exc
                if name:
                    frame.store(name, exc.value)
                stack = getattr(self, "_handled_stack", None)
                if stack is None:
                    stack = self._handled_stack = []
                stack.append(exc.value)
                try:
                    result = self.exec_block(handler["body"], frame)
                finally:
                    stack.pop()
                    frame.current_exc = previous
                    if name:
                        frame.locals.pop(name, None)
            else:
                result = self.exec_block(node["orelse"], frame)
        except BaseException as exc:
            # A terminal resource error unwinds without running the ``finally`` block, the way the
            # reference reaches the host: nothing in the snippet may observe or delay it.
            if isinstance(exc, MontyExit) and exc.uncatchable:
                raise
            self.exec_block(node["finalbody"], frame)
            raise
        else:
            self.exec_block(node["finalbody"], frame)
        return result

    def _matching_handler(self, handlers: list[Node], exc: MontyExit, frame: Frame) -> Node | None:
        for handler in handlers:
            type_node = handler.get("type")
            if type_node is None:
                return handler
            target = self.eval(type_node, frame)
            if self.matches_exception(exc.value, target):
                return handler
        return None

    def handled_exception(self, frame: Frame | None) -> BaseException | None:
        """The exception CPython considers handled here: this frame's, else the innermost."""
        if frame is not None and frame.current_exc is not None:
            return frame.current_exc.value
        stack = getattr(self, "_handled_stack", None)
        return stack[-1] if stack else None

    def exception_class(self, target: Any) -> type:
        """The host exception class a ``except`` target names."""
        if isinstance(target, NativeClass):
            # A module's exception class is exported wrapped, so ``except`` must unwrap it.
            target = target.cls
        if isinstance(target, type) and issubclass(target, BaseException):
            return target
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                "catching classes that do not inherit from BaseException is not allowed"
            )
        )

    def matches_exception(self, value: BaseException, target: Any) -> bool:
        if isinstance(target, tuple):
            # CPython validates the whole tuple one level deep before matching any entry, so a
            # bad entry after a matching one is still the TypeError, and a nested tuple is bad.
            classes = [self.exception_class(item) for item in target]
            return any(isinstance(value, klass) for klass in classes)
        return isinstance(value, self.exception_class(target))

    def exec_With(self, node: Node, frame: Frame) -> None:
        self._exec_with(node["items"], 0, node["body"], frame, node)

    def _exec_with(
        self, items: list[Node], index: int, body: list[Node], frame: Frame, statement: Node
    ) -> None:
        if index == len(items):
            self.exec_block(body, frame)
            return
        item = items[index]
        manager = self.eval(item["context_expr"], frame)
        enter, exit_ = self._with_methods(manager, frame)
        value = self.call(enter, (), {}, frame)
        try:
            # The `as` target is bound inside the protected region, so a failing unpack still
            # runs `__exit__` with the error in flight.
            target = item.get("optional_vars")
            if target is not None:
                self.assign(target, value, frame)
            self._exec_with(items, index + 1, body, frame, statement)
        except MontyExit as exc:
            if exc.uncatchable:
                raise
            # The third argument is always None, matching docs/limitations/with.md.
            try:
                suppressed = self.call(exit_, (type(exc.value), exc.value, None), {}, frame)
            except MontyExit as exit_exc:
                if not exit_exc.uncatchable:
                    # An ``__exit__`` that raises chains to the body's exception, as CPython
                    # records the context while the body's error is still in flight.
                    self.stamp_context(exit_exc.value, frame, handled=exc.value)
                raise
            if not ops.truth(self, suppressed):
                raise
        except BaseException as exc:
            if isinstance(exc, MontyExit) and exc.uncatchable:
                raise
            self.call(exit_, (None, None, None), {}, frame)
            raise
        else:
            # CPython blames the `with` statement for a failure on the normal-exit path, not the
            # body line the frame had reached when the body finished.
            saved = frame.pos
            frame.pos = statement.span
            try:
                self.call(exit_, (None, None, None), {}, frame)
            finally:
                frame.pos = saved

    def _with_methods(self, manager: Any, frame: Frame) -> tuple[Any, Any]:
        """The ``with`` statement's ``__enter__``/``__exit__``, looked up on the type.

        CPython checks ``__exit__`` first and spells a missing one as the context-manager
        protocol TypeError; an instance attribute never shadows either hook.
        """
        found: dict[str, Any] = {}
        for name in ("__exit__", "__enter__"):
            try:
                found[name] = self._type_attribute(manager, name)
            except MontyExit as exc:
                if not isinstance(exc.value, AttributeError):
                    raise
                found[name] = None
        if found["__exit__"] is None or found["__enter__"] is None:
            missing = "__exit__" if found["__exit__"] is None else "__enter__"
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"'{self.type_name(manager)}' object does not support the context manager "
                    f"protocol (missed {missing} method)"
                ),
                [frame.entry()],
            )
        return found["__enter__"], found["__exit__"]

    def _type_attribute(self, obj: Any, name: str) -> Any:
        """Read ``name`` the way the interpreter looks up a special method: on the class.

        A class member always wins over an instance attribute; a class that has none still
        reaches a module-provided hook through the normal lookup, which is how the
        host-backed context managers in the standard library expose ``__enter__``/``__exit__``.
        """
        if isinstance(obj, SandboxInstance):
            found, attr = obj.cls.lookup(name)
            if found:
                return self.bind_descriptor(attr, obj, obj.cls)
        return self.getattr(obj, name)

    def exec_Assert(self, node: Node, frame: Frame) -> None:
        """``docs/limitations/assert.md``: a failed assert carries an introspected text.

        A single binary comparison substitutes both operands' ``repr``s (each evaluated once); any
        other failing test shows the falsy value's repr, except a literal ``False``, which adds
        nothing and so raises a message-less ``AssertionError`` as CPython does. An explicit
        message comes first, with the detail appended on a new line.
        """
        test = node["test"]
        detail: str | None
        if test.kind == "Compare" and len(test["ops"]) == 1:
            left = self.eval(test["left"], frame)
            operator_name = test["ops"][0]
            right = self.eval(test["comparators"][0], frame)
            if ops.truth(self, ops.compare_op(self, operator_name, left, right)):
                return
            detail = self._assert_comparison(left, operator_name, right)
        else:
            value = self.eval(test, frame)
            if ops.truth(self, value):
                return
            detail = None if value is False else self._assert_repr(value)
        message_node = node.get("msg")
        message = None if message_node is None else self._assert_message(message_node, frame)
        if message:
            text = message if detail is None else f"{message}\nassert {detail}"
        else:
            text = None if detail is None else f"assert {detail}"
        if text is None:
            raise MontyExit(EXCEPTION_CLASSES["AssertionError"](), [frame.entry()])
        raise MontyExit(EXCEPTION_CLASSES["AssertionError"](text), [frame.entry()])

    def _assert_comparison(self, left: Any, operator_name: str, right: Any) -> str | None:
        left_repr = self._assert_repr(left)
        right_repr = self._assert_repr(right)
        if left_repr is None or right_repr is None:
            return None
        symbol = _ASSERT_SYMBOLS.get(operator_name, operator_name)
        return f"{left_repr} {symbol} {right_repr}"

    def _assert_repr(self, value: Any) -> str | None:
        """An operand's repr, capped as documented; a raising ``__repr__`` drops the detail."""
        try:
            return _clipped(repr_of(self, value))
        except MontyExit as exc:
            if exc.uncatchable:
                raise
            return None

    def _assert_message(self, node: Node, frame: Frame) -> str | None:
        """The explicit message's ``str``; one that raises or is empty is treated as absent."""
        try:
            return str_of(self, self.eval(node, frame))
        except MontyExit as exc:
            if exc.uncatchable:
                raise
            return None

    def exec_Delete(self, node: Node, frame: Frame) -> None:
        for target in node["targets"]:
            self._delete_target(target, frame)

    def _delete_target(self, target: Node, frame: Frame) -> None:
        kind = target.kind
        if kind == "Name":
            frame.delete(target["id"])
        elif kind == "Attribute":
            self.delattr(self.eval(target["value"], frame), target["attr"])
        elif kind == "Subscript":
            obj = self.eval(target["value"], frame)
            ops.delitem(self, obj, self.eval(target["slice"], frame))
        elif kind in ("Tuple", "List"):
            for item in target["elts"]:
                self._delete_target(item, frame)
        else:
            raise MontyExit(
                EXCEPTION_CLASSES["SyntaxError"]("cannot delete this expression"), [frame.entry()]
            )

    def exec_Global(self, node: Node, frame: Frame) -> None:
        del node, frame

    def exec_Nonlocal(self, node: Node, frame: Frame) -> None:
        del node, frame

    def exec_FunctionDef(self, node: Node, frame: Frame) -> None:
        function = self.make_function(node, frame)
        result = self._apply_decorators(node, function, frame)
        frame.store(node["name"], result)

    def exec_AsyncFunctionDef(self, node: Node, frame: Frame) -> None:
        self.exec_FunctionDef(node, frame)

    def annotation_spec(
        self, node: Node, args: Node, frame: Frame, function: SandboxFunction
    ) -> Any:
        """A ``def``'s annotations, compiled in declaration order (PEP 649).

        Positional-only parameters come first, then regular ones, ``*args``, the keyword-only
        ones, ``**kwargs`` and finally ``return`` — the order ``get_type_hints`` reports.
        """
        from pymonty.rt import typing_rt

        spec = typing_rt.make_spec(self, self.program, frame.globals)
        spec.owner = function
        for field in ("posonlyargs", "args", "vararg", "kwonlyargs", "kwarg"):
            entry = args.get(field)
            candidates = (entry,) if isinstance(entry, Node) else tuple(entry or ())
            for arg in candidates:
                annotation = arg.get("annotation")
                if annotation is not None:
                    spec.record(arg["arg"], annotation)
        returns = node.get("returns")
        if returns is not None:
            spec.record("return", returns)
        return spec

    def exec_ClassDef(self, node: Node, frame: Frame) -> None:
        # CPython's order: decorator expressions, then bases, then class keywords in source
        # order, then the body, then __set_name__/__init_subclass__, then the decorators.
        decorators = [self.eval(item, frame) for item in node.get("decorator_list") or ()]
        bases: list[Any] = []
        for base in node["bases"]:
            if base.kind == "Starred":
                # ``class C(*bases)`` unpacks in place, in source order, as CPython does.
                bases.extend(self.to_list(self.eval(base["value"], frame)))
            else:
                bases.append(self.eval(base, frame))
        keywords: dict[str, Any] = {}
        for keyword in node.get("keywords") or ():
            value = self.eval(keyword["value"], frame)
            if keyword.get("arg") != "metaclass":
                keywords[keyword["arg"]] = value
        if not bases:
            bases = [self.object_class]
        module = frame.globals.get("__name__")
        if not isinstance(module, str):
            module = "__main__"
        qualname = self.qualified_name(node["name"], frame)
        namespace: dict[str, Any] = {"__module__": module, "__qualname__": qualname}
        # A class compiled from a vendored module carries its module in the display name, as a
        # CPython class does; ``__name__`` still reads bare and ``__module__`` reads the module.
        display = node["name"] if module == "__main__" else f"{module}.{node['name']}"
        doc = _docstring(node["body"])
        if doc is not None:
            # CPython binds the docstring in the class namespace before the body runs, so a
            # body that reads ``__doc__`` sees it; assigning it there still overrides it.
            namespace["__doc__"] = doc
        cls = SandboxClass(display, node["name"], tuple(bases), namespace, self)
        class_frame = Frame(
            node["name"],
            node.scope,
            namespace,
            frame.globals,
            frame,
            self,
            owner_class=cls,
            qualname=qualname,
        )
        self._class_frames[cls] = class_frame
        try:
            self.exec_block(node["body"], class_frame)
        except MontyExit as exc:
            # A body that raises names the class among the frames, as CPython's traceback does.
            if not exc.entries or exc.entries[0].function_name != node["name"]:
                exc.entries.insert(0, class_frame.entry())
            raise
        self.set_class_hooks(cls, keywords)
        result: Any = cls
        declared = list(node.get("decorator_list") or ())
        for decorator, callable_ in zip(reversed(declared), reversed(decorators), strict=True):
            result = self._call_decorator(callable_, result, decorator, frame)
        frame.store(node["name"], result)

    def set_class_hooks(self, cls: SandboxClass, keywords: dict[str, Any]) -> None:
        """Notify a new class's descriptors, then run its nearest ``__init_subclass__``."""
        for name, value in list(cls.namespace.items()):
            hook = self._descriptor_hook(value, "__set_name__")
            if hook is not None:
                self.call(hook, (cls, name), {}, None)
        if "__eq__" in cls.namespace and "__hash__" not in cls.namespace:
            # ``type`` gives a class that defines equality the identity-hash opt-out, so its
            # instances are unhashable until the body writes ``__hash__`` too.
            cls.namespace["__hash__"] = None
        for name in _IMPLICIT_CLASSMETHODS:
            member = cls.namespace.get(name)
            if isinstance(member, SandboxFunction):
                # ``type.__new__`` wraps these two hooks in a classmethod, so a body's plain
                # ``def`` binds the class; assigning one after creation does not.
                cls.namespace[name] = classmethod(member)
        found, hook = False, None
        for klass in cls.mro[1:]:
            if "__init_subclass__" in klass.namespace:
                found, hook = True, klass.namespace["__init_subclass__"]
                break
        if not found:
            if keywords:
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"{cls.bare_name()}.__init_subclass__() takes no keyword arguments"
                    )
                )
            return
        self.call(self.bind_descriptor(hook, cls, cls), (), dict(keywords), None)

    def _descriptor_hook(self, value: Any, name: str) -> Any:
        """The ``value.__set_name__`` a class body's member exposes, or None."""
        if isinstance(value, SandboxInstance):
            found, attr = value.cls.lookup(name)
            if not found:
                return None
            return self.bind_descriptor(attr, value, value.cls)
        if isinstance(value, SandboxClass | SandboxFunction | NativeClass | NativeFunction | type):
            return None
        try:
            hook = getattr(value, name, None)
        except MontyExit:
            # A sandbox value that delegates attribute reads (a typing alias to its origin) may
            # answer the probe with a sandbox ``AttributeError``: that means "no hook".
            return None
        if hook is None:
            return None
        return NativeFunction(name, hook)

    def _apply_decorators(self, node: Node, value: Any, frame: Frame) -> Any:
        # CPython evaluates the decorator expressions top-down and applies them bottom-up.
        declared = list(node.get("decorator_list") or ())
        decorators = [self.eval(item, frame) for item in declared]
        for decorator, func in zip(reversed(declared), reversed(decorators), strict=True):
            value = self._call_decorator(func, value, decorator, frame)
        return value

    def _call_decorator(self, func: Any, value: Any, decorator: Node, frame: Frame) -> Any:
        """Apply one decorator with its own expression as the calling position.

        ``decorator__class_traceback`` pins that a stack names the decorator that raised, not the
        ``def``/``class`` statement the whole application belongs to.
        """
        saved = frame.pos
        frame.pos = decorator.span
        try:
            return self.call(func, (value,), {}, frame)
        finally:
            frame.pos = saved

    def qualified_name(self, name: str, frame: Frame) -> str:
        """``__qualname__`` of a function or class defined directly in ``frame``."""
        if not frame.qualname or name in frame.scope.globals_decl:
            # A ``def`` its enclosing scope declares ``global`` lands in the module's globals,
            # so CPython qualifies it by its bare name.
            return name
        if frame.scope.kind in ("function", "lambda"):
            return f"{frame.qualname}.<locals>.{name}"
        return f"{frame.qualname}.{name}"

    def make_function(self, node: Node, frame: Frame) -> SandboxFunction:
        name = node.get("name") or "<lambda>"
        scope = node.scope
        if scope is None:
            # A `def`/`lambda` written inside an assignment or `for` target is never reached by
            # the scope analyser's expression walk, so it arrives without a scope of its own.
            from pymonty.parser.scope import ScopeInfo

            scope = ScopeInfo("lambda" if node.kind == "Lambda" else "function", node, None)
            node.scope = scope
        function = SandboxFunction(
            name,
            self.qualified_name(name, frame),
            node,
            scope,
            frame,
            self,
            is_lambda=node.kind == "Lambda",
            is_generator=_has_yield(node),
            is_async=node.kind == "AsyncFunctionDef",
        )
        function.globals = frame.globals
        args = node.get("args")
        if args is not None:
            function.defaults = tuple(
                self.eval(item, frame) for item in args.get("defaults") or ()
            )
            kwdefaults: dict[str, Any] = {}
            for kwonly, default in zip(
                args.get("kwonlyargs") or (), args.get("kw_defaults") or (), strict=False
            ):
                if default is not None:
                    kwdefaults[kwonly["arg"]] = self.eval(default, frame)
            function.kwdefaults = kwdefaults
            function.annotations = self.annotation_spec(node, args, frame, function)
        if frame.scope.kind == "class":
            function.owner_class = frame.owner_class
        body = node.get("body")
        if isinstance(body, list):
            function.doc = _docstring(body)
        return function

    def exec_Import(self, node: Node, frame: Frame) -> None:
        from pymonty.rt.modules import import_module

        for alias in node["names"]:
            dotted = alias["name"]
            module = import_module(self, dotted)
            asname = alias.get("asname")
            if asname:
                frame.store(asname, module)
            elif "." in dotted:
                frame.store(dotted.split(".")[0], import_module(self, dotted.split(".")[0]))
            else:
                frame.store(dotted, module)

    def exec_ImportFrom(self, node: Node, frame: Frame) -> None:
        from pymonty.rt.modules import import_from, import_from_name, star_bind

        if node.get("module") == "__future__" and not (node.get("level") or 0):
            self.future_import(node["names"], frame)
            return
        module = import_from(self, node["module"] or "", node.get("level") or 0, frame)
        for alias in node["names"]:
            if alias["name"] == "*":
                star_bind(self, module, frame)
                continue
            value = import_from_name(self, module, alias["name"])
            frame.store(alias.get("asname") or alias["name"], value)

    def future_import(self, names: list[Any], frame: Frame) -> None:
        """``from __future__ import ...``: a compiler directive that binds nothing."""
        for alias in names:
            name = alias["name"]
            if alias.get("asname"):
                raise MontyExit(
                    EXCEPTION_CLASSES["NotImplementedError"](
                        "The monty syntax parser does not yet support aliasing a "
                        "`__future__` feature"
                    ),
                    [frame.entry()],
                )
            if name == "barry_as_FLUFL":
                raise MontyExit(
                    EXCEPTION_CLASSES["NotImplementedError"](
                        "The monty syntax parser does not yet support the "
                        "'barry_as_FLUFL' future feature"
                    ),
                    [frame.entry()],
                )
            if name == "annotations":
                # PEP 563: every later ``def`` and class body stores its annotations as text.
                self.future_annotations = True

    def exec_Match(self, node: Node, frame: Frame) -> None:
        subject = self.eval(node["subject"], frame)
        for case in node["cases"]:
            captures: dict[str, Any] = {}
            if not self.match_pattern(case["pattern"], subject, captures, frame):
                continue
            for name, value in captures.items():
                frame.store(name, value)
            guard = case.get("guard")
            if guard is not None and not ops.truth(self, self.eval(guard, frame)):
                continue
            self.exec_block(case["body"], frame)
            return

    # -- assignments
    def assign(self, target: Node, value: Any, frame: Frame) -> None:
        kind = target.kind
        if kind == "Name":
            frame.store(target["id"], value)
            return
        if kind == "Attribute":
            obj = self.eval(target["value"], frame)
            self.setattr(obj, target["attr"], value)
            return
        if kind == "Subscript":
            obj = self.eval(target["value"], frame)
            ops.setitem(self, obj, self.eval(target["slice"], frame), value)
            return
        if kind in ("Tuple", "List"):
            self._unpack(target["elts"], value, frame)
            return
        if kind == "Starred":
            self.assign(target["value"], value, frame)
            return
        raise MontyExit(
            EXCEPTION_CLASSES["SyntaxError"]("cannot assign to this expression"), [frame.entry()]
        )

    def _unpack(self, targets: list[Node], value: Any, frame: Frame) -> None:
        star_index = None
        for index, target in enumerate(targets):
            if target.kind == "Starred":
                star_index = index
                break
        if star_index is None:
            items = self._unpack_items(value, len(targets), frame)
            for target, item in zip(targets, items, strict=True):
                self.assign(target, item, frame)
            return
        before = targets[:star_index]
        after = targets[star_index + 1 :]
        needed = len(before) + len(after)
        items = self._unpack_rest(value, frame)
        if len(items) < needed:
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"](
                    f"not enough values to unpack (expected at least {needed}, got {len(items)})"
                ),
                [frame.entry()],
            )
        for target, item in zip(before, items[: len(before)], strict=True):
            self.assign(target, item, frame)
        middle = items[len(before) : len(items) - len(after)]
        self.assign(targets[star_index]["value"], middle, frame)
        for target, item in zip(after, items[len(items) - len(after) :], strict=True):
            self.assign(target, item, frame)

    def _unpack_items(self, value: Any, count: int, frame: Frame) -> list[Any]:
        """Exactly ``count`` items of ``value``, with CPython's two unpacking errors."""
        if isinstance(value, tuple | list):
            if len(value) != count:
                raise self._unpack_size_error(count, len(value), frame)
            return list(value)
        # A sized value reports its total; an iterator stops at the first surplus item, so it
        # has none and the rest stays available. Sizing is what keeps a huge ``range`` from
        # being walked: ``len()`` refuses it at once.
        total = self._unpack_total(value)
        items = self._unpack_rest(value, frame, limit=count + 1)
        if len(items) == count:
            return items
        if len(items) > count:
            if total is None:
                raise MontyExit(
                    EXCEPTION_CLASSES["ValueError"](
                        f"too many values to unpack (expected {count})"
                    ),
                    [frame.entry()],
                )
            raise self._unpack_size_error(count, total, frame)
        raise self._unpack_size_error(count, len(items), frame)

    def _unpack_total(self, value: Any) -> int | None:
        """The total CPython reports for a surplus item, or None when it stops instead.

        Only a list, tuple or dict has its length reported; every other value is walked, so
        the first surplus item ends the unpacking and there is no total to name. Nothing is
        sized by walking, which keeps a huge ``range`` from being materialised.
        """
        if isinstance(value, dict | list | tuple):
            return len(value)
        return None

    def _unpack_rest(self, value: Any, frame: Frame, limit: int | None = None) -> list[Any]:
        """Items of ``value``, stopping after ``limit`` of them when one is given."""
        try:
            iterator = self.iterate(value)
        except MontyExit as exc:
            if not isinstance(exc.value, TypeError) or self._opts_out_of_iter(value):
                raise
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"cannot unpack non-iterable {self.type_name(value)} object"
                ),
                exc.entries or [frame.entry()],
            ) from None
        out: list[Any] = []
        while limit is None or len(out) < limit:
            ok, item, _stop = self.next_or_stop(iterator)
            if not ok:
                break
            out.append(item)
            if len(out) % LOOP_CHECK_INTERVAL == 0:
                self.check_list_growth(len(out))
        return out

    def _unpack_size_error(self, expected: int, actual: int | None, frame: Frame) -> MontyExit:
        if actual is None:
            message = f"too many values to unpack (expected {expected})"
        elif actual < expected:
            message = f"not enough values to unpack (expected {expected}, got {actual})"
        else:
            message = f"too many values to unpack (expected {expected}, got {actual})"
        return MontyExit(EXCEPTION_CLASSES["ValueError"](message), [frame.entry()])

    def _opts_out_of_iter(self, value: Any) -> bool:
        """Is ``value`` non-iterable only because its class sets ``__iter__ = None``?"""
        if not isinstance(value, SandboxInstance):
            return False
        found, attr = value.cls.lookup("__iter__")
        return found and attr is None

    # -- expressions
    def eval(self, node: Node, frame: Frame) -> Any:
        handler = _EXPRESSIONS.get(node.kind)
        if handler is None:
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    f"{node.kind} expressions are not supported by the Monty subset"
                ),
                [frame.entry()],
            )
        try:
            return handler(self, node, frame)
        except MontyExit as exc:
            # A handler that refuses without naming a position still reports this expression's
            # line, which is what a traceback block in the corpus shows.
            if not exc.entries:
                exc.entries.append(frame.entry())
            raise

    def eval_Constant(self, node: Node, frame: Frame) -> Any:
        del frame
        return node["value"]

    def eval_Name(self, node: Node, frame: Frame) -> Any:
        value = frame.load(node["id"])
        if isinstance(value, DeferredName):
            return deferred_name(self, value, node, frame)
        return value

    def eval_Attribute(self, node: Node, frame: Frame) -> Any:
        return self.getattr(self.eval(node["value"], frame), node["attr"])

    def eval_Subscript(self, node: Node, frame: Frame) -> Any:
        obj = self.eval(node["value"], frame)
        return ops.getitem(self, obj, self.eval_slice(node["slice"], frame))

    def eval_slice(self, node: Node, frame: Frame) -> Any:
        if node.kind == "Slice":
            lower = node.get("lower")
            upper = node.get("upper")
            step = node.get("step")
            return slice(
                None if lower is None else self.eval(lower, frame),
                None if upper is None else self.eval(upper, frame),
                None if step is None else self.eval(step, frame),
            )
        if node.kind == "Tuple":
            return tuple(self.eval_slice(item, frame) for item in node["elts"])
        return self.eval(node, frame)

    def eval_Slice(self, node: Node, frame: Frame) -> Any:
        return self.eval_slice(node, frame)

    def eval_BinOp(self, node: Node, frame: Frame) -> Any:
        left = self.eval(node["left"], frame)
        right = self.eval(node["right"], frame)
        return ops.binop(self, node["op"], left, right)

    def eval_UnaryOp(self, node: Node, frame: Frame) -> Any:
        return ops.unary(self, node["op"], self.eval(node["operand"], frame))

    def eval_BoolOp(self, node: Node, frame: Frame) -> Any:
        values = node["values"]
        is_and = node["op"] == "And"
        result = self.eval(values[0], frame)
        for value in values[1:]:
            truthy = ops.truth(self, result)
            if is_and and not truthy:
                return result
            if not is_and and truthy:
                return result
            result = self.eval(value, frame)
        return result

    def eval_Compare(self, node: Node, frame: Frame) -> Any:
        # A comparison yields its hook's own answer; a chain stops at the first falsy link, which
        # CPython leaves on the stack as the chain's value.
        left = self.eval(node["left"], frame)
        operator_names = node["ops"]
        comparators = node["comparators"]
        if len(operator_names) == 1:
            # A single comparison is the operator's own result, not a coerced truth value.
            return ops.compare_op(self, operator_names[0], left, self.eval(comparators[0], frame))
        result: Any = True
        links = len(operator_names)
        for index, (operator_name, comparator) in enumerate(
            zip(operator_names, comparators, strict=True)
        ):
            right = self.eval(comparator, frame)
            result = ops.compare_op(self, operator_name, left, right)
            if index < links - 1 and not ops.truth(self, result):
                return result
            left = right
        return result

    def eval_IfExp(self, node: Node, frame: Frame) -> Any:
        if ops.truth(self, self.eval(node["test"], frame)):
            return self.eval(node["body"], frame)
        return self.eval(node["orelse"], frame)

    def eval_NamedExpr(self, node: Node, frame: Frame) -> Any:
        value = self.eval(node["value"], frame)
        target = node["target"]
        self._store_walrus(frame, target["id"], value)
        return value

    def _store_walrus(self, frame: Frame, name: str, value: Any) -> None:
        if frame.scope.kind != "comprehension" or name in frame.scope.locals:
            frame.store(name, value)
            return
        holder = frame.parent
        while holder is not None:
            if holder.scope.kind != "comprehension" and name in holder.scope.locals:
                holder.store(name, value)
                return
            holder = holder.parent
        frame.store(name, value)

    def eval_List(self, node: Node, frame: Frame) -> Any:
        return self._build_sequence(node["elts"], frame, list)

    def eval_Tuple(self, node: Node, frame: Frame) -> Any:
        return self._build_sequence(node["elts"], frame, tuple)

    def eval_Set(self, node: Node, frame: Frame) -> Any:
        return self._build_sequence(node["elts"], frame, set)

    def _set_elements(self, elts: list[Node], frame: Frame) -> list[Any]:
        """A set literal's elements; a non-iterable ``*`` operand names only itself."""
        items: list[Any] = []
        for elt in elts:
            if elt.kind != "Starred":
                items.append(self.eval(elt, frame))
                continue
            value = self.eval(elt["value"], frame)
            try:
                items.extend(self.to_list(value))
            except MontyExit as exc:
                if not isinstance(exc.value, TypeError):
                    raise
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"'{self.type_name(value)}' object is not iterable"
                    ),
                    exc.entries or [frame.entry()],
                ) from None
        return items

    def _build_sequence(self, elts: list[Node], frame: Frame, factory: Any) -> Any:
        items: list[Any] = []
        for elt in elts:
            if elt.kind == "Starred":
                value = self.eval(elt["value"], frame)
                items.extend(self.star_items(value, set_display=factory is set))
            else:
                items.append(self.eval(elt, frame))
        if factory is set:
            return self._build_set(items)
        return factory(items)

    def _build_set(self, items: list[Any]) -> set[Any]:
        """A set display or comprehension, wording an unhashable element CPython's way."""
        result: set[Any] = set()
        for item in items:
            ops.set_add(self, result, item)
        return result

    def eval_Dict(self, node: Node, frame: Frame) -> Any:
        result: dict[Any, Any] = {}
        for key, value in zip(node["keys"], node["values"], strict=True):
            if key is None:
                mapping = self.eval(value, frame)
                if isinstance(mapping, dict):
                    result.update(mapping)
                elif isinstance(mapping, SandboxInstance) and mapping.cls.lookup("keys")[0]:
                    for pair_key in self.iterate(mapping):
                        result[pair_key] = ops.getitem(self, mapping, pair_key)
                elif hasattr(mapping, "keys") and not isinstance(mapping, SandboxInstance):
                    # A host mapping other than ``dict`` (a ``Mapping``-shaped type).
                    for pair_key in list(mapping.keys()):
                        result[pair_key] = mapping[pair_key]
                else:
                    # ``{**value}`` needs a mapping, and CPython names the operand it refused.
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            f"'{self.type_name(mapping)}' object is not a mapping"
                        ),
                        [frame.entry()],
                    )
                continue
            ops.dict_insert(self, result, self.eval(key, frame), self.eval(value, frame))
        return result

    def eval_Lambda(self, node: Node, frame: Frame) -> Any:
        return self.make_function(node, frame)

    def eval_Call(self, node: Node, frame: Frame) -> Any:
        self._resource_checkpoint()
        target = node["func"]
        # A bare name is loaded without ``eval_Name``'s name-lookup park: calling an unresolved
        # name is what a parking feed asks the host for a *function*, not a value.
        func = frame.load(target["id"]) if target.kind == "Name" else self.eval(target, frame)
        args: list[Any] = []
        for arg in node["args"]:
            if arg.kind == "Starred":
                args.extend(self.to_list(self.eval(arg["value"], frame)))
            else:
                args.append(self.eval(arg, frame))
        kwargs: dict[str, Any] = {}
        for keyword in node["keywords"]:
            name = keyword["arg"]
            value = self.eval(keyword["value"], frame)
            if name is None:
                if not isinstance(value, dict):
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            f"Value after ** must be a mapping, not {self.type_name(value)}"
                        ),
                        [frame.entry()],
                    )
                for key, item in value.items():
                    if not isinstance(key, str):
                        raise MontyExit(
                            EXCEPTION_CLASSES["TypeError"]("keywords must be strings"),
                            [frame.entry()],
                        )
                    if key in kwargs:
                        raise MontyExit(
                            EXCEPTION_CLASSES["TypeError"](
                                f"{self.call_display_name(func)}() got multiple values for "
                                f"keyword argument '{key}'"
                            ),
                            [frame.entry()],
                        )
                    kwargs[key] = item
                continue
            if name in kwargs:
                # CPython refuses this at compile time; the parse gate does not yet, so keep a
                # runtime check rather than letting the last keyword win silently.
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"{self.call_display_name(func)}() got multiple values for keyword "
                        f"argument '{name}'"
                    ),
                    [frame.entry()],
                )
            kwargs[name] = value
        if isinstance(func, DeferredName):
            return deferred_call(self, func, tuple(args), kwargs, node, frame)
        if self.park_on_host is not None:
            # A parking feed reports the *call* it stopped in, not the enclosing statement.
            self.park_on_host.call_span = node.span
        return self.call(func, tuple(args), kwargs, frame)

    def eval_JoinedStr(self, node: Node, frame: Frame) -> str:
        parts: list[str] = []
        for value in node["values"]:
            if value.kind == "Constant":
                parts.append(str(value["value"]))
            else:
                parts.append(self._formatted(value, frame))
        return "".join(parts)

    def _formatted(self, node: Node, frame: Frame) -> str:
        value = self.eval(node["value"], frame)
        conversion = node.get("conversion")
        if conversion == -1 or conversion is None:
            pass
        elif conversion in (ord("r"), "r"):
            value = repr_of(self, value)
        elif conversion in (ord("s"), "s"):
            value = str_of(self, value)
        elif conversion in (ord("a"), "a"):
            value = repr_of(self, value).encode("ascii", "backslashreplace").decode("ascii")
        spec_node = node.get("format_spec")
        spec = "" if spec_node is None else self.eval(spec_node, frame)
        return format_of(self, value, spec)

    def eval_FormattedValue(self, node: Node, frame: Frame) -> str:
        return self._formatted(node, frame)

    def eval_Starred(self, node: Node, frame: Frame) -> Any:
        raise MontyExit(
            EXCEPTION_CLASSES["SyntaxError"]("can't use starred expression here"), [frame.entry()]
        )

    def eval_Await(self, node: Node, frame: Frame) -> Any:
        from pymonty.rt.stdlib.aio import await_value

        return await_value(self, self.eval(node["value"], frame), frame)

    def eval_Yield(self, node: Node, frame: Frame) -> Any:
        generator = getattr(frame, "generator", None)
        if generator is None:
            raise MontyExit(
                EXCEPTION_CLASSES["SyntaxError"]("'yield' outside function"), [frame.entry()]
            )
        value_node = node.get("value")
        value = None if value_node is None else self.eval(value_node, frame)
        return generator.yield_value(value)

    def eval_YieldFrom(self, node: Node, frame: Frame) -> Any:
        generator = getattr(frame, "generator", None)
        if generator is None:
            raise MontyExit(
                EXCEPTION_CLASSES["SyntaxError"]("'yield from' outside function"), [frame.entry()]
            )
        sub = self.eval(node["value"], frame)
        return self._yield_from(generator, sub)

    def _yield_from(self, generator: Any, sub: Any) -> Any:
        iterator = self.iterate(sub)
        sent: Any = None
        while True:
            if sent is None:
                ok, value, stop_value = self.next_or_stop(iterator)
                if not ok:
                    return stop_value
            else:
                # A resumed ``yield from`` forwards the sent value to the sub-iterator itself,
                # so one send resumes it once; a plain iterator has no ``send`` to resume. A
                # ``StopIteration`` from that send is the sub-iterator's exhaustion, its value
                # becoming the ``yield from`` result.
                try:
                    value = self.call(self.getattr(sub, "send"), (sent,), {}, None)
                except MontyExit as exc:
                    if isinstance(exc.value, StopIteration):
                        return exc.value.value
                    raise
                except StopIteration as stop:
                    return stop.value
            sent = generator.yield_value(value)

    def next_or_stop(self, iterator: Any) -> tuple[bool, Any, Any]:
        """``next()`` returning exhaustion instead of raising, keeping ``StopIteration.value``."""

        """``next()`` returning exhaustion instead of raising, keeping ``StopIteration.value``."""
        try:
            return True, next(iterator), None
        except StopIteration as stop:
            return False, None, stop.value
        except MontyExit as exc:
            if isinstance(exc.value, StopIteration):
                return False, None, exc.value.value
            raise
        except Exception as exc:
            raise MontyExit(exc) from None

    def eval_ListComp(self, node: Node, frame: Frame) -> list[Any]:
        out: list[Any] = []
        for value in self._comp_iter(node, frame):
            out.append(value)
        return out

    def eval_SetComp(self, node: Node, frame: Frame) -> set[Any]:
        out: set[Any] = set()
        for value in self._comp_iter(node, frame):
            ops.set_add(self, out, value)
        return out

    def eval_DictComp(self, node: Node, frame: Frame) -> dict[Any, Any]:
        out: dict[Any, Any] = {}
        scope = node.scope
        comp_frame = Frame("<dictcomp>", scope, {}, frame.globals, frame, self)
        for _ in self._comp_loop(node, 0, comp_frame, frame):
            ops.dict_insert(
                self, out, self.eval(node["key"], comp_frame), self.eval(node["value"], comp_frame)
            )
        return out

    def eval_GeneratorExp(self, node: Node, frame: Frame) -> Any:
        return _GeneratedExpression(self, node, frame)

    def _comp_iter(self, node: Node, frame: Frame, first: Any = None) -> Any:
        scope = node.scope
        comp_frame = Frame("<comp>", scope, {}, frame.globals, frame, self)
        for _ in self._comp_loop(node, 0, comp_frame, frame, first):
            yield self.eval(node["elt"], comp_frame)

    def _comp_loop(
        self, node: Node, index: int, comp_frame: Frame, outer: Frame, first: Any = None
    ) -> Any:
        generators = node["generators"]
        if index == len(generators):
            yield None
            return
        gen = generators[index]
        if index == 0 and first is not None:
            iterable = first
        else:
            iterable = self.iterate(self.eval(gen["iter"], outer if index == 0 else comp_frame))
        while True:
            ok, value = self.next_item(iterable)
            if not ok:
                break
            self.assign(gen["target"], value, comp_frame)
            if not all(ops.truth(self, self.eval(cond, comp_frame)) for cond in gen["ifs"]):
                continue
            yield from self._comp_loop(node, index + 1, comp_frame, outer)

    # -- patterns
    def match_pattern(
        self, pattern: Node, subject: Any, captures: dict[str, Any], frame: Frame
    ) -> bool:
        kind = pattern.kind
        if kind == "MatchValue":
            value = self.eval(pattern["value"], frame)
            return ops.compare_bool(self, "Eq", subject, value)
        if kind == "MatchSingleton":
            value = pattern["value"]
            if value is None:
                return subject is None
            return subject is value
        if kind == "MatchAs":
            name = pattern.get("name")
            inner = pattern.get("pattern")
            if inner is not None and not self.match_pattern(inner, subject, captures, frame):
                return False
            if name:
                captures[name] = subject
            return True
        if kind == "MatchStar":
            return True
        if kind == "MatchOr":
            for sub in pattern["patterns"]:
                local: dict[str, Any] = {}
                if self.match_pattern(sub, subject, local, frame):
                    captures.update(local)
                    return True
            return False
        if kind == "MatchSequence":
            length = self._sequence_length(subject)
            if length is None:
                return False
            return self._match_sequence(pattern["patterns"], subject, length, captures, frame)
        if kind == "MatchMapping":
            if not isinstance(subject, dict):
                return False
            keys: list[Any] = []
            seen: set[Any] = set()
            for key_node in pattern["keys"]:
                key = self.eval(key_node, frame)
                try:
                    duplicate = key in seen
                    if not duplicate:
                        seen.add(key)
                except TypeError as exc:
                    raise MontyExit(
                        self._unhashable_key_error(key, exc), [frame.entry()]
                    ) from None
                if duplicate:
                    raise MontyExit(
                        EXCEPTION_CLASSES["ValueError"](
                            f"mapping pattern checks duplicate key ({repr_of(self, key)})"
                        ),
                        [frame.entry()],
                    )
                if key not in subject:
                    return False
                keys.append(key)
            for key, sub in zip(keys, pattern["patterns"], strict=True):
                if not self.match_pattern(sub, subject[key], captures, frame):
                    return False
            rest = pattern.get("rest")
            if rest:
                captures[rest] = {key: value for key, value in subject.items() if key not in keys}
            return True
        if kind == "MatchClass":
            cls = self.eval(pattern["cls"], frame)
            if not isinstance(cls, SandboxClass | NativeClass | type):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"]("class pattern must refer to a class")
                )
            if not self.isinstance_(subject, cls):
                return False
            positional = pattern["patterns"]
            if positional and self._self_matching(cls):
                # CPython's self-matching builtin types take one sub-pattern bound to the
                # subject itself: `case str(text)` binds the whole string.
                attributes: list[Any] = self._match_self(cls, len(positional))
            else:
                attributes = self._match_args(cls, len(positional)) if positional else []
            for name, sub in zip(attributes, positional, strict=False):
                if name is _SELF_MATCH:
                    value = subject
                else:
                    if not isinstance(name, str):
                        raise MontyExit(
                            EXCEPTION_CLASSES["TypeError"](
                                f"__match_args__ elements must be strings "
                                f"(got {self.type_name(name)})"
                            )
                        )
                    try:
                        value = self.getattr(subject, name)
                    except MontyExit as exc:
                        if isinstance(exc.value, AttributeError):
                            return False
                        raise
                if not self.match_pattern(sub, value, captures, frame):
                    return False
            used = [name for name in attributes[: len(positional)] if isinstance(name, str)]
            for attr, sub in zip(pattern["kwd_attrs"], pattern["kwd_patterns"], strict=True):
                if attr in used:
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            f"{self.pattern_class_name(cls)}() got multiple sub-patterns "
                            f"for attribute '{attr}'"
                        )
                    )
                try:
                    value: Any = self.getattr(subject, attr)
                except MontyExit as exc:
                    if isinstance(exc.value, AttributeError):
                        return False
                    raise
                if not self.match_pattern(sub, value, captures, frame):
                    return False
            return True
        raise MontyExit(
            EXCEPTION_CLASSES["NotImplementedError"](f"pattern {kind} is not supported")
        )

    def set_element_error(self, item: Any, exc: BaseException | None = None) -> BaseException:
        """CPython's wording for an element a set cannot hash."""
        inner = self.type_name(item)
        text = str(exc) if exc is not None else ""
        marker = "unhashable type: "
        if marker in text:
            inner = text.split(marker, 1)[1].strip("'\"")
        return EXCEPTION_CLASSES["TypeError"](
            f"cannot use '{self.type_name(item)}' as a set element (unhashable type: '{inner}')"
        )

    def dict_key_error(self, key: Any, exc: BaseException | None = None) -> BaseException:
        """CPython's wording for a key a dict cannot hash."""
        inner = self.type_name(key)
        text = str(exc) if exc is not None else ""
        marker = "unhashable type: "
        if marker in text:
            inner = text.split(marker, 1)[1].strip("'\"")
        return EXCEPTION_CLASSES["TypeError"](
            f"cannot use '{self.type_name(key)}' as a dict key (unhashable type: '{inner}')"
        )

    def _unhashable_key_error(self, key: Any, exc: TypeError) -> BaseException:
        """Monty's set-element wording for a mapping-pattern key it cannot hash."""
        text = str(exc)
        marker = "unhashable type: "
        inner = self.type_name(key)
        if marker in text:
            inner = text.split(marker, 1)[1].strip("'\"")
        return EXCEPTION_CLASSES["TypeError"](
            f"cannot use '{self.type_name(key)}' as a set element (unhashable type: '{inner}')"
        )

    def _self_matching(self, cls: Any) -> bool:
        """Does this builtin type bind one positional sub-pattern to the subject itself?

        A subclass inherits the flag, which is how ``collections.Counter`` matches ``case
        Counter(c)``.
        """
        return isinstance(cls, NativeClass) and issubclass(cls.cls, _SELF_MATCH_TUPLE)

    def _match_self(self, cls: Any, wanted: int) -> list[Any]:
        """A self-matching builtin accepts exactly one positional sub-pattern."""
        if wanted > 1:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{self.pattern_class_name(cls)}() accepts 1 positional sub-pattern "
                    f"({wanted} given)"
                )
            )
        return [_SELF_MATCH]

    def _match_args(self, cls: Any, wanted: int) -> list[Any]:
        """``cls.__match_args__``, validated the way CPython validates it for a class pattern."""
        try:
            value = self.getattr(cls, "__match_args__")
        except MontyExit:
            value = ()
        if not wanted and value == ():
            return []
        name = self.pattern_class_name(cls)
        if not isinstance(value, tuple):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{name}.__match_args__ must be a tuple (got {self.type_name(value)})"
                )
            )
        if wanted > len(value):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{name}() accepts {len(value)} positional "
                    f"sub-pattern{'' if len(value) == 1 else 's'} ({wanted} given)"
                )
            )
        return list(value)

    def pattern_class_name(self, cls: Any) -> str:
        if isinstance(cls, SandboxClass):
            return cls.bare_name()
        if isinstance(cls, NativeClass):
            return cls.name
        if isinstance(cls, type):
            return cls.__name__
        return self.type_name(cls)

    def _sequence_length(self, subject: Any) -> int | None:
        """The length a sequence pattern needs up front, or None for a non-sequence.

        CPython asks the sequence for its length before it compares anything, so an empty
        pattern over a ``range`` too long for an ``ssize_t`` raises ``OverflowError`` here
        instead of the pattern materialising it.
        """
        if isinstance(subject, str | bytes | bytearray | dict | set | frozenset):
            return None
        if isinstance(subject, list | tuple):
            return len(subject)
        if isinstance(subject, SandboxInstance):
            found, _ = subject.cls.lookup("__len__")
            return self.length(subject) if found else None
        if hasattr(subject, "__next__"):
            return None
        if hasattr(subject, "__len__") and hasattr(subject, "__getitem__"):
            # ``range``, ``deque`` and the other host sequence types CPython's match accepts.
            return self.length(subject)
        return None

    def _sequence_items(self, subject: Any) -> list[Any]:
        """The items a sequence pattern matches against, once its length is known."""
        if isinstance(subject, list | tuple):
            return list(subject)
        return self.to_list(subject)

    def _match_sequence(
        self,
        patterns: list[Node],
        subject: Any,
        length: int,
        captures: dict[str, Any],
        frame: Frame,
    ) -> bool:
        star = None
        for index, pattern in enumerate(patterns):
            if pattern.kind == "MatchStar":
                star = index
                break
        if star is None:
            if length != len(patterns):
                return False
            items = self._sequence_items(subject)
            for pattern, item in zip(patterns, items, strict=True):
                if not self.match_pattern(pattern, item, captures, frame):
                    return False
            return True
        before = patterns[:star]
        after = patterns[star + 1 :]
        if length < len(before) + len(after):
            return False
        items = self._sequence_items(subject)
        for pattern, item in zip(before, items[: len(before)], strict=True):
            if not self.match_pattern(pattern, item, captures, frame):
                return False
        middle = items[len(before) : len(items) - len(after)]
        star_pattern = patterns[star]
        if star_pattern.get("name"):
            captures[star_pattern["name"]] = middle
        for pattern, item in zip(after, items[len(items) - len(after) :], strict=True):
            if not self.match_pattern(pattern, item, captures, frame):
                return False
        return True

    # -- calling
    def call_display_name(self, func: Any) -> str:
        """How a call-site error names ``func``: ``module.qualname``, as CPython's does."""
        if isinstance(func, BoundMethod):
            if isinstance(func.func, NativeFunction):
                # A bound native method is named for its receiver: ``list.sort()``.
                return f"{self.type_name(func.self_obj)}.{func.func.name}"
            return self.call_display_name(func.func)
        if isinstance(func, SandboxFunction):
            module = function_module(func) or "__main__"
            return f"{module}.{func.qualname}"
        if isinstance(func, SandboxClass):
            return func.bare_name()
        if isinstance(func, NativeClass | NativeFunction | type):
            return func.name if isinstance(func, NativeClass | NativeFunction) else func.__name__
        name = getattr(func, "__name__", None)
        return name if isinstance(name, str) else self.type_name(func)

    def call(
        self, func: Any, args: tuple[Any, ...], kwargs: dict[str, Any], frame: Frame | None
    ) -> Any:
        if isinstance(func, SandboxFunction):
            return self.call_sandbox_function(func, args, kwargs, frame)
        if isinstance(func, BoundMethod):
            return self.call(func.func, (func.self_obj, *args), kwargs, frame)
        if isinstance(func, NativeFunction):
            return self.call_native(func.name, func.func, args, kwargs, frame)
        if isinstance(func, SandboxClass):
            return self.instantiate(func, args, kwargs, frame)
        if isinstance(func, SandboxInstance):
            result = self.call_dunder(func, "__call__", args, kwargs)
            if result is _NOT_IMPLEMENTED:
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"'{self.type_name(func)}' object is not callable"
                    )
                )
            return result
        if isinstance(func, SandboxGenerator):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("generator object is not callable"),
                [frame.entry()] if frame is not None else [],
            )
        if isinstance(func, NativeClass):
            return self.call_native(func.name, func.invoke or func.cls, args, kwargs, frame)
        if isinstance(func, SuperProxy):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("'super' object is not callable"),
                [frame.entry()] if frame is not None else [],
            )
        if isinstance(func, type):
            return self.call_native(func.__name__, func, args, kwargs, frame)
        if callable(func):
            # Not ``getattr(func, "__name__")``: a sandbox-facing host type (a typing alias, a
            # union) refuses dunder lookups, and the name is only for diagnostics anyway.
            return self.call_native(type(func).__name__, func, args, kwargs, frame)
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](f"'{self.type_name(func)}' object is not callable"),
            [frame.entry()] if frame is not None else [],
        )

    def call_native(
        self,
        name: str,
        func: Any,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        frame: Frame | None,
    ) -> Any:
        del name
        previous = getattr(_CURRENT, "interp", None)
        _CURRENT.interp = self
        try:
            return func(*args, **kwargs)
        except MontyExit as exc:
            # A native that raises without naming a frame still reports the caller's line, and a
            # sandbox callback it ran (``re.sub``'s repl) leaves the caller's line to add here.
            if frame is not None and (not exc.entries or exc.entries[-1] != frame.entry()):
                exc.entries.append(frame.entry())
            raise
        except BaseException as exc:
            if isinstance(exc, BreakSignal | ContinueSignal | ReturnSignal | GeneratorExitSignal):
                raise
            if isinstance(exc, TypeError) and "unhashable" in str(exc) and args:
                # A container *constructor* hashes its argument here; the bound methods go
                # through ``ops.reword_bound_hash_error`` below.
                name = getattr(func, "__name__", "")
                if name in ("dict", "set", "frozenset"):
                    role = "dict key" if name == "dict" else "set element"
                    entries = [] if frame is None else [frame.entry()]
                    raise MontyExit(hashing.hashed(self, args[0], role), entries) from None
            if (
                isinstance(exc, ValueError)
                and getattr(func, "__name__", "") == "index"
                and isinstance(getattr(func, "__self__", None), list | tuple)
            ):
                # exception_private.rs keeps the older ``T.index(x): x not in T`` wording and names
                # the type that owns ``index``, so a namedtuple reports ``tuple`` as CPython does.
                receiver = func.__self__
                label = interp_type_name(receiver)
                raise MontyExit(
                    EXCEPTION_CLASSES["ValueError"](f"{label}.index(x): x not in {label}"),
                    [] if frame is None else [frame.entry()],
                ) from None
            if isinstance(exc, TypeError) and "slice indices must be integers" in str(exc):
                # The host spells a str/bytes bound check with 3.12's "or None or"; the
                # reference drops it, a ``None`` bound never reaching here.
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        "slice indices must be integers or have an __index__ method"
                    ),
                    [] if frame is None else [frame.entry()],
                ) from None
            error = self.stamp_context(
                _modernise(
                    ops.reword_argument_type_error(
                        self, ops.reword_bound_hash_error(func, exc), args
                    )
                ),
                frame,
            )
            if frame is not None:
                raise MontyExit(error, [frame.entry()]) from None
            raise MontyExit(error) from None
        finally:
            _CURRENT.interp = previous

    def call_sandbox_function(
        self,
        function: SandboxFunction,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        caller: Frame | None,
    ) -> Any:
        if function.is_generator:
            return SandboxGenerator(self, function, args, kwargs)
        if function.is_async:
            from pymonty.rt.stdlib.aio import Coroutine

            return Coroutine(self, function, args, kwargs)
        self.depth += 1
        try:
            if self.depth > self.max_depth:
                raise MontyExit(
                    EXCEPTION_CLASSES["RecursionError"]("maximum recursion depth exceeded"),
                    [caller.entry()] if caller is not None else [],
                )
            return self.run_function_body(function, args, kwargs, None)
        except MontyExit as exc:
            if caller is not None:
                exc.add_entry(caller.entry())
            raise
        finally:
            self.depth -= 1

    def function_frame(
        self, function: SandboxFunction, args: tuple[Any, ...], generator: Any = None
    ) -> Frame:
        """A fresh frame for one activation of ``function``, with its closure and source."""
        self_obj = args[0] if function.owner_class is not None and args else None
        frame = Frame(
            function.name,
            function.scope,
            {},
            function.globals,
            function.parent_frame,
            self,
            owner_class=function.owner_class,
            self_obj=self_obj,
            qualname=function.qualname,
        )
        if function.parent_frame is not None:
            # The body's source is the feed that *defined* the function, so a suspension (and a
            # traceback) inside it points into that feed even when a later feed calls it.
            frame.program = function.parent_frame.program
        frame.generator = generator  # type: ignore[attr-defined]
        frame.pos = function.node.span
        return frame

    def run_coroutine_body(self, coroutine: Any) -> Any:
        """Run one ``async def`` body on this task's stack, as awaiting its coroutine does."""
        function = coroutine.function
        frame = coroutine.frame
        previous = self.current_frame
        self._local.frame = frame
        try:
            body = function.node["body"]
            self.exec_block(body, frame)
            return None
        except ReturnSignal as signal:
            return signal.value
        finally:
            self._local.frame = previous

    def run_function_body(
        self,
        function: SandboxFunction,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        generator: Any,
    ) -> Any:
        frame = self.function_frame(function, args, generator)
        previous = self.current_frame
        # A call that never binds its arguments has no activation, so CPython reports it at the
        # call sites alone; binding therefore runs before this frame becomes current, and the
        # def-position entry it names is dropped again.
        try:
            self.bind_arguments(function, args, kwargs, frame)
        except MontyExit as exc:
            own = frame.entry()
            if exc.entries and exc.entries[0].line == own.line:
                del exc.entries[0]
            raise
        self._local.frame = frame
        try:
            body = function.node["body"]
            if function.is_lambda:
                return self.eval(body, frame)
            self.exec_block(body, frame)
            return None
        except ReturnSignal as signal:
            return signal.value
        finally:
            self._local.frame = previous

    def run_snippet(self, source: Any, mode: str, globals_in: Any, locals_in: Any) -> Any:
        """``eval()``/``exec()``: run source text in a fresh module frame over given namespaces."""
        from pymonty.parser import parse, parse_expression

        if isinstance(source, bytes):
            source = _decode_snippet(source, "<string>")
        elif isinstance(source, bytearray):
            source = _decode_snippet(bytes(source), "<string>")
        if not isinstance(source, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{mode}() arg 1 must be a string, bytes or code object"
                ),
                self._frame_for(self.current_frame),
            )
        caller = self.current_frame
        globals_dict = globals_in if globals_in is not None else (caller.globals if caller else {})
        if not isinstance(globals_dict, dict):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{mode}() globals must be a dict, not {self.type_name(globals_dict)}"
                ),
                self._frame_for(caller),
            )
        if locals_in is not None:
            if not isinstance(locals_in, dict):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"{mode}() locals must be a dict, not {self.type_name(locals_in)}"
                    ),
                    self._frame_for(caller),
                )
            locals_dict = locals_in
        elif caller is not None and caller.scope.kind != "module":
            # PEP 667: a function sees a snapshot of its locals plus the module globals.
            locals_dict = dict(caller.locals)
        else:
            locals_dict = globals_dict
        try:
            program = (
                parse_expression(source, "<string>")
                if mode == "eval"
                # An `exec` string is an ordinary module: no scheduler, so no top-level `await`.
                else parse(source, "<string>", top_level_await=False)
            )
        except MontySyntaxError as exc:
            # ``exec``/``eval`` of unparseable source raises a *catchable* SyntaxError, its
            # location carried the way CPython's ``<msg> (<string>, line N)`` text shows it.
            message = str(exc) or "invalid syntax"
            blamed = exc.traceback()
            if blamed:
                first = blamed[0]
                value: BaseException = EXCEPTION_CLASSES["SyntaxError"](
                    message, (first.filename, first.line, first.column, first.source_line)
                )
            else:
                value = EXCEPTION_CLASSES["SyntaxError"](message)
            raise MontyExit(value, self._frame_for(caller)) from None
        saved = self.program
        saved_frame = getattr(self._local, "frame", None)
        self.program = program
        explicit = globals_in is not None
        if explicit:
            self._externals_off += 1
        try:
            frame = Frame("<module>", program.scope, locals_dict, globals_dict, None, self)
            frame.explicit_ns = explicit
            return self.run_module(frame)
        finally:
            if explicit:
                self._externals_off -= 1
            self.program = saved
            # ``run_module`` installs the frame ``globals()`` and ``exec()`` read; an ``exec``
            # in a loop must not leave its own namespace behind for the snippet that ran it.
            self._local.frame = saved_frame

    def run_generator_body(self, channel: Any) -> Any:
        """Run a generator function's body to completion in its hand-off thread."""
        function = channel.func
        self.sync_session_zone()
        self.depth += 1
        if self.depth > self.max_depth:
            self.depth -= 1
            raise MontyExit(
                EXCEPTION_CLASSES["RecursionError"]("maximum recursion depth exceeded")
            )
        try:
            return self.run_function_body(function, channel.args, channel.kwargs, channel)
        except MontyExit as exc:
            if isinstance(exc.value, StopIteration):
                raise MontyExit(
                    EXCEPTION_CLASSES["RuntimeError"]("generator raised StopIteration")
                ) from None
            raise
        finally:
            self.depth -= 1

    def bind_arguments(
        self,
        function: SandboxFunction,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        frame: Frame,
    ) -> None:
        """Bind a call's arguments the way CPython's ``initialize_locals`` does.

        Parameters fill positionally first, then keywords bind in call order. Unmatched
        keywords raise the positional-only conflict when one exists and the unexpected-keyword
        error otherwise, which is what makes CPython report a positional-only clash even when
        the clashing keyword is not the first one. Arity errors come last, so a keyword error
        always beats a too-many-positional one.
        """
        args_node = function.node.get("args")
        posonly = [item["arg"] for item in args_node.get("posonlyargs") or ()] if args_node else []
        positional = [item["arg"] for item in args_node.get("args") or ()] if args_node else []
        kwonly = [item["arg"] for item in args_node.get("kwonlyargs") or ()] if args_node else []
        vararg = args_node.get("vararg")["arg"] if args_node and args_node.get("vararg") else None
        kwarg = args_node.get("kwarg")["arg"] if args_node and args_node.get("kwarg") else None
        names = posonly + positional
        name = function.name
        local_vars = frame.locals

        given = len(args)
        for index, param in enumerate(names):
            if index < given:
                local_vars[param] = args[index]
        if vararg is not None:
            local_vars[vararg] = tuple(args[len(names) :])

        extra_kwargs: dict[str, Any] | None = {} if kwarg is not None else None
        bound_kwonly = 0
        for key, value in kwargs.items():
            if key in positional or key in kwonly:
                if key in local_vars:
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            f"{name}() got multiple values for argument '{key}'"
                        ),
                        [frame.entry()],
                    )
                local_vars[key] = value
                if key not in positional:
                    bound_kwonly += 1
                continue
            if extra_kwargs is None:
                conflicts = [param for param in posonly if param in kwargs]
                if conflicts:
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            f"{name}() got some positional-only arguments passed as keyword "
                            f"arguments: '{', '.join(conflicts)}'"
                        ),
                        [frame.entry()],
                    )
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"{name}() got an unexpected keyword argument '{key}'"
                    ),
                    [frame.entry()],
                )
            extra_kwargs[key] = value
        if kwarg is not None:
            local_vars[kwarg] = extra_kwargs

        if vararg is None and given > len(names):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    _too_many_text(name, names, function.defaults, given, bound_kwonly)
                ),
                [frame.entry()],
            )
        defaults = function.defaults
        first_default = len(names) - len(defaults)
        missing_positional = [
            param
            for index, param in enumerate(names)
            if index < first_default and param not in local_vars
        ]
        for index, param in enumerate(names):
            if index >= first_default and param not in local_vars:
                local_vars[param] = defaults[index - first_default]
        if missing_positional:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{name}() missing {len(missing_positional)} required positional argument"
                    f"{'' if len(missing_positional) == 1 else 's'}: "
                    f"{_format_names(missing_positional)}"
                ),
                [frame.entry()],
            )
        missing_kwonly = [
            param
            for param in kwonly
            if param not in local_vars and param not in function.kwdefaults
        ]
        for param in kwonly:
            if param not in local_vars and param in function.kwdefaults:
                local_vars[param] = function.kwdefaults[param]
        if missing_kwonly:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"{name}() missing {len(missing_kwonly)} required keyword-only argument"
                    f"{'' if len(missing_kwonly) == 1 else 's'}: {_format_names(missing_kwonly)}"
                ),
                [frame.entry()],
            )

    def instantiate(
        self,
        cls: SandboxClass,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        frame: Frame | None = None,
    ) -> Any:
        found_new, new = cls.lookup("__new__")
        if found_new and new is not _OBJECT_NEW:
            instance = self.call(new, (cls, *args), kwargs, frame)
            if not isinstance(instance, SandboxInstance):
                return instance
        else:
            instance = SandboxInstance(cls)
            self.resources.note_allocation()
        found_init, init = cls.lookup("__init__")
        if found_init and init is not _OBJECT_INIT:
            # Bind the way a special method is bound: a `staticmethod`/`classmethod` `__init__`
            # takes no `self`, and an already-bound member takes no second receiver. A hand
            # written descriptor (``super.__init__``) is called with the instance itself.
            if isinstance(
                init, SandboxFunction | NativeFunction | classmethod | staticmethod | BoundMethod
            ):
                result = self.call(self.bind_descriptor(init, instance, cls), args, kwargs, frame)
            else:
                result = self.call(init, (instance, *args), kwargs, frame)
            if result is not None:
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"__init__() should return None, not {self.type_name(result)!r}"
                    ),
                    [frame.entry()] if frame is not None else [],
                )
        elif args or kwargs:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"{cls.name}() takes no arguments"),
                [frame.entry()] if frame is not None else [],
            )
        return instance

    # -- attributes
    def getattr(self, obj: Any, name: str) -> Any:
        if isinstance(obj, SuperProxy):
            return self.getattr_super_proxy(obj, name)
        if isinstance(obj, SandboxInstance):
            return self.getattr_instance(obj, name)
        if isinstance(obj, SandboxClass):
            return self.getattr_class(obj, name)
        if isinstance(obj, SandboxFunction):
            return self.getattr_function(obj, name)
        if isinstance(obj, SandboxGenerator):
            return self.getattr_generator(obj, name)
        if isinstance(obj, TypeObject):
            return self.getattr_type_object(obj, name)
        if isinstance(obj, NativeFunction):
            return self.getattr_native_function(obj, name)
        if isinstance(obj, BoundMethod):
            return self.getattr_bound_method(obj, name)
        if isinstance(obj, NativeClass):
            if name in obj.extra:
                return obj.extra[name]
            if name.startswith("__") and name.endswith("__") and name not in _TYPE_SELF_NAMES:
                # A builtin type's own dunder, unbound: ``str.__add__(a, b)``, ``list.__init__``.
                slot = getattr(obj.cls, name, None)
                if slot is not None and not isinstance(slot, type):
                    # Cached so ``list.__lt__ is list.__lt__``, as CPython's slot wrappers are.
                    member = NativeFunction(name, slot, qualname=f"{obj.name}.{name}")
                    obj.extra[name] = member
                    return member
            if obj.cls is str and name == "maketrans":
                from pymonty.rt.formatting import str_maketrans

                return NativeFunction(
                    "maketrans", lambda *a, **k: str_maketrans(self, a, k), no_receiver=True
                )
            if name in ("__name__", "__qualname__"):
                return obj.name
            if name == "__doc__":
                return getattr(obj.cls, "__doc__", None)
            if name == "__module__":
                # A native class names the module a snippet imports it from, not the port's
                # own implementation module: ``datetime.date`` and ``_io.StringIO``.
                declared = self.native_modules.get(obj.cls)
                if declared is not None:
                    return declared
                display = obj.display
                if isinstance(display, str) and "." in display:
                    return display.rsplit(".", 1)[0]
                return getattr(obj.cls, "__module__", None)
            try:
                return self.getattr_host_value(obj.cls, name)
            except MontyExit as exc:
                # A type object names the class, never the metaclass that holds it.
                if isinstance(
                    exc.value, AttributeError
                ) and "'type' object has no attribute" in str(exc.value):
                    raise MontyExit(
                        EXCEPTION_CLASSES["AttributeError"](
                            f"type object '{obj.qualified()}' has no attribute '{name}'"
                        )
                    ) from None
                raise
        if isinstance(obj, FileModule):
            return obj.get_attribute(self, name)
        if isinstance(obj, SandboxModule):
            if name in obj.attrs:
                return obj.attrs[name]
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"module '{obj.name}' has no attribute '{name}'"
                )
            )
        if isinstance(obj, range) and name == "index":
            return NativeFunction("index", _range_index(obj), "range.index")
        return self.getattr_host_value(obj, name)

    def getattr_instance(self, instance: SandboxInstance, name: str) -> Any:
        if name == "__dict__":
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"'{instance.cls.name}' object has no attribute '__dict__'"
                )
            )
        if name == "__class__":
            return instance.cls
        found, attr = instance.cls.lookup(name)
        if found and isinstance(attr, property):
            getter = attr.fget
            if getter is None:
                raise MontyExit(
                    EXCEPTION_CLASSES["AttributeError"](
                        f"property{_property_label(attr)} of '{instance.cls.name}' object "
                        f"has no getter"
                    )
                )
            return self.call(getter, (instance,), {}, None)
        if found and isinstance(attr, SandboxInstance):
            # A sandbox instance kept as a class member is a descriptor: `__set__`/`__delete__`
            # make it a data descriptor that wins over instance storage, `__get__` alone does not.
            getter = self._descriptor_hook(attr, "__get__")
            if getter is not None:
                data = (
                    self._descriptor_hook(attr, "__set__") is not None
                    or self._descriptor_hook(attr, "__delete__") is not None
                )
                if data or name not in instance.attrs:
                    return self.call(getter, (instance, instance.cls), {}, None)
            elif (
                self._descriptor_hook(attr, "__set__") is not None
                or self._descriptor_hook(attr, "__delete__") is not None
            ):
                # A data descriptor with no ``__get__`` reads as the class member itself.
                return attr
        if name in instance.attrs:
            return instance.attrs[name]
        if found:
            return self.bind_descriptor(attr, instance, instance.cls)
        if name == "__doc__":
            # An instance reports its class's docstring, which is ``None`` when it has none.
            return instance.cls.namespace.get("__doc__")
        found_getattr, hook = instance.cls.lookup("__getattr__")
        if found_getattr:
            return self.call(hook, (instance, name), {}, None)
        raise MontyExit(
            EXCEPTION_CLASSES["AttributeError"](
                f"'{instance.cls.name}' object has no attribute '{name}'"
            )
        )

    def class_annotations(self, cls: SandboxClass) -> dict[str, Any]:
        """A class's ``__annotations__``, evaluated on first access and then cached (PEP 649).

        The annotations are read in a frame named ``__annotate__`` over the class namespace, so
        class-body names resolve as they did when the annotation was written, and a forward
        reference only fails when the dict is first read.
        """
        namespace = cls.namespace
        stored = namespace.get("__annotations__")
        if not isinstance(stored, dict):
            stored = {}
            namespace["__annotations__"] = stored
            return stored
        if not any(isinstance(value, Node) for value in stored.values()):
            return stored
        source = self._class_frames.get(cls)
        scope: Any = None
        globals_: dict[str, Any] = {}
        if source is not None:
            scope = source.scope
            globals_ = source.globals
        if scope is None:
            # A class built by `type(...)` has no body to resolve names in: a module scope
            # over its globals is what its annotations get, as in CPython.
            from pymonty.parser.scope import ScopeInfo

            scope = ScopeInfo("module", None, None)
        frame = Frame("__annotate__", scope, namespace, globals_, None, self)
        evaluated: dict[str, Any] = {}
        for name, value in stored.items():
            if isinstance(value, Node):
                frame.pos = value.span
                evaluated[name] = self.eval(value, frame)
            else:
                evaluated[name] = value
        namespace["__annotations__"] = evaluated
        return evaluated

    def unbind_descriptor(self, attr: Any, owner: Any) -> Any:
        """The member a ``super(cls, Klass)`` read answers, with no instance to bind to."""
        if isinstance(attr, classmethod):
            return BoundMethod(attr.__func__, owner, self)
        if isinstance(attr, staticmethod):
            return attr.__func__
        if isinstance(attr, SandboxInstance):
            # A snippet's descriptor still runs, with ``None`` for the instance: that is how
            # ``Describe.__get__`` answers the class and a ``property`` answers itself.
            getter = self._descriptor_hook(attr, "__get__")
            if getter is not None:
                return self.call(getter, (None, owner), {}, None)
        return attr

    def bind_descriptor(self, attr: Any, obj: Any, owner: Any) -> Any:
        if isinstance(attr, SandboxFunction):
            return BoundMethod(attr, obj, self)
        if isinstance(attr, BoundMethod):
            # An already-bound method stored on a class is not a descriptor: CPython binds it
            # no further, so `Bar.__repr__ = Greeter().greet` calls `greet` with one receiver.
            return attr
        if isinstance(attr, NativeFunction):
            if attr.no_receiver:
                return attr
            return NativeFunction(attr.name, BoundNativeCall(attr.func, obj), attr.doc)
        if isinstance(attr, classmethod):
            return BoundMethod(attr.__func__, owner, self)
        if isinstance(attr, staticmethod):
            return attr.__func__
        if isinstance(attr, SandboxInstance):
            # A snippet's own descriptor: its ``__get__`` runs with the receiver and owner it
            # was written for, and an ``AttributeError`` it raises reaches the caller as itself.
            getter = self._descriptor_hook(attr, "__get__")
            if getter is not None:
                return self.call(getter, (obj, owner), {}, None)
        get = getattr(type(attr), "__get__", None)
        if get is not None and obj is not None:
            # A host descriptor (a bound method kept on a native class) binds to the instance.
            try:
                return get(attr, obj, owner)
            except TypeError as exc:
                # The host descriptor saw our internal value: name the sandbox class instead.
                message = str(exc)
                if isinstance(obj, SandboxInstance):
                    message = message.replace("'SandboxInstance'", f"'{obj.cls.bare_name()}'")
                raise MontyExit(EXCEPTION_CLASSES["TypeError"](message)) from None
        if isinstance(attr, MethodType | BuiltinMethodType | MethodWrapperType) and not hasattr(
            attr, "__get__"
        ):
            # A C function keeps its own identity wherever it is read: ``str.maketrans`` stored
            # on a class body reads the same object from the class, an instance and ``super``.
            return attr
        if callable(attr) and obj is not None and not isinstance(attr, SandboxClass | NativeClass):
            # CPython passes the receiver to a class member that is callable but not itself a
            # descriptor, such as a ``functools.partial`` standing in for a hook. A class member
            # is callable too, but stays unbound, so ``instance.Nested(...)`` builds a plain one.
            return NativeFunction(
                getattr(attr, "__name__", "call"), lambda *a, **k: attr(obj, *a, **k)
            )
        return attr

    def getattr_class(self, cls: SandboxClass, name: str) -> Any:
        if name == "__name__":
            return cls.bare_name()
        if name == "__qualname__":
            return cls.namespace.get("__qualname__", cls.bare_name())
        if name == "__module__":
            declared = cls.namespace.get("__sandbox_module__")
            if isinstance(declared, str):
                return declared
            return cls.namespace.get("__module__", "__main__")
        if name == "__doc__":
            return cls.namespace.get("__doc__")
        found_member, member = type_object_member(self, cls, name)
        if found_member:
            return member
        if name == "__dict__":
            raise type_attribute_error(cls, "__dict__")
        if name == "__annotations__":
            from pymonty.rt import typing_rt

            return typing_rt.class_annotations(self, cls)
        found, attr = cls.lookup(name)
        if found:
            if isinstance(attr, classmethod):
                return BoundMethod(attr.__func__, cls, self)
            if isinstance(attr, staticmethod):
                return attr.__func__
            if isinstance(attr, SandboxInstance):
                getter = self._descriptor_hook(attr, "__get__")
                if getter is not None:
                    return self.call(getter, (None, cls), {}, None)
            return attr
        fallback = _OBJECT_METHODS.get(name)
        if fallback is not None:
            if name == "__init_subclass__":
                hook = _init_subclass_hook(cls.bare_name())
                return NativeFunction(
                    f"{cls.bare_name()}.{name}", lambda *a, **k: hook(cls, *a, **k)
                )
            return NativeFunction(name, fallback(self), qualname=f"object.{name}")
        raise type_attribute_error(cls, name)

    def getattr_super_proxy(self, proxy: SuperProxy, name: str) -> Any:
        # CPython's ``super.__getattribute__`` searches the receiver's MRO first and only then
        # the proxy's own type, so ``super().__init__`` is the receiver's and ``__thisclass__``
        # still comes from ``super``.
        try:
            return self.getattr_super(proxy, name)
        except MontyExit as exc:
            if not isinstance(exc.value, AttributeError):
                raise
            try:
                return self.getattr_instance(proxy, name)
            except MontyExit:
                raise exc from None

    def getattr_super(self, proxy: SuperProxy, name: str) -> Any:
        if not isinstance(proxy.objtype, SandboxClass):
            return self.getattr_super_native(proxy, name)
        mro = proxy.objtype.mro
        try:
            start = mro.index(proxy.owner) + 1
        except ValueError:
            start = 0
        for klass in mro[start:]:
            namespace = klass.namespace
            if name in namespace:
                if isinstance(proxy.obj, SandboxClass):
                    # CPython hands a class receiver the member unbound, except the two hooks it
                    # defines as implicit classmethods, which bind to the class itself.
                    if name in _IMPLICIT_CLASSMETHODS:
                        return self.bind_descriptor(namespace[name], proxy.objtype, proxy.objtype)
                    return self.unbind_descriptor(namespace[name], proxy.objtype)
                return self.bind_descriptor(namespace[name], proxy.obj, proxy.objtype)
        found, member = self._super_object_member(proxy, name)
        if found:
            return member
        raise MontyExit(
            EXCEPTION_CLASSES["AttributeError"](f"'super' object has no attribute '{name}'")
        )

    def getattr_super_native(self, proxy: SuperProxy, name: str) -> Any:
        """A proxy over a host type: the member comes from the host MRO after the owner."""
        host_type = _host_type(proxy.objtype)
        host_owner = _host_type(proxy.owner) if proxy.owner is not None else None
        if proxy.obj is not None:
            mro = getattr(host_type, "__mro__", ())
            start = 0
            for index, klass in enumerate(mro):
                if klass is host_owner:
                    start = index + 1
                    break
            for klass in mro[start:]:
                if name in klass.__dict__:
                    member = klass.__dict__[name]
                    get = getattr(type(member), "__get__", None)
                    if get is None:
                        return member
                    # A class receiver binds nothing (a classmethod still binds to the class).
                    receiver = None if isinstance(proxy.obj, NativeClass | type) else proxy.obj
                    return get(member, receiver, host_type)
        found, member = self._super_object_member(proxy, name)
        if found:
            return member
        raise MontyExit(
            EXCEPTION_CLASSES["AttributeError"](f"'super' object has no attribute '{name}'")
        )

    def _super_object_member(self, proxy: SuperProxy, name: str) -> tuple[bool, Any]:
        """What ``object`` answers through a proxy: the members every class ends at."""
        fallback = _OBJECT_METHODS.get(name)
        if fallback is None:
            return False, None
        owner = bare_type_name(proxy.owner)
        if name == "__init_subclass__":
            hook = _init_subclass_hook(owner)
            return True, NativeFunction(
                f"{owner}.{name}", lambda *a, **k: hook(proxy.objtype, *a, **k)
            )
        member = fallback(self)
        if name in ("__init__", "__setattr__"):
            receiver = proxy.objtype if proxy.obj is None else proxy.obj
            return True, NativeFunction(
                name, lambda *a, **k: member(receiver, *a, **k), qualname=f"object.{name}"
            )
        return True, NativeFunction(name, member, qualname=f"object.{name}")

    def getattr_function(self, function: SandboxFunction, name: str) -> Any:
        if name == "__annotations__":
            from pymonty.rt import typing_rt

            return typing_rt.function_annotations(self, function)
        if name == "__annotate__":
            # PEP 649's ``__annotate__(format)``: Monty keeps annotations in the compiled spec
            # rather than a generated code object, so only the two VALUE formats are answered
            # and the forward-ref ones raise, as CPython's own lazy function does.
            from pymonty.rt import typing_rt

            spec = function.annotations
            if not isinstance(spec, typing_rt._AnnotationSpec) or not len(spec):
                return None

            def annotate(format_: Any = typing_rt.VALUE) -> Any:
                if format_ in (typing_rt.VALUE, typing_rt.VALUE_WITH_FAKE_GLOBALS):
                    return spec.evaluate(typing_rt.VALUE, function)
                raise MontyExit(EXCEPTION_CLASSES["NotImplementedError"](""))

            return NativeFunction(
                "__annotate__", annotate, qualname=f"{function.qualname}.__annotate__"
            )
        if name == "__name__":
            return function.name
        if name == "__qualname__":
            return function.qualname
        if name == "__doc__":
            return function.doc
        if name == "__module__":
            return function_module(function)
        if name == "__defaults__":
            return function.defaults or None
        if name == "__kwdefaults__":
            return function.kwdefaults or None
        if name in function.attrs:
            return function.attrs[name]
        raise MontyExit(
            EXCEPTION_CLASSES["AttributeError"](f"'function' object has no attribute '{name}'")
        )

    def getattr_generator(self, generator: SandboxGenerator, name: str) -> Any:
        if name == "__iter__":
            return NativeFunction("__iter__", lambda: generator)
        if name == "__next__":
            return NativeFunction("__next__", generator.__next__)
        if name == "send":
            return NativeFunction("send", generator.send_value)
        raise MontyExit(
            EXCEPTION_CLASSES["AttributeError"](f"'generator' object has no attribute '{name}'")
        )

    def getattr_type_object(self, obj: TypeObject, name: str) -> Any:
        if name in ("__name__", "__qualname__"):
            return obj.name
        if name == "__module__":
            return self.native_modules.get(obj, "builtins")
        if name == "__doc__":
            return obj.doc
        found, value = type_object_member(self, obj, name)
        if found:
            return value
        raise type_attribute_error(obj, name)

    def getattr_native_function(self, function: NativeFunction, name: str) -> Any:
        if name == "__name__":
            return function.name
        if name == "__qualname__":
            # A builtin has no nested spelling: its qualname is its name.
            return getattr(function, "qualname_override", None) or function.name
        if name == "__module__":
            # A reimplemented module's function belongs to that module, a port builtin to
            # ``builtins``.
            return getattr(function, "module", None) or "builtins"
        if name == "__doc__":
            return function.doc
        raise MontyExit(
            EXCEPTION_CLASSES["AttributeError"](
                f"'{self.type_name(function)}' object has no attribute '{name}'"
            )
        )

    def getattr_bound_method(self, method: BoundMethod, name: str) -> Any:
        if name in (
            "__name__",
            "__qualname__",
            "__doc__",
            "__module__",
            "__defaults__",
            "__kwdefaults__",
            "__annotations__",
            "__annotate__",
        ):
            if isinstance(method.func, SandboxFunction):
                return self.getattr_function(method.func, name)
            return getattr(method.func, name, None)
        if name == "__func__":
            return method.func
        if name == "__self__":
            return method.self_obj
        raise MontyExit(
            EXCEPTION_CLASSES["AttributeError"](f"'method' object has no attribute '{name}'")
        )

    def getattr_host_value(self, obj: Any, name: str) -> Any:
        if name in _DESCRIPTOR_SPECIALS and isinstance(obj, _DESCRIPTOR_TYPES):
            # classes.md: a `property`/`classmethod`/`staticmethod` exposes its descriptor
            # protocol for explicit calls (`property(len).__get__([1, 2])`).
            try:
                hook = getattr(obj, name)
            except AttributeError:
                raise MontyExit(
                    EXCEPTION_CLASSES["AttributeError"](
                        f"'{self.type_name(obj)}' object has no attribute '{name}'"
                    )
                ) from None
            if name == "__get__" and isinstance(obj, classmethod):
                # ``classmethod.__get__`` binds to ``type(receiver)``, or to the class it is
                # given: a sandbox receiver binds to the sandbox class, never to the host
                # dataclass that models it.
                def bind(receiver: Any = None, owner: Any = None) -> Any:
                    if isinstance(receiver, SandboxClass):
                        return hook(None, receiver if owner is None else owner)
                    if isinstance(receiver, SandboxInstance):
                        return hook(None, receiver.cls if owner is None else owner)
                    return hook(receiver, owner)

                return NativeFunction("__get__", bind)
            if isinstance(obj, property) and name in ("__get__", "__set__", "__delete__"):
                return NativeFunction(name, _property_access(hook))
            return hook
        if isinstance(obj, classmethod | staticmethod) and name in (
            "__func__",
            "__wrapped__",
            "__name__",
            "__qualname__",
            "__doc__",
        ):
            # The two decorator members carry the function they wrap, which a snippet may read
            # to build a decorator of its own.
            try:
                return getattr(obj, name)
            except AttributeError:
                raise MontyExit(
                    EXCEPTION_CLASSES["AttributeError"](
                        f"'{self.type_name(obj)}' object has no attribute '{name}'"
                    )
                ) from None
        if name in _DESCRIPTOR_SPECIALS and obj in _DESCRIPTOR_TYPES:
            # The type object behind a native descriptor answers its own slots unbound:
            # ``type(list.append).__get__(list.append, items)`` is the bound method again.
            return getattr(obj, name)
        if isinstance(obj, type):
            if name == "__module__":
                declared = self.native_modules.get(obj)
                if declared is not None:
                    return declared
            # classes.md lets a class decorator read these; the type object carries them, and
            # the bases and MRO map to the sandbox values that name them.
            found, value = type_object_member(self, obj, name)
            if found:
                return value
            if name in _CLASS_ATTRIBUTES:
                try:
                    return getattr(obj, name)
                except AttributeError:
                    raise type_attribute_error(obj, name) from None
        if name == "__objclass__":
            # A host descriptor names the class it is defined on, as the sandbox knows that class.
            owner = getattr(obj, "__objclass__", None)
            if owner is None:
                raise MontyExit(
                    EXCEPTION_CLASSES["AttributeError"](
                        f"'{self.type_name(obj)}' object has no attribute '__objclass__'"
                    )
                )
            return sandbox_type_value(self, owner)
        if name == "__qualname__" and not isinstance(obj, type):
            # A host descriptor carries the qualified name of the class member it was written as.
            qualified = getattr(obj, "__qualname__", None)
            if qualified is None:
                raise MontyExit(
                    EXCEPTION_CLASSES["AttributeError"](
                        f"'{self.type_name(obj)}' object has no attribute '__qualname__'"
                    )
                )
            return qualified
        if name == "translate" and isinstance(obj, str):
            # The reference ports `str.translate`: the host's own ignores a mapping protocol it
            # does not recognise and words its refusals differently.
            from pymonty.rt.formatting import str_translate

            return NativeFunction("translate", lambda *a, **k: str_translate(self, obj, a, k))
        if name == "replace" and isinstance(obj, bytes | bytearray):
            # The reference's bytes methods take `count` as a keyword, which the host refuses.
            from pymonty.rt.ops import bytes_replace

            return NativeFunction("replace", bytes_replace(self, obj))
        if name == "__class__":
            # A native value reports the type the sandbox knows it by, never the host class.
            return self.native_classes.get(type(obj), type(obj))
        if name in ("__self__", "__func__") and isinstance(
            obj, MethodType | BuiltinMethodType | MethodWrapperType
        ):
            # A host method keeps its receiver and function: ``[].__iter__.__self__`` is the list.
            # A bound C method has only the receiver: ``[].append`` has no ``__func__``.
            try:
                value = getattr(obj, name)
            except AttributeError:
                raise MontyExit(
                    EXCEPTION_CLASSES["AttributeError"](
                        f"'{self.type_name(obj)}' object has no attribute '{name}'"
                    )
                ) from None
            if name == "__self__" and isinstance(value, type):
                # A classmethod's receiver is a host type: a snippet knows it as its wrapper.
                return self.native_classes.get(value, value)
            return value
        if name == "__module__":
            declared = self.native_modules.get(obj if isinstance(obj, type) else type(obj))
            if declared is not None:
                return declared
            # An instance has none of its own: it reports the class's, as CPython does.
            return getattr(type(obj), "__module__", None)
        if name in _DUMPER:
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"'{self.type_name(obj)}' object has no attribute '{name}'"
                )
            )
        if name.startswith("_") and name not in _ALLOWED_DUNDERS and name not in _ALLOWED_PRIVATE:
            if isinstance(obj, type):
                raise type_attribute_error(obj, name)
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"'{self.type_name(obj)}' object has no attribute '{name}'"
                )
            )
        if name == "hex" and isinstance(obj, bytes | bytearray):
            # CPython's ``bytes.hex`` takes a C ``ssize_t`` count, so a snippet's enormous
            # ``bytes_per_sep`` overflows where the reference clamps it (binascii.hexlify too).
            return _clamped_hex(obj)
        try:
            return getattr(obj, name)
        except MontyExit:
            raise
        except AttributeError:
            if isinstance(obj, type):
                raise type_attribute_error(obj, name) from None
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"'{self.type_name(obj)}' object has no attribute '{name}'"
                )
            ) from None
        except Exception as exc:
            raise MontyExit(exc) from None

    def setattr(self, obj: Any, name: str, value: Any) -> None:
        if isinstance(obj, FileModule):
            # A module file's namespace is the snippet's own: `m.x = 1` rebinds its globals.
            obj.set_attribute(name, value)
            return
        if isinstance(obj, SandboxModule) and not isinstance(obj, HostModule):
            # A bundled module's attribute table is writable, as in CPython: an existing name
            # rebinds and a new one is defined, so `quopri.b2a_qp = None` reaches the fallback.
            # A host module keeps refusing (its table belongs to the host, seam 3).
            obj.attrs[name] = value
            return
        if isinstance(obj, SandboxInstance):
            self.setattr_instance(obj, name, value)
            return
        if isinstance(obj, SandboxClass):
            if name in ("__bases__", "__class__"):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"]("type controls __class__ and __bases__")
                )
            obj.namespace[name] = value
            return
        if isinstance(obj, SandboxFunction):
            if name == "__name__":
                obj.name = value
            elif name == "__qualname__":
                obj.qualname = value
            elif name == "__doc__":
                obj.doc = value
            else:
                obj.attrs[name] = value
            return
        if isinstance(obj, NativeClass):
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"cannot set attribute '{name}' of immutable type '{obj.name}'"
                )
            )
        cls = type(obj)
        if cls in self.readonly_types:
            raise MontyExit(EXCEPTION_CLASSES["AttributeError"]("readonly attribute"))
        attribute = cls.__dict__.get(
            name,
            *[base.__dict__[name] for base in cls.__mro__[1:] if name in base.__dict__] or [None],
        )
        if isinstance(attribute, property) and attribute.fset is None:
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"attribute '{name}' of '{self.type_name(obj)}' objects is not writable"
                )
            )
        try:
            object.__setattr__(obj, name, value)
        except AttributeError:
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"'{self.type_name(obj)}' object has no attribute '{name}' "
                    "and no __dict__ for setting new attributes"
                )
            ) from None
        except Exception as exc:
            raise MontyExit(exc) from None

    def mark_readonly(self, cls: type) -> None:
        """Record a module type whose attributes CPython refuses to let a snippet write."""
        self.readonly_types.add(cls)

    # -- buffer exports
    def export_buffer(self, value: Any) -> Any:
        """Hold a real export on a mutable buffer, so CPython refuses to resize it meanwhile.

        A consumer that scans a ``bytearray`` across a sandbox callback (``hashlib.blake2b(key=…)``
        is the reference case) keeps the token alive and calls :meth:`release_buffer` afterwards;
        a resize inside the callback then raises CPython's own ``BufferError``.
        """
        if not isinstance(value, bytearray | bytes):
            return None
        token = memoryview(value)
        self._buffer_exports.setdefault(id(value), []).append(token)
        return token

    def release_buffer(self, value: Any, token: Any) -> None:
        """Drop an export taken by :meth:`export_buffer`."""
        if token is None:
            return
        tokens = self._buffer_exports.get(id(value))
        if tokens and token in tokens:
            tokens.remove(token)
            if not tokens:
                del self._buffer_exports[id(value)]
        token.release()

    def check_resizable(self, value: Any) -> None:
        """Raise the reference's ``BufferError`` when a buffer still has live exports."""
        if not isinstance(value, bytearray):
            return
        try:
            value.append(0)
        except BufferError as exc:
            raise MontyExit(EXCEPTION_CLASSES["BufferError"](str(exc))) from None
        del value[-1]

    def descriptor_delete(self, instance: SandboxInstance, name: str) -> bool:
        """Run a data descriptor's ``__delete__``; False when the member is not one."""
        found, attr = instance.cls.lookup(name)
        if not found or not isinstance(attr, SandboxInstance):
            return False
        hook = self._descriptor_hook(attr, "__delete__")
        if hook is None:
            if self._descriptor_hook(attr, "__set__") is not None:
                raise MontyExit(EXCEPTION_CLASSES["AttributeError"]("__delete__"))
            return False
        self.call(hook, (instance,), {}, None)
        return True

    def getitem_class(self, cls: SandboxClass, key: Any) -> Any:
        """``Cls[key]``: ``__class_getitem__`` bound to the class, as CPython's implicit hook."""
        found, member = cls.lookup("__class_getitem__")
        if not found:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"type '{cls.bare_name()}' is not subscriptable")
            )
        if isinstance(member, classmethod):
            # Only the hook ``type.__new__`` wrapped binds the class; a plain function assigned
            # after creation takes the key alone, as CPython's does.
            member = self.bind_descriptor(member, cls, cls)
        return self.call(member, (key,), {}, None)

    def object_setattr(self, instance: SandboxInstance, name: str, value: Any) -> None:
        """``object.__setattr__``: a data descriptor on the class takes the value, else the dict.

        A frozen dataclass's ``__setattr__`` refuses every write, so its generated ``__init__``
        and an explicit ``object.__setattr__`` both come through here instead.
        """
        found, attr = instance.cls.lookup(name)
        if found:
            hook = self._descriptor_hook(attr, "__set__")
            if hook is not None:
                self.call(hook, (instance, value), {}, None)
                return
        instance.attrs[name] = value

    def setattr_instance(self, instance: SandboxInstance, name: str, value: Any) -> None:
        from pymonty.rt.dataclass import frozen_error, is_frozen

        if is_frozen(instance.cls):
            raise frozen_error(name)
        found_hook, hook = instance.cls.lookup("__setattr__")
        if found_hook:
            self.call(hook, (instance, name, value), {}, None)
            return
        found, attr = instance.cls.lookup(name)
        if found and isinstance(attr, property):
            setter = attr.fset
            if setter is None:
                raise MontyExit(
                    EXCEPTION_CLASSES["AttributeError"](
                        f"property{_property_label(attr)} of "
                        f"'{_class_qualname(instance.cls)}' object has no setter"
                    )
                )
            self.call(setter, (instance, value), {}, None)
            return
        if found and isinstance(attr, SandboxInstance):
            hook = self._descriptor_hook(attr, "__set__")
            if hook is not None:
                self.call(hook, (instance, value), {}, None)
                return
            if self._descriptor_hook(attr, "__delete__") is not None:
                # CPython names the missing slot, not the attribute, for a mutation-only member.
                raise MontyExit(EXCEPTION_CLASSES["AttributeError"]("__set__"))
        if found:
            hook = self._descriptor_hook(attr, "__set__")
            if hook is not None:
                self.store_native_descriptor(hook, instance, value)
                return
        instance.attrs[name] = value

    def store_native_descriptor(self, hook: Any, instance: SandboxInstance, value: Any) -> None:
        """Store through a native data descriptor, naming the sandbox class in its refusal."""
        try:
            self.call(hook, (instance, value), {}, None)
        except MontyExit as exc:
            message = str(exc.value.args[0]) if getattr(exc.value, "args", ()) else ""
            if "a 'SandboxInstance' object" in message:
                # The host descriptor saw our internal value, not the class the snippet knows.
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        message.replace(
                            "a 'SandboxInstance' object", f"a '{instance.cls.bare_name()}' object"
                        )
                    )
                ) from None
            raise

    def delattr(self, obj: Any, name: str) -> None:
        if isinstance(obj, SandboxInstance):
            found_hook, hook = obj.cls.lookup("__delattr__")
            if found_hook:
                self.call(hook, (obj, name), {}, None)
                return
            found, attr = obj.cls.lookup(name)
            if found and isinstance(attr, property):
                deleter = attr.fdel
                if deleter is None:
                    raise MontyExit(
                        EXCEPTION_CLASSES["AttributeError"](
                            f"property{_property_label(attr)} of '{obj.cls.name}' object "
                            f"has no deleter"
                        )
                    )
                self.call(deleter, (obj,), {}, None)
                return
            if self.descriptor_delete(obj, name):
                return
            if name in obj.attrs:
                del obj.attrs[name]
                return
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"'{obj.cls.name}' object has no attribute {name!r}"
                )
            )
        if isinstance(obj, SandboxClass):
            obj.namespace.pop(name, None)
            return
        raise MontyExit(
            EXCEPTION_CLASSES["AttributeError"](
                f"'{self.type_name(obj)}' object has no attribute {name!r}"
            )
        )

    def _frame_for(self, frame: Frame | None) -> list[Any]:
        if frame is None:
            return []
        return [frame.entry()]

    def _has_dunder(self, value: Any, name: str) -> tuple[bool, Any]:
        if isinstance(value, SandboxInstance):
            return value.cls.lookup(name)
        return False, None

    # -- dunder dispatch used by operators
    def call_dunder(
        self, instance: Any, name: str, args: tuple[Any, ...], kwargs: dict[str, Any] | None = None
    ) -> Any:
        if isinstance(instance, SandboxInstance):
            found, method = instance.cls.lookup(name)
            if not found:
                return _NOT_IMPLEMENTED
            bound = self.bind_descriptor(method, instance, instance.cls)
            result = self.call(bound, args, kwargs or {}, None)
            if result is NotImplemented:
                return _NOT_IMPLEMENTED
            return result
        return _NOT_IMPLEMENTED

    def dunder_or_error(self, instance: Any, name: str, args: tuple[Any, ...]) -> Any:
        """Call a dunder a host builtin asked for; CPython's TypeError when it is missing."""
        result = self.call_dunder(instance, name, args)
        if result is not _NOT_IMPLEMENTED:
            return result
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"bad operand type for unary {name.strip('_')}: '{self.type_name(instance)}'"
            )
        )

    def rich_eq(self, left: Any, right: Any) -> Any:
        from pymonty.rt.ops import compare

        return compare(self, "Eq", left, right)

    def rich_ne(self, left: Any, right: Any) -> Any:
        from pymonty.rt.ops import compare

        return compare(self, "NotEq", left, right)

    def rich_order(self, left: Any, right: Any, dunder: str) -> Any:
        from pymonty.rt.ops import COMPARE_OPS, compare

        for name, (_, forward, _) in COMPARE_OPS.items():
            if forward == dunder:
                return compare(self, name, left, right)
        raise TypeError(dunder)

    def hash_of(self, value: Any) -> int:
        found, method = value.cls.lookup("__hash__")
        if (found and method is None) or (not found and self._defines_equality(value.cls)):
            # CPython's rule: `__eq__` without `__hash__` (and an explicit `__hash__ = None`,
            # which is what a non-frozen dataclass gets) makes the class unhashable.
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"unhashable type: '{value.cls.bare_name()}'")
            )
        if not found:
            return id(value)
        result = self.call_dunder(value, "__hash__", ())
        if result is _NOT_IMPLEMENTED:
            return id(value)
        if not isinstance(result, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("__hash__ method should return an integer")
            )
        return result

    def _defines_equality(self, cls: SandboxClass) -> bool:
        """Does ``cls`` (or a base before any ``__hash__``) define ``__eq__``?"""
        for klass in cls.mro:
            if "__hash__" in klass.namespace:
                return False
            if "__eq__" in klass.namespace:
                return True
        return False

    # -- iteration
    def iterate(self, value: Any) -> Any:
        if isinstance(value, SandboxGenerator):
            # A generator is its own iterator: ``iter(g) is g``.
            return value
        if isinstance(value, SandboxInstance):
            found, member = value.cls.lookup("__iter__")
            if found and member is None:
                # ``__iter__ = None`` disables iteration outright, including the
                # ``__getitem__`` fallback CPython would otherwise reach.
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"'{self.type_name(value)}' object is not iterable"
                    )
                )
            if found:
                result = self.call_dunder(value, "__iter__", ())
                if result is value:
                    # ``__iter__`` returning ``self`` makes the instance its own iterator, as
                    # CPython's iterators do, so ``iter(x) is x`` holds and iterating it again
                    # would recurse for ever.
                    return value
                if isinstance(result, SandboxInstance):
                    if result is not value and not self.is_iterator(result):
                        raise MontyExit(
                            EXCEPTION_CLASSES["TypeError"](
                                f"{value.cls.bare_name()}.__iter__() must return an iterator, "
                                f"not {self.type_name(result)}"
                            )
                        )
                    return self.iterate(result) if result is not value else value
                if isinstance(result, SandboxGenerator):
                    return _GeneratorIterator(self, result)
                if not hasattr(result, "__next__"):
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            f"{value.cls.bare_name()}.__iter__() must return an iterator, "
                            f"not {self.type_name(result)}"
                        )
                    )
                return result
            return self._sequence_iterator(value)
        try:
            return iter(value)
        except MontyExit:
            raise
        except TypeError as exc:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"'{self.type_name(value)}' object is not iterable")
            ) from exc
        except Exception as exc:
            raise MontyExit(exc) from None

    def is_iterator(self, value: SandboxInstance) -> bool:
        """Does ``value``'s class provide ``__next__``?"""
        return value.cls.lookup("__next__")[0]

    def _sequence_iterator(self, value: SandboxInstance) -> Any:
        found, _ = value.cls.lookup("__getitem__")
        if not found:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"'{self.type_name(value)}' object is not iterable")
            )
        return _SequenceIterator(self, value)

    def next_item(self, iterator: Any) -> tuple[bool, Any]:
        self._resource_checkpoint()
        if isinstance(iterator, SandboxInstance):
            try:
                result = self.call_dunder(iterator, "__next__", ())
            except MontyExit as exc:
                if isinstance(exc.value, StopIteration):
                    return False, None
                raise
            if result is _NOT_IMPLEMENTED:
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"'{self.type_name(iterator)}' object is not an iterator"
                    )
                )
            return True, result
        try:
            return True, next(iterator)
        except StopIteration:
            return False, None
        except MontyExit as exc:
            if isinstance(exc.value, StopIteration):
                return False, None
            raise
        except TypeError as exc:
            raise MontyExit(EXCEPTION_CLASSES["TypeError"](str(exc))) from None
        except Exception as exc:
            raise MontyExit(exc) from None

    def star_items(self, value: Any, set_display: bool = False) -> list[Any]:
        """Elements of ``value`` for a ``*`` element in a display, with CPython's message."""
        if isinstance(value, list | tuple):
            return self.to_list(value)
        if set_display:
            # A set display reports the plain iteration error instead.
            return self.to_list(value)
        try:
            iterator = self.iterate(value)
        except MontyExit as exc:
            if isinstance(exc.value, TypeError):
                # A class that fills ``__iter__`` with ``None`` keeps the plain message.
                message = (
                    str(exc.value)
                    if self._opts_out_of_iter(value)
                    else f"Value after * must be an iterable, not {self.type_name(value)}"
                )
                raise MontyExit(EXCEPTION_CLASSES["TypeError"](message), exc.entries) from None
            raise
        return self.to_list(iterator)

    def to_list(self, value: Any) -> list[Any]:
        if isinstance(value, list):
            return list(value)
        iterator = self.iterate(value)
        out: list[Any] = []
        while True:
            ok, item = self.next_item(iterator)
            if not ok:
                return out
            out.append(item)
            if len(out) % LOOP_CHECK_INTERVAL == 0:
                self.check_list_growth(len(out))

    def host_iterator(self, value: Any) -> Any:
        """A Python iterator over a sandbox value, for host code that calls ``iter()`` on it."""
        return _HostIterator(self, self.iterate(value))

    def length(self, value: Any) -> int:
        if isinstance(value, SandboxInstance):
            from pymonty.rt.ops import length_of

            return length_of(self, value)
        try:
            return len(value)
        except MontyExit:
            raise
        except Exception as exc:
            raise MontyExit(exc) from None

    def special_hook(self, value: SandboxInstance, name: str) -> tuple[bool, Any]:
        """CPython's special-method lookup: the class's member, with its descriptor applied.

        Instance storage is ignored, and a descriptor's ``__get__`` runs here so a failed lookup
        reports what the descriptor raised rather than a missing method.
        """
        found, attr = value.cls.lookup(name)
        if not found:
            return False, None
        if isinstance(attr, SandboxInstance):
            getter = self._descriptor_hook(attr, "__get__")
            if getter is not None:
                return True, self.call(getter, (value, value.cls), {}, None)
        return True, self.bind_descriptor(attr, value, value.cls)

    # -- conversions
    def fail(self, exc: BaseException) -> MontyExit:
        """Wrap a native exception as a sandbox exception carrying this frame's position."""
        frame = self.current_frame
        value = self.stamp_context(_modernise(exc), frame)
        return MontyExit(value, [frame.entry()] if frame is not None else [])

    def stamp_context(
        self, value: BaseException, frame: Frame | None, handled: BaseException | None = None
    ) -> BaseException:
        """CPython's implicit chaining: the exception being handled is the new one's context.

        The host may have stamped its own wrapper instead, so that link is unwrapped here.
        """
        context = getattr(value, "__context__", None)
        if isinstance(context, MontyExit):
            value.__context__ = context.value
        if handled is None:
            handled = self.handled_exception(frame)
        if value.__context__ is None and handled is not None and handled is not value:
            value.__context__ = handled
        return value

    def is_sandbox_instance(self, value: Any) -> bool:
        return isinstance(value, SandboxInstance)

    def repr_value(self, value: Any) -> str:
        return repr_of(self, value)

    def str_value(self, value: Any) -> str:
        return str_of(self, value)

    def format_value(self, value: Any, spec: str) -> str:
        return format_of(self, value, spec)

    def truth(self, value: Any) -> bool:
        return ops.truth(self, value)

    def repr_instance(self, instance: SandboxInstance) -> str:
        found, method = instance.cls.lookup("__repr__")
        if found:
            result = self.call(self.bind_descriptor(method, instance, instance.cls), (), {}, None)
            if not isinstance(result, str):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"{instance.cls.bare_name()}.__repr__() must return a str, "
                        f"not {self.type_name(result)}"
                    )
                )
            return result
        return f"<{instance.cls.name} object at {hex(id(instance))}>"

    def str_instance(self, instance: SandboxInstance) -> str:
        found, method = instance.cls.lookup("__str__")
        if found:
            result = self.call(self.bind_descriptor(method, instance, instance.cls), (), {}, None)
            if not isinstance(result, str):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"{instance.cls.bare_name()}.__str__() must return a str, "
                        f"not {self.type_name(result)}"
                    )
                )
            return result
        return self.repr_instance(instance)

    def int_of(self, value: Any) -> int:
        if isinstance(value, SandboxInstance):
            for dunder in ("__int__", "__index__"):
                result = self.call_dunder(value, dunder, ())
                if result is not _NOT_IMPLEMENTED:
                    return int(result)
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"int() argument must be a string, a bytes-like object or a real number, "
                    f"not '{self.type_name(value)}'"
                )
            )
        return int(value)

    def float_of(self, value: Any) -> float:
        if isinstance(value, SandboxInstance):
            result = self.call_dunder(value, "__float__", ())
            if result is not _NOT_IMPLEMENTED:
                return float(result)
            index = self.call_dunder(value, "__index__", ())
            if index is not _NOT_IMPLEMENTED:
                return float(index)
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    "float() argument must be a string or a real number, "
                    f"not {self.type_name(value)!r}"
                )
            )
        return float(value)

    def index_of(self, value: Any) -> int:
        if isinstance(value, SandboxInstance):
            result = self.call_dunder(value, "__index__", ())
            if result is not _NOT_IMPLEMENTED:
                if not isinstance(result, int):
                    # CPython names the hook that broke the contract.
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            f"{value.cls.bare_name()}.__index__() must return an int, "
                            f"not {self.type_name(result)}"
                        )
                    )
                return int(result)
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"'{self.type_name(value)}' object cannot be interpreted as an integer"
                )
            )
        index = getattr(value, "__index__", None)
        if index is None:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"'{self.type_name(value)}' object cannot be interpreted as an integer"
                )
            )
        try:
            return index()
        except MontyExit:
            raise
        except Exception as exc:
            raise self.fail(exc) from None

    def type_name(self, value: Any) -> str:
        if isinstance(value, SandboxInstance):
            return value.cls.name
        if isinstance(value, SandboxClass):
            return "type"
        if isinstance(value, SandboxFunction | BoundMethod):
            return "function"
        if isinstance(value, SandboxGenerator):
            return "generator"
        if isinstance(value, NativeFunction):
            # A host function handed in through ``external_lookup`` is a plain function to a
            # snippet; only the port's own builtins answer ``builtin_function_or_method``.
            return value.type_display
        if isinstance(value, NativeClass):
            return "type"
        if value is None:
            return "NoneType"
        if value is _NOT_IMPLEMENTED:
            return "NotImplementedType"
        native = self.native_classes.get(type(value))
        if native is not None:
            return native.name if native.heap else native.qualified()
        return type(value).__name__

    def isinstance_(self, obj: Any, cls: Any) -> bool:
        if isinstance(cls, tuple):
            return any(self.isinstance_(obj, item) for item in cls)
        from pymonty.rt.typing_rt import _GenericAlias, union_members

        members = union_members(cls)
        if members is not None:
            for member in members:
                if isinstance(member, _GenericAlias):
                    raise MontyExit(
                        EXCEPTION_CLASSES["TypeError"](
                            "isinstance() argument 2 cannot be a parameterized generic"
                        )
                    )
                if self.isinstance_(obj, member):
                    return True
            return False
        if isinstance(cls, SandboxClass):
            if isinstance(obj, SandboxInstance):
                return any(klass is cls for klass in obj.cls.mro)
            return False
        if isinstance(cls, NativeClass):
            return isinstance(obj, cls.cls) or self.native_classes.get(type(obj)) is cls
        if isinstance(cls, type):
            if isinstance(obj, SandboxInstance):
                return False
            return isinstance(obj, cls)
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                "isinstance() arg 2 must be a type, a tuple of types, or a union"
            )
        )

    def issubclass_(self, sub: Any, cls: Any) -> bool:
        if not isinstance(sub, SandboxClass | NativeClass | type):
            raise MontyExit(EXCEPTION_CLASSES["TypeError"]("issubclass() arg 1 must be a class"))
        targets = cls if isinstance(cls, tuple) else (cls,)
        for target in targets:
            if not isinstance(target, SandboxClass | NativeClass | type):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        "issubclass() arg 2 must be a class, a tuple of classes, or a union"
                    )
                )
        for target in targets:
            if isinstance(target, SandboxClass):
                if isinstance(sub, SandboxClass) and any(k is target for k in sub.mro):
                    return True
            elif isinstance(target, NativeClass):
                base = target.cls
                if isinstance(sub, SandboxClass):
                    continue
                real = sub.cls if isinstance(sub, NativeClass) else sub
                if isinstance(real, type) and issubclass(real, base):
                    return True
            elif isinstance(target, type) and isinstance(sub, type) and issubclass(sub, target):
                return True
        return False

    def name_missing(self, name: str) -> Any:
        if self._externals_off:
            return None
        deferred = unresolved_name(self, name)
        if deferred is not None:
            return deferred
        wrapper = self._externals.get(name)
        if wrapper is None:
            if not callable(self.external_lookup.get(name)):
                return None
            # The proxy dispatches by name against the feed's current lookup, so replacing the
            # entry retargets a proxy the snippet retained; the call itself is the round trip.
            wrapper = HostFunction(name, HostCallable(self, name))
            self._externals[name] = wrapper
        return wrapper

    def instantiate_super(self, args: tuple[Any, ...], frame: Frame) -> Any:
        if len(args) == 2:
            owner, obj = args
            if not isinstance(owner, SandboxClass):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"]("super() argument 1 must be a type")
                )
            objtype = (
                obj
                if isinstance(obj, SandboxClass)
                else (obj.cls if isinstance(obj, SandboxInstance) else None)
            )
        elif not args:
            current = frame
            owner = current.owner_class
            obj = current.self_obj
            objtype = (
                obj
                if isinstance(obj, SandboxClass)
                else (obj.cls if isinstance(obj, SandboxInstance) else None)
            )
            if owner is None:
                raise MontyExit(EXCEPTION_CLASSES["RuntimeError"]("super(): no arguments"))
        else:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"super() takes 0 or 2 arguments ({len(args)} given)"
                )
            )
        if objtype is None:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("super() argument 2 must be a type or an instance")
            )
        return SuperProxy(owner, obj, objtype, self)


class _IndexedSequence:
    """A host sequence read by index, so a pattern match never materializes it."""

    __slots__ = ("interp", "length", "subject")

    def __init__(self, interp: Any, subject: Any, length: int) -> None:
        self.interp = interp
        self.subject = subject
        self.length = length

    def __len__(self) -> int:
        return self.length

    def __getitem__(self, index: Any) -> Any:
        if isinstance(index, slice):
            return [self.position(item) for item in range(*index.indices(self.length))]
        return self.position(index)

    def position(self, index: int) -> Any:
        from pymonty.rt.ops import getitem

        return getitem(self.interp, self.subject, index)


class _GeneratorIterator:
    """Iterates a sandbox generator, translating its StopIteration into Python's protocol."""

    __slots__ = ("generator", "interp")

    def __init__(self, interp: Interpreter, generator: SandboxGenerator) -> None:
        self.interp = interp
        self.generator = generator

    def __iter__(self) -> _GeneratorIterator:
        return self

    def __next__(self) -> Any:
        try:
            return self.generator.send_value(None)
        except MontyExit as exc:
            if isinstance(exc.value, StopIteration):
                raise StopIteration(exc.value.value) from None
            raise


#: ``bytes.hex`` reads ``bytes_per_sep`` as a C ``int``, so anything wider overflows the host.
_C_INT_MIN = -(2**31)
_C_INT_MAX = 2**31 - 1


def _clamped_hex(value: Any) -> NativeFunction:
    """``bytes.hex`` with ``bytes_per_sep`` saturated to the C ``int`` the host reads."""

    def clamped(sep: Any = None, bytes_per_sep: Any = 1) -> Any:
        count = bytes_per_sep
        if isinstance(count, int) and not isinstance(count, bool):
            count = max(_C_INT_MIN, min(_C_INT_MAX, count))
        if sep is None:
            return value.hex()
        return value.hex(sep, count)

    return NativeFunction("hex", clamped)


class _SequenceIterator:
    """CPython's ``__getitem__``-based fallback iterator for instances without ``__iter__``."""

    __slots__ = ("depleted", "index", "interp", "obj")

    def __init__(self, interp: Interpreter, obj: Any) -> None:
        self.interp = interp
        self.obj = obj
        self.index = 0
        self.depleted = False

    def __iter__(self) -> _SequenceIterator:
        return self

    def __next__(self) -> Any:
        # CPython's __getitem__ iterator advances only after a successful call and stays
        # depleted once it has seen IndexError/StopIteration, so a raised error is retried
        # at the same index instead of being skipped.
        if self.depleted:
            raise StopIteration
        found, method = self.obj.cls.lookup("__getitem__")
        if not found:
            self.depleted = True
            raise StopIteration
        index = self.index
        try:
            value = self.interp.call(method, (self.obj, index), {}, None)
        except MontyExit as exc:
            if isinstance(exc.value, IndexError | StopIteration):
                self.depleted = True
                raise StopIteration from None
            raise
        if self.index == index:
            # A re-entrant `__getitem__` may already have advanced the shared index.
            self.index = index + 1
        return value


class _HostIterator:
    """Adapts our iterator into a real Python iterator for host-side consumers."""

    __slots__ = ("interp", "iterator")

    def __init__(self, interp: Interpreter, iterator: Any) -> None:
        self.interp = interp
        self.iterator = iterator

    def __iter__(self) -> _HostIterator:
        return self

    def __next__(self) -> Any:
        ok, value = self.interp.next_item(self.iterator)
        if not ok:
            raise StopIteration
        return value


class _GeneratedExpression:
    """A generator expression: lazy, like CPython's."""

    __slots__ = (
        "_closed",
        "_first",
        "_iterator",
        "_running",
        "frame",
        "interp",
        "node",
        "qualname",
    )

    def __init__(self, interp: Interpreter, node: Node, frame: Frame) -> None:
        self.interp = interp
        self.node = node
        self.frame = frame
        self.qualname = interp.qualified_name("<genexpr>", frame)
        self._iterator: Any = None
        self._running = False
        self._closed = False
        # CPython evaluates a generator expression's outermost iterable where the expression
        # is created, so its side effects (and a non-iterable) happen then, not on first next().
        generators = node["generators"]
        self._first = (
            interp.iterate(interp.eval(generators[0]["iter"], frame)) if generators else None
        )

    def __iter__(self) -> _GeneratedExpression:
        return self

    def __next__(self) -> Any:
        """Drive the expression, with CPython's PEP 479 conversion and re-entry rejection."""
        if self._closed:
            raise StopIteration
        if self._running:
            raise MontyExit(EXCEPTION_CLASSES["ValueError"]("generator already executing"))
        self._running = True
        try:
            return self._advance()
        finally:
            self._running = False

    def _advance(self) -> Any:
        if self._iterator is None:
            scope = self.node.scope
            assert scope is not None  # the scope analyser sets one for every genexp
            # A genexpr written at module level is compiled as a function of its globals, so a
            # runtime ``eval`` whose locals differ from its globals must not leak them in: the
            # frame hangs off a module frame over the globals, which is where a walrus written
            # inside it binds too.
            parent = self.frame
            if parent.parent is None and parent.locals is not parent.globals:
                parent = Frame(
                    "<module>", parent.scope, parent.globals, parent.globals, None, self.interp
                )
            comp_frame = Frame(
                "<genexpr>",
                scope,
                {},
                self.frame.globals,
                parent,
                self.interp,
                qualname=self.qualname,
            )
            self._iterator = self.interp._comp_iter(self.node, comp_frame, first=self._first)
        try:
            return next(self._iterator)
        except StopIteration:
            self._closed = True
            raise StopIteration from None
        except MontyExit as exc:
            self._closed = True
            if isinstance(exc.value, StopIteration):
                raise MontyExit(
                    EXCEPTION_CLASSES["RuntimeError"]("generator raised StopIteration"),
                    exc.entries,
                ) from None
            raise
        except Exception as exc:
            self._closed = True
            raise MontyExit(exc) from None

    def send(self, value: Any) -> Any:
        """Resume the expression: a generator expression never receives a sent value."""
        del value
        return next(self)

    def throw(self, exc: Any) -> Any:
        raise exc

    def __repr__(self) -> str:
        return f"<generator object {self.qualname} at {hex(id(self))}>"


class _Sentinel:
    __slots__ = ()

    def __repr__(self) -> str:
        return "<no value>"


#: CPython's self-matching builtin types: `case str(text)` binds the whole subject.
_SELF_MATCH_TYPES = frozenset(
    {bool, bytearray, bytes, dict, float, frozenset, int, list, set, str, tuple}
)
_SELF_MATCH_TUPLE = tuple(_SELF_MATCH_TYPES)
_SELF_MATCH = object()

_NO_VALUE = _Sentinel()
_FUNCTION_TYPE = NativeClass("function", SandboxFunction)


class _IteratorType:
    """The ``iterator`` type CPython's ``type()`` reports for an ``__getitem__`` iterator."""

    __slots__ = ()

    def __new__(cls, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise TypeError("cannot create 'iterator' instances")


_ITERATOR_TYPE = NativeClass("iterator", _IteratorType)


def _break_context_cycle(value: BaseException, context: BaseException) -> None:
    """Cut a context link that would loop, as CPython does before recording a new context."""
    node = context
    while node is not None:
        following = getattr(node, "__context__", None)
        if following is value:
            node.__context__ = None
            return
        node = following


def _range_index(value: range) -> Any:
    """``range.index``: the reference names the method and the sequence it searched."""

    def index(*args: Any, **kwargs: Any) -> Any:
        try:
            return value.index(*args, **kwargs)
        except ValueError:
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"]("range.index(x): x not in range")
            ) from None

    return index


def _docstring(body: list[Node]) -> str | None:
    if body and body[0].kind == "Expr":
        value = body[0]["value"]
        if value.kind == "Constant" and isinstance(value["value"], str):
            return _clean_doc(value["value"])
    return None


def _clean_doc(doc: str) -> str:
    """The docstring the compiler stores: tabs expanded, first line flushed, indent removed."""
    import sys

    lines = doc.expandtabs().split("\n")
    lines[0] = lines[0].lstrip()
    margin = sys.maxsize
    for line in lines[1:]:
        content = len(line.lstrip())
        if content:
            margin = min(margin, len(line) - content)
    if margin < sys.maxsize:
        for index in range(1, len(lines)):
            lines[index] = lines[index][margin:]
    return "\n".join(lines)


def function_module(function: SandboxFunction) -> str | None:
    """The ``__module__`` a sandbox function reports: its globals' ``__name__``, or None."""
    globals_ = function.globals if isinstance(function.globals, dict) else {}
    module = globals_.get("__name__")
    return module if isinstance(module, str) else None


def _class_qualname(cls: Any) -> str:
    """CPython names the class in an error by ``__qualname__``, never by its module."""
    stored = cls.namespace.get("__qualname__")
    return stored if isinstance(stored, str) and stored else cls.qualname


#: ``docs/limitations/assert.md``: how a failed assert spells each comparison.
_ASSERT_SYMBOLS = {
    "Eq": "==",
    "NotEq": "!=",
    "Lt": "<",
    "LtE": "<=",
    "Gt": ">",
    "GtE": ">=",
    "Is": "is",
    "IsNot": "is not",
    "In": "in",
    "NotIn": "not in",
}

#: ``docs/limitations/assert.md``: each operand's repr keeps this many bytes, then a ``…``.
_ASSERT_REPR_BYTES = 120


def _clipped(text: str, limit: int = _ASSERT_REPR_BYTES) -> str:
    encoded = text.encode("utf-8", "surrogatepass")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", "ignore") + "…"


def _property_label(attr: property) -> str:
    """``' <name>'`` for the property's own name, empty when it has none, as CPython words it."""
    name = getattr(attr, "__name__", None)
    return f" '{name}'" if isinstance(name, str) else ""


def _format_names(names: list[str]) -> str:
    """CPython's natural-language list of the names in an arity error."""
    quoted = [f"'{name}'" for name in names]
    if len(quoted) == 1:
        return quoted[0]
    if len(quoted) == 2:
        return f"{quoted[0]} and {quoted[1]}"
    return f"{', '.join(quoted[:-1])}, and {quoted[-1]}"


def _too_many_text(
    name: str, names: list[str], defaults: tuple[Any, ...], given: int, bound_kwonly: int
) -> str:
    """CPython's too-many-positional message, including its ``takes from X to Y`` form."""
    count = len(names)
    signature = f"from {count - len(defaults)} to {count}" if defaults else str(count)
    suffix = ""
    if bound_kwonly:
        suffix = (
            f" positional argument{'' if given == 1 else 's'}"
            f" (and {bound_kwonly} keyword-only argument{'' if bound_kwonly == 1 else 's'})"
        )
    plural = "s" if defaults or count != 1 else ""
    verb = "was" if given == 1 and not bound_kwonly else "were"
    return (
        f"{name}() takes {signature} positional argument{plural} but {given}{suffix} {verb} given"
    )


def _has_yield(node: Node) -> bool:
    """Does this function body yield (without entering a nested function/class body)?"""
    stack = [node.get("body")]
    while stack:
        current = stack.pop()
        if current is None:
            continue
        if isinstance(current, list | tuple):
            stack.extend(current)
            continue
        if not isinstance(current, Node):
            continue
        if current.kind in ("FunctionDef", "AsyncFunctionDef", "Lambda", "ClassDef"):
            continue
        if current.kind in ("Yield", "YieldFrom"):
            return True
        stack.extend(current.fields.values())
    return False


def _object_init(interp: Any) -> Any:
    def __init__(self: Any, *args: Any, **kwargs: Any) -> None:
        del args, kwargs

    return __init__


def _object_new(interp: Any) -> Any:
    def __new__(cls: Any, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        return SandboxInstance(cls)

    return __new__


def _property_access(hook: Any) -> Any:
    """A ``property``'s explicit slot call, naming the sandbox class in a receiver refusal."""

    def access(*args: Any) -> Any:
        try:
            return hook(*args)
        except AttributeError as exc:
            message = str(exc)
            receiver = args[0] if args else None
            if "'SandboxInstance'" in message and isinstance(receiver, SandboxInstance):
                message = message.replace("'SandboxInstance'", f"'{receiver.cls.bare_name()}'")
            raise MontyExit(EXCEPTION_CLASSES["AttributeError"](message)) from None

    return access


def _object_setattr(interp: Any) -> Any:
    def __setattr__(self: Any, name: str, value: Any) -> None:
        interp.object_setattr(self, name, value)

    return __setattr__


def _object_init_subclass(interp: Any) -> Any:
    del interp
    return _init_subclass_hook("object")


def _init_subclass_hook(owner: str) -> Any:
    """``object.__init_subclass__``: accepts no arguments, and names the class it was read from."""

    def __init_subclass__(cls: Any, *args: Any, **kwargs: Any) -> None:
        del cls
        if args:
            raise TypeError(f"{owner}.__init_subclass__() takes no arguments ({len(args)} given)")
        if kwargs:
            raise TypeError(f"{owner}.__init_subclass__() takes no keyword arguments")

    return __init_subclass__


#: Dunders a type object answers about *itself* rather than through the host type.
_TYPE_SELF_NAMES = frozenset(
    {
        "__bases__",
        "__base__",
        "__class__",
        "__dict__",
        "__doc__",
        "__module__",
        "__mro__",
        "__name__",
        "__qualname__",
        "__subclasses__",
    }
)


_OBJECT_METHODS: dict[str, Any] = {
    "__init__": _object_init,
    "__new__": _object_new,
    "__setattr__": _object_setattr,
    "__init_subclass__": _object_init_subclass,
}


#: The hooks CPython defines as implicit classmethods: a class receiver binds them to itself.
_IMPLICIT_CLASSMETHODS = frozenset({"__init_subclass__", "__class_getitem__"})

#: ``sys.maxsize``: the widest length CPython fits into an index-sized integer.
_MAX_INDEX = 2**63 - 1

_OBJECT_NEW = None
_OBJECT_INIT = None


class _ObjectNew:
    __slots__ = ()

    def __repr__(self) -> str:
        return "<built-in method __new__ of type object>"


_OBJECT_NEW = _ObjectNew()
_OBJECT_INIT = _ObjectNew()


def interp_type_name(value: Any) -> str:
    """The bare type name a reference message quotes."""
    return "tuple" if isinstance(value, tuple) else "list"


#: CPython's ``PY_SSIZE_T_MAX``: the widest value ``__len__`` may return.
_SSIZE_T_MAX = 2**63 - 1

#: Bytes one list slot costs when a growing list is preflighted against ``max_memory``.
_LIST_ITEM_BYTES = 8


def _tracker_for(limits: Any) -> ResourceTracker:
    """The tracker a session runs under, from its ``limits=`` as the checkout validated them."""
    if limits is None:
        return ResourceTracker()
    if isinstance(limits, ResourceTracker):
        return limits
    from pymonty.limits import LimitConfig, ResourceLimits

    if isinstance(limits, LimitConfig):
        return limits.tracker()
    if isinstance(limits, ResourceLimits):
        return ResourceTracker(limits)
    return ResourceTracker()


def _build_tables() -> None:
    for name in dir(Interpreter):
        if name.startswith("exec_"):
            _STATEMENTS[name[5:]] = getattr(Interpreter, name)
        elif name.startswith("eval_"):
            _EXPRESSIONS[name[5:]] = getattr(Interpreter, name)


_STATEMENTS: dict[str, Any] = {}
_EXPRESSIONS: dict[str, Any] = {}
_build_tables()
