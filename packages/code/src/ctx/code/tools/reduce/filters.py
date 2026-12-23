"""Declarative filters: a single JSON file of line-dropping rules and a stage pipeline.

A filter never reformats output, it drops noise lines. The stage order is the one rtk
documents, and every field is optional except `match_command`:

    strip_ansi -> replace -> match_output -> strip/keep_lines
    -> truncate_lines_at -> tail_lines -> max_lines -> on_empty

All built-in filters live in :data:`FILTER_FILE` (``filter.json``); each is a key under
``"filters"`` and its inline cases are keyed by the same name under ``"tests"``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .text import strip_ansi, truncate

FILTER_FILE = Path(__file__).resolve().parent / "filter.json"

FILTER_FIELDS = frozenset(
    {
        "description",
        "match_command",
        "exclude_command",
        "strip_ansi",
        "filter_stderr",
        "strip_lines_matching",
        "keep_lines_matching",
        "replace",
        "match_output",
        "truncate_lines_at",
        "max_lines",
        "tail_lines",
        "on_empty",
    }
)


@dataclass
class Filter:
    name: str
    description: str
    match_command: re.Pattern[str]
    exclude_command: re.Pattern[str] | None = None
    strip_ansi: bool = False
    filter_stderr: bool = False
    strip_lines_matching: list[re.Pattern[str]] = field(default_factory=list)
    keep_lines_matching: list[re.Pattern[str]] = field(default_factory=list)
    replace: list[tuple[re.Pattern[str], str]] = field(default_factory=list)
    match_output: list[tuple[re.Pattern[str], str]] = field(default_factory=list)
    truncate_lines_at: int = 0
    max_lines: int = 0
    tail_lines: int = 0
    on_empty: str = ""

    def matches(self, command: str) -> bool:
        if not self.match_command.search(command):
            return False
        return not (self.exclude_command and self.exclude_command.search(command))

    def apply(self, output: str) -> str:
        text = strip_ansi(output) if self.strip_ansi else output
        for pattern, replacement in self.replace:
            text = pattern.sub(replacement, text)
        for pattern, message in self.match_output:
            if pattern.search(text):
                return message
        lines = text.splitlines()
        if self.strip_lines_matching:
            lines = [
                line
                for line in lines
                if not any(pattern.search(line) for pattern in self.strip_lines_matching)
            ]
        if self.keep_lines_matching:
            lines = [
                line
                for line in lines
                if any(pattern.search(line) for pattern in self.keep_lines_matching)
            ]
        if self.truncate_lines_at:
            lines = [truncate(line, self.truncate_lines_at) for line in lines]
        if self.tail_lines and len(lines) > self.tail_lines:
            lines = lines[-self.tail_lines :]
        if self.max_lines and len(lines) > self.max_lines:
            lines = lines[: self.max_lines]
        text = "\n".join(lines)
        if not text.strip() and self.on_empty:
            return self.on_empty
        return text


def _compile(name: str, field_name: str, pattern: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"filter {name!r}: bad regex in {field_name}: {exc}") from None


def load_filters(path: Path) -> list[Filter]:
    """Read one JSON file: every entry under ``"filters"`` becomes a :class:`Filter`."""
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"{path}: {exc}") from None
    filters: list[Filter] = []
    for name, spec in (data.get("filters") or {}).items():
        unknown = set(spec) - FILTER_FIELDS
        if unknown:
            raise ValueError(f"filter {name!r}: unknown field {sorted(unknown)[0]!r}")
        if "match_command" not in spec:
            raise ValueError(f"filter {name!r}: match_command is required")
        filters.append(
            Filter(
                name=name,
                description=spec.get("description", ""),
                match_command=_compile(name, "match_command", spec["match_command"]),
                exclude_command=(
                    _compile(name, "exclude_command", spec["exclude_command"])
                    if "exclude_command" in spec
                    else None
                ),
                strip_ansi=bool(spec.get("strip_ansi", False)),
                filter_stderr=bool(spec.get("filter_stderr", False)),
                strip_lines_matching=[
                    _compile(name, "strip_lines_matching", item)
                    for item in spec.get("strip_lines_matching", [])
                ],
                keep_lines_matching=[
                    _compile(name, "keep_lines_matching", item)
                    for item in spec.get("keep_lines_matching", [])
                ],
                replace=[
                    (_compile(name, "replace", rule["pattern"]), rule.get("replacement", ""))
                    for rule in spec.get("replace", [])
                ],
                match_output=[
                    (_compile(name, "match_output", rule["pattern"]), rule.get("message", ""))
                    for rule in spec.get("match_output", [])
                ],
                truncate_lines_at=int(spec.get("truncate_lines_at", 0)),
                max_lines=int(spec.get("max_lines", 0)),
                tail_lines=int(spec.get("tail_lines", 0)),
                on_empty=spec.get("on_empty", ""),
            )
        )
    return filters


def builtin_filters(path: Path = FILTER_FILE) -> list[Filter]:
    """Every filter in the bundled ``filter.json``."""
    return load_filters(path)


def user_filters(cwd: Path) -> list[Filter]:
    """Project filters override builtins; ``~/.ctx/reduce-filters.json`` is the fallback."""
    candidates = [
        cwd / ".ctx" / "reduce-filters.json",
        Path.home() / ".ctx" / "reduce-filters.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return load_filters(candidate)
    return []


class Registry:
    """Filter lookup in rtk's order: user filters, then builtins, then no filter."""

    def __init__(self, filters: list[Filter]) -> None:
        self.filters = filters

    @classmethod
    def load(cls, cwd: Path, path: Path = FILTER_FILE) -> Registry:
        return cls([*user_filters(cwd), *builtin_filters(path)])

    def find(self, command: str) -> Filter | None:
        for candidate in self.filters:
            if candidate.matches(command):
                return candidate
        return None

    def names(self) -> list[str]:
        return [candidate.name for candidate in self.filters]
