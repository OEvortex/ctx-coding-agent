"""SearchParams and the simple path/glob helpers it resolves against."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .shared import (
    _GLOB_ALIASES,
    _PATH_ALIASES,
    _PATTERN_ALIASES,
    DEFAULT_RESULTS,
    _ext_alias_glob,
    _first_str,
)


class SearchParams(BaseModel):
    """One pattern, one scope; three modes: find text, find files, or match code."""

    pattern: str | list[str] = Field(
        default="",
        description=(
            "Search regex in content mode; filename glob in files mode; code in ast mode "
            "(`$X` = one node, `$$$X` = many). A list runs each pattern; in content mode "
            "`a|b` is regex OR."
        ),
    )

    mode: Literal["content", "files", "ast"] = Field(
        default="content",
        description=(
            "content searches text; files finds paths; ast matches code structure "
            "(`$X` one node, `$$$X` any run)."
        ),
    )
    path: str = Field(default="", description="Where to search; defaults to the cwd")
    glob: str = Field(default="", description="Only files matching this glob, e.g. `*.py`")
    literal: bool = Field(default=False, description="Plain text, not a regex")

    @model_validator(mode="before")
    @classmethod
    def _accept_aliases(cls, value: Any) -> Any:
        """Models name `pattern`/`path`/`glob` differently; take them all."""
        if not isinstance(value, dict):
            return value
        out = dict(value)
        if not out.get("pattern") and isinstance(out.get("patterns"), list):
            # The field used to be called `patterns`; a model that learnt that
            # name should not get "give a pattern" back.
            out["pattern"] = [
                part.strip() for part in out["patterns"] if isinstance(part, str) and part.strip()
            ]
        if not out.get("pattern"):
            found = _first_str(out, _PATTERN_ALIASES)
            if found:
                out["pattern"] = found
        if not out.get("path"):
            found = _first_str(out, _PATH_ALIASES)
            if found:
                out["path"] = found
        if not out.get("glob"):
            for key in _GLOB_ALIASES:
                value = out.get(key)
                if isinstance(value, str) and value.strip():
                    out["glob"] = (
                        _ext_alias_glob(value.strip())
                        if key in ("extension", "ext")
                        else value.strip()
                    )
                    break
        if out.get("mode") in (None, ""):
            out["mode"] = "content"
        return out

    @field_validator("pattern", mode="before")
    @classmethod
    def _plain_pattern(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [v.strip() if isinstance(v, str) else v for v in value]
        return value.strip() if isinstance(value, str) else value

    @field_validator("path", "glob", mode="before")
    @classmethod
    def _plain(cls, value: Any) -> str:
        return value.strip() if isinstance(value, str) else ""

    @field_validator("mode", mode="before")
    @classmethod
    def _mode(cls, value: Any) -> str:
        flat = str(value or "content").strip().lower()
        if flat in ("file", "files", "paths", "path", "list", "name"):
            return "files"
        if flat in ("ast", "ast-grep", "structural", "syntax", "code"):
            return "ast"
        return "content"

    def pattern_list(self) -> list[str]:
        raw = self.pattern
        items = raw if isinstance(raw, list) else ([raw] if raw else [])
        # Only strings: a list with a null in it is not a pattern called "None".
        return [item.strip() for item in items if isinstance(item, str) and item.strip()]

    def literal_single(self) -> bool:
        """`-F` takes one string. An escaped union is already exact as a regex,
        so passing `--fixed-strings` for several items searches for the literal
        text `a|b` and answers "no matches" -- wrong, and instantly."""
        return self.literal and len(self.pattern_list()) < 2

    def query(self) -> str:
        """The pattern actually searched for: literals escaped and joined."""
        items = self.pattern_list()
        if not items:
            return ""
        source = re.escape if self.literal else (lambda item: item)
        return "|".join(source(item) for item in items)

    def scope(self) -> Path:
        return Path(self.path).expanduser() if self.path else Path.cwd()

    @property
    def case_sensitive(self) -> bool:
        return False

    @property
    def no_ignore(self) -> bool:
        return False

    def limit(self) -> int:
        return DEFAULT_RESULTS

    def context(self) -> int:
        return 0

    def alternatives(self) -> list[str]:
        """The top-level alternatives of the pattern, or [] if it is one thing.

        Only a clean ``a|b`` splits: a ``|`` inside ``(…)`` or ``[…]`` is not
        something the user is asking to be counted separately. In ast mode the
        pattern is code, where ``|`` is a bitwise-or operator, not a union.
        """
        if self.mode == "ast":
            return []
        if isinstance(self.pattern, list):
            items = self.pattern_list()
            return items if len(items) > 1 else []
        pattern = self.query()
        if self.literal or not pattern:
            if "|" in pattern and self.literal:
                return [part for part in pattern.split("|") if part]
            return []
        parts: list[str] = []
        depth = 0
        current: list[str] = []
        escaped = False
        for char in pattern:
            if escaped:
                current.append(char)
                escaped = False
                continue
            if char == "\\":
                current.append(char)
                escaped = True
                continue
            if char in "([":
                depth += 1
            elif char in ")]":
                depth = max(0, depth - 1)
            elif char == "|" and depth == 0:
                parts.append("".join(current))
                current = []
                continue
            current.append(char)
        parts.append("".join(current))
        if len(parts) < 2 or any(not part for part in parts):
            return []
        for part in parts:
            try:
                re.compile(part)
            except re.error:
                return []
        return parts
