"""CSS selectors: compounds, pseudo-classes, specificity, and the stylesheet."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .model import _Node, _Overrides
from .properties import (
    _COMMENT_RE,
    _RULE_RE,
    _declarations,
    _overrides_from,
    _resolve,
    _strip_at_rules,
)


def _element_siblings(node: _Node) -> list[_Node]:
    """Element siblings of ``node`` (itself included), in document order."""
    if node.parent is None:
        return [node]
    siblings = [child for child in node.parent.children if child.tag is not None]
    return siblings if any(sibling is node for sibling in siblings) else [node]


def _previous_element_siblings(node: _Node) -> list[_Node]:
    siblings = _element_siblings(node)
    for index, sibling in enumerate(siblings):
        if sibling is node:
            return list(reversed(siblings[:index]))
    return []


def _sibling_index(node: _Node, *, same_type: bool = False) -> tuple[int, int]:
    """1-based ``(index, count)`` among element (or same-tag) siblings."""
    siblings = _element_siblings(node)
    name = getattr(node, "tag", None)
    group = [s for s in siblings if not same_type or s.tag == name]
    for index, sibling in enumerate(group):
        if sibling is node:
            return index + 1, len(group)
    return 1, len(group)


def _nth_matches(index: int, expr: str) -> bool:
    """CSS ``An+B`` micro-syntax (``odd``/``even``/integer/``2n+1``/``-n+3``)."""
    text = re.sub(r"\s+", "", expr.strip().lower())
    if text == "odd":
        a, b = 2, 1
    elif text == "even":
        a, b = 2, 0
    elif re.fullmatch(r"[+-]?\d+", text):
        return index == int(text)
    else:
        match = re.fullmatch(r"([+-]?\d*)n(?:([+-]\d+))?", text)
        if match is None:
            return False
        coeff = match.group(1)
        a = 1 if coeff in ("", "+") else -1 if coeff == "-" else int(coeff)
        b = int(match.group(2)) if match.group(2) else 0
    if a == 0:
        return index == b
    diff = index - b
    return diff % a == 0 and diff // a >= 0


def _split_commas(text: str) -> list[str]:
    """Split a selector list on top-level commas (paren depth 0)."""
    out: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf))
    return [part.strip() for part in out if part.strip()]


def _match_pseudo(name: str, arg: str, node: _Node) -> bool:
    """One pseudo-class against one element. Dynamic ones never match statically."""
    if name == "root":
        return node.parent is None or node.parent.tag == "root"
    if name == "empty":
        return not any(child.tag is not None or child.text.strip() for child in node.children)
    if name in ("first-child", "last-child", "only-child", "nth-child", "nth-last-child"):
        index, count = _sibling_index(node)
        if name == "first-child":
            return index == 1
        if name == "last-child":
            return index == count
        if name == "only-child":
            return count == 1
        if name == "nth-child":
            return _nth_matches(index, arg)
        return _nth_matches(count - index + 1, arg)
    if name in (
        "first-of-type",
        "last-of-type",
        "only-of-type",
        "nth-of-type",
        "nth-last-of-type",
    ):
        index, count = _sibling_index(node, same_type=True)
        if name == "first-of-type":
            return index == 1
        if name == "last-of-type":
            return index == count
        if name == "only-of-type":
            return count == 1
        if name == "nth-of-type":
            return _nth_matches(index, arg)
        return _nth_matches(count - index + 1, arg)
    if name in ("link", "visited", "any-link"):
        # A static fragment cannot tell visited from unvisited; both are links.
        return node.tag == "a" and "href" in node.attrs
    if name == "disabled":
        return "disabled" in node.attrs
    if name in ("enabled", "optional"):
        form_tags = ("input", "button", "select", "textarea", "option", "a")
        if node.tag not in form_tags:
            return False
        if name == "enabled":
            return "disabled" not in node.attrs
        return "required" not in node.attrs
    if name == "required":
        return "required" in node.attrs
    if name == "checked":
        return "checked" in node.attrs or "selected" in node.attrs
    if name in ("read-only", "readonly"):
        return "readonly" in node.attrs
    if name == "read-write":
        return node.tag in ("input", "textarea") and "readonly" not in node.attrs
    if name in ("not", "is", "where"):
        selectors = [
            parsed
            for piece in _split_commas(arg)
            if (parsed := _parse_selector(piece)) is not None
        ]
        hit = any(selector.matches(node) for selector in selectors)
        return not hit if name == "not" else hit
    if name == "has":
        body = arg.strip()
        immediate = body.startswith(">")
        if immediate:
            body = body[1:].strip()
        inner = _parse_selector(body)
        if inner is None:
            return False
        if immediate:
            candidates = [child for child in node.children if child.tag is not None]
        else:
            candidates = []

            def collect(current: _Node) -> None:
                for child in current.children:
                    if child.tag is not None:
                        candidates.append(child)
                        collect(child)

            collect(node)
        return any(inner.matches(candidate) for candidate in candidates)
    if name == "focus":
        return bool(node.attrs.get("focus"))
    # :hover/:active/:target/:lang(...) and anything unrecognised:
    # parsed (so its rule is harmless) but never true of a static render.
    return False


@dataclass(frozen=True)
class _Pseudo:
    name: str
    arg: str = ""


@dataclass(frozen=True)
class _Part:
    tag: str = ""
    ident: str = ""
    classes: frozenset[str] = frozenset()
    pseudos: tuple[_Pseudo, ...] = ()
    attrs: tuple[str, ...] = ()

    @property
    def specificity(self) -> int:
        score = (
            (100 if self.ident else 0)
            + 10 * len(self.classes)
            + 10 * len(self.attrs)
            + (1 if self.tag else 0)
        )
        for pseudo in self.pseudos:
            if pseudo.name == "where":
                continue
            if pseudo.name in ("not", "is", "has"):
                inner = [
                    parsed.specificity
                    for piece in _split_commas(pseudo.arg)
                    if (parsed := _parse_selector(piece.lstrip("> "))) is not None
                ]
                score += max(inner, default=10)
            else:
                score += 10
        return score

    def matches(self, node: _Node) -> bool:
        if node.tag is None:
            return False
        if self.tag and self.tag != node.tag:
            types = set(node.attrs.get("types", "").split())
            if self.tag not in types:
                return False
        if self.ident and node.attrs.get("id", "") != self.ident:
            return False
        classes = set(node.attrs.get("class", "").split())
        if self.classes and not self.classes <= classes:
            return False
        return all(_match_attr(condition, node) for condition in self.attrs) and all(
            _match_pseudo(pseudo.name, pseudo.arg, node) for pseudo in self.pseudos
        )


@dataclass(frozen=True)
class _Selector:
    parts: tuple[_Part, ...]
    specificity: int
    combinators: tuple[str, ...] = ()  # between parts: " " descendant, ">" child, "+"/"~" sibling
    pseudo_element: str = ""

    def matches(self, node: _Node) -> bool:
        if not self.parts:
            return False

        def rec(index: int, current: _Node | None) -> bool:
            if current is None or not self.parts[index].matches(current):
                return False
            if index == 0:
                return True
            combinator = self.combinators[index - 1] if index - 1 < len(self.combinators) else " "
            if combinator == ">":
                return rec(index - 1, current.parent)
            if combinator == "+":
                previous = _previous_element_siblings(current)
                return rec(index - 1, previous[0] if previous else None)
            if combinator == "~":
                return any(
                    rec(index - 1, previous) for previous in _previous_element_siblings(current)
                )
            ancestor = current.parent
            while ancestor is not None:
                if rec(index - 1, ancestor):
                    return True
                ancestor = ancestor.parent
            return False

        return rec(len(self.parts) - 1, node)


_COMPOUND_TOKEN_RE = re.compile(
    r"::[a-zA-Z-]+|:[a-zA-Z-]+(?:\((?:[^()]|\([^()]*\))*\))?"
    r"|\[[^\]]*\][.#]?[\w-]*|[.#][\w-]+|\*|[a-zA-Z][\w-]*"
)
_ATTR_RE = re.compile(
    r"""^\s*([\w:-]+)\s*(?:([~|^$*]?=)\s*(?:"([^"]*)"|'([^']*)'|([^\s\]]+))(?:\s+([iIsS]))?)?\s*$"""
)


