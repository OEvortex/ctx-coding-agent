"""Source text -> IR, with Monty's parse-time rejections in front of the evaluator.

Parsing uses the stdlib ``ast`` module (pure Python, part of the standard library) purely as a
reader. Everything after this point runs on :mod:`pymonty.parser.ir` nodes. Syntax the subset does
not support is refused *before* any code runs, with the ``NotImplementedError`` the Monty docs
promise for each construct.
"""

from __future__ import annotations

import ast

from pymonty.errors import Frame, MontyRuntimeError, MontySyntaxError
from pymonty.parser.ir import Node, Program, build
from pymonty.parser.scope import analyse

__all__ = ["Node", "Program", "build", "parse"]


def parse(source: str, filename: str) -> Program:
    """Parse ``source`` into a :class:`Program`.

    Syntax the subset refuses raises ``MontySyntaxError`` (bad syntax) or ``NotImplementedError``
    (valid Python outside the subset), both before any code runs.
    """

    """Parse ``source`` into a :class:`Program`.

    Syntax the subset refuses raises ``MontySyntaxError`` (bad syntax) or ``NotImplementedError``
    (valid Python outside the subset), both before any code runs.
    """
    try:
        tree = _parse_ast(source, filename, "exec")
    except SyntaxError as exc:
        raise _syntax_error(source, filename, exc) from None
    _reject_unsupported(tree)
    module = build(tree)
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


def parse_expression(source: str, filename: str) -> Program:
    """Parse ``source`` as a single expression, for ``eval()``."""
    try:
        tree = _parse_ast(source, filename, "eval")
    except SyntaxError as exc:
        raise _syntax_error(source, filename, exc) from None
    _reject_unsupported(tree)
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
    if exc.text and exc.offset:
        line = exc.lineno or 1
        column = max(exc.offset, 1)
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


class _Gate(ast.NodeVisitor):
    """Refuses the grammar Monty's docs list as rejected at parse time."""

    def __init__(self) -> None:
        self.in_async_def = 0

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        children = list(ast.walk(node))
        if any(isinstance(child, ast.YieldFrom) for child in children):
            # CPython's parser has no async generator to delegate from, so this is a syntax error
            # there; ``generators.md`` records the same wording.
            raise MontySyntaxError("'yield from' inside async function")
        if any(isinstance(child, ast.Yield) for child in children):
            raise _reject("async generator functions", "not supported")
        self.in_async_def += 1
        try:
            self.generic_visit(node)
        finally:
            self.in_async_def -= 1

    def visit_Await(self, node: ast.Await) -> None:
        self.generic_visit(node)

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

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        if node.keywords:
            raise _reject("**kwargs in a class header", "not supported")
        self.generic_visit(node)


def _reject_unsupported(tree: ast.AST) -> None:
    _Gate().visit(tree)
