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
        tree = ast.parse(source, filename, "exec")
    except SyntaxError as exc:
        raise _syntax_error(source, filename, exc) from None
    _reject_unsupported(tree, filename)
    module = build(tree)
    program = Program(source, filename, module)
    analyse(program)
    return program


def parse_expression(source: str, filename: str) -> Program:
    """Parse ``source`` as a single expression, for ``eval()``."""
    try:
        tree = ast.parse(source, filename, "eval")
    except SyntaxError as exc:
        raise _syntax_error(source, filename, exc) from None
    _reject_unsupported(tree, filename)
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

    def __init__(self, filename: str = "<string>") -> None:
        self.in_async_def = 0
        self.filename = filename

    # -- annotations are their own scope
    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._check_annotation(node.annotation)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._check_annotation(node.returns)
        for arg in self._all_args(node.args):
            self._check_annotation(arg.annotation)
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

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        if any(isinstance(child, ast.Yield | ast.YieldFrom) for child in ast.walk(node)):
            raise _reject("async generator functions", "not supported")
        self._check_annotation(node.returns)
        for arg in self._all_args(node.args):
            self._check_annotation(arg.annotation)
        self.in_async_def += 1
        try:
            self.generic_visit(node)
        finally:
            self.in_async_def -= 1

    def visit_Await(self, node: ast.Await) -> None:
        raise _reject("async / await", "implemented in phase P4")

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
        self._check_comp_elt(node.elt)
        self.generic_visit(node)

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._check_comp_elt(node.elt)
        self.generic_visit(node)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._check_comp_elt(node.elt)
        self.generic_visit(node)

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._check_comp_elt(node.key)
        self._check_comp_elt(node.value)
        for generator in node.generators:
            if generator.is_async:
                raise _reject("async comprehensions", "not supported")
        self.generic_visit(node)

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


def _reject_unsupported(tree: ast.AST, filename: str = "<string>") -> None:
    _Gate(filename).visit(tree)
