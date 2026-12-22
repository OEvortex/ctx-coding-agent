"""Execution frames: an explicit ``Frame`` per call, holding a ``ScopeInfo`` and its bindings.

A frame knows its static scope (which names are local, global or nonlocal) and the frame chain it
was created in. Name lookup walks that chain directly, skipping class bodies, which is what gives
closures their late binding without a separate cell representation: the enclosing frame stays alive
as long as something holds it.
"""

from __future__ import annotations

from typing import Any

from sandbox.errors import TracebackEntry
from sandbox.parser.scope import ScopeInfo
from sandbox.rt.exceptions import MontyExit

#: The module names CPython suggests importing after an undefined name, as Monty's does.
_IMPORT_HINTS = frozenset({"asyncio", "sys", "typing", "types", "re", "json"})


def undefined_name(name: str) -> str:
    message = f"name '{name}' is not defined"
    if name in _IMPORT_HINTS:
        return f"{message}. Did you forget to import '{name}'?"
    return message


class Frame:
    """One activation record."""

    __slots__ = (
        "current_exc",
        "explicit_ns",
        "generator",
        "globals",
        "interp",
        "locals",
        "module_package",
        "name",
        "owner_class",
        "parent",
        "pos",
        "program",
        "qualname",
        "scope",
        "self_obj",
    )

    def __init__(
        self,
        name: str,
        scope: ScopeInfo,
        locals: dict[str, Any],
        globals_: dict[str, Any],
        parent: Frame | None,
        interp: Any,
        owner_class: Any = None,
        self_obj: Any = None,
        qualname: str | None = None,
    ) -> None:
        self.name = name
        self.scope = scope
        self.locals = locals
        self.globals = globals_
        self.parent = parent
        self.program = interp.program
        self.interp = interp
        self.owner_class = owner_class
        self.self_obj = self_obj
        #: The `__qualname__` prefix a `def`/`class` inside this frame is qualified by.
        self.qualname = (
            qualname if qualname is not None else ("" if parent is None else parent.qualname)
        )
        self.pos: tuple[int, int, int, int] = (1, 0, 1, 0)
        self.current_exc: MontyExit | None = None
        #: ``exec()``/``eval()`` given its own namespace resolves host names and packages there.
        self.explicit_ns = False
        #: The package a module file's frame imports against; ``None`` for a feed.
        self.module_package: str | None = None
        self.generator: Any = None

    # -- traceback
    def entry(self) -> TracebackEntry:
        lineno, col, end_lineno, end_col = self.pos
        source_line = self._source_line(lineno, end_lineno)
        return TracebackEntry(
            function_name=None if self.name == "<module>" else self.name,
            filename=self.program.filename,
            line=lineno,
            column=col + 1,
            end_line=end_lineno,
            end_column=end_col + 1,
            source_line=source_line,
        )

    def _source_line(self, lineno: int, end_lineno: int) -> str | None:
        program = self.program
        if lineno == end_lineno:
            return program.line_of(lineno)
        if end_lineno - lineno > 8:
            return program.line_of(lineno)
        lines = [program.line_of(number) for number in range(lineno, end_lineno + 1)]
        stripped = [line for line in lines if line]
        return "\n".join(stripped) if stripped else None

    # -- names
    def load(self, name: str) -> Any:
        scope = self.scope
        if name in scope.globals_decl:
            return self._from_globals(name)
        if name in scope.nonlocals:
            holder = self._nonlocal_frame(name)
            if holder is None:
                raise self._error("NameError", f"no binding for nonlocal '{name}' found")
            try:
                return holder.locals[name]
            except KeyError:
                raise self._error(
                    "NameError",
                    f"cannot access free variable '{name}' where it is not associated with a "
                    "value in enclosing scope",
                ) from None
        if scope.kind not in ("class", "module") and name in scope.locals:
            try:
                return self.locals[name]
            except KeyError:
                raise self._error(
                    "UnboundLocalError",
                    f"cannot access local variable '{name}' where it is not "
                    "associated with a value",
                ) from None
        if name == "__class__" and self.owner_class is not None:
            return self.owner_class
        if scope.kind == "class":
            if name in self.locals:
                return self.locals[name]
            if name in scope.locals:
                # A name the class body binds resolves through the class namespace and then
                # the module, never through an enclosing function's locals, so
                # `class C: x = x` reads the global `x` when the class body also binds one.
                return self._from_globals(name)
        return self._from_enclosing(name)

    def _from_enclosing(self, name: str) -> Any:
        frame = self.parent
        while frame is not None:
            if name in frame.scope.globals_decl:
                # A `global` declared in an intermediate frame owns the name for the whole
                # closure: the walk stops there and reads the module, as CPython's cell does.
                return self._from_globals(name)
            # A snippet frame an ``eval``/``exec`` inside a function runs over keeps its own
            # names in a locals snapshot, which a comprehension nested in it still sees.
            visible = name in frame.scope.locals or (
                frame.scope.kind == "module"
                and frame.locals is not frame.globals
                and name in frame.locals
            )
            if frame.scope.kind != "class" and visible:
                try:
                    return frame.locals[name]
                except KeyError:
                    if frame.scope.kind != "module":
                        # The enclosing function owns the name but holds no binding for it — a
                        # deleted or not-yet-assigned closure cell, which CPython words this way.
                        raise self._error(
                            "NameError",
                            f"cannot access free variable '{name}' where it is not associated "
                            "with a value in enclosing scope",
                        ) from None
            elif frame.scope.kind == "class":
                pass
            frame = frame.parent
        return self._from_globals(name)

    def _from_globals(self, name: str) -> Any:
        globals_ = self.globals
        if self.scope.kind == "module" and self.locals is not globals_ and name in self.locals:
            return self.locals[name]
        if name in globals_:
            return globals_[name]
        builtins = self.interp.builtins
        if name in builtins:
            return builtins[name]
        name_error = self.interp.name_missing(name)
        if name_error is not None:
            return name_error
        if name in globals_:
            # A lookup value the host bound while resolving is the answer, ``None`` included.
            return globals_[name]
        raise self._error("NameError", undefined_name(name))

    def _nonlocal_frame(self, name: str) -> Frame | None:
        frame = self.parent
        while frame is not None:
            if (
                frame.scope.kind in ("function", "lambda", "comprehension")
                and name in frame.scope.locals
            ):
                return frame
            frame = frame.parent
        return None

    def store(self, name: str, value: Any) -> None:
        scope = self.scope
        if name in scope.globals_decl:
            self._bind(self.globals, name, value)
            return
        if name in scope.nonlocals:
            holder = self._nonlocal_frame(name)
            if holder is None:
                raise self._error("NameError", f"no binding for nonlocal '{name}' found")
            self._bind(holder.locals, name, value)
            return
        self._bind(self.locals, name, value)

    def _bind(self, container: dict[str, Any], name: str, value: Any) -> None:
        """Write one binding, keeping the session's memory ledger in step when a budget is set."""
        if self.interp.resources.max_memory is not None:
            self.interp.note_binding(container, name, value)
        container[name] = value

    def delete(self, name: str) -> None:
        scope = self.scope
        if name in scope.globals_decl:
            container = self.globals
        elif name in scope.nonlocals:
            holder = self._nonlocal_frame(name)
            if holder is None:
                raise self._error("NameError", f"no binding for nonlocal '{name}' found")
            container = holder.locals
        else:
            container = self.locals
        if name not in container:
            if name in scope.nonlocals:
                # A deleted closure cell: CPython names it a free variable.
                raise self._error(
                    "NameError",
                    f"cannot access free variable '{name}' where it is not associated with a "
                    "value in enclosing scope",
                )
            if scope.kind not in ("class", "module") and name in scope.locals:
                raise self._error(
                    "UnboundLocalError",
                    f"cannot access local variable '{name}' where it is not associated with a "
                    "value",
                )
            raise self._error("NameError", f"name '{name}' is not defined")
        if self.interp.resources.max_memory is not None:
            self.interp.note_binding(container, name, None)
        del container[name]

    def _error(self, exc_type: str, message: str) -> MontyExit:
        from sandbox.rt.exceptions import EXCEPTION_CLASSES

        exit_ = MontyExit(EXCEPTION_CLASSES[exc_type](message), [self.entry()])
        return exit_

    def __repr__(self) -> str:
        return f"<Frame {self.name} at line {self.pos[0]}>"
