"""Source text -> IR, with Monty's parse-time rejections in front of the evaluator.

Parsing uses the stdlib ``ast`` module (pure Python, part of the standard library) purely as a
reader. Everything after this point runs on :mod:`sandbox.parser.ir` nodes. Syntax the subset does
not support is refused *before* any code runs, with the ``NotImplementedError`` the Monty docs
promise for each construct; the constructs CPython itself refuses at compile time raise
:class:`~sandbox.errors.MontySyntaxError` with CPython's wording, since a snippet sees those as
ordinary ``SyntaxError``.
"""

from __future__ import annotations

import ast
import io
import tokenize
from collections.abc import Iterator
from typing import Any

from sandbox.errors import Frame, MontyRuntimeError, MontySyntaxError
from sandbox.parser.ir import Node, Program, build
from sandbox.parser.scope import analyse

__all__ = ["Node", "Program", "build", "parse"]


def parse(source: str, filename: str, *, top_level_await: bool = True) -> Program:
    """Parse ``source`` into a :class:`Program`.

    Syntax the subset refuses raises ``MontySyntaxError`` (bad syntax) or ``NotImplementedError``
    (valid Python outside the subset), both before any code runs. ``top_level_await`` is the
    feed's own allowance — a snippet's module body runs inside the VM's scheduler, while the
    code ``exec``/``eval`` compiles is an ordinary module where CPython refuses a module-level
    ``await``.
    """
    stripped, lazy = _strip_lazy(source)
    try:
        tree = _parse_ast(stripped, filename, "exec")
    except SyntaxError as exc:
        raise _syntax_error(source, filename, exc) from None
    _check_lazy_imports(tree, lazy, source, filename)
    _check_future_imports(tree, source, filename)
    _reject_unsupported(tree, source, filename, top_level_await=top_level_await)
    module = build(tree)
    _mark_lazy(module, lazy)
    program = Program(source, filename, module)
    analyse(program)
    return program


def _parse_ast(source: str, filename: str, mode: str) -> ast.Module:
    """Parse with ``await`` allowed at module level, which is where a feed's body lives.

    Monty's VM runs a feed's module frame inside its own scheduler, so ``await`` at the top level
    of a snippet suspends the main task exactly as it does inside an ``async def``; CPython's
    parser only allows it with this flag, which is how its own async REPL does it.
    """
    flags = ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
    return compile(source, filename, mode, flags=flags, dont_inherit=True)


def parse_expression(source: str, filename: str, *, top_level_await: bool = False) -> Program:
    """Parse ``source`` as a single expression, for ``eval()``.

    CPython's ``eval`` tolerates leading spaces and tabs on its first line (its ``eval_input``
    grammar skips them, which ``compile(..., "eval")`` does not), so they are dropped here.
    """
    source = source.lstrip(" \t")
    try:
        tree = _parse_ast(source, filename, "eval")
    except SyntaxError as exc:
        raise _syntax_error(source, filename, exc) from None
    # an expression holds no statement, so it can hold no future import
    _reject_unsupported(tree, source, filename, top_level_await=top_level_await)
    expression = build(tree.body)
    module = Node(
        "Module", {"body": [Node("Expr", {"value": expression}, 1, 0, 1, 0)]}, 1, 0, 1, 0
    )
    program = Program(source, filename, module)
    analyse(program)
    return program


def _syntax_error(source: str, filename: str, exc: SyntaxError) -> MontySyntaxError:
    message = exc.msg or "invalid syntax"
    # CPython's parser itself refuses these, so the rejection happens here, not in the gate.
    if "iterable unpacking cannot be used in comprehension" in message:
        raise _reject(
            "unpacking in a comprehension result", "comprehension result expressions cannot unpack"
        ) from None
    if exc.text:
        line = exc.lineno or 1
        # CPython reports offset 0 for an incomplete expression (`eval('1 +')`), and the message
        # still carries its `(<file>, line N)` suffix.
        column = max(exc.offset or 0, 1)
        frame = Frame(
            filename=filename,
            line=line,
            column=column,
            end_line=exc.end_lineno or line,
            end_column=exc.end_offset or column,
            function_name=None,
            source_line=exc.text.strip() or None,
        )
        del source
        return MontySyntaxError(message, frames=[frame])
    return MontySyntaxError(message)


