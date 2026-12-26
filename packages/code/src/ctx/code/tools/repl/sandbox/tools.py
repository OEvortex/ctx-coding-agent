"""Tool metadata, catalog search, call hooks and static scanning.

Modelled on Code Mode's tool layer: every host capability is a named entry with a
model-visible description and signature, namespaces are nested records whose dotted
path is the callable form, and a program's static ``tools.<path>`` references can be
scanned before it runs. Hooks surround every admitted call, keyed by ``<run>:<call>``,
so the host can authorize, trace or refuse calls without the program seeing the gate.
"""

from __future__ import annotations

import ast
import inspect
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ctx.code.tools.repl.sandbox.errors import SandboxSyntaxError

_WORDS = re.compile(r"[A-Za-z0-9_]+")
_CALLABLE = Callable[..., Any]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One host capability, with the contract the model sees."""

    name: str
    fn: _CALLABLE
    description: str = ""
    signature: str = ""
    async_: bool | None = None
    idempotent: bool = False
    durable: bool = False

    @property
    def path(self) -> str:
        return self.name

    @property
    def __name__(self) -> str:
        return getattr(self.fn, "__name__", self.name)


@dataclass(frozen=True, slots=True)
class ToolInvocation:
    """One admitted or refused host call, passed to before/after hooks."""

    path: str
    key: str
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    spec: ToolSpec | None = None


@dataclass(slots=True)
class ToolOutcome:
    """How a host call ended."""

    status: str  # "success" | "failure" | "interrupted" | "denied"
    value: Any = None
    error: str = ""


@dataclass(slots=True)
class ToolCallRecord:
    """One call retained for the run's transcript."""

    path: str
    key: str
    status: str
    error: str = ""
    result_len: int = 0


@dataclass(slots=True)
class ToolHooks:
    """Host callbacks around every tool call; a failing ``before`` denies it."""

    before: Callable[[ToolInvocation], Any] | None = None
    after: Callable[[ToolInvocation, ToolOutcome], Any] | None = None


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    path: str
    description: str
    signature: str


def _signature(path: str, fn: _CALLABLE, given: str = "") -> str:
    if given:
        return given
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return f"{path}(...)"
    labels: list[str] = []
    for param in params:
        if param.name in ("self", "cls"):
            continue
        label = param.name
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            label = f"**{param.name}"
        elif param.kind is inspect.Parameter.VAR_POSITIONAL:
            label = f"*{param.name}"
        elif param.default is not inspect.Parameter.empty:
            label += "?"
        labels.append(label)
    return f"{path}({', '.join(labels)})"


def _is_async(fn: _CALLABLE) -> bool:
    if inspect.iscoroutinefunction(fn):
        return True
    try:
        return inspect.iscoroutinefunction(fn.__call__)
    except AttributeError:
        return False


def flatten_tools(tools: Mapping[str, Any], prefix: str = "") -> OrderedDict[str, ToolSpec]:
    """Turn nested tool records (or callables/``ToolSpec``s) into dotted specs."""
    flat: OrderedDict[str, ToolSpec] = OrderedDict()
    for key, value in tools.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, ToolSpec):
            flat[path] = ToolSpec(
                name=path,
                fn=value.fn,
                description=value.description,
                signature=value.signature,
                async_=value.async_,
                idempotent=value.idempotent,
                durable=value.durable,
            )
        elif isinstance(value, Mapping):
            flat.update(flatten_tools(value, path))
        elif callable(value):
            flat[path] = ToolSpec(name=path, fn=value, async_=_is_async(value))
        else:
            raise TypeError(f"tool {path!r} is not callable")
    return flat


def _words(text: str) -> set[str]:
    return set(_WORDS.findall(text.lower())) - {"get", "list", "set", "run", "tool"}


def _score(entry: CatalogEntry, query: str, query_words: set[str]) -> float:
    q = query.lower().strip()
    path = entry.path.lower()
    path_words = _words(path)
    desc_words = _words(entry.description)
    sig_words = _words(entry.signature)
    total = 0.0
    if q and (path == q or q in path or path in q):
        total += 8.0
    total += 4.0 * len(query_words & path_words)
    total += 2.0 * min(len(query_words & sig_words), 4)
    total += 1.0 * min(len(query_words & desc_words), 6)
    if total > 0:
        total /= 1.0 + 0.12 * len(desc_words)
    return total