def _match_attr(condition: str, node: _Node) -> bool:
    match = _ATTR_RE.match(condition)
    if match is None:
        return False
    name = match.group(1).lower()
    op = match.group(2) or ""
    if name not in node.attrs:
        return False
    if not op:
        return True
    value = match.group(3)
    if value is None:
        value = match.group(4)
    if value is None:
        value = match.group(5) or ""
    if match.group(6) and match.group(6).lower() == "i":
        value = value.lower()
        actual = node.attrs[name].lower()
    else:
        actual = node.attrs[name]
    if op == "=":
        return actual == value
    if op == "~=":
        return value in actual.split()
    if op == "|=":
        return actual == value or actual.startswith(value + "-")
    if op == "^=":
        return bool(value) and actual.startswith(value)
    if op == "$=":
        return bool(value) and actual.endswith(value)
    if op == "*=":
        return bool(value) and value in actual
    return False


def _parse_compound(text: str) -> _Part:
    tag, ident, classes, pseudos, attrs = "", "", set(), [], []
    for match in _COMPOUND_TOKEN_RE.finditer(text):
        piece = match.group(0)
        if piece == "*":
            continue
        if piece.startswith("::"):
            continue  # pseudo-elements are lifted onto the whole selector
        if piece.startswith(":"):
            body = piece[1:]
            if "(" in body:
                name, _, rest = body.partition("(")
                pseudos.append(
                    _Pseudo(name.strip().lower(), rest[:-1] if rest.endswith(")") else rest)
                )
            else:
                pseudos.append(_Pseudo(body.strip().lower()))
        elif piece.startswith("["):
            end = piece.find("]")
            attrs.append(piece[1:end].strip())
            rest = piece[end + 1 :]
            for tail in re.finditer(r"[.#][\w-]+", rest):
                token = tail.group(0)
                if token.startswith("#"):
                    ident = token[1:]
                else:
                    classes.add(token[1:])
        elif piece.startswith("#"):
            ident = piece[1:]
        elif piece.startswith("."):
            classes.add(piece[1:])
        else:
            tag = piece.lower()
    return _Part(tag, ident, frozenset(classes), tuple(pseudos), tuple(attrs))