def _reject(kind: str, detail: str) -> MontyRuntimeError:
    return MontyRuntimeError("NotImplementedError", f"{kind}: {detail}")


def _syntax_at(message: str, node: ast.AST, source: str, filename: str) -> MontySyntaxError:
    """A compile-time ``SyntaxError`` pinned to the ``ast`` node CPython blames."""
    lineno = getattr(node, "lineno", 1) or 1
    column = getattr(node, "col_offset", 0) or 0
    end_lineno = getattr(node, "end_lineno", None) or lineno
    end_column = getattr(node, "end_col_offset", None)
    if end_column is None:
        end_column = column
    lines = source.splitlines()
    source_line = lines[lineno - 1].strip() if 1 <= lineno <= len(lines) else None
    frame = Frame(
        filename=filename,
        line=lineno,
        column=column + 1,
        end_line=end_lineno,
        end_column=end_column + 1,
        function_name=None,
        source_line=source_line or None,
    )
    return MontySyntaxError(message, frames=[frame])


#: Tokens that belong to no statement, so they leave the "at the start of one" state alone.
_NOT_CODE = frozenset({tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT})

#: The two statement spellings a deferred import can have, as the reference names them in errors.
_LAZY_IMPORT = "lazy import"
_LAZY_FROM = "lazy from ... import"


def _strip_lazy(source: str) -> tuple[str, set[tuple[int, int]]]:
    """Delete the ``lazy`` keyword of a deferred import so the stdlib parser can read the rest.

    ``lazy import a.b`` is not Python syntax, so the keyword is removed before parsing and each
    such statement is remembered by where its ``import``/``from`` keyword then starts. Only text
    on the keyword's own line changes, so line numbers never move; a ``lazy`` that does not open
    an import statement is an ordinary name and is left alone. Unparseable source is returned
    untouched, leaving the error to the parser.
    """
    if "lazy" not in source:
        return source, set()
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return source, set()
    deletions: dict[int, list[tuple[int, int]]] = {}
    at_start = True
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token.type in _NOT_CODE:
            continue
        if token.type == tokenize.NEWLINE or (token.type == tokenize.OP and token.string == ";"):
            at_start = True
            continue
        if at_start and token.type == tokenize.NAME and token.string == "lazy":
            following = _next_keyword(tokens, index)
            if following is not None and following.string in ("import", "from"):
                row, column = token.start
                deletions.setdefault(row, []).append((column, following.start[1]))
                at_start = False
                continue
        at_start = False
    if not deletions:
        return source, set()
    lazy: set[tuple[int, int]] = set()
    lines = source.splitlines()
    for row, spans in deletions.items():
        line = lines[row - 1]
        kept: list[str] = []
        cursor = removed = 0
        for start, end in spans:
            kept.append(line[cursor:start])
            lazy.add((row, start - removed))
            removed += end - start
            cursor = end
        kept.append(line[cursor:])
        lines[row - 1] = "".join(kept)
    return "\n".join(lines), lazy


def _next_keyword(tokens: list[tokenize.TokenInfo], index: int) -> tokenize.TokenInfo | None:
    """The next token of the same logical line, or ``None`` when the statement has ended."""
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token.type in (tokenize.NL, tokenize.COMMENT):
            continue
        if token.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
            return None
        return token
    return None


