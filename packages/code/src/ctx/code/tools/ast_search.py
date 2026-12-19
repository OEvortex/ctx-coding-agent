"""Pure-stdlib structural search for Python source.

Patterns are ordinary Python code with metavariables:

* ``$X`` -- one node, statement, name or string field, captured as ``X``.
* ``$$$X`` -- zero or more nodes in a list field (call arguments, parameters,
  a body, ...), captured as ``X``.
* ``$_`` / ``$$$`` -- the same wildcards, not captured.

Semantics follow ast-grep's:

* only what the pattern *wrote* is compared -- a pattern ``raise $E`` matches
  ``raise X from Y`` because the pattern has no ``from``; a decorated function
  still matches ``def $F(): ...`` because decorators are not part of what was
  written;
* ``$$$`` is lazy: it takes the shortest run that lets the rest match, and
  backtracks otherwise;
* a name used twice must match structurally equal nodes (``$A == $A`` finds
  ``x == x``, not ``x == y``);
* matching is over the AST, so comments and string literals can never be
  false positives.

No third-party dependency: ``ast`` parses, ``ast.dump`` compares, and
``ast.get_source_segment`` renders the hit.
"""

from __future__ import annotations

import ast
import multiprocessing
import re
import sys
import textwrap
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

#: Placeholder prefixes the pattern preprocessor writes into valid Python.
_META = "__ctx_meta_"
_MULTI = "__ctx_multi_"

_META_RE = re.compile(rf"^{_META}([A-Za-z_]\w*)$")
_MULTI_RE = re.compile(rf"^{_MULTI}([A-Za-z_]\w*)$")
_SUBST_RE = re.compile(r"\$\$\$([A-Za-z_]\w*)|\$([A-Za-z_]\w*)")

#: Fields that say where a node sits or how the parser spelled it, not what
#: it means. ``ctx`` is Load/Store; comparing it made ``$X = 1`` miss targets.
_IGNORED_FIELDS = frozenset({"ctx", "type_comment"})

#: Empty in the pattern and harmless in the target: a pattern that wrote no
#: decorator or ``/`` marker should not fail a decorated or positional-only
#: function. Content fields (args, body, elts, ...) are never in this set.
_OPTIONAL_EMPTY = frozenset(
    {"decorator_list", "type_params", "posonlyargs", "kwonlyargs", "kw_defaults"}
)

#: ``None`` in the pattern means "not written", not "must be None": a pattern
#: ``raise $E`` has no ``from`` clause and still matches one. Constant's own
#: ``value`` is deliberately absent -- the pattern ``None`` means the literal.
_OPTIONAL_NONE = frozenset({"returns", "cause", "annotation", "type_comment"})

#: Backtracking budget per node, so a pathological pattern cannot hang a scan.
_MAX_STEPS = 50_000

#: Longest hit text kept; the search tool has its own clipping, but a library
#: caller should not get a minified blob either.
MAX_HIT_TEXT = 400


@dataclass
class AstHit:
    path: str
    line: int
    text: str


@dataclass
class SearchResult:
    hits: list[AstHit] = field(default_factory=list)
    #: Matches past MAX_HITS were still counted, so ``total`` is exact.
    total: int = 0
    scanned: int = 0
    error: str = ""
    truncated: bool = False