def _combinators(text: str) -> tuple[list[str], list[str]]:
    """Split a selector into compound texts and the combinators between them."""
    parts: list[str] = []
    combinators: list[str] = []
    buf: list[str] = []
    depth = 0
    bracket = 0
    pending: str | None = None

    def flush() -> None:
        nonlocal pending
        token = "".join(buf).strip()
        buf.clear()
        if not token:
            return
        if parts:
            combinators.append(pending or " ")
        parts.append(token)
        pending = None

    for ch in text:
        if ch == "(":
            depth += 1
            buf.append(ch)
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
            continue
        if ch == "[":
            bracket += 1
            buf.append(ch)
            continue
        if ch == "]":
            bracket = max(0, bracket - 1)
            buf.append(ch)
            continue
        if depth == 0 and bracket == 0 and ch in ">+~":
            flush()
            pending = ch
            continue
        if depth == 0 and bracket == 0 and ch.isspace():
            flush()
            if pending is None and parts:
                pending = " "
            continue
        buf.append(ch)
    flush()
    return parts, combinators


_PSEUDO_ELEMENT_RE = re.compile(r"::([a-zA-Z-]+)\s*$")


def _parse_selector(text: str) -> _Selector | None:
    text = text.strip()
    if not text or text.startswith("@"):
        return None
    pseudo_element = ""
    match = _PSEUDO_ELEMENT_RE.search(text)
    if match is not None:
        pseudo_element = match.group(1).lower()
        text = text[: match.start()].strip()
        if not text:
            text = "*"
    part_texts, combinators = _combinators(text)
    if not part_texts:
        return None
    parts = tuple(_parse_compound(token) for token in part_texts)
    specificity = sum(part.specificity for part in parts) + (1 if pseudo_element else 0)
    return _Selector(parts, specificity, tuple(combinators), pseudo_element)