class _LazyGate(ast.NodeVisitor):
    """Refuses a ``lazy`` import where the reference does: a function, a class or a ``try``."""

    def __init__(self, lazy: set[tuple[int, int]], source: str, filename: str) -> None:
        self.lazy = lazy
        self.source = source
        self.filename = filename
        self.function_depth = 0
        self.class_depth = 0
        self.try_depth = 0

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._inside(node, "function_depth")

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._inside(node, "function_depth")

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._inside(node, "class_depth")

    def visit_Try(self, node: ast.Try) -> None:
        self._inside(node, "try_depth")

    def visit_TryStar(self, node: ast.TryStar) -> None:
        self._inside(node, "try_depth")

    def _inside(self, node: ast.AST, counter: str) -> None:
        setattr(self, counter, getattr(self, counter) + 1)
        try:
            self.generic_visit(node)
        finally:
            setattr(self, counter, getattr(self, counter) - 1)

    def visit_Import(self, node: ast.Import) -> None:
        if self._is_lazy(node):
            self._refuse(node, _LAZY_IMPORT)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if not self._is_lazy(node):
            return
        # A future statement is a compiler directive, so a deferred one has no meaning at all.
        if node.level == 0 and node.module == "__future__":
            raise _syntax_at(
                "lazy from __future__ import is not allowed", node, self.source, self.filename
            )
        self._refuse(node, _LAZY_FROM)
        if len(node.names) == 1 and node.names[0].name == "*":
            raise _syntax_at(
                "lazy from ... import * is not allowed", node, self.source, self.filename
            )

    def _is_lazy(self, node: ast.Import | ast.ImportFrom) -> bool:
        return (node.lineno, node.col_offset) in self.lazy

    def _refuse(self, node: ast.AST, statement: str) -> None:
        if self.function_depth:
            scope = "functions"
        elif self.class_depth:
            scope = "classes"
        elif self.try_depth:
            scope = "try/except blocks"
        else:
            return
        raise _syntax_at(
            f"{statement} not allowed inside {scope}", node, self.source, self.filename
        )


def _check_lazy_imports(
    tree: ast.Module, lazy: set[tuple[int, int]], source: str, filename: str
) -> None:
    if lazy:
        _LazyGate(lazy, source, filename).visit(tree)


def _mark_lazy(module: Node, lazy: set[tuple[int, int]]) -> None:
    """Tag the IR imports whose statement was written with ``lazy`` for the binding pass."""
    if not lazy:
        return
    for node in _ir_nodes(module):
        if node.kind in ("Import", "ImportFrom") and (node.lineno, node.col) in lazy:
            node.fields["lazy"] = True


