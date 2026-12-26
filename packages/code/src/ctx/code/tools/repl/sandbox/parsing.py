"""Source to IR, using CPython's parser and mapping its nodes onto this evaluator's tuples.

``ast.parse`` only reads the source: nothing here compiles or runs it, and any construct the
interpreter does not implement is refused with a clear message before evaluation starts.
"""

from __future__ import annotations

import ast

from ctx.code.tools.repl.sandbox.errors import SyntaxIssue

_BINOPS = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.FloorDiv: "//",
    ast.Mod: "%",
    ast.Pow: "**",
    ast.BitAnd: "&",
    ast.BitOr: "|",
    ast.BitXor: "^",
    ast.LShift: "<<",
    ast.RShift: ">>",
    ast.MatMult: "@",
}
_UNARYOPS = {ast.USub: "-", ast.UAdd: "+", ast.Invert: "~", ast.Not: "not"}
_CMPOPS = {
    ast.Eq: "==",
    ast.NotEq: "!=",
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.In: "in",
    ast.NotIn: "not in",
    ast.Is: "is",
    ast.IsNot: "is not",
}

_UNSUPPORTED = {ast.TypeAlias: "type aliases are not supported in the sandbox", ast.Import: None}


def _refuse_return_outside_function(node: ast.AST, in_function: bool = False) -> None:
    if isinstance(node, ast.Return) and not in_function:
        raise SyntaxIssue("return outside function", getattr(node, "lineno", 0))
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        for child in node.body:
            _refuse_return_outside_function(child, True)
        return
    for child in ast.iter_child_nodes(node):
        _refuse_return_outside_function(child, in_function)


def parse(source: str) -> list[tuple]:
    try:
        module = ast.parse(source, "<sandbox>", "exec")
    except SyntaxError as exc:
        raise SyntaxIssue(exc.msg, exc.lineno or 0) from None
    except (ValueError, RecursionError) as exc:
        raise SyntaxIssue(str(exc), 0) from None
    for stmt in module.body:
        _refuse_return_outside_function(stmt, False)
    return [_statement(node) for node in module.body]


def _refuse(node: ast.AST) -> SyntaxIssue:
    message = _UNSUPPORTED.get(type(node))
    return SyntaxIssue(
        message or f"{type(node).__name__} is not supported in the sandbox",
        getattr(node, "lineno", 0),
    )


def _statement(node: ast.stmt) -> tuple:
    """One statement, with ``line, col`` appended for the traceback renderer."""
    return (*_statement_node(node), getattr(node, "col_offset", 0))


