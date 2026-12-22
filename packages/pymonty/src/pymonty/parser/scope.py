"""Static scope analysis over the IR.

Each ``def``, ``lambda``, ``class`` and comprehension gets a :class:`ScopeInfo`. The analyser
records which names are *bound* in each scope and which are declared ``global`` / ``nonlocal``;
``locals`` is then the bound set minus those declarations.
Runtime name resolution uses this only to answer "is this name local here?" — enclosing scopes are
walked dynamically, which gives CPython's late-binding closure semantics for free (a closure sees
the enclosing frame's current values, and the frame stays alive while the closure holds it) and
correctly skips class bodies, which are not part of the enclosing-namespace chain.
"""

from __future__ import annotations

from typing import Any

from pymonty.parser.ir import Node, Program


class ScopeInfo:
    """The static facts the evaluator needs about one scope."""

    __slots__ = (
        "assigned",
        "binds",
        "globals_decl",
        "kind",
        "locals",
        "node",
        "nonlocals",
        "parent",
        "used",
    )

    def __init__(self, kind: str, node: Node | None, parent: ScopeInfo | None) -> None:
        self.kind = kind
        self.node = node
        self.parent = parent
        self.binds: set[str] = set()
        self.globals_decl: set[str] = set()
        self.nonlocals: set[str] = set()
        self.locals: frozenset[str] = frozenset()
        #: Names bound by a statement (not an import) and names read, in source order, for
        #: CPython's "assigned to / used prior to a global/nonlocal declaration" checks.
        self.assigned: list[str] = []
        self.used: list[str] = []

    def finish(self) -> None:
        self.locals = frozenset(self.binds - self.globals_decl - self.nonlocals)

    def __repr__(self) -> str:
        return f"ScopeInfo({self.kind}, locals={sorted(self.locals)})"


def analyse(program: Program) -> ScopeInfo:
    """Build the scope tree for ``program`` and attach each child scope to its node."""
    root = ScopeInfo("module", None, None)
    collector = _Collector(root)
    collector.visit(program.module["body"], root)
    root.finish()
    collector.validate()
    program.scope = root
    return root


def arguments_of(node: Node) -> list[str]:
    """Parameter names of a ``def``/``lambda`` node, in signature order."""

    """Parameter names of a ``def``/``lambda`` node, in signature order."""
    args = node.get("args")
    if args is None:
        return []
    names: list[str] = []
    for field in ("posonlyargs", "args", "kwonlyargs"):
        for arg in args.get(field) or ():
            names.append(arg["arg"])
    for field in ("vararg", "kwarg"):
        arg = args.get(field)
        if arg is not None:
            names.append(arg["arg"])
    return names