class _Stylesheet:
    """Minimal CSS: selectors, specificity, ``!important`` and variables."""

    def __init__(
        self, css: str = "", cols: int = 80, variables: dict[str, str] | None = None
    ) -> None:
        self._cols = cols
        self.variables: dict[str, str] = dict(variables or {})
        self.rules: list[tuple[_Selector, int, _Overrides, _Overrides, str]] = []
        self._parse(css)

    def _parse(self, css: str) -> None:
        parsed: list[tuple[str, dict[str, tuple[str, bool]]]] = []
        for match in _RULE_RE.finditer(_strip_at_rules(_COMMENT_RE.sub("", css))):
            parsed.append((match.group(1), _declarations(match.group(2))))
        for _, declarations in parsed:
            for prop, (value, _) in declarations.items():
                if prop.startswith("--"):
                    self.variables[prop] = value
        for order, (selector_text, declarations) in enumerate(parsed):
            normal, important = _overrides_from(declarations, self.variables, cols=self._cols)
            for raw in _split_commas(selector_text):
                selector = _parse_selector(raw)
                if selector is None:
                    continue
                pseudo = selector.pseudo_element
                if pseudo:
                    # ::before/::after rules keep their `content` (parked in
                    # the `before` field until pseudo_for routes
                    # it by target); other pseudo-elements are inert here.
                    self.rules.append((selector, order, normal, important, pseudo))
                else:
                    # `content` on a plain element does nothing in CSS.
                    self.rules.append(
                        (
                            selector,
                            order,
                            replace(normal, before=None, after=None),
                            replace(important, before=None, after=None),
                            pseudo,
                        )
                    )

    def _merged_for(self, node: _Node, pseudo_values: set[str]) -> tuple[_Overrides, _Overrides]:
        normal: list[tuple[int, int, _Overrides]] = []
        important: list[tuple[int, int, _Overrides]] = []
        for selector, order, ordinary, urgent, pseudo in self.rules:
            if pseudo not in pseudo_values or not selector.matches(node):
                continue
            if ordinary.any():
                normal.append((selector.specificity, order, ordinary))
            if urgent.any():
                important.append((selector.specificity, order, urgent))
        merged = _Overrides()
        for _, _, overrides in sorted(normal, key=lambda rule: (rule[0], rule[1])):
            merged = merged.merge(overrides)
        urgent_merged = _Overrides()
        for _, _, overrides in sorted(important, key=lambda rule: (rule[0], rule[1])):
            urgent_merged = urgent_merged.merge(overrides)
        return merged, urgent_merged

    def overrides_for(self, node: _Node) -> tuple[_Overrides, _Overrides]:
        return self._merged_for(node, {""})

    def pseudo_for(self, node: _Node) -> _Overrides:
        """``::before``/``::after`` content for ``node`` as before/after fields."""
        contents: dict[str, str] = {}
        for target in ("before", "after"):
            normal, important = self._merged_for(node, {target})
            contents[target] = normal.merge(important).before or ""
        return _Overrides(before=contents["before"], after=contents["after"])

    def declarations(self, text: str) -> tuple[_Overrides, _Overrides]:
        declarations = _declarations(text)
        local = dict(self.variables)
        for prop, (value, _) in declarations.items():
            if prop.startswith("--"):
                local[prop] = _resolve(value, local)
        normal, important = _overrides_from(declarations, local, cols=self._cols)
        # An inline style cannot target a pseudo-element.
        return (
            replace(normal, before=None, after=None),
            replace(important, before=None, after=None),
        )