def _statement_node(node: ast.stmt) -> tuple:
    line = node.lineno
    if isinstance(node, ast.Expr):
        return ("Expr", _expression(node.value), line)
    if isinstance(node, ast.Assign):
        return (
            "Assign",
            [_target(target) for target in node.targets],
            _expression(node.value),
            line,
        )
    if isinstance(node, ast.AugAssign):
        op = _BINOPS.get(type(node.op))
        if op is None:
            raise _refuse(node)
        return ("AugAssign", op, _target(node.target), _expression(node.value), line)
    if isinstance(node, ast.AnnAssign):
        if node.value is None:
            return ("Pass", line)
        return ("Assign", [_target(node.target)], _expression(node.value), line)
    if isinstance(node, ast.If):
        return ("If", _expression(node.test), _block(node.body), _block(node.orelse), line)
    if isinstance(node, ast.While):
        return ("While", _expression(node.test), _block(node.body), _block(node.orelse), line)
    if isinstance(node, ast.For):
        return (
            "For",
            _target(node.target),
            _expression(node.iter),
            _block(node.body),
            _block(node.orelse),
            line,
        )
    if isinstance(node, ast.AsyncFor):
        return (
            "AsyncFor",
            _target(node.target),
            _expression(node.iter),
            _block(node.body),
            _block(node.orelse),
            line,
        )
    if isinstance(node, ast.Break):
        return ("Break", line)
    if isinstance(node, ast.Continue):
        return ("Continue", line)
    if isinstance(node, ast.Pass):
        return ("Pass", line)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        args = node.args
        if args.posonlyargs:
            raise SyntaxIssue("positional-only parameters are not supported", line)
        positional = [
            (arg.arg, _expression(default) if default else None)
            for arg, default in _pairs(args.args, args.defaults)
        ]
        kwonly = [
            (arg.arg, _expression(default) if default else None)
            for arg, default in _pairs(args.kwonlyargs, args.kw_defaults)
        ]
        vararg = (args.vararg.arg, None) if args.vararg else None
        kwarg = (args.kwarg.arg, None) if args.kwarg else None
        decorators = [_expression(item) for item in node.decorator_list]
        return (
            "Def",
            node.name,
            positional,
            vararg,
            kwonly,
            kwarg,
            _block(node.body),
            isinstance(node, ast.AsyncFunctionDef),
            decorators,
            line,
        )
    if isinstance(node, ast.ClassDef):
        return (
            "Class",
            node.name,
            [_expression(base) for base in node.bases],
            _block(node.body),
            [_expression(item) for item in node.decorator_list],
            line,
        )
    if isinstance(node, ast.Return):
        return ("Return", None if node.value is None else _expression(node.value), line)
    if isinstance(node, ast.Raise):
        return (
            "Raise",
            None if node.exc is None else _expression(node.exc),
            line,
            None if node.cause is None else _expression(node.cause),
        )
    if isinstance(node, ast.Assert):
        return (
            "Assert",
            _expression(node.test),
            None if node.msg is None else _expression(node.msg),
            line,
        )
    if isinstance(node, ast.Delete):
        return ("Del", [_target(target) for target in node.targets], line)
    if isinstance(node, ast.Global):
        return ("Global", tuple(node.names), line)
    if isinstance(node, ast.Nonlocal):
        return ("Nonlocal", tuple(node.names), line)
    if isinstance(node, ast.Match):
        cases = [
            (
                _pattern(case.pattern),
                None if case.guard is None else _expression(case.guard),
                _block(case.body),
            )
            for case in node.cases
        ]
        return ("Match", _expression(node.subject), cases, line)
    if isinstance(node, ast.TryStar):
        handlers = [
            (_expression(h.type) if h.type else None, h.name, _block(h.body))
            for h in node.handlers
        ]
        return ("TryStar", _block(node.body), handlers, _block(node.finalbody), line)
    if isinstance(node, ast.Try):
        handlers = [
            (_expression(h.type) if h.type else None, h.name, _block(h.body))
            for h in node.handlers
        ]
        return ("Try", _block(node.body), handlers, _block(node.finalbody), line)
    if isinstance(node, ast.Import):
        return (
            "Import",
            [(alias.name, alias.asname or alias.name.split(".")[0]) for alias in node.names],
            line,
        )
    if isinstance(node, ast.ImportFrom):
        if node.level:
            raise SyntaxIssue("relative imports are not supported", line)
        module = node.module or ""
        if len(node.names) == 1 and node.names[0].name == "*":
            return ("ImportStar", module, line)
        return (
            "ImportFrom",
            module,
            [(alias.name, alias.asname or alias.name) for alias in node.names],
            line,
        )
    if isinstance(node, (ast.With, ast.AsyncWith)):
        items = []
        for item in node.items:
            if item.optional_vars is not None and not isinstance(item.optional_vars, ast.Name):
                raise SyntaxIssue("with targets must be names", line)
            items.append(
                (
                    _expression(item.context_expr),
                    item.optional_vars.id if item.optional_vars else None,
                )
            )
        kind = "With" if isinstance(node, ast.With) else "AsyncWith"
        return (kind, items, _block(node.body), line)
    raise _refuse(node)


def _block(body: list[ast.stmt]) -> list[tuple]:
    return [_statement(node) for node in body]


def _pairs(args: list, defaults: list):
    offset = len(args) - len(defaults)
    for index, arg in enumerate(args):
        yield arg, defaults[index - offset] if index >= offset else None