class _Collector:
    def __init__(self, root: ScopeInfo) -> None:
        self.chain: list[ScopeInfo] = [root]
        self.scopes: list[ScopeInfo] = [root]

    # -- helpers
    def _bind_target(self, target: Any, scope: ScopeInfo) -> None:
        if target is None or not isinstance(target, Node):
            return
        kind = target.kind
        if kind == "Name":
            scope.binds.add(target["id"])
            scope.assigned.append(target["id"])
        elif kind == "Starred":
            self._bind_target(target["value"], scope)
        elif kind in ("Tuple", "List"):
            for item in target["elts"]:
                self._bind_target(item, scope)

    def visit_target_parts(self, target: Any, scope: ScopeInfo) -> None:
        """Attribute and subscript targets still evaluate their object and index expressions."""
        if target is None or not isinstance(target, Node):
            return
        kind = target.kind
        if kind == "Subscript":
            self.visit_target_parts(target["value"], scope)
            self.visit(target["slice"], scope)
        elif kind == "Attribute" or kind == "Starred":
            self.visit_target_parts(target["value"], scope)
        elif kind in ("Tuple", "List"):
            for item in target["elts"]:
                self.visit_target_parts(item, scope)

    def _walrus_scope(self) -> ScopeInfo:
        for scope in reversed(self.chain):
            if scope.kind != "comprehension":
                return scope
        return self.chain[0]

    def _function_scope(self, kind: str, node: Node, body_fields: tuple[str, ...]) -> None:
        outer = self.chain[-1]
        scope = ScopeInfo(kind, node, outer)
        node.scope = scope
        self.scopes.append(scope)
        args = node.get("args")
        if args is not None:
            for name in arguments_of(node):
                scope.binds.add(name)
            for field in ("posonlyargs", "args", "kwonlyargs", "vararg", "kwarg"):
                values = args.get(field)
                if values is None:
                    continue
                if isinstance(values, Node):
                    values = [values]
                for arg in values:
                    annotation = arg.get("annotation")
                    if annotation is not None:
                        self.visit(annotation, outer)
            for default in args.get("defaults") or ():
                self.visit(default, outer)
            for default in args.get("kw_defaults") or ():
                self.visit(default, outer)
        self.chain.append(scope)
        try:
            for field in body_fields:
                self.visit(node.get(field), scope)
        finally:
            self.chain.pop()
        scope.finish()

    def _comprehension(self, node: Node, extra_fields: tuple[str, ...]) -> None:
        generators = node["generators"]
        outer = self.chain[-1]
        if generators:
            self.visit(generators[0]["iter"], outer)
        scope = ScopeInfo("comprehension", node, outer)
        node.scope = scope
        self.scopes.append(scope)
        self.chain.append(scope)
        try:
            for index, gen in enumerate(generators):
                if index:
                    self.visit(gen["iter"], scope)
                self._bind_target(gen["target"], scope)
                for condition in gen["ifs"]:
                    self.visit(condition, scope)
            for field in extra_fields:
                self.visit(node.get(field), scope)
        finally:
            self.chain.pop()
        scope.finish()

    # -- dispatch
    def visit(self, node: Any, scope: ScopeInfo) -> None:
        if node is None:
            return
        if isinstance(node, list | tuple):
            for item in node:
                self.visit(item, scope)
            return
        if not isinstance(node, Node):
            return
        handler = _HANDLERS.get(node.kind)
        if handler is not None:
            handler(self, node, scope)
            return
        for value in node.fields.values():
            self.visit(value, scope)

    def visit_function(self, node: Node, scope: ScopeInfo) -> None:
        scope.binds.add(node["name"])
        scope.assigned.append(node["name"])
        for decorator in node.get("decorator_list") or ():
            self.visit(decorator, scope)
        returns = node.get("returns")
        if returns is not None:
            self.visit(returns, scope)
        self._function_scope("function", node, ("body",))

    def visit_lambda(self, node: Node, scope: ScopeInfo) -> None:
        del scope
        self._function_scope("lambda", node, ("body",))

    def visit_class(self, node: Node, scope: ScopeInfo) -> None:
        scope.binds.add(node["name"])
        scope.assigned.append(node["name"])
        for decorator in node.get("decorator_list") or ():
            self.visit(decorator, scope)
        for base in node.get("bases") or ():
            self.visit(base, scope)
        for keyword in node.get("keywords") or ():
            self.visit(keyword, scope)
        child = ScopeInfo("class", node, scope)
        node.scope = child
        self.scopes.append(child)
        self.chain.append(child)
        try:
            self.visit(node["body"], child)
        finally:
            self.chain.pop()
        child.finish()

    def visit_named_expr(self, node: Node, scope: ScopeInfo) -> None:
        self.visit(node["value"], scope)
        target = node["target"]
        if target.kind == "Name":
            self._walrus_scope().binds.add(target["id"])
        else:
            self._bind_target(target, scope)

    def visit_assign(self, node: Node, scope: ScopeInfo) -> None:
        self.visit(node["value"], scope)
        for target in node["targets"]:
            self._bind_target(target, scope)
            self.visit_target_parts(target, scope)

    def visit_aug_assign(self, node: Node, scope: ScopeInfo) -> None:
        self.visit(node["value"], scope)
        self.visit_target_parts(node["target"], scope)
        self._bind_target(node["target"], scope)

    def visit_ann_assign(self, node: Node, scope: ScopeInfo) -> None:
        self.visit(node.get("value"), scope)
        self.visit(node.get("annotation"), scope)
        self._bind_target(node["target"], scope)
        self.visit_target_parts(node["target"], scope)

    def visit_for(self, node: Node, scope: ScopeInfo) -> None:
        self.visit(node["iter"], scope)
        self._bind_target(node["target"], scope)
        self.visit_target_parts(node["target"], scope)
        self.visit(node["body"], scope)
        self.visit(node.get("orelse") or [], scope)

    def visit_with(self, node: Node, scope: ScopeInfo) -> None:
        for item in node["items"]:
            self.visit(item["context_expr"], scope)
            target = item.get("optional_vars")
            self._bind_target(target, scope)
            self.visit_target_parts(target, scope)
        self.visit(node["body"], scope)

    def visit_except(self, node: Node, scope: ScopeInfo) -> None:
        name = node.get("name")
        if name:
            scope.binds.add(name)
            scope.assigned.append(name)
        self.visit(node.get("type"), scope)
        self.visit(node["body"], scope)

    def visit_import(self, node: Node, scope: ScopeInfo) -> None:
        for alias in node["names"]:
            asname = alias.get("asname")
            scope.binds.add(asname or alias["name"].split(".")[0])

    def visit_import_from(self, node: Node, scope: ScopeInfo) -> None:
        for alias in node["names"]:
            if alias["name"] != "*":
                scope.binds.add(alias.get("asname") or alias["name"])

    def visit_global(self, node: Node, scope: ScopeInfo) -> None:
        # At module level `global` is a no-op, so CPython only diagnoses inside a scope.
        if scope.kind != "module":
            _check_declaration_order("global", node["names"], scope)
        scope.globals_decl.update(node["names"])

    def visit_nonlocal(self, node: Node, scope: ScopeInfo) -> None:
        if scope.kind != "module":
            _check_declaration_order("nonlocal", node["names"], scope)
        scope.nonlocals.update(node["names"])

    def visit_name(self, node: Node, scope: ScopeInfo) -> None:
        if node.get("ctx") is not None:
            return
        scope.used.append(node["id"])

    def visit_del(self, node: Node, scope: ScopeInfo) -> None:
        for target in node["targets"]:
            self._bind_target(target, scope)
            self.visit_target_parts(target, scope)

    def visit_match(self, node: Node, scope: ScopeInfo) -> None:
        self.visit(node["subject"], scope)
        for case in node["cases"]:
            self.visit_pattern(case["pattern"], scope)
            self.visit(case.get("guard"), scope)
            self.visit(case["body"], scope)

    def visit_pattern(self, pattern: Any, scope: ScopeInfo) -> None:
        if pattern is None or not isinstance(pattern, Node):
            return
        kind = pattern.kind
        if kind in ("MatchAs", "MatchStar"):
            name = pattern.get("name")
            if name:
                scope.binds.add(name)
            self.visit_pattern(pattern.get("pattern"), scope)
        elif kind == "MatchMapping":
            for key in pattern["keys"]:
                self.visit(key, scope)
            rest = pattern.get("rest")
            if rest:
                scope.binds.add(rest)
            for sub in pattern["patterns"]:
                self.visit_pattern(sub, scope)
        elif kind == "MatchSequence":
            for sub in pattern["patterns"]:
                self.visit_pattern(sub, scope)
        elif kind == "MatchClass":
            self.visit(pattern["cls"], scope)
            for sub in pattern["patterns"]:
                self.visit_pattern(sub, scope)
            for sub in pattern["kwd_patterns"]:
                self.visit_pattern(sub, scope)
        elif kind == "MatchOr":
            for sub in pattern["patterns"]:
                self.visit_pattern(sub, scope)
        elif kind == "MatchValue":
            self.visit(pattern["value"], scope)

    def validate(self) -> None:
        _check_declarations(self.scopes)

    def visit_comp_list(self, node: Node, scope: ScopeInfo) -> None:
        del scope
        self._comprehension(node, ("elt",))

    def visit_comp_dict(self, node: Node, scope: ScopeInfo) -> None:
        del scope
        self._comprehension(node, ("key", "value"))