def _substitute(source: str) -> str:
    """Rewrite ``$X`` / ``$$$X`` into identifiers Python can parse.

    ``$$$`` first: the single-``$`` rule would otherwise eat its tail.
    """

    def repl(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return _MULTI + match.group(1)
        return _META + match.group(2)

    return _SUBST_RE.sub(repl, source)


def _parse_source(source: str) -> list[ast.stmt]:
    """The statements of a pattern, wrapping when it needs a function body.

    ``await $X``, ``return $X`` and ``yield $X`` only parse inside a function;
    a bare expression is kept as one statement either way.
    """
    rewritten = _substitute(source).strip()
    if not rewritten:
        raise SyntaxError("empty pattern")
    attempts = [rewritten, f"async def __ctx__():\n{textwrap.indent(rewritten, '    ')}"]
    last: SyntaxError | None = None
    for attempt in attempts:
        try:
            return ast.parse(attempt).body
        except SyntaxError as exc:
            last = exc
    raise SyntaxError(str(last.msg) if last is not None else "cannot parse pattern")


def _dump(value: object) -> str:
    if isinstance(value, ast.AST):
        return ast.dump(value, include_attributes=False)
    if isinstance(value, list):
        return "[" + ",".join(_dump(item) for item in value) + "]"
    return repr(value)


def _meta_name(node: ast.AST) -> str | None:
    """The capture name of a ``$X`` wildcard in node position, if it is one."""
    if isinstance(node, ast.Name):
        match = _META_RE.match(node.id)
        if match:
            return match.group(1)
    return None


def _multi_name(node: ast.AST | str) -> str | None:
    """The capture name of a ``$$$X`` wildcard in a list, if it is one."""
    if isinstance(node, str):
        match = _MULTI_RE.match(node)
        return match.group(1) if match else None
    if isinstance(node, ast.Expr):
        node = node.value
    if isinstance(node, ast.Name):
        match = _MULTI_RE.match(node.id)
        if match:
            return match.group(1)
    if isinstance(node, ast.arg):
        match = _MULTI_RE.match(node.arg)
        if match:
            return match.group(1)
    return None


def _anonymous(name: str | None) -> bool:
    return name is not None and name.startswith("_")


class _Matcher:
    """One pattern, matched against nodes with captures and a step budget."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.statements = _parse_source(source)
        if not self.statements:
            raise SyntaxError("empty pattern")
        self.steps = 0
        # A single statement is matched against every node; several are a
        # sequence matched against every statement list.
        self.sequence = len(self.statements) > 1
        # A sequence matches a subsequence of a list, so the tail is consumed
        # by an anonymous `$$$` rather than requiring the list to end.
        self.sequence_tail = [
            *self.statements,
            ast.Expr(value=ast.Name(id=_MULTI + "_", ctx=ast.Load())),
        ]
        node = self.statements[0]
        self.node = node.value if isinstance(node, ast.Expr) else node

    # -- captures -----------------------------------------------------------

    def _bind(self, caps: dict, name: str | None, value: object) -> bool:
        if name is None or _anonymous(name):
            return True
        if name in caps and _dump(caps[name]) != _dump(value):
            return False
        caps[name] = value
        return True

    # -- node matching ------------------------------------------------------

    def match(self, pattern: ast.AST, node: ast.AST, caps: dict) -> bool:
        self.steps += 1
        if self.steps > _MAX_STEPS:
            return False
        name = _meta_name(pattern)
        if name is not None:
            return self._bind(caps, name, node)
        if type(pattern) is not type(node):
            return False
        for field_name, wanted in ast.iter_fields(pattern):
            if field_name in _IGNORED_FIELDS:
                continue
            actual = getattr(node, field_name, None)
            if self._absorbs(pattern, field_name):
                continue
            if isinstance(wanted, list):
                if not wanted and field_name in _OPTIONAL_EMPTY:
                    continue
                if not self._match_seq(wanted, actual or [], caps):
                    return False
            elif isinstance(wanted, ast.AST):
                if not isinstance(actual, ast.AST) or not self.match(wanted, actual, caps):
                    return False
            elif wanted is None and field_name in _OPTIONAL_NONE:
                continue
            elif isinstance(wanted, str) and (meta := _META_RE.match(wanted)):
                if not self._bind(caps, meta.group(1), actual):
                    return False
            elif wanted != actual:
                return False
        return True

    @staticmethod
    def _absorbs(pattern: ast.AST, field_name: str) -> bool:
        """Whether a trailing ``$$$`` in a sibling list covers this field.

        ``f($$$A)`` means every argument, keyword ones included; in Python's
        AST keywords are their own field. Same for a parameter list's
        defaults.
        """
        if isinstance(pattern, ast.Call):
            return field_name == "keywords" and not pattern.keywords and _has_multi(pattern.args)
        if isinstance(pattern, ast.arguments):
            if _has_multi(pattern.args):
                return field_name in ("defaults", "kw_defaults", "kwonlyargs", "vararg", "kwarg")
            if _has_multi(pattern.kwonlyargs):
                return field_name == "kw_defaults"
        if isinstance(pattern, ast.ClassDef):
            return field_name == "keywords" and not pattern.keywords and _has_multi(pattern.bases)
        return False

    def _match_seq(self, patterns: list, nodes: list, caps: dict) -> bool:
        """List matching with lazy ``$$$`` and backtracking."""
        self.steps += 1
        if self.steps > _MAX_STEPS:
            return False
        if not patterns:
            return not nodes
        head = patterns[0]
        multi = _multi_name(head)
        if multi is not None:
            for taken in range(len(nodes) + 1):
                trial = dict(caps)
                if not self._bind(trial, multi, nodes[:taken]):
                    continue
                if self._match_seq(patterns[1:], nodes[taken:], trial):
                    caps.update(trial)
                    return True
            return False
        if not nodes:
            return False
        trial = dict(caps)
        if isinstance(head, str):
            if not self._bind(trial, _meta_name_str(head), nodes[0]):
                return False
        elif not self.match(head, nodes[0], trial):
            return False
        if self._match_seq(patterns[1:], nodes[1:], trial):
            caps.update(trial)
            return True
        return False

    # -- searching ----------------------------------------------------------

    def find(self, tree: ast.Module, source: str, path: str) -> list[AstHit]:
        # The budget is per file: a matcher is reused across a whole scan, and
        # a running total silently stopped matching after the first files.
        self.steps = 0
        source_lines = source.splitlines()
        hits: list[AstHit] = []
        if self.sequence:
            for node in ast.walk(tree):
                for _name, value in ast.iter_fields(node):
                    if not isinstance(value, list) or not value:
                        continue
                    position = 0
                    while position < len(value):
                        caps: dict = {}
                        if self._match_seq(self.sequence_tail, value[position:], caps):
                            hits.append(self._hit(source_lines, path, value[position]))
                        position += 1
        else:
            for node in ast.walk(tree):
                caps: dict = {}
                if self.match(self.node, node, caps):
                    hits.append(self._hit(source_lines, path, node))
        return hits

    @staticmethod
    def _hit(source_lines: list[str], path: str, node: ast.AST) -> AstHit:
        # The first source line, not ast.get_source_segment: that is O(file)
        # per hit, and a 900-hit file spent more time slicing than matching.
        line = getattr(node, "lineno", 0)
        text = source_lines[line - 1].strip() if 0 < line <= len(source_lines) else ""
        if len(text) > MAX_HIT_TEXT:
            text = text[: MAX_HIT_TEXT - 1] + "…"
        return AstHit(path=path, line=line, text=text)


def _meta_name_str(value: str) -> str | None:
    match = _META_RE.match(value)
    return match.group(1) if match else None


def _has_multi(items: list) -> bool:
    return any(_multi_name(item) is not None for item in items)


def _search_path(matchers: list[_Matcher], path: Path, cwd: Path) -> list[AstHit]:
    """Parse ``path`` once, then run every pattern over the same tree."""
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source)
    except (OSError, SyntaxError, ValueError, RecursionError):
        return []
    try:
        display = str(path.resolve().relative_to(cwd.resolve()))
    except (OSError, ValueError):
        display = str(path)
    hits: list[AstHit] = []
    for matcher in matchers:
        hits.extend(matcher.find(tree, source, display))
    return hits


#: Rebuilt in pool workers from the pattern sources.
_WORKER: list[_Matcher] = []
_WORKER_CWD = "."


def _init_worker(sources: tuple[str, ...], cwd: str) -> None:
    global _WORKER, _WORKER_CWD
    _WORKER = [_Matcher(source) for source in sources]
    _WORKER_CWD = cwd


def _worker(path: str) -> list[AstHit]:
    return _search_path(_WORKER, Path(path), Path(_WORKER_CWD))


def search_files(
    patterns: Iterable[str],
    files: Iterable[Path],
    *,
    cwd: Path,
    max_hits: int = 200,
    jobs: int = 1,
) -> SearchResult:
    """Match every pattern against every file; the union, sorted, capped.

    ``jobs`` > 1 forks workers on Linux only -- on Windows and macOS the
    spawn start method re-imports the host application, which is not worth
    the risk for a search.
    """
    path_list = [path for path in files if path.suffix in (".py", ".pyi")]
    sources = [source for source in patterns if source.strip()]
    if not sources:
        return SearchResult(error="give a pattern")

    matchers: list[_Matcher] = []
    for source in sources:
        try:
            matchers.append(_Matcher(source))
        except SyntaxError as exc:
            return SearchResult(error=f"pattern {source!r} is not valid Python: {exc}")

    per_file: list[list[AstHit]] = []
    use_pool = jobs > 1 and sys.platform.startswith("linux") and len(path_list) > 8
    if use_pool:
        with ProcessPoolExecutor(
            max_workers=jobs,
            mp_context=multiprocessing.get_context("fork"),
            initializer=_init_worker,
            initargs=(tuple(sources), str(cwd)),
        ) as pool:
            per_file = list(pool.map(_worker, map(str, path_list), chunksize=8))
    else:
        per_file = [_search_path(matchers, path, cwd) for path in path_list]

    seen: set[tuple[str, int, str]] = set()
    hits: list[AstHit] = []
    total = 0
    for part in per_file:
        for hit in part:
            total += 1
            key = (hit.path, hit.line, hit.text)
            if key in seen:
                continue
            seen.add(key)
            if len(hits) < max_hits:
                hits.append(hit)
    hits.sort(key=lambda hit: (hit.path, hit.line))
    return SearchResult(
        hits=hits, total=total, scanned=len(path_list), truncated=total > len(hits)
    )


def _cli() -> int:
    import argparse
    import time

    parser = argparse.ArgumentParser(description="Structural search for Python, no deps.")
    parser.add_argument("--pattern", required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("root", nargs="?", default=".")
    args = parser.parse_args()

    root = Path(args.root)
    files = [root] if root.is_file() else sorted(root.rglob("*.py"))
    started = time.perf_counter()
    result = search_files(
        [args.pattern], files, cwd=Path.cwd(), max_hits=args.limit, jobs=args.jobs
    )
    for hit in result.hits:
        print(f"{hit.path}:{hit.line}:{hit.text}")
    elapsed = (time.perf_counter() - started) * 1000
    if result.error:
        print(f"error: {result.error}", file=sys.stderr)
        return 2
    suffix = "+" if result.truncated else ""
    print(
        f"\n{len(result.hits)} of {result.total}{suffix} matches in "
        f"{result.scanned} files · python-ast · {elapsed:.0f}ms",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())


__all__ = ["AstHit", "SearchResult", "search_files"]
