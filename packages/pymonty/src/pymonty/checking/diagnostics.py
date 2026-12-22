"""Diagnostics: what the checker reports, and how the reference renders them.

The reference runs ty and passes its *rendered* text across the wire, so a host never sees a
structured diagnostic. This package keeps the structure so the same diagnostic can be rendered
in each of ty's formats (`full`, `concise`, `json`, ...), which is what
``checkout(type_check_format=...)`` selects.

Spans are 1-based rows with 0-based columns, matching CPython's ``ast`` so a node's positions
carry over unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Span:
    """Where a diagnostic points: a start and an end inside one file."""

    row: int
    column: int
    end_row: int
    end_column: int

    @classmethod
    def of(cls, node: object) -> Span:
        """The span of an ``ast`` node."""
        return cls(
            getattr(node, "lineno", 1),
            getattr(node, "col_offset", 0),
            getattr(node, "end_lineno", None) or getattr(node, "lineno", 1),
            getattr(node, "end_col_offset", None) or getattr(node, "col_offset", 0),
        )

    def shifted(self, rows: int) -> Span:
        return Span(self.row - rows, self.column, self.end_row - rows, self.end_column)


@dataclass
class Label:
    """One annotated span inside a diagnostic: the underlined part of the source."""

    span: Span
    message: str | None = None
    primary: bool = False


@dataclass
class Diagnostic:
    """One reported problem, in ty's vocabulary."""

    name: str
    message: str
    span: Span
    labels: list[Label] = field(default_factory=list)
    concise: str | None = None
    notes: list[tuple[str, str]] = field(default_factory=list)

    @property
    def severity(self) -> str:
        return "error"
