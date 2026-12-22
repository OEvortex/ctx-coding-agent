"""The check pass: refuse what the sandbox cannot run, before the snippet runs.

The reference embeds ty and checks against ``monty-typeshed``. This port cannot port a type
checker, so it checks the two things the reference's docs say the check is *for* — a name,
module or module attribute the sandbox does not have, and the handful of static errors a
model's snippet makes most often — and reports them in ty's vocabulary and renderings, so
``MontyTypingError.display()`` reads the way a host expects.

What is checked:

* names that resolve nowhere (``unresolved-reference``);
* imports the import gate would refuse (``import-not-found``) and module attributes the
  module does not export (``unresolved-attribute``);
* annotated assignments whose value cannot fit (``invalid-assignment``);
* a function's returned value against its ``->`` annotation (``invalid-explicit-return``);
* binary operators on operands this port knows cannot take them (``unsupported-operator``);
* calls to functions whose signature this port knows (``invalid-argument-type``,
  ``missing-argument``, ``too-many-positional-arguments``).

Anything it cannot prove is left alone: a check that invents errors is worse than no check.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any

from sandbox.checking.diagnostics import Diagnostic, Label, Span
from sandbox.checking.surface import Surface
from sandbox.checking.types import (
    BOOL,
    INT,
    NONE,
    STR,
    UNKNOWN,
    Ty,
    assignable,
    builtin,
    literal,
    of_python_value,
    union,
)

#: Operators whose operand types this port checks, mapped to the pairs that are legal.
_ARITHMETIC = frozenset({"Add", "Sub", "Mult", "Div", "FloorDiv", "Mod", "Pow"})

#: The symbol each binary operator prints in a message.
_OPERATOR_TEXT = {
    "Add": "+",
    "Sub": "-",
    "Mult": "*",
    "Div": "/",
    "FloorDiv": "//",
    "Mod": "%",
    "Pow": "**",
    "BitOr": "|",
    "BitXor": "^",
    "BitAnd": "&",
    "LShift": "<<",
    "RShift": ">>",
    "MatMult": "@",
}

#: The operators that also work on two strings or two byte strings.
_STRINGY = frozenset({"Add", "Mod", "Mult"})


@dataclass
class Param:
    """One declared parameter of a function this port knows the signature of."""

    name: str
    ty: Ty = UNKNOWN
    has_default: bool = False
    keyword_only: bool = False


@dataclass
class Signature:
    """A function's declared shape, as far as the checker can see it."""

    name: str
    params: list[Param] = field(default_factory=list)
    returns: Ty = UNKNOWN
    accepts_any: bool = False


class Scope:
    """A block of bindings: module, function or class body."""

    __slots__ = ("kind", "names", "parent", "return_ty")

    def __init__(self, kind: str, parent: Scope | None, return_ty: Ty = UNKNOWN) -> None:
        self.kind = kind
        self.names: dict[str, Ty] = {}
        self.parent = parent
        self.return_ty = return_ty

    def lookup(self, name: str) -> Ty | None:
        scope: Scope | None = self
        while scope is not None:
            found = scope.names.get(name)
            if found is not None:
                return found
            scope = scope.parent
        return None


class TypeChecker:
    """One session's checker: it accumulates snippets and checks each one in their context."""

    def __init__(
        self,
        script_name: str = "main.py",
        *,
        format: str = "full",
        color: bool = False,
        allow_host_modules: bool = False,
    ) -> None:
        self.script_name = script_name
        self.format = format
        self.color = color
        self.surface = Surface(allow_host_modules=allow_host_modules)
        self.context: list[str] = []

    # -- the public entry point
    def check(
        self, source: str, *, script_name: str | None = None, stubs: str | None = None
    ) -> list[Diagnostic]:
        """Check ``source`` after the snippets this session already ran."""
        del stubs
        name = script_name or self.script_name
        offset = sum(part.count("\n") + 1 for part in self.context)
        combined = "\n".join([*self.context, source])
        try:
            tree = ast.parse(combined, name, "exec")
        except SyntaxError:
            return []
        lines = combined.splitlines()
        checker = _Checker(self.surface, lines, name)
        diagnostics = checker.run(tree)
        return [_shift(item, offset) for item in diagnostics if item.span.row > offset]

    def remember(self, source: str) -> None:
        """A snippet that ran joins the context later snippets are checked against."""
        self.context.append(source)