def _target(node: ast.expr) -> tuple:
    if isinstance(node, ast.Name):
        return ("Name", node.id)
    if isinstance(node, ast.Attribute):
        return ("Attr", _target(node.value), node.attr)
    if isinstance(node, ast.Subscript):
        if isinstance(node.slice, ast.Slice):
            raise SyntaxIssue("slice assignment/deletion is not supported", node.lineno)
        return ("Subscript", _target(node.value), _index(node))
    if isinstance(node, (ast.Tuple, ast.List)):
        kind = "Tuple" if isinstance(node, ast.Tuple) else "List"
        return (kind, [_target(item) for item in node.elts])
    if isinstance(node, ast.Starred):
        return ("Starred", _target(node.value))
    raise SyntaxIssue("cannot assign to this expression", node.lineno)


def _index(node: ast.Subscript) -> tuple:
    """The key of a subscript; a slice is expressed as its three parts."""
    index = node.slice
    if isinstance(index, ast.Slice):
        return (
            "Slice",
            None if index.lower is None else _expression(index.lower),
            None if index.upper is None else _expression(index.upper),
            None if index.step is None else _expression(index.step),
        )
    if isinstance(index, ast.Tuple):
        return ("Tuple", [_expression(item) for item in index.elts])
    return _expression(index)


def _expression(node: ast.expr) -> tuple:
    if isinstance(node, ast.Constant):
        return ("Const", node.value)
    if isinstance(node, ast.Name):
        return ("Name", node.id)
    if isinstance(node, ast.Attribute):
        return ("Attr", _expression(node.value), node.attr)
    if isinstance(node, ast.Subscript):
        if isinstance(node.slice, ast.Slice):
            return ("Slice", _expression(node.value), *_index(node)[1:])
        return ("Subscript", _expression(node.value), _index(node))
    if isinstance(node, ast.BinOp):
        op = _BINOPS.get(type(node.op))
        if op is None:
            raise _refuse(node)
        return ("Bin", op, _expression(node.left), _expression(node.right))
    if isinstance(node, ast.UnaryOp):
        op = _UNARYOPS.get(type(node.op))
        if op is None:
            raise _refuse(node)
        return ("Unary", op, _expression(node.operand))
    if isinstance(node, ast.BoolOp):
        op = "and" if isinstance(node.op, ast.And) else "or"
        result = _expression(node.values[0])
        for value in node.values[1:]:
            result = ("Bool", op, result, _expression(value))
        return result
    if isinstance(node, ast.Compare):
        comparisons = []
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            name = _CMPOPS.get(type(op))
            if name is None:
                raise _refuse(node)
            comparisons.append((name, _expression(comparator)))
        return ("Compare", _expression(node.left), comparisons)
    if isinstance(node, ast.IfExp):
        return ("IfExp", _expression(node.test), _expression(node.body), _expression(node.orelse))
    if isinstance(node, ast.Call):
        args = []
        for arg in node.args:
            if isinstance(arg, ast.Starred):
                args.append(("star", _expression(arg.value)))
            else:
                args.append(("pos", _expression(arg)))
        kwargs = [(kw.arg, _expression(kw.value)) for kw in node.keywords if kw.arg is not None]
        for kw in node.keywords:
            if kw.arg is None:
                args.append(("double_star", _expression(kw.value)))
        return ("Call", _expression(node.func), args, kwargs)
    if isinstance(node, ast.Tuple):
        return ("Tuple", [_expression(item) for item in node.elts])
    if isinstance(node, ast.List):
        items = []
        for item in node.elts:
            items.append(
                ("star", _expression(item.value))
                if isinstance(item, ast.Starred)
                else ("pos", _expression(item))
            )
        return ("List", items)
    if isinstance(node, ast.Set):
        return ("Set", [("pos", _expression(item)) for item in node.elts])
    if isinstance(node, ast.Dict):
        entries = []
        for key, value in zip(node.keys, node.values, strict=True):
            if key is None:
                entries.append(("double_star", _expression(value)))
            else:
                entries.append(("pair", _expression(key), _expression(value)))
        return ("Dict", entries)
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
        # A generator expression is evaluated eagerly, as a list: same values and order,
        # and the interpreter has no generator objects to hand back.
        kind = "set" if isinstance(node, ast.SetComp) else "list"
        return ("Comp", kind, _expression(node.elt), _generators(node.generators))
    if isinstance(node, ast.DictComp):
        return (
            "Comp",
            "dict",
            (_expression(node.key), _expression(node.value)),
            _generators(node.generators),
        )
    if isinstance(node, ast.Lambda):
        args = node.args
        if args.posonlyargs or args.vararg or args.kwonlyargs or args.kwarg:
            raise SyntaxIssue("lambda parameters must be simple names with defaults", node.lineno)
        positional = [
            (arg.arg, _expression(default) if default else None)
            for arg, default in _pairs(args.args, args.defaults)
        ]
        return ("Lambda", positional, None, [], None, _expression(node.body))
    if isinstance(node, ast.Await):
        return ("Await", _expression(node.value))
    if isinstance(node, ast.NamedExpr):
        if not isinstance(node.target, ast.Name):
            raise SyntaxIssue(":= target must be a name", node.lineno)
        return ("Walrus", node.target.id, _expression(node.value))
    if isinstance(node, ast.JoinedStr):
        return ("FString", [_fstring_part(part) for part in node.values])
    if isinstance(node, ast.Starred):
        return ("Starred", _expression(node.value))
    if isinstance(node, ast.Yield):
        return ("Yield", None if node.value is None else _expression(node.value))
    if isinstance(node, ast.YieldFrom):
        return ("YieldFrom", _expression(node.value))
    raise _refuse(node)


