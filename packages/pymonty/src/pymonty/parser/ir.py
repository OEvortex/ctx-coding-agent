"""Our own intermediate representation, built from the stdlib ``ast``.

The stdlib parser is used only as a *reader*: every node is translated into a :class:`Node` whose
``kind`` is the Python grammar production name and whose ``fields`` hold the translated children.
The evaluator never touches an ``ast`` object, so the runtime owns the shape of the tree it walks
(and can serialize a suspended position later).
"""

from __future__ import annotations

import ast
from typing import Any

# Operator nodes carry no position and no children: keep just their name.
_OPERATOR_NAMES = (ast.operator, ast.unaryop, ast.cmpop, ast.boolop)

# Fields that describe how a name is bound (Load/Store/Del) rather than what the node means, plus
# formatting-only fields we do not need.
_SKIPPED_FIELDS = frozenset({"ctx", "type_comment", "kind", "type_ignores"})

# Fields whose translation also keeps its source text (annotations, reported as written).
_SOURCED_FIELDS = frozenset({"annotation", "returns"})


class Node:
    """One IR node: a grammar production name, its translated fields and its source span."""

    __slots__ = ("col", "end_col", "end_lineno", "fields", "kind", "lineno", "scope")

    def __init__(
        self,
        kind: str,
        fields: dict[str, Any],
        lineno: int,
        col: int,
        end_lineno: int,
        end_col: int,
    ) -> None:
        self.kind = kind
        self.fields = fields
        self.lineno = lineno
        self.col = col
        self.end_lineno = end_lineno
        self.end_col = end_col
        # Filled in by the scope analyser for scopes that own it.
        self.scope: Any = None

    def __getitem__(self, name: str) -> Any:
        return self.fields[name]

    def get(self, name: str, default: Any = None) -> Any:
        return self.fields.get(name, default)

    @property
    def span(self) -> tuple[int, int, int, int]:
        return (self.lineno, self.col, self.end_lineno, self.end_col)

    def __repr__(self) -> str:
        return f"Node({self.kind}, line={self.lineno})"


def _pos(node: ast.AST) -> tuple[int, int, int, int]:
    lineno = getattr(node, "lineno", 1) or 1
    col = getattr(node, "col_offset", 0) or 0
    end_lineno = getattr(node, "end_lineno", None) or lineno
    end_col = getattr(node, "end_col_offset", None)
    if end_col is None:
        end_col = col
    return lineno, col, end_lineno, end_col


def build(tree: object) -> Any:
    """Translate an ``ast`` tree into :class:`Node` form."""
    if isinstance(tree, _OPERATOR_NAMES):
        return type(tree).__name__
    if isinstance(tree, list | tuple):
        return type(tree)(build(item) for item in tree)
    if not isinstance(tree, ast.AST):
        return tree
    fields: dict[str, Any] = {}
    for name, value in ast.iter_fields(tree):
        if name in _SKIPPED_FIELDS:
            continue
        translated = build(value)
        if name in _SOURCED_FIELDS and isinstance(translated, Node):
            # An annotation keeps its source text: ``__annotations__``, ``get_type_hints`` and
            # ``annotationlib``'s STRING format all report the expression as written.
            translated.fields["__text__"] = ast.unparse(value)
        fields[name] = translated
    lineno, col, end_lineno, end_col = _pos(tree)
    return Node(type(tree).__name__, fields, lineno, col, end_lineno, end_col)


class Program:
    """A parsed snippet: the source, its lines, the IR module and the module scope."""

    __slots__ = ("filename", "lines", "module", "scope", "source")

    def __init__(self, source: str, filename: str, module: Node) -> None:
        self.source = source
        self.filename = filename
        self.module = module
        self.lines = source.splitlines()
        self.scope: Any = None

    def line_of(self, lineno: int) -> str | None:
        if 1 <= lineno <= len(self.lines):
            return self.lines[lineno - 1].strip()
        return None

    def text(self, node: Node) -> str:
        """The source text a node spans on a single line, for assert messages."""
        if node.lineno == node.end_lineno and 1 <= node.lineno <= len(self.lines):
            return self.lines[node.lineno - 1][node.col : node.end_col]
        return ""