def _ir_nodes(value: Any) -> Iterator[Any]:
    if isinstance(value, Node):
        yield value
        for field in value.fields.values():
            yield from _ir_nodes(field)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _ir_nodes(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _ir_nodes(item)


_NO_LITERAL = object()


def _literal_key(node: ast.AST) -> Any:
    """The value of a pattern mapping key CPython folds to a constant, else ``_NO_LITERAL``."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        value = _literal_key(node.operand)
        if not isinstance(value, int | float | complex) or isinstance(value, bool):
            return _NO_LITERAL
        return -value if isinstance(node.op, ast.USub) else +value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Sub | ast.Mult):
        left = _literal_key(node.left)
        right = _literal_key(node.right)
        if left is _NO_LITERAL or right is _NO_LITERAL:
            return _NO_LITERAL
        for value in (left, right):
            if not isinstance(value, int | float | complex) or isinstance(value, bool):
                return _NO_LITERAL
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        return left * right
    return _NO_LITERAL


class _Gate(ast.NodeVisitor):
    """Refuses the grammar Monty's docs list as rejected at parse time."""

    def __init__(self, source: str, filename: str, *, top_level_await: bool = True) -> None:
        self.source = source
        self.filename = filename
        self.top_level_await = top_level_await
        #: Innermost scope an `await` would sit in: ``module``, ``class``, ``async`` or ``sync``.
        self.await_scope = ["module"]
        self.in_async_def = 0
        self.loop_depth = 0
        self.function_depth = 0
        self.class_depth = 0
        self.match_subject_pending = False

    # -- annotations are their own scope
    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._check_annotation(node.annotation)
        self.generic_visit(node)

    @staticmethod
    def _all_args(args: ast.arguments) -> list[ast.arg]:
        found = [*args.posonlyargs, *args.args, *args.kwonlyargs]
        if args.vararg is not None:
            found.append(args.vararg)
        if args.kwarg is not None:
            found.append(args.kwarg)
        return found

    def _check_annotation(self, node: ast.expr | None) -> None:
        """Refuse what CPython's compiler refuses inside an annotation (``yield``, ``:=``)."""
        if node is None:
            return
        self._scan_annotation(node)

    def _scan_annotation(self, node: ast.AST) -> None:
        if isinstance(node, ast.Lambda):
            # The lambda's body is its own scope; its defaults are this one's.
            self._scan_annotation(node.args)
            return
        if isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp):
            # Only the first iterable runs in the annotation's scope.
            self._scan_annotation(node.generators[0].iter)
            return
        if isinstance(node, ast.NamedExpr):
            self._annotation_error("named expression", node.lineno)
        if isinstance(node, ast.Yield | ast.YieldFrom):
            self._annotation_error("yield expression", node.lineno)
        if isinstance(node, ast.Await):
            self._annotation_error("await expression", node.lineno)
        for child in ast.iter_child_nodes(node):
            self._scan_annotation(child)

    def _annotation_error(self, what: str, lineno: int) -> None:
        raise MontySyntaxError(
            f"{what} cannot be used within an annotation ({self.filename}, line {lineno})"
        )
        self.loop_depth = 0
        self.function_depth = 0
        self.match_subject_pending = False

    # -- helpers
    def _syntax(self, message: str, node: ast.AST) -> MontySyntaxError:
        return _syntax_at(message, node, self.source, self.filename)

    def _scoped(self, node: ast.AST, *, function: bool = True) -> None:
        """Visit a nested statement scope: `break`/`continue` and `import *` restart in it."""
        saved_loop = self.loop_depth
        self.loop_depth = 0
        if function:
            self.function_depth += 1
        try:
            self.generic_visit(node)
        finally:
            if function:
                self.function_depth -= 1
            self.loop_depth = saved_loop

    # -- async
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        children = list(ast.walk(node))
        if any(isinstance(child, ast.YieldFrom) for child in children):
            # CPython's parser has no async generator to delegate from, so this is a syntax error
            # there; ``generators.md`` records the same wording.
            raise MontySyntaxError("'yield from' inside async function")
        if any(isinstance(child, ast.Yield) for child in children):
            raise _reject("async generator functions", "not supported")
        self._check_parameters(node)
        self._check_annotation(node.returns)
        for arg in self._all_args(node.args):
            self._check_annotation(arg.annotation)
        self.in_async_def += 1
        try:
            self._awaiting_scope("async", node)
        finally:
            self.in_async_def -= 1

    def visit_Await(self, node: ast.Await) -> None:
        # CPython refuses `await` where its compiler has no coroutine to await in, and words a
        # class body (never a function) differently from a sync function or a lambda.
        scope = self.await_scope[-1]
        if scope == "class" or (scope == "module" and not self.top_level_await):
            raise self._syntax("'await' outside function", node)
        if scope == "sync":
            raise self._syntax("'await' outside async function", node)
        self.generic_visit(node)

    def _awaiting_scope(self, kind: str, node: ast.AST) -> None:
        """Visit an ``async def`` body: its own await scope, and a function scope of its own."""
        self.await_scope.append(kind)
        try:
            self._scoped(node)
        finally:
            self.await_scope.pop()

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        raise _reject("async for", "not supported")

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        raise _reject("async with", "not supported")

    def visit_TryStar(self, node: ast.AST) -> None:
        raise _reject("except*", "exception groups are not supported")

    def visit_TypeAlias(self, node: ast.AST) -> None:
        raise _reject("type alias statements", "PEP 695 aliases are not supported")

    def visit_TemplateStr(self, node: ast.AST) -> None:
        raise _reject("t-strings", "template strings are not supported")

    def visit_Yield(self, node: ast.Yield) -> None:
        if self.in_async_def:
            raise MontySyntaxError("'yield' inside async function")
        self.generic_visit(node)

    def visit_YieldFrom(self, node: ast.YieldFrom) -> None:
        if self.in_async_def:
            raise MontySyntaxError("'yield from' inside async function")
        self.generic_visit(node)

    # -- comprehensions
    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._check_comp(node, node.elt)
        self.generic_visit(node)

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._check_comp(node, node.elt)
        self.generic_visit(node)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._check_comp(node, node.elt)
        self.generic_visit(node)

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._check_comp(node, node.key)
        self._check_comp_elt(node.value)
        self.generic_visit(node)

    def _check_comp(
        self, node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp, elt: ast.expr
    ) -> None:
        if any(generator.is_async for generator in node.generators):
            raise _reject("async comprehensions", "not supported")
        self._check_comp_elt(elt)

    def _check_comp_elt(self, elt: ast.expr) -> None:
        elements = elt.elts if isinstance(elt, ast.Tuple | ast.List) else [elt]
        if any(isinstance(item, ast.Starred) for item in elements):
            raise _reject(
                "unpacking in a comprehension result",
                "comprehension result expressions cannot unpack",
            )

    # -- functions
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._check_parameters(node)
        self._check_annotation(node.returns)
        for arg in self._all_args(node.args):
            self._check_annotation(arg.annotation)
        self._function_scope("sync", node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._check_parameters(node)
        self._function_scope("sync", node)

    def _function_scope(self, kind: str, node: ast.AST) -> None:
        self.await_scope.append(kind)
        try:
            self._scoped(node)
        finally:
            self.await_scope.pop()

    def _check_parameters(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> None:
        seen: set[str] = set()
        arguments = node.args
        names = [arg.arg for arg in (*arguments.posonlyargs, *arguments.args)]
        names += [arg.arg for arg in arguments.kwonlyargs]
        for extra in (arguments.vararg, arguments.kwarg):
            if extra is not None:
                names.append(extra.arg)
        for name in names:
            if name in seen:
                raise self._syntax(f"duplicate parameter '{name}' in function definition", node)
            seen.add(name)

    # -- classes: only `**kwargs` unpacking is outside the subset
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for keyword in node.keywords:
            if keyword.arg is None:
                raise _reject("**kwargs in a class header", "not supported")
        self.await_scope.append("class")
        self.class_depth += 1
        try:
            self._scoped(node, function=False)
        finally:
            self.class_depth -= 1
            self.await_scope.pop()

    # -- loops
    def visit_For(self, node: ast.For) -> None:
        self._check_starred_target(node.target)
        self._loop(node)

    def visit_While(self, node: ast.While) -> None:
        self._loop(node)

    def _loop(self, node: ast.AST) -> None:
        self.loop_depth += 1
        try:
            self.generic_visit(node)
        finally:
            self.loop_depth -= 1

    def visit_Break(self, node: ast.Break) -> None:
        if not self.loop_depth:
            raise self._syntax("'break' outside loop", node)

    def visit_Continue(self, node: ast.Continue) -> None:
        if not self.loop_depth:
            raise self._syntax("'continue' not properly in loop", node)

    # -- assignments
    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._check_starred_target(target)
        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        for item in node.items:
            if item.optional_vars is not None:
                self._check_starred_target(item.optional_vars)
        self.generic_visit(node)

    def _check_starred_target(self, target: ast.expr) -> None:
        if isinstance(target, ast.Tuple | ast.List):
            stars = sum(isinstance(item, ast.Starred) for item in target.elts)
            if stars > 1:
                raise self._syntax("multiple starred expressions in assignment", target)
            for item in target.elts:
                self._check_starred_target(item)

    # -- calls and imports
    def visit_Call(self, node: ast.Call) -> None:
        seen: set[str] = set()
        for keyword in node.keywords:
            if keyword.arg is None:
                continue
            if keyword.arg in seen:
                raise self._syntax(f"keyword argument repeated: {keyword.arg}", keyword.value)
            seen.add(keyword.arg)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        # A star import binds into the executing frame's globals, so CPython's compiler allows it
        # only where a module body runs — not in a function or a class body nested anywhere.
        if self.function_depth or self.class_depth:
            for alias in node.names:
                if alias.name == "*":
                    raise self._syntax("import * only allowed at module level", node)

    # -- match statements
    def visit_Match(self, node: ast.Match) -> None:
        unreachable: ast.pattern | None = None
        for case in node.cases:
            if unreachable is not None:
                raise self._syntax(self._unreachable_message(unreachable), unreachable)
            binds: set[str] = set()
            # A guard makes even a wildcard case refutable, so it never ends the statement.
            if case.guard is None and self._check_pattern(case.pattern, binds):
                unreachable = case.pattern
        self.generic_visit(node)

    def _unreachable_message(self, pattern: ast.pattern) -> str:
        name = getattr(pattern, "name", None)
        if name:
            return f"name capture '{name}' makes remaining patterns unreachable"
        return "wildcard makes remaining patterns unreachable"

    def _capture(self, name: str | None, binds: set[str], node: ast.AST) -> None:
        if not name:
            return
        if name in binds:
            raise self._syntax(f"multiple assignments to name '{name}' in pattern", node)
        binds.add(name)

    def _check_pattern(self, pattern: ast.pattern, binds: set[str]) -> bool:
        """Validate one pattern, collecting its captures; True when it matches everything."""
        if isinstance(pattern, ast.MatchValue | ast.MatchSingleton):
            return False
        if isinstance(pattern, ast.MatchSequence):
            if sum(isinstance(item, ast.MatchStar) for item in pattern.patterns) > 1:
                raise self._syntax("multiple starred names in sequence pattern", pattern)
            for item in pattern.patterns:
                self._check_pattern(item, binds)
            return False
        if isinstance(pattern, ast.MatchMapping):
            keys: list[Any] = []
            for key in pattern.keys:
                value = _literal_key(key)
                if value is _NO_LITERAL:
                    continue
                if any(value == earlier for earlier in keys):
                    raise self._syntax(
                        f"mapping pattern checks duplicate key ({value!r})", pattern
                    )
                keys.append(value)
            for item in pattern.patterns:
                self._check_pattern(item, binds)
            self._capture(pattern.rest, binds, pattern)
            return False
        if isinstance(pattern, ast.MatchClass):
            seen: set[str] = set()
            for attr in pattern.kwd_attrs:
                if attr in seen:
                    raise self._syntax(
                        f"attribute name repeated in class pattern: {attr}", pattern
                    )
                seen.add(attr)
            for item in (*pattern.patterns, *pattern.kwd_patterns):
                self._check_pattern(item, binds)
            return False
        if isinstance(pattern, ast.MatchStar):
            self._capture(pattern.name, binds, pattern)
            return True
        if isinstance(pattern, ast.MatchAs):
            if pattern.pattern is not None:
                irrefutable = self._check_pattern(pattern.pattern, binds)
            else:
                irrefutable = True
            self._capture(pattern.name, binds, pattern)
            return irrefutable
        if isinstance(pattern, ast.MatchOr):
            first: set[str] | None = None
            for index, item in enumerate(pattern.patterns):
                alternative: set[str] = set()
                irrefutable = self._check_pattern(item, alternative)
                if first is None:
                    first = alternative
                elif alternative != first:
                    raise self._syntax("alternative patterns bind different names", pattern)
                if irrefutable and index != len(pattern.patterns) - 1:
                    raise self._syntax(self._unreachable_message(item), item)
            binds.update(first or ())
            return False
        return False


#: The features ``__future__`` defines. Monty's subset either already has each one or has no
#: use for it, so a well-placed future statement is a no-op; an unknown name is refused the way
#: CPython's compiler refuses it, which keeps a typo from silently doing nothing.
_FUTURE_FEATURES = frozenset(
    {
        "nested_scopes",
        "generators",
        "division",
        "absolute_import",
        "with_statement",
        "print_function",
        "unicode_literals",
        "barry_as_FLUFL",
        "generator_stop",
        "annotations",
    }
)


def _is_future_import(node: ast.AST) -> bool:
    return isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "__future__"


def _check_future_imports(tree: ast.Module, source: str, filename: str) -> None:
    """Refuse a mislaid or unknown ``from __future__ import ...`` as CPython's compiler does.

    Only the leading run of the module body, after at most its docstring, may hold a future
    statement. One anywhere else — a nested body, or after any other statement — is refused
    before its feature names are read, so it cannot change how the surrounding code compiles.
    """
    leading: list[ast.ImportFrom] = []
    for index, statement in enumerate(tree.body):
        if isinstance(statement, ast.ImportFrom) and _is_future_import(statement):
            leading.append(statement)
            continue
        if (
            index == 0
            and isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
        ):
            continue
        break
    accepted = {id(statement) for statement in leading}
    for node in ast.walk(tree):
        if _is_future_import(node) and id(node) not in accepted:
            raise _syntax_at(
                "from __future__ imports must occur at the beginning of the file",
                node,
                source,
                filename,
            )
    for statement in leading:
        for alias in statement.names:
            if alias.name not in _FUTURE_FEATURES:
                raise _syntax_at(
                    f"future feature {alias.name} is not defined", alias, source, filename
                )


def _reject_unsupported(
    tree: ast.AST, source: str, filename: str, *, top_level_await: bool = True
) -> None:
    _Gate(source, filename, top_level_await=top_level_await).visit(tree)