def _shift(item: Diagnostic, rows: int) -> Diagnostic:
    """Report a diagnostic against the snippet alone, not the accumulated program."""
    return Diagnostic(
        name=item.name,
        message=item.message,
        span=item.span.shifted(rows),
        labels=[
            Label(label.span.shifted(rows), label.message, label.primary) for label in item.labels
        ],
        concise=item.concise,
    )


class _Checker:
    """The walk over one parsed program."""

    def __init__(self, surface: Surface, lines: list[str], filename: str) -> None:
        self.surface = surface
        self.lines = lines
        self.filename = filename
        self.module = Scope("module", None)
        self.scope = self.module
        self.diagnostics: list[Diagnostic] = []
        self.signatures: dict[str, Signature] = {}
        self.modules: dict[str, str] = {}
        self.function_nodes: list[ast.FunctionDef | ast.AsyncFunctionDef] = []

    # -- module entry
    def run(self, tree: ast.Module) -> list[Diagnostic]:
        # Every name the program binds is in scope before its first use, as a checker that sees
        # the whole program does; only names that resolve nowhere are unresolved.
        for name in _bound_names(tree.body):
            self.module.names.setdefault(name, UNKNOWN)
        self._statements(tree.body)
        return self.diagnostics

    # -- statements
    def _statements(self, body: list[ast.stmt]) -> None:
        for statement in body:
            self._statement(statement)

    def _statement(self, node: ast.stmt) -> None:
        handler = getattr(self, f"_stmt_{type(node).__name__}", None)
        if handler is not None:
            handler(node)
            return
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                self._statement(child)
            elif isinstance(child, ast.expr):
                self._expression(child)

    def _stmt_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        signature = self._signature(node)
        self.signatures[node.name] = signature
        self.scope.names[node.name] = Ty("callable")
        inner = Scope("function", self.scope, signature.returns)
        for param in signature.params:
            inner.names[param.name] = param.ty
        for name in _bound_names(node.body):
            inner.names.setdefault(name, UNKNOWN)
        saved = self.scope
        self.function_nodes.append(node)
        self.scope = inner
        try:
            self._statements(node.body)
        finally:
            self.scope = saved
            self.function_nodes.pop()

    _stmt_AsyncFunctionDef = _stmt_FunctionDef

    def _stmt_ClassDef(self, node: ast.ClassDef) -> None:
        for base in node.bases:
            self._expression(base)
        self.scope.names[node.name] = Ty("class", name=node.name)
        inner = Scope("class", self.scope)
        saved = self.scope
        self.scope = inner
        try:
            self._statements(node.body)
        finally:
            self.scope = saved
        self.scope.names[node.name] = Ty("class", name=node.name)

    def _stmt_Assign(self, node: ast.Assign) -> None:
        value = self._expression(node.value)
        for target in node.targets:
            self._bind(target, value)

    def _stmt_AnnAssign(self, node: ast.AnnAssign) -> None:
        declared = self._annotation(node.annotation)
        if node.value is None:
            if isinstance(node.target, ast.Name):
                self.scope.names[node.target.id] = declared
            return
        value = self._expression(node.value)
        if not assignable(value, declared):
            self.diagnostics.append(
                Diagnostic(
                    name="invalid-assignment",
                    message=(
                        f"Object of type `{value.display()}` is not assignable to "
                        f"`{declared.display()}`"
                    ),
                    span=Span.of(node.value),
                    labels=[
                        Label(
                            Span.of(node.value),
                            f"Incompatible value of type `{value.display()}`",
                            True,
                        ),
                        Label(Span.of(node.annotation), "Declared type"),
                    ],
                    concise=(
                        f"Type `{value.display()}` is not assignable to declared type "
                        f"`{declared.display()}`"
                    ),
                )
            )
        self._bind(node.target, declared)

    def _stmt_AugAssign(self, node: ast.AugAssign) -> None:
        target = self._expression(node.target)
        value = self._expression(node.value)
        text = _operator_text(node.op)
        if text is not None:
            self._check_binop(
                node.op, text, target, Span.of(node.target), value, Span.of(node.value)
            )

    def _stmt_Return(self, node: ast.Return) -> None:
        if node.value is None:
            return
        value = self._expression(node.value)
        declared = self.scope.return_ty
        if not declared.known or assignable(value, declared):
            return
        owner = self.function_nodes[-1] if self.function_nodes else None
        labels = [
            Label(
                Span.of(node.value),
                f"expected `{declared.display()}`, found `{value.display()}`",
                True,
            )
        ]
        if owner is not None and owner.returns is not None:
            labels.append(
                Label(
                    Span.of(owner.returns),
                    f"Expected `{declared.display()}` because of return type",
                )
            )
        self.diagnostics.append(
            Diagnostic(
                name="invalid-explicit-return",
                message="Return type does not match returned value",
                span=Span.of(node.value),
                labels=labels,
                concise=(
                    f"Returned value of type `{value.display()}` is not assignable to "
                    f"declared type `{declared.display()}`"
                ),
            )
        )

    def _stmt_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            exports = self._import(node, alias.name)
            bound = alias.asname or alias.name.split(".")[0]
            self.modules[bound] = alias.name if alias.asname else bound
            self.scope.names[bound] = Ty("module", name=alias.name)
            del exports

    def _stmt_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module == "__future__" or node.level:
            return
        module = node.module or ""
        exports = self._import(node, module)
        self.modules[module.split(".")[0]] = module.split(".")[0]
        for alias in node.names:
            if alias.name == "*":
                continue
            if exports is not None and alias.name not in exports:
                self.diagnostics.append(
                    Diagnostic(
                        name="missing-module-member",
                        message=f"Module `{module}` has no member `{alias.name}`",
                        span=Span.of(alias),
                        labels=[Label(Span.of(alias), None, True)],
                        concise=f"Module `{module}` has no member `{alias.name}`",
                    )
                )
            self.scope.names[alias.asname or alias.name] = (
                of_python_value(exports[alias.name])
                if exports and alias.name in exports
                else UNKNOWN
            )

    def _stmt_For(self, node: ast.For) -> None:
        self._expression(node.iter)
        self._bind(node.target, UNKNOWN)
        self._statements(node.body)
        self._statements(node.orelse)

    _stmt_AsyncFor = _stmt_For

    def _stmt_With(self, node: ast.With) -> None:
        for item in node.items:
            self._expression(item.context_expr)
            if item.optional_vars is not None:
                self._bind(item.optional_vars, UNKNOWN)
        self._statements(node.body)

    _stmt_AsyncWith = _stmt_With

    def _stmt_Try(self, node: ast.Try) -> None:
        self._statements(node.body)
        for handler in node.handlers:
            if handler.name:
                self.scope.names[handler.name] = UNKNOWN
            self._statements(handler.body)
        self._statements(node.orelse)
        self._statements(node.finalbody)

    def _stmt_If(self, node: ast.If) -> None:
        self._expression(node.test)
        self._statements(node.body)
        self._statements(node.orelse)

    _stmt_While = _stmt_If

    def _stmt_Expr(self, node: ast.Expr) -> None:
        self._expression(node.value)

    def _stmt_Delete(self, node: ast.Delete) -> None:
        for target in node.targets:
            self._expression(target)

    # -- imports
    def _import(self, node: ast.stmt, dotted: str) -> dict[str, Any] | None:
        if self.surface.importable(dotted):
            exports = self.surface.exports(dotted)
            return exports
        self.diagnostics.append(
            Diagnostic(
                name="import-not-found",
                message=f"Cannot resolve imported module `{dotted}`",
                span=Span.of(node),
                labels=[],
                concise=(
                    f"Cannot resolve imported module `{dotted}`: {self.surface.reason(dotted)}"
                ),
            )
        )
        return None

    # -- bindings
    def _bind(self, target: ast.expr, value: Ty) -> None:
        if isinstance(target, ast.Name):
            self.scope.names[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            for index, item in enumerate(target.elts):
                inner = (
                    value.args[index]
                    if value.kind == "tuple" and index < len(value.args)
                    else UNKNOWN
                )
                self._bind(item, inner)
        elif isinstance(target, ast.Starred):
            self._bind(target.value, value)
        else:
            self._expression(target)

    # -- annotations
    def _annotation(self, node: ast.expr) -> Ty:
        return _annotation_ty(node, self.scope)

    def _signature(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> Signature:
        params: list[Param] = []
        args = node.args
        positional = [*args.posonlyargs, *args.args]
        defaults = len(args.defaults)
        for index, arg in enumerate(positional):
            params.append(
                Param(
                    arg.arg,
                    self._annotation(arg.annotation) if arg.annotation else UNKNOWN,
                    has_default=index >= len(positional) - defaults,
                )
            )
        if args.vararg is not None:
            params.append(Param(args.vararg.arg, UNKNOWN, has_default=True))
        for index, arg in enumerate(args.kwonlyargs):
            default = args.kw_defaults[index] if index < len(args.kw_defaults) else None
            params.append(
                Param(
                    arg.arg,
                    self._annotation(arg.annotation) if arg.annotation else UNKNOWN,
                    has_default=default is not None,
                    keyword_only=True,
                )
            )
        if args.kwarg is not None:
            params.append(Param(args.kwarg.arg, UNKNOWN, has_default=True))
        returns = self._annotation(node.returns) if node.returns else UNKNOWN
        return Signature(node.name, params, returns)

    # -- expressions
    def _expression(self, node: ast.expr) -> Ty:
        handler = getattr(self, f"_expr_{type(node).__name__}", None)
        if handler is not None:
            return handler(node)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self._expression(child)
        return UNKNOWN

    def _expr_Constant(self, node: ast.Constant) -> Ty:
        return literal(node.value)

    def _expr_Name(self, node: ast.Name) -> Ty:
        found = self.scope.lookup(node.id)
        if found is not None:
            return found
        builtin_ty = builtin(node.id)
        if builtin_ty is not None:
            return Ty("class", name=node.id)
        if node.id in self.surface.builtins:
            return of_python_value(self.surface.builtins[node.id])
        self.diagnostics.append(
            Diagnostic(
                name="unresolved-reference",
                message=f"Name `{node.id}` used when not defined",
                span=Span.of(node),
                labels=[Label(Span.of(node), None, True)],
                concise=f"Name `{node.id}` used when not defined",
            )
        )
        return UNKNOWN

    def _expr_JoinedStr(self, node: ast.JoinedStr) -> Ty:
        for value in node.values:
            if isinstance(value, ast.FormattedValue):
                self._expression(value.value)
        return STR

    def _expr_FormattedValue(self, node: ast.FormattedValue) -> Ty:
        self._expression(node.value)
        return STR

    def _expr_BinOp(self, node: ast.BinOp) -> Ty:
        left = self._expression(node.left)
        right = self._expression(node.right)
        text = _operator_text(node.op)
        if text is not None and not self._check_binop(
            node.op, text, left, Span.of(node.left), right, Span.of(node.right)
        ):
            return UNKNOWN
        return _binop_result(type(node.op).__name__, left, right)

    def _expr_UnaryOp(self, node: ast.UnaryOp) -> Ty:
        operand = self._expression(node.operand)
        if isinstance(node.op, ast.Not):
            return BOOL
        return operand

    def _expr_BoolOp(self, node: ast.BoolOp) -> Ty:
        return union([self._expression(value) for value in node.values])

    def _expr_IfExp(self, node: ast.IfExp) -> Ty:
        self._expression(node.test)
        return union([self._expression(node.body), self._expression(node.orelse)])

    def _expr_Compare(self, node: ast.Compare) -> Ty:
        self._expression(node.left)
        for comparator in node.comparators:
            self._expression(comparator)
        return BOOL

    def _expr_List(self, node: ast.List) -> Ty:
        return Ty("list", tuple(self._expression(item) for item in node.elts))

    def _expr_Set(self, node: ast.Set) -> Ty:
        return Ty("set", tuple(self._expression(item) for item in node.elts))

    def _expr_Tuple(self, node: ast.Tuple) -> Ty:
        return Ty("tuple", tuple(self._expression(item) for item in node.elts))

    def _expr_Dict(self, node: ast.Dict) -> Ty:
        keys, values = UNKNOWN, UNKNOWN
        for key, value in zip(node.keys, node.values, strict=False):
            if key is not None:
                keys = self._expression(key)
            values = self._expression(value)
        return Ty("dict", (keys, values))

    def _expr_Lambda(self, node: ast.Lambda) -> Ty:
        inner = Scope("function", self.scope)
        for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
            inner.names[arg.arg] = UNKNOWN
        saved = self.scope
        self.scope = inner
        try:
            self._expression(node.body)
        finally:
            self.scope = saved
        return Ty("callable")

    def _expr_Attribute(self, node: ast.Attribute) -> Ty:
        self._expression(node.value)
        if isinstance(node.value, ast.Name) and node.value.id in self.modules:
            dotted = f"{self.modules[node.value.id]}.{node.attr}"
            children = self.surface.exports(dotted)
            if children is not None:
                return Ty("module", name=dotted)
            exports = self.surface.exports(self.modules[node.value.id])
            if exports is not None and node.attr not in exports:
                self.diagnostics.append(
                    Diagnostic(
                        name="unresolved-attribute",
                        message=(
                            f"Module `{self.modules[node.value.id]}` has no attribute "
                            f"`{node.attr}`"
                        ),
                        span=Span(
                            node.end_lineno or node.lineno,
                            (node.end_col_offset or 0) - len(node.attr),
                            node.end_lineno or node.lineno,
                            node.end_col_offset or 0,
                        ),
                        labels=[
                            Label(
                                Span(
                                    node.end_lineno or node.lineno,
                                    (node.end_col_offset or 0) - len(node.attr),
                                    node.end_lineno or node.lineno,
                                    node.end_col_offset or 0,
                                ),
                                None,
                                True,
                            )
                        ],
                        concise=(
                            f"Module `{self.modules[node.value.id]}` has no attribute "
                            f"`{node.attr}`"
                        ),
                    )
                )
                return UNKNOWN
            if exports is not None:
                return of_python_value(exports[node.attr])
        return UNKNOWN

    def _expr_Call(self, node: ast.Call) -> Ty:
        callee = self._expression(node.func)
        args = [self._expression(arg) for arg in node.args]
        kwargs: dict[str, Ty] = {}
        for keyword in node.keywords:
            kwargs[keyword.arg or "**"] = self._expression(keyword.value)
        name = _callee_name(node.func)
        signature = self.signatures.get(name) if name else None
        if signature is not None:
            self._check_call(node, signature, args, kwargs)
            return signature.returns
        if name in ("int",):
            return INT
        if name in ("float",):
            return Ty("float")
        if name in ("str", "repr", "input"):
            return STR
        if name in ("bool",):
            return BOOL
        if name in ("len", "ord", "hash", "id"):
            return INT
        if name in ("list", "sorted"):
            return Ty("list", (UNKNOWN,))
        if name == "dict":
            return Ty("dict", (UNKNOWN, UNKNOWN))
        if name == "set":
            return Ty("set", (UNKNOWN,))
        if name == "print":
            return NONE
        if name == "range":
            return Ty("callable")
        del callee
        return UNKNOWN

    def _check_call(
        self, node: ast.Call, signature: Signature, args: list[Ty], kwargs: dict[str, Ty]
    ) -> None:
        params = signature.params
        positional = [
            param for param in params if not param.keyword_only and param.name != "kwargs"
        ]
        for index, value in enumerate(args):
            if index >= len(positional):
                break
            param = positional[index]
            if param.ty.known and value.known and not assignable(value, param.ty):
                self._argument_error(node, node.args[index], signature, param, value)
        required = [param for param in params if not param.has_default and param.name != "kwargs"]
        if len(args) < len(required) and not _accepts_any(params):
            missing = required[len(args)]
            self.diagnostics.append(
                Diagnostic(
                    name="missing-argument",
                    message=f"No argument provided for required parameter `{missing.name}`",
                    span=Span.of(node),
                    labels=[],
                    concise=f"No argument provided for required parameter `{missing.name}`",
                )
            )
        if len(args) > len(positional) and not _accepts_any(params):
            self.diagnostics.append(
                Diagnostic(
                    name="too-many-positional-arguments",
                    message="Too many positional arguments",
                    span=Span.of(node),
                    labels=[],
                    concise=(
                        f"Expected {len(positional)} positional "
                        f"argument{'s' if len(positional) != 1 else ''}, "
                        f"got {len(args)}"
                    ),
                )
            )
        for keyword in node.keywords:
            if keyword.arg is None:
                continue
            param = next((item for item in params if item.name == keyword.arg), None)
            if param is None:
                continue
            value = kwargs.get(keyword.arg, UNKNOWN)
            if param.ty.known and value.known and not assignable(value, param.ty):
                self._argument_error(node, keyword.value, signature, param, value)

    def _argument_error(
        self, node: ast.Call, argument: ast.expr, signature: Signature, param: Param, value: Ty
    ) -> None:
        self.diagnostics.append(
            Diagnostic(
                name="invalid-argument-type",
                message=f"Argument to function `{signature.name}` is incorrect",
                span=Span.of(argument),
                labels=[
                    Label(
                        Span.of(argument),
                        f"Expected `{param.ty.display()}`, found `{value.display()}`",
                        True,
                    )
                ],
                concise=(
                    f"Argument `{param.name}` to function `{signature.name}` has type "
                    f"`{value.display()}`; expected `{param.ty.display()}`"
                ),
            )
        )
        del node

    # -- operators
    def _check_binop(
        self, op: ast.operator, text: str, left: Ty, left_span: Span, right: Ty, right_span: Span
    ) -> bool:
        """Report an impossible operator use; ``False`` when one was reported."""
        if not (left.known and right.known) or isinstance(op, ast.BitOr):
            return True
        if _binop_allowed(type(op).__name__, left, right):
            return True
        operator_span = Span(
            left_span.end_row, left_span.end_column, right_span.row, right_span.column
        )
        labels = [
            Label(left_span, f"Has type `{left.display()}`"),
            Label(right_span, f"Has type `{right.display()}`"),
        ]
        if operator_span.end_column > operator_span.column:
            labels.append(Label(operator_span, None, True))
        self.diagnostics.append(
            Diagnostic(
                name="unsupported-operator",
                message=f"Unsupported `{text}` operation",
                span=left_span,
                labels=sorted(labels, key=lambda label: label.span.column),
                concise=(
                    f"Operator `{text}` is not supported between objects of type "
                    f"`{left.display()}` and `{right.display()}`"
                ),
            )
        )
        return False


def _accepts_any(params: list[Param]) -> bool:
    return any(param.name in ("args", "kwargs") for param in params)


def _callee_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _operator_text(op: ast.operator) -> str | None:
    return _OPERATOR_TEXT.get(type(op).__name__)


def _binop_allowed(op: str, left: Ty, right: Ty) -> bool:
    """Whether an operator can apply to the two operand types (a superset of ty's rules)."""
    kinds = {_kind_of(left), _kind_of(right)}
    if "unknown" in kinds:
        return True
    if op in _STRINGY and kinds == {"str"}:
        return True
    if op in _STRINGY and kinds == {"bytes"}:
        return True
    if op == "Mod" and kinds == {"bytes"}:
        return True
    if op == "Mult" and (kinds == {"str", "int"} or kinds == {"bytes", "int"}):
        return True
    if op == "Mult" and "list" in kinds and ({"int"} & kinds):
        return True
    numeric = {"int", "float", "bool"}
    if op == "Div":
        return kinds <= numeric
    if op in ("Add", "Sub", "Mult", "Mod", "Pow"):
        return kinds <= numeric or (op == "Add" and kinds == {"list"})
    if op in ("FloorDiv", "BitOr", "BitXor", "BitAnd", "LShift", "RShift"):
        return kinds <= {"int", "bool"} or _is_set(left, right)
    return True


def _is_set(left: Ty, right: Ty) -> bool:
    return left.kind in ("set", "frozenset") and right.kind in ("set", "frozenset")


def _kind_of(value: Ty) -> str:
    if value.kind == "literal":
        inner = literal(value.value)
        return inner.kind if inner.kind != "literal" else type(value.value).__name__
    if value.kind == "union":
        return "unknown"
    return value.kind


def _binop_result(op: str, left: Ty, right: Ty) -> Ty:
    kinds = {_kind_of(left), _kind_of(right)}
    if "float" in kinds:
        return Ty("float")
    if kinds == {"int"}:
        return INT
    if kinds == {"bool"}:
        return INT
    if op == "Div":
        return Ty("float")
    if op == "Add" and kinds == {"str"}:
        return STR
    if op == "Mult" and "str" in kinds:
        return STR
    if kinds == {"list"}:
        return left
    return UNKNOWN


def _bound_names(body: list[ast.stmt]) -> set[str]:
    """Every name a block binds, without descending into nested function or class bodies."""
    found: set[str] = set()

    def walk(node: ast.AST) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found.add(node.name)
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            found.add(node.id)
        if isinstance(node, ast.alias):
            found.add((node.asname or node.name).split(".")[0])
        if isinstance(node, ast.arg):
            found.add(node.arg)
        if isinstance(node, ast.ExceptHandler) and node.name:
            found.add(node.name)
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            found.update(node.names)
        for child in ast.iter_child_nodes(node):
            walk(child)

    for statement in body:
        walk(statement)
    return found


def _annotation_ty(node: ast.expr | None, scope: Scope) -> Ty:
    """What an annotation names, as far as this port can tell."""
    if node is None:
        return UNKNOWN
    if isinstance(node, ast.Constant):
        if node.value is None:
            return NONE
        if isinstance(node.value, str):
            try:
                inner = ast.parse(node.value.strip(), mode="eval").body
            except SyntaxError:
                return UNKNOWN
            return _annotation_ty(inner, scope)
        return UNKNOWN
    if isinstance(node, ast.Name):
        found = builtin(node.id)
        if found is not None:
            return found
        if node.id in ("NoneType",):
            return NONE
        bound = scope.lookup(node.id)
        return bound if bound is not None else UNKNOWN
    if isinstance(node, ast.Subscript):
        target = _annotation_ty(node.value, scope)
        inner = node.slice
        if isinstance(inner, ast.Tuple):
            args = [_annotation_ty(item, scope) for item in inner.elts]
        elif isinstance(inner, ast.Constant) and inner.value is None:
            args = [NONE]
        else:
            args = [_annotation_ty(inner, scope)]
        if target.kind in ("list", "set", "frozenset", "tuple", "dict", "type"):
            return (
                Ty(target.kind, tuple(args))
                if target.args or target.kind != "type"
                else Ty("class")
            )
        if isinstance(node.value, ast.Name) and node.value.id in (
            "list",
            "dict",
            "set",
            "tuple",
            "type",
            "frozenset",
        ):
            kind = node.value.id
            return Ty("class", name=kind) if kind == "type" else Ty(kind, tuple(args))
        return UNKNOWN
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return union([_annotation_ty(node.left, scope), _annotation_ty(node.right, scope)])
    if isinstance(node, ast.Attribute):
        return UNKNOWN
    return UNKNOWN