class ToolRegistry:
    """The namespaced catalog and the search built-in's backing store."""

    def __init__(self, tools: Mapping[str, Any] | None = None) -> None:
        self.specs: OrderedDict[str, ToolSpec] = (
            flatten_tools(tools) if tools is not None else OrderedDict()
        )

    def register(self, spec: ToolSpec) -> ToolSpec:
        self.specs[spec.name] = spec
        return spec

    def get(self, path: str) -> ToolSpec | None:
        return self.specs.get(path)

    def catalog(self) -> list[CatalogEntry]:
        return [
            CatalogEntry(
                path=spec.name,
                description=" ".join(spec.description.split()),
                signature=_signature(spec.name, spec.fn, spec.signature),
            )
            for spec in self.specs.values()
        ]

    def search(self, query: str = "", limit: int = 5, page: int = 0) -> str:
        entries = self.catalog()
        if not entries:
            return "no tools available in this session"
        limit = max(1, min(20, int(limit)))
        page = max(0, int(page))
        if not query.strip():
            shown = entries[page * limit : (page + 1) * limit]
            head = f"catalog ({len(entries)} tools)"
            if page:
                head += f" · page {page + 1}"
            return "\n".join([head + ":", *[self._line(e) for e in shown]]) if shown else head
        query_words = _words(query)
        ranked = sorted(
            ((_score(entry, query, query_words), entry) for entry in entries),
            key=lambda item: (-item[0], item[1].path),
        )
        hits = [entry for score, entry in ranked if score > 0]
        if not hits:
            return f"no tools matching {query!r}; search() with no query lists the catalog"
        page_hits = hits[page * limit : (page + 1) * limit]
        head = f"{len(hits)} tools matching {query!r}:"
        return "\n".join([head, *[self._line(entry) for entry in page_hits]])

    @staticmethod
    def _line(entry: CatalogEntry) -> str:
        summary = entry.description.split(". ", 1)[0][:120]
        line = f"{entry.signature} — {summary}" if summary else entry.signature
        return line if len(line) <= 180 else line[:179] + "…"


def scan_tools(code: str) -> list[str]:
    """Every static ``tools.<path>`` reference in ``code``, in first-seen order.

    Mirrors Code Mode's ``scanTools``: a bare ``tools`` value (alias, dynamic
    subscript, or passing it to a call) fails with ``UnsupportedSyntax`` rather than
    hiding a tool call from the host.
    """
    try:
        tree = ast.parse(code, "<tools>", "exec")
    except SyntaxError as exc:
        raise SandboxSyntaxError(exc.msg, exc.lineno or 0) from None
    found: list[str] = []
    seen: set[str] = set()
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent

    def fail(node: ast.AST, message: str) -> SandboxSyntaxError:
        return SandboxSyntaxError(message, getattr(node, "lineno", 0))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Name) or node.id != "tools":
            continue
        if not isinstance(node.ctx, ast.Load):
            raise fail(node, "tools cannot be reassigned in a program")
        chain: list[str] = []
        current: ast.AST = node
        while True:
            parent = parents.get(id(current))
            if isinstance(parent, ast.Attribute):
                chain.append(parent.attr)
                current = parent
            elif isinstance(parent, ast.Subscript) and parent.value is current:
                raise fail(
                    parent, "tools must be called by static name (tools.<path>), not by subscript"
                )
            else:
                break
        if not chain:
            raise fail(node, "tools must be called directly as tools.<path>(...)")
        path = ".".join(chain)
        if path not in seen:
            seen.add(path)
            found.append(path)
    return found


__all__ = [
    "CatalogEntry",
    "ToolCallRecord",
    "ToolHooks",
    "ToolInvocation",
    "ToolOutcome",
    "ToolRegistry",
    "ToolSpec",
    "flatten_tools",
    "scan_tools",
]