def _check_declaration_order(kind: str, names: list[str], scope: ScopeInfo) -> None:
    """CPython's ordering diagnostics for a ``global``/``nonlocal`` statement."""
    from pymonty.errors import MontySyntaxError

    for name in names:
        if name in scope.assigned:
            raise MontySyntaxError(f"name '{name}' is assigned to before {kind} declaration")
        if name in scope.used:
            raise MontySyntaxError(f"name '{name}' is used prior to {kind} declaration")


def _check_declarations(scopes: list[ScopeInfo]) -> None:
    """CPython's symbol-table checks for ``nonlocal``, once every scope's bindings are known."""
    from pymonty.errors import MontySyntaxError

    for scope in scopes:
        if not scope.nonlocals:
            continue
        if scope.kind == "module":
            raise MontySyntaxError("nonlocal declaration not allowed at module level")
        for name in scope.nonlocals:
            holder = scope.parent
            found = False
            while holder is not None:
                if holder.kind == "function" and name in holder.binds:
                    found = True
                    break
                holder = holder.parent
            if not found:
                raise MontySyntaxError(f"no binding for nonlocal '{name}' found")


_HANDLERS = {
    "FunctionDef": _Collector.visit_function,
    "AsyncFunctionDef": _Collector.visit_function,
    "Lambda": _Collector.visit_lambda,
    "ClassDef": _Collector.visit_class,
    "NamedExpr": _Collector.visit_named_expr,
    "Assign": _Collector.visit_assign,
    "AugAssign": _Collector.visit_aug_assign,
    "AnnAssign": _Collector.visit_ann_assign,
    "For": _Collector.visit_for,
    "AsyncFor": _Collector.visit_for,
    "With": _Collector.visit_with,
    "AsyncWith": _Collector.visit_with,
    "ExceptHandler": _Collector.visit_except,
    "Import": _Collector.visit_import,
    "ImportFrom": _Collector.visit_import_from,
    "Global": _Collector.visit_global,
    "Name": _Collector.visit_name,
    "Nonlocal": _Collector.visit_nonlocal,
    "Delete": _Collector.visit_del,
    "Match": _Collector.visit_match,
    "ListComp": _Collector.visit_comp_list,
    "SetComp": _Collector.visit_comp_list,
    "GeneratorExp": _Collector.visit_comp_list,
    "DictComp": _Collector.visit_comp_dict,
}