def _fstring_part(node: ast.expr) -> tuple:
    if isinstance(node, ast.Constant):
        return ("lit", str(node.value))
    if isinstance(node, ast.FormattedValue):
        conversion = {115: "s", 114: "r", 97: "a"}.get(node.conversion, "")
        spec: list[tuple] = []
        if node.format_spec is not None:
            for part in getattr(node.format_spec, "values", []):
                if isinstance(part, ast.Constant):
                    spec.append(("lit", str(part.value)))
                elif isinstance(part, ast.FormattedValue):
                    spec.append(("expr", _expression(part.value)))
                else:
                    raise _refuse(part)
        return ("fmt", _expression(node.value), conversion, spec)
    raise _refuse(node)


def _generators(generators: list[ast.comprehension]) -> list[tuple]:
    clauses = []
    for generator in generators:
        clauses.append(
            (
                _target(generator.target),
                _expression(generator.iter),
                [_expression(item) for item in generator.ifs],
                bool(generator.is_async),
            )
        )
    return clauses


def _pattern(node: ast.pattern) -> tuple:
    """A match pattern, in the shapes the binder in interp.py recognises."""
    if isinstance(node, ast.MatchValue):
        return ("value", _expression(node.value))
    if isinstance(node, ast.MatchSingleton):
        return ("value", ("Const", node.value))
    if isinstance(node, ast.MatchAs):
        if node.pattern is None:
            return ("wildcard",) if node.name is None else ("capture", node.name)
        return ("as", _pattern(node.pattern), node.name) if node.name else _pattern(node.pattern)
    if isinstance(node, ast.MatchOr):
        return ("or", [_pattern(item) for item in node.patterns])
    if isinstance(node, ast.MatchSequence):
        return ("seq", [_pattern(item) for item in node.patterns])
    if isinstance(node, ast.MatchStar):
        return ("star", node.name)
    if isinstance(node, ast.MatchMapping):
        return (
            "map",
            [_expression(key) for key in node.keys],
            [_pattern(item) for item in node.patterns],
            node.rest,
        )
    if isinstance(node, ast.MatchClass):
        return (
            "class",
            _expression(node.cls),
            [_pattern(item) for item in node.patterns],
            [
                (name, _pattern(item))
                for name, item in zip(node.kwd_attrs, node.kwd_patterns, strict=True)
            ],
        )
    raise SyntaxIssue("this match pattern is not supported", getattr(node, "lineno", 0))
