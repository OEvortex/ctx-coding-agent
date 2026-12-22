"""A file's skeleton: every item it defines with the lines its body occupies.

The point is to let a model see a file's shape without reading the file: names, kinds,
line spans, and the signature line, typically 5-15% of the source bytes.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .specs import ALTERNATES, Spec, spec_for, spec_for_language, suffix_of

# tree-sitter costs ~18 ms to import and is only needed for non-Python files, so the
# grammar binding is loaded on first use instead of at import time. `TREE_SITTER` stays
# readable at module level through __getattr__ below.
_ts = None
_get_language = None
_ts_available: bool | None = None


def _tree_sitter() -> bool:
    """Whether a grammar backend is installed, importing it the first time it matters."""
    global _ts, _get_language, _ts_available
    if _ts_available is None:
        try:
            import tree_sitter
            from tree_sitter_language_pack import get_language

            _ts = tree_sitter
            _get_language = get_language
            _ts_available = True
        except ImportError:  # pragma: no cover - the fallback path is tested on its own
            _ts_available = False
    return _ts_available


def __getattr__(name: str):
    if name == "TREE_SITTER":
        return _tree_sitter()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


MAX_SIGNATURE = 96

KIND_TAGS = {
    "class": "c",
    "def": "f",
    "method": "m",
    "function": "F",
    "fn": "n",
    "impl": "i",
    "struct": "s",
    "enum": "e",
    "trait": "t",
    "type": "y",
    "interface": "I",
    "mod": "o",
    "module": "O",
    "macro": "M",
    "const": "k",
    "static": "K",
    "var": "v",
    "func": "g",
    "union": "u",
    "field": "l",
    "record": "r",
    "ctor": "z",
    "property": "p",
    "object": "b",
    "fun": "j",
    "val": "w",
    "protocol": "q",
    "heading": "h",
    "namespace": "N",
    "template": "T",
    "fields": "L",
    "container": "B",
    "@interface": "A",
}
TAG_KINDS = {tag: kind for kind, tag in KIND_TAGS.items()}
ASYNC_TAG = "a"
FORMATS = ("terse", "lean", "verbose")


@dataclass
class Item:
    kind: str
    name: str
    start: int
    end: int
    signature: str = ""
    children: list[Item] = field(default_factory=list)

    @property
    def lines(self) -> int:
        return self.end - self.start + 1

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


@dataclass
class Skeleton:
    path: str
    language: str
    total_lines: int
    items: list[Item]
    engine: str = "tree-sitter"
    full_tokens: int = 0

    def count(self) -> int:
        return sum(1 for item in self.items for _ in item.walk())

    def tuples(self) -> list[tuple[int, str, str, int, int]]:
        """(depth, kind, name, start, end) for every item, in render order."""

        def rows(items: list[Item], depth: int):
            for item in items:
                yield (depth, item.kind, item.name, item.start, item.end)
                yield from rows(item.children, depth + 1)

        return list(rows(self.items, 1))

    def render(self, max_depth: int = 99, indent: str = "  ", format: str = "terse") -> str:
        if format not in FORMATS:
            raise ValueError(f"format must be one of {FORMATS}, not {format!r}")
        body = self._body(max_depth, indent, format)
        lines = [f"{self.path} · {self.total_lines} lines"]
        if self.full_tokens and estimate_tokens(body) * 2 > self.full_tokens:
            lines.append(f"{indent}(skeleton is over half the source — read the file instead)")
        lines.extend(body.splitlines())
        return "\n".join(lines)

    def _body(self, max_depth: int, indent: str, format: str = "terse") -> str:
        rows: list[str] = []
        for item in self.items:
            rows.extend(_render_item(item, 1, max_depth, indent, format))
        return "\n".join(rows)


def item_line(item: Item, depth: int, indent: str = "  ", format: str = "terse") -> str:
    """One rendered line: the terse form by default, the original for `verbose`."""
    if format == "verbose":
        span = f"L{item.start}-{item.end}" if item.end > item.start else f"L{item.start}"
        signature = f"  {item.signature}" if item.signature and item.lines > 3 else ""
        return f"{indent * depth}{item.kind} {item.name} @ {span}{signature}"
    return _terse_line(item, depth, indent, format == "terse")


def _render_item(
    item: Item, depth: int, max_depth: int, indent: str, format: str = "terse"
) -> list[str]:
    if depth > max_depth:
        return []
    rows = [item_line(item, depth, indent, format)]
    for child in item.children:
        rows.extend(_render_item(child, depth + 1, max_depth, indent, format))
    return rows


# -- terse format -----------------------------------------------------------------------
#
# `<tag> <name> <start>-<end> (<params>)-><return>` — the tag stands for the kind, the span
# carries no `@ L` decoration, and the signature drops what the line already says: the
# keyword, the repeated name, `self`, and a `-> None` return. Types are kept.

_ASYNC_HEAD = re.compile(
    r"^(?:(?:export|public|pub|private|protected|static|abstract|final|override|declare|"
    r"readonly|default|const)\s+)*async\s"
)
_SELF_ARGS = frozenset({"self", "cls", "*self", "**self"})
_VALUE_KINDS = frozenset({"const", "static", "var", "val"})
_KEEP_BARE = ("(", "{", "throws ", "where ", "implements ", "extends ", "return ")


def _terse_line(item: Item, depth: int, indent: str, types: bool = True) -> str:
    tag = KIND_TAGS.get(item.kind, item.kind)
    if _ASYNC_HEAD.match(item.signature or ""):
        tag += ASYNC_TAG
    span = f"{item.start}-{item.end}" if item.end > item.start else str(item.start)
    line = f"{indent * depth}{tag} {span} {item.name}"
    signature = _terse_signature(item, types) if item.signature and item.lines > 3 else ""
    return f"{line}  {signature}" if signature else line


def _terse_signature(item: Item, types: bool = True) -> str:
    sig = item.signature
    at = _find_name(sig, item.name)
    tail = sig[at + len(item.name) :] if at is not None else sig
    tail = tail.split(" #", 1)[0].strip()  # a comment after the header is not a type
    if item.kind in _VALUE_KINDS and "=" in tail:
        tail = tail.split("=", 1)[
            0
        ].rstrip()  # a constant's initializer is its body, not its shape
    clipped = len(sig) >= MAX_SIGNATURE
    generic = ""
    if tail[:1] in ("[", "<"):
        closer = "]" if tail[0] == "[" else ">"
        close_at = tail.find(closer)
        if close_at > 0:
            generic = _dense(tail[: close_at + 1])
            tail = tail[close_at + 1 :].strip()
    params = ""
    rest = tail
    if tail.startswith("("):
        close_at = _closing_paren(tail)
        inner = tail[1:close_at] if close_at is not None else tail[1:]
        cut = close_at is None or (clipped and _incomplete(inner))
        params = _param_list(inner, cut, types)
        rest = tail[close_at + 1 :].strip() if close_at is not None else ""
    rendered = _returned(rest, clipped and bool(rest))
    if item.kind in _VALUE_KINDS and rendered.startswith("->"):
        return generic + ":" + rendered[2:]  # a constant has a type, not a return type
    return generic + (f"({params})" if params else "") + rendered


def _param_list(inner: str, cut: bool, types: bool = True) -> str:
    kept: list[str] = []
    for position, param in enumerate(_split_top(inner)):
        if position == 0 and param in _SELF_ARGS:
            continue
        param = _dense(param)
        if not types:
            param = _untyped(param)
        kept.append(param)
    if cut:
        kept.append("…")
    return ",".join(kept)


def _untyped(param: str) -> str:
    """`name: type = default` -> `name=default` (the default's own `:` is left alone)."""
    name, sep, rest = param.partition(":")
    if not sep or not name or "=" in name:
        return param
    default = rest.partition("=")[2]
    return f"{name}={default}" if default else name


def _incomplete(inner: str) -> bool:
    """True when the header was cut mid-parameter: a dangling `name:` or an open bracket."""
    parts = _split_top(inner)
    if not parts:
        return False
    last = parts[-1]
    if last.endswith((":", "=")):
        return True
    return any(last.count(open_) > last.count(close) for open_, close in ("()", "[]", "{}"))


def _returned(rest: str, cut: bool = False) -> str:
    if not rest:
        return ""
    rest = rest.rstrip(":").strip()
    arrow = re.match(r"->\s*(.+)$", rest)
    if arrow:
        result = _dense(arrow.group(1))
    elif rest.startswith(":") and len(rest) > 1:
        result = _dense(rest[1:].rstrip("{").strip())
    elif rest.startswith(_KEEP_BARE):
        return " " + _dense(rest)
    else:
        result = _dense(rest)
    if cut:
        return f"->{result.rstrip('-<|,.:&')}…"
    if result in ("", "None", "NoneType"):
        return ""
    return f"->{result}"


def _find_name(text: str, name: str) -> int | None:
    """Where `name` starts as a word of its own, without compiling a pattern per item."""
    at = text.find(name)
    while at >= 0:
        end = at + len(name)
        before = text[at - 1] if at else " "
        after = text[end] if end < len(text) else " "
        if not (before.isalnum() or before in "_.") and not (after.isalnum() or after in "_."):
            return at
        at = text.find(name, at + 1)
    return None


_TIGHT_AFTER = frozenset("([{,:|=")
_TIGHT_BEFORE = frozenset(")]},:|=")


def _dense(text: str) -> str:
    """`name: str = "x" | None` -> `name:str="x"|None`: no space hugs a punctuation mark."""
    parts = text.split()
    if len(parts) < 2:
        return parts[0] if parts else ""
    out = [parts[0]]
    for part in parts[1:]:
        previous = out[-1]
        last = previous[-1]
        tight = last in _TIGHT_AFTER or (last == ">" and previous.endswith("->"))
        if not tight and part[0] not in _TIGHT_BEFORE and not part.startswith("->"):
            out.append(" ")
        out.append(part)
    return "".join(out)


def _split_top(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current = ""
    for char in text:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += char
    if current.strip():
        parts.append(current.strip())
    return [part for part in parts if part]


def _closing_paren(text: str) -> int | None:
    depth = 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return None


_TERSE_LINE = re.compile(r"^(\s*)(\S+) (\d+)(?:-(\d+))? (.+?)(?:  (.*))?$")


def parse_terse(text: str, indent: str = "  ") -> list[tuple[int, str, str, int, int]]:
    """Read terse output back into (depth, kind, name, start, end), in render order.

    The first line is the `path · N lines` header and the parenthesised "read the file instead"
    hint is skipped; everything else is an item line. Comparing the result with
    `Skeleton.tuples()` is the losslessness check the terse format is held to.
    """
    rows: list[tuple[int, str, str, int, int]] = []
    for number, line in enumerate(text.splitlines()):
        stripped = line.lstrip()
        if number == 0 or not stripped or stripped.startswith("("):
            continue
        match = _TERSE_LINE.match(line)
        if match is None:
            continue
        padding, tag, start, end, name, _signature = match.groups()
        rows.append(
            (len(padding) // len(indent), _tag_kind(tag), name, int(start), int(end or start))
        )
    return rows


def _tag_kind(tag: str) -> str:
    kind = TAG_KINDS.get(tag)
    if kind is None and tag.endswith(ASYNC_TAG):
        kind = TAG_KINDS.get(tag[: -len(ASYNC_TAG)])
    return kind if kind is not None else tag


# -- tree-sitter path -------------------------------------------------------------------


_parsers: dict[str, object] = {}


def _parser(language: str):
    assert _tree_sitter() and _ts is not None and _get_language is not None
    if language not in _parsers:
        _parsers[language] = _ts.Parser(_get_language(language))
    return _parsers[language]


def index_source(text: str, path: str = "<text>", engine: str = "auto") -> Skeleton:
    """Index one file. Python goes through `ast` (exact, no dependency); other
    languages go through their tree-sitter grammar, then a line-based outline."""
    spec = spec_for(path)
    total = text.count("\n") + 1
    full = estimate_tokens(text)
    if spec is None:
        return Skeleton(path, "unknown", total, [], engine="none")
    if engine in ("auto", "ast") and spec.language == "python":
        items = _python_ast(text, path)
        if items is not None:
            return Skeleton(path, "python", total, items, engine="ast", full_tokens=full)
    if engine != "ast" and _tree_sitter():
        source = text.encode("utf-8")
        try:
            tree = _parser(spec.language).parse(source)
        except Exception:  # noqa: BLE001 - a grammar that cannot load falls back, never crashes
            return _fallback(text, path, spec, total)
        items, spec = _best_items(tree, spec, source, path)
        return Skeleton(path, spec.language, total, items, engine="tree-sitter", full_tokens=full)
    return _fallback(text, path, spec, total)


def _best_items(tree, spec: Spec, source: bytes, path: str = ""):
    """A `.h` may be C or C++: when the grammar for the extension reports errors, try the sibling
    and keep the cleaner parse (the C++ grammar reads C++-hedged headers that the C grammar
    swallows whole). Only files that failed to parse pay for the second try."""
    items = _collect(tree.root_node, spec, source)
    candidates = ALTERNATES.get(suffix_of(path))
    if not candidates or not tree.root_node.has_error:
        return items, spec
    best = (_error_count(tree.root_node), -_total(items))
    best_items, best_spec = items, spec
    for name in candidates:
        try:
            other_spec = replace(spec_for_language(name), errors_descend=True)
            candidate = _parser(name).parse(source)
        except Exception:  # noqa: BLE001,S112 - an unavailable grammar just loses
            continue
        other = _collect(candidate.root_node, other_spec, source)
        score = (_error_count(candidate.root_node), -_total(other))
        if score < best:
            best, best_items, best_spec = score, other, other_spec
    return best_items, best_spec


def _total(items: list[Item]) -> int:
    return sum(1 for item in items for _ in item.walk())


def _error_count(node) -> int:
    total = 1 if node.is_error or node.is_missing else 0
    for child in node.children:
        total += _error_count(child)
    return total


def _collect(
    node, spec: Spec, source: bytes, callable_scope: bool = False, in_type: bool = False
) -> list[Item]:
    items: list[Item] = []
    for child in node.children:
        kind = spec.items.get(child.type)
        if kind is None:
            # tree-sitter wraps unparsable regions in ERROR nodes; the definitions inside
            # them are still real, so walk through instead of dropping the subtree
            if child.type == "ERROR" and spec.errors_descend:
                items.extend(_collect(child, spec, source, callable_scope))
                continue
            if child.type == "call_expression" and spec.call_items:
                block = _call_item(child, spec, source)
                if block is not None:
                    items.append(block)
                    continue
            if child.type in spec.block_calls and not callable_scope:
                block = _block_call(child, spec, source)
                if block is not None:
                    items.append(block)
                    continue
            if child.type in spec.descend:
                items.extend(_collect(child, spec, source))
            continue
        if callable_scope and kind in VAR_KINDS and not _function_valued(child, spec):
            continue  # a local `const`/`val` is not part of the file's shape
        body = _body_of(child, spec)
        name = spec.default_names.get(child.type) or (
            _name_from(child, spec) if spec.name_from else _name_of(child, spec)
        )
        if not name or name in spec.reserved_names:  # untagged struct, macro-mangled declaration
            # — keep whatever it wraps instead of printing a keyword as a name
            items.extend(_collect(body if body is not None else child, spec, source))
            continue
        name = _qualify(name, child, spec)
        kind = _kind_of(child, kind, spec, in_type)
        item = Item(
            kind,
            name,
            child.start_point[0] + 1,
            child.end_point[0] + 1,
            _signature(source, child, body, name) if spec.signature else "",
        )
        if body is not None:
            inner = callable_scope or kind in CALLABLE_KINDS
            item.children = _collect(body, spec, source, inner, kind in TYPE_KINDS)
        elif spec.members_from_self:
            item.children = _collect(child, spec, source, callable_scope)
        items.append(item)
    return items


def _call_item(node, spec: Spec, source: bytes) -> Item | None:
    """A test block: `describe("title", () => { ... })` is the shape of a test file."""
    callee = node.child_by_field_name("function")
    arguments = node.child_by_field_name("arguments")
    if callee is None or arguments is None:
        return None
    kind = spec.call_items.get(callee.text.decode("utf-8", "replace"))
    if kind is None:
        return None
    callback, title = None, ""
    for argument in arguments.named_children:
        if argument.type == "string" and not title:
            title = _clean(argument.text.decode("utf-8", "replace"))
        if argument.type in FUNCTION_TYPES or argument.type in spec.body_fields:
            callback = argument
    if callback is None:
        return None
    body = _field(callback, spec.body_fields) or callback
    return Item(
        kind,
        title or kind,
        node.start_point[0] + 1,
        node.end_point[0] + 1,
        _signature(source, node, body),
        _collect(body, spec, source, True),
    )


def _block_call(node, spec: Spec, source: bytes) -> Item | None:
    """Ruby's DSL shape: `get "/" do ... end` is a top-level definition."""
    block = node.child_by_field_name("block")
    method = node.child_by_field_name("method")
    if block is None or method is None:
        return None
    title = method.text.decode("utf-8", "replace")
    arguments = node.child_by_field_name("arguments")
    if arguments is not None:
        for argument in arguments.named_children:
            if argument.type in ("string", "simple_symbol"):
                literal = " ".join(argument.text.decode("utf-8", "replace").split())
                title = f"{title} {literal}"
                break
    body = _field(block, spec.body_fields) or block
    return Item(
        "block",
        title[:60],
        node.start_point[0] + 1,
        node.end_point[0] + 1,
        _signature(source, node, body),
        _collect(body, spec, source, True),
    )


def _field(node, names: tuple[str, ...]):
    for name in names:
        found = node.child_by_field_name(name)
        if found is not None:
            return found
    for child in node.children:
        if child.type in names:
            return child
    return None


# node types that *are* a name; anything ending in `_identifier` counts too
NAME_TYPES = frozenset(
    {
        "identifier",
        "constant",
        "name",
        "word",
        "variable_name",
        "namespace_name",
        "scoped_identifier",
        "qualified_name",
        "inline",
    }
)
QUALIFIED_TYPES = frozenset(
    {
        "qualified_identifier",
        "scoped_identifier",
        "scoped_type_identifier",
        "dot_index_expression",
        "method_index_expression",
        "member_expression",
        "field_expression",
        "navigation_expression",
    }
)
FUNCTION_TYPES = frozenset(
    {
        "arrow_function",
        "function_expression",
        "function",
        "generator_function",
        "function_definition",
        "lambda_expression",
        "lambda",
        "anonymous_function",
    }
)
SKIP_NAME_FIELDS = frozenset(
    {
        "value",
        "body",
        "type",
        "return_type",
        "type_arguments",
        "parameters",
        "arguments",
        "initializer",
        "condition",
        "superclass",
        "interfaces",
        "object",
    }
)


def _is_name(node) -> bool:
    return node.type in NAME_TYPES or node.type.endswith("_identifier")


def _follow_field(node, fields: tuple[str, ...]):
    """Follow a field (or chain of them) until it lands on a name token."""
    current, hops = node, 0
    while hops < 6:
        found = None
        for name in fields:
            found = current.child_by_field_name(name)
            if found is not None:
                break
        if found is None:
            return current if current is not node else None
        if _is_name(found) or not found.child_count:
            return found
        current, hops = found, hops + 1
    return None


def _search_name(node, depth: int, spec: Spec):
    """Breadth-limited search for the first name token that is not part of a value."""
    for index, child in enumerate(node.children):
        if _is_name(child):
            return child
        if child.type in spec.body_fields or not child.child_count:
            continue
        if node.field_name_for_child(index) in SKIP_NAME_FIELDS:
            continue
        if depth > 0:
            found = _search_name(child, depth - 1, spec)
            if found is not None:
                return found
    return None


def _clean(text: str, strip: str = "") -> str:
    name = " ".join(text.split()).lstrip("#$").strip("\"'")
    if strip:
        name = name.lstrip(strip).strip()
    return name[:60].strip()


def _name_of(node, spec: Spec) -> str:
    found = _follow_field(node, spec.name_fields)
    if found is not None and not (_is_name(found) or found.type in QUALIFIED_TYPES):
        # C's declarator chain ends on `int (*fn)(void)`-shaped nodes: look inside for the
        # declared name before giving up on the node's text.
        found = _search_name(found, spec.name_depth, spec)
    elif found is None:
        found = _search_name(node, spec.name_depth, spec)
    if found is None or not (_is_name(found) or found.type in QUALIFIED_TYPES):
        return ""
    return _clean(found.text.decode("utf-8", "replace"), spec.strip_name)


def _name_from(node, spec: Spec) -> str:
    """Some items only have a name inside one kind of child (`section` -> `atx_heading`)."""
    stack = [(node, 0)]
    while stack:
        current, depth = stack.pop(0)
        for child in current.children:
            if child.type in spec.name_from:
                found = _field(child, spec.name_fields) or child
                return _clean(found.text.decode("utf-8", "replace"), spec.strip_name)
            if depth < 2:
                stack.append((child, depth + 1))
    return ""


def _qualify(name: str, node, spec: Spec) -> str:
    """Prefix Go receiver types (`func (s *Server) Handle` -> `Server.Handle`) and Rust
    trait impls (`impl Display for Point` -> `Display for Point`)."""
    if spec.receiver_fields:
        receiver = _field(node, spec.receiver_fields)
        if receiver is not None:
            words = receiver.text.decode("utf-8", "replace").replace("*", " ").split()
            words = [word.strip("(),[]") for word in words if word.strip("(),[]")]
            if words:
                return f"{words[-1]}.{name}"[:60]
    if spec.for_fields and node.type == "impl_item":
        outer = _field(node, spec.for_fields)
        if outer is not None:
            trait = _clean(outer.text.decode("utf-8", "replace"))
            if trait:
                return f"{trait} for {name}"
    return name


def _kind_of(node, kind: str, spec: Spec, in_type: bool = False) -> str:
    if in_type:
        kind = spec.member_kind.get(kind, kind)
    for word, refined in spec.kind_of:
        if word.encode() in node.text.split(b"\n", 1)[0]:
            return refined
    for child_type, refined in spec.child_kind if kind in ("field", "typedef") else ():
        if any(desc.type == child_type for desc in node.children) or any(
            desc.type == child_type for child in node.children for desc in child.children
        ):
            return refined
    return kind


def _body_of(node, spec: Spec):
    body = _field(node, spec.body_fields)
    if body is not None:
        return body
    for value in _values_of(node, spec):
        if value.type in FUNCTION_TYPES:
            return _field(value, spec.body_fields) or value
        if value.type in spec.body_fields:
            return value
    return None


VAR_KINDS = frozenset({"const", "var", "val"})
TYPE_KINDS = frozenset(
    {"class", "struct", "interface", "trait", "object", "record", "enum", "@interface"}
)
CALLABLE_KINDS = frozenset(
    {
        "def",
        "function",
        "method",
        "fn",
        "func",
        "fun",
        "ctor",
        "init",
        "deinit",
        "subscript",
        "suite",
        "test",
    }
)


def _function_valued(node, spec: Spec) -> bool:
    return any(value.type in FUNCTION_TYPES for value in _values_of(node, spec))


def _values_of(node, spec: Spec):
    values = []
    for outer in ("value",):
        found = node.child_by_field_name(outer)
        if found is not None:
            values.append(found)
    for child in node.children:
        if child.type in spec.value_types:
            found = child.child_by_field_name("value")
            values.append(found if found is not None else child)
    return values


def _decoration(line: str) -> bool:
    """Comment or attribute lines that belong to an item's span but not to its header."""
    stripped = line.lstrip()
    return stripped.startswith(("//", "/*", "*", "*/", "#[", "@", "[", "///"))


def _signature(source: bytes, node, body, name: str = "") -> str:
    """The header of the item: everything before the body, on one line."""
    end_byte = body.start_byte if body is not None else node.end_byte
    lines = source[node.start_byte : end_byte].decode("utf-8", "replace").splitlines()
    while lines and _decoration(lines[0]):
        lines.pop(0)  # a doc comment or attribute rides in the item's span, not in its signature
    text = " ".join(" ".join(lines).split())
    if body is None:
        # no body field: the header is what comes before the initializer, `{`, or `;`
        for stop in ("=", "{", ";"):
            at = text.find(stop)
            if at > 0:
                text = text[:at]
                break
    if name and name not in text:  # the body started before the name (`typedef struct x`)
        text = " ".join(node.text.split(b"\n", 1)[0].decode("utf-8", "replace").split())
    text = re.sub(r":\s*#.*$", ":", text)
    text = text.rstrip("{:(")
    return text[:MAX_SIGNATURE].strip()


# -- fallback: ast for Python, indentation for the rest ---------------------------------


def _fallback(text: str, path: str, spec: Spec, total: int) -> Skeleton:
    if spec.language == "python":
        return Skeleton(
            path,
            "python",
            total,
            _python_ast(text, path) or _outline(text, "python"),
            engine="ast",
            full_tokens=estimate_tokens(text),
        )
    return Skeleton(
        path,
        spec.language,
        total,
        _outline(text, spec.language),
        engine="outline",
        full_tokens=estimate_tokens(text),
    )


def _python_ast(text: str, path: str = "<text>") -> list[Item] | None:
    """Items from the real parser; None when the file does not parse."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    lines = text.splitlines()

    def visit(body: list[ast.stmt], scope: str = "module") -> list[Item]:
        items: list[Item] = []
        for node in body:
            if isinstance(node, ast.ClassDef):
                items.append(
                    Item(
                        "class",
                        node.name,
                        node.lineno,
                        node.end_lineno or node.lineno,
                        _header(
                            lines, node.lineno, node.body[0].lineno if node.body else node.lineno
                        ),
                        visit(node.body, "class"),
                    )
                )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                header_line = node.lineno - len(node.decorator_list)
                items.append(
                    Item(
                        "def",
                        node.name,
                        header_line,
                        node.end_lineno or node.lineno,
                        _header(
                            lines, node.lineno, node.body[0].lineno if node.body else node.lineno
                        ),
                        visit(node.body, "function"),
                    )
                )
            elif scope != "function":
                items.extend(_assigned(node, lines, scope))
        return items

    return visit(tree.body)


def _assigned(node: ast.stmt, lines: list[str], scope: str) -> list[Item]:
    """Module constants and annotated class attributes are part of a file's shape: an agent
    looking for `DEFAULT_TOOLS` or a model field needs their line, not the whole file."""
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
        targets = [node.target]
    else:
        return []
    if scope == "class" and not isinstance(node, ast.AnnAssign):
        return []  # a bare class-level assignment is usually plumbing, not an interface
    items = []
    for target in targets:
        if not isinstance(target, ast.Name) or target.id.startswith("__"):
            continue
        summary = " ".join(
            " ".join(lines[node.lineno - 1 : node.end_lineno or node.lineno]).split()
        )
        items.append(
            Item(
                "var",
                target.id,
                node.lineno,
                node.end_lineno or node.lineno,
                summary[:MAX_SIGNATURE],
            )
        )
    return items


def _header(lines: list[str], start: int, body_start: int) -> str:
    text = " ".join(" ".join(lines[start - 1 : max(start, body_start - 1)]).split())
    return text.rstrip("{:(")[:MAX_SIGNATURE]


OUTLINE_PATTERNS: dict[str, list[tuple[re.Pattern[str], str]]] = {
    "python": [(re.compile(r"^(\s*)(class|def)\s+(\w+)"), "def")],
    "markdown": [(re.compile(r"^(#+)\s+(.+)$"), "heading")],
    "java": [
        (re.compile(r"^(\s*)(?:[\w@]+\s+)*(?:class|interface|enum|record)\s+(\w+)"), "class")
    ],
    "kotlin": [(re.compile(r"^(\s*)(?:[\w@]+\s+)*(?:class|interface|object)\s+(\w+)"), "class")],
    "csharp": [
        (re.compile(r"^(\s*)(?:[\w@]+\s+)*(?:class|interface|struct|record)\s+(\w+)"), "class")
    ],
    "ruby": [
        (re.compile(r"^(\s*)(?:class|module)\s+([\w:]+)"), "class"),
        (re.compile(r"^(\s*)def\s+(?:self\.)?(\w+[?!=]?)"), "def"),
    ],
    "php": [
        (re.compile(r"^(\s*)(?:\w+\s+)*(?:class|interface|trait|enum)\s+(\w+)"), "class"),
        (re.compile(r"^(\s*)(?:[\w]+\s+)*function\s+(\w+)"), "function"),
    ],
    "c": [
        (re.compile(r"^(\s*)(?:struct|union|enum)\s+(\w+)\s*\{"), "struct"),
        (re.compile(r"^(?:[A-Za-z_]\w*[\s*]+)+[*\s]*([A-Za-z_]\w*)\s*\([^;]*\)\s*\{"), "fn"),
    ],
    "javascript": [
        (re.compile(r"^(\s*)(class)\s+(\w+)"), "class"),
        (re.compile(r"^(\s*)(?:async\s+)?function\s+(\w+)"), "function"),
        (re.compile(r"^(\s*)(?:export\s+)?(?:const|let)\s+(\w+)\s*="), "const"),
        (
            re.compile(
                r"^(\s*)(?!(?:if|for|while|switch|catch|return|new|function|class)\b)"
                r"(?:async\s+)?([a-zA-Z_$][\w$]*)\s*\([^)]*\)\s*\{"
            ),
            "method",
        ),
    ],
    "rust": [(re.compile(r"^(\s*)(?:pub\s+)?(fn|struct|enum|impl|trait|mod)\s+(\w+)"), "fn")],
    "go": [(re.compile(r"^(\s*)func\s+(?:\([^)]*\)\s*)?(\w+)"), "func")],
    "bash": [(re.compile(r"^(\s*)(\w+)\s*\(\)\s*\{"), "function")],
}


def _outline(text: str, language: str) -> list[Item]:
    """A line-based outline for when no grammar can parse the file."""
    patterns = OUTLINE_PATTERNS.get(language) or OUTLINE_PATTERNS["javascript"]
    lines = text.splitlines()
    found: list[tuple[int, Item]] = []
    for number, line in enumerate(lines, 1):
        for pattern, kind in patterns:
            match = pattern.match(line)
            if match:
                name = match.group(match.lastindex or 1)
                indent = len(match.group(1))
                if language == "python":
                    kind = match.group(2)
                found.append(
                    (indent, Item(kind, name, number, number, line.strip()[:MAX_SIGNATURE]))
                )
                break
    # close each item at the line before the next item at the same or lower indent
    items: list[Item] = []
    stack: list[tuple[int, Item]] = []
    for indent, item in found:
        item.end = len(lines)
        while stack and stack[-1][0] >= indent:
            parent = stack.pop()[1]
            parent.end = item.start - 1
        (stack[-1][1].children if stack else items).append(item)
        stack.append((indent, item))
    return items


def index_file(path: str | Path) -> Skeleton:
    target = Path(path)
    text = target.read_text(encoding="utf-8", errors="replace")
    return index_source(text, str(path))


def estimate_tokens(text: str) -> int:
    return max(1, len(text.encode("utf-8")) // 4)
