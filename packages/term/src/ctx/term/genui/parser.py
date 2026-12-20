"""Tokenizing and parsing genui source text into a definition graph.

Nothing here evaluates or paints. :func:`_parse_program` turns a source
buffer into a ``_Program`` (``name -> expression node``), skipping the
half-written lines a stream starts with so the UI can paint from the first
chunk; :class:`_TailLine` keeps the tokenizer state for the one line that is
still growing, so a chunk only re-scans what is new."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: One alternation, no capture groups: the scanner below is on the hot path of
#: every newly arrived line, and named groups cost about twice as much per
#: match as classifying the matched text afterwards. Order matters -- strings
#: before numbers, two-character operators before single ones.
_TOKEN_RE = re.compile(
    r'"(?:\\.|[^"\\])*"'
    r"|'(?:\\.|[^'\\])*'"
    r"|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
    r"|\.\d+"
    r"|\$[A-Za-z_]\w*"
    r"|@[A-Za-z_]\w*"
    r"|[A-Za-z_]\w*"
    r"|==|!=|>=|<=|&&|\|\|"
    r"|[()\[\]{},:?.+\-*/%<>=!]"
    r"|\s+"
)


class _Tok:
    __slots__ = ("kind", "pos", "text")

    def __init__(self, kind: str, text: str, pos: int = -1) -> None:
        self.kind = kind
        self.text = text
        #: Column of the token in the statement's expression, for parse errors.
        self.pos = pos


def _tok_kind(text: str) -> str:
    first = text[0]
    if first in "\"'":
        return "string"
    if first == "$":
        return "var"
    if first == "@":
        return "func"
    if first.isdigit() or (first == "." and len(text) > 1):
        return "number"
    if first.isalpha() or first == "_":
        return "ident"
    return "ws" if text.isspace() else "op"


def _scan_error(line: str, pos: int) -> ValueError:
    """The error for the first character the scanner cannot take.

    A quote that never closes is the normal state of a string between two
    stream frames, so it gets its own message instead of reading as junk.
    """
    if line[pos] in "\"'":
        return ValueError(f"unterminated string at column {pos}")
    return ValueError(f"bad character {line[pos]!r} at column {pos}")


def _tokenize(line: str) -> list[_Tok]:
    tokens: list[_Tok] = []
    pos = 0
    for match in _TOKEN_RE.finditer(line):
        if match.start() != pos:
            raise _scan_error(line, pos)
        pos = match.end()
        text = match.group()
        kind = _tok_kind(text)
        if kind == "ws":
            continue
        tokens.append(_Tok(kind, text, match.start()))
    if pos < len(line):
        raise _scan_error(line, pos)
    return tokens


def _unquote(raw: str) -> str:
    body = raw[1:-1]
    return (
        body.replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace("\\r", "\r")
        .replace('\\"', '"')
        .replace("\\'", "'")
        .replace("\\\\", "\\")
    )


class _Parser:
    """Recursive-descent parser for one assignment line's expression."""

    def __init__(self, tokens: list[_Tok], offset: int = 0) -> None:
        self._tokens = tokens
        self._pos = 0
        #: Column of the first token within the assignment line, so an error
        #: points at where the reader can see it.
        self._offset = offset

    def _where(self, tok: _Tok | None = None) -> str:
        """``" at column 12"`` for a token, empty at the end of a statement."""
        tok = tok if tok is not None else self.peek()
        if tok is None or tok.pos < 0:
            return ""
        return f" at column {self._offset + tok.pos}"

    def peek(self) -> _Tok | None:
        return self._tokens[self._pos] if self._pos < len(self._tokens) else None

    def next(self) -> _Tok:
        tok = self.peek()
        if tok is None:
            raise ValueError("unexpected end of statement")
        self._pos += 1
        return tok

    def accept(self, text: str) -> bool:
        tok = self.peek()
        if tok is not None and tok.text == text:
            self._pos += 1
            return True
        return False

    def expect(self, text: str) -> None:
        if not self.accept(text):
            raise ValueError(f"expected {text!r}{self._where()}")

    def at_end(self) -> bool:
        return self._pos >= len(self._tokens)

    def parse_expr(self) -> tuple:
        node = self._parse_or()
        if self.accept("?"):
            yes = self.parse_expr()
            self.expect(":")
            no = self.parse_expr()
            return ("tern", node, yes, no)
        return node

    def _parse_or(self) -> tuple:
        node = self._parse_and()
        while self.accept("||"):
            node = ("bin", "||", node, self._parse_and())
        return node

    def _parse_and(self) -> tuple:
        node = self._parse_cmp()
        while self.accept("&&"):
            node = ("bin", "&&", node, self._parse_cmp())
        return node

    def _parse_cmp(self) -> tuple:
        node = self._parse_add()
        while True:
            tok = self.peek()
            if tok is not None and tok.text in ("==", "!=", ">=", "<=", ">", "<"):
                self._pos += 1
                node = ("bin", tok.text, node, self._parse_add())
            else:
                return node

    def _parse_add(self) -> tuple:
        node = self._parse_mul()
        while True:
            tok = self.peek()
            if tok is not None and tok.text in ("+", "-"):
                self._pos += 1
                node = ("bin", tok.text, node, self._parse_mul())
            else:
                return node

    def _parse_mul(self) -> tuple:
        node = self._parse_unary()
        while True:
            tok = self.peek()
            if tok is not None and tok.text in ("*", "/", "%"):
                self._pos += 1
                node = ("bin", tok.text, node, self._parse_unary())
            else:
                return node

    def _parse_unary(self) -> tuple:
        tok = self.peek()
        if tok is not None and tok.text == "!":
            self._pos += 1
            return ("un", "!", self._parse_unary())
        if tok is not None and tok.text == "-":
            self._pos += 1
            return ("un", "-", self._parse_unary())
        return self._parse_postfix()

    def _parse_postfix(self) -> tuple:
        node = self._parse_primary()
        while True:
            if self.accept("."):
                name = self.next()
                if name.kind != "ident":
                    raise ValueError(f"expected field name after '.'{self._where(name)}")
                node = ("get", node, name.text)
            elif self.accept("["):
                index = self.parse_expr()
                self.expect("]")
                node = ("index", node, index)
            else:
                return node

    def _parse_args(self) -> list[tuple]:
        args: list[tuple] = []
        if self.accept(")"):
            return args
        while True:
            tok = self.peek()
            nxt = self._tokens[self._pos + 1] if self._pos + 1 < len(self._tokens) else None
            if tok is not None and tok.kind == "ident" and nxt is not None and nxt.text == ":":
                # Named argument: ``name: expression``. A ternary always has a
                # ``?`` before its ``:``, so ``ident :`` is unambiguous.
                self._pos += 2
                args.append(("named", tok.text, self.parse_expr()))
            else:
                args.append(self.parse_expr())
            if self.accept(")"):
                return args
            self.expect(",")
            if self.accept(")"):
                return args  # a single trailing comma: what a formatter writes

    def _parse_primary(self) -> tuple:
        tok = self.next()
        if tok.kind == "string":
            return ("lit", _unquote(tok.text))
        if tok.kind == "number":
            return ("lit", float(tok.text) if any(c in tok.text for c in ".eE") else int(tok.text))
        if tok.kind == "var":
            return ("var", tok.text[1:])
        if tok.kind == "func":
            self.expect("(")
            return ("func", tok.text[1:], self._parse_args())
        if tok.kind == "ident":
            if tok.text == "true":
                return ("lit", True)
            if tok.text == "false":
                return ("lit", False)
            if tok.text == "null":
                return ("lit", None)
            if self.accept("("):
                return ("comp", tok.text, self._parse_args())
            return ("ref", tok.text)
        if tok.text == "(":
            node = self.parse_expr()
            self.expect(")")
            return node
        if tok.text == "[":
            items: list[tuple] = []
            if self.accept("]"):
                return ("arr", items)
            while True:
                items.append(self.parse_expr())
                if self.accept("]"):
                    return ("arr", items)
                self.expect(",")
                if self.accept("]"):
                    return ("arr", items)  # a single trailing comma
        if tok.text == "{":
            pairs: list[tuple[str, tuple]] = []
            if self.accept("}"):
                return ("obj", pairs)
            while True:
                key = self.next()
                if key.kind == "string":
                    name = _unquote(key.text)
                elif key.kind == "ident":
                    name = key.text
                else:
                    raise ValueError(f"expected object key{self._where(key)}")
                self.expect(":")
                pairs.append((name, self.parse_expr()))
                if self.accept("}"):
                    return ("obj", pairs)
                self.expect(",")
                if self.accept("}"):
                    return ("obj", pairs)  # a single trailing comma
        raise ValueError(f"unexpected {tok.text!r}{self._where(tok)}")


@dataclass
class _Program:
    defs: dict[str, tuple] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    #: (name, line) for every assignment that shadowed an earlier definition.
    duplicates: list[tuple[str, int]] = field(default_factory=list)


_ASSIGN_RE = re.compile(r"^\s*(\$?[A-Za-z_]\w*)\s*=\s*(.+)$", re.S)


#: Bound on the memo of parsed lines: a long stream would otherwise keep one
#: entry per intermediate prefix of every line that parsed on the way.
_LINE_CACHE_MAX = 512


def _balanced(tokens: list[_Tok]) -> bool:
    """Whether every bracket in the token run is closed.

    A single-line expression that still has an open ``(``/``[``/``{`` cannot
    parse, so the recursive-descent parser is skipped for it: while a long
    component definition streams in, that check is the difference between a
    few microseconds and re-parsing the half-written line on every chunk.
    """
    depth = 0
    for tok in tokens:
        if tok.kind != "op":
            continue
        text = tok.text
        if text in ("(", "[", "{"):
            depth += 1
        elif text in (")", "]", "}"):
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _parse_tokens(name: str, tokens: list[_Tok], offset: int = 0) -> tuple:
    if not _balanced(tokens):
        return ("err", "unexpected end of statement")
    try:
        parser = _Parser(tokens, offset)
        node = parser.parse_expr()
        if not parser.at_end():
            extra = parser.peek()
            raise ValueError(f"trailing tokens: {extra.text if extra else ''!r}")
    except (ValueError, IndexError) as exc:
        return ("err", str(exc))
    return ("ok", name, node)


def _strip_comment(line: str) -> str:
    """Drop a ``//`` comment outside string literals, keeping the rest."""
    quote = ""
    escaped = False
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == "/" and index + 1 < len(line) and line[index + 1] == "/":
            return line[:index]
        index += 1
    return line


def _parse_line(line: str) -> tuple:
    """Parse one assignment line into ``("skip")``, ``("err", msg)`` or
    ``("ok", name, node)``. Kept line-independent so a streaming host can
    cache results for the stable prefix and only re-parse the tail."""
    line = _strip_comment(line)
    stripped = line.strip()
    if not stripped or stripped.startswith("//"):
        return ("skip",)
    match = _ASSIGN_RE.match(line)
    if match is None:
        return ("err", f"not an assignment: {stripped[:40]!r}")
    try:
        tokens = _tokenize(match.group(2))
    except ValueError as exc:
        # Half-written strings and junk are per-statement: a host receiving
        # model output character by character sees the first on most frames,
        # and it must cost that statement, never the program.
        return ("err", str(exc))
    return _parse_tokens(match.group(1), tokens, match.start(2))


def _open_depth(text: str) -> int:
    """Bracket depth of *text*, ignoring brackets inside string literals."""
    depth = 0
    quote = ""
    escaped = False
    for char in text:
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
    return depth


@dataclass
class _TailLine:
    """Tokenizer state for the one line a stream is still growing.

    Chunks only ever extend that line, and re-tokenizing a 400-character
    component definition from its first character on every chunk is quadratic
    in the line length -- the biggest remaining cost of a fast stream. Every
    token but the last is final (the last one may still grow: ``IconB`` ->
    ``IconButton``), so the scan resumes at the last token's start instead of
    at column zero.
    """

    rhs: str = ""
    prefix: list[_Tok] = field(default_factory=list)
    resume: int = 0

    def parse(self, line: str) -> tuple:
        """Same contract as :func:`_parse_line`, reusing earlier tokens."""
        line = _strip_comment(line)
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            return ("skip",)
        match = _ASSIGN_RE.match(line)
        if match is None:
            return ("err", f"not an assignment: {stripped[:40]!r}")
        tokens, complete = self._scan(match.group(2))
        if not complete:
            # An unclosed string or a stray character: the line cannot parse
            # yet, and the scan stays where it stopped so the next chunk only
            # picks up what is new.
            return ("err", "unexpected end of statement")
        return _parse_tokens(match.group(1), tokens, match.start(2))

    def _scan(self, rhs: str) -> tuple[list[_Tok], bool]:
        if not rhs.startswith(self.rhs) or self.resume > len(rhs):
            self.prefix, self.resume = [], 0
        self.rhs = rhs
        tokens = list(self.prefix)
        pos = self.resume
        last_start = -1
        last_token: _Tok | None = None
        complete = True
        for match in _TOKEN_RE.finditer(rhs, pos):
            if match.start() != pos:
                complete = False
                break
            pos = match.end()
            text = match.group()
            kind = _tok_kind(text)
            if kind == "ws":
                continue
            last_start = match.start()
            last_token = _Tok(kind, text, match.start())
            tokens.append(last_token)
        else:
            complete = pos == len(rhs)
        if last_token is None:
            return tokens, complete
        # Hold the newest token back out of the stable prefix: a chunk may
        # still extend it, and it is re-scanned next time.
        tokens.pop()
        result = [*tokens, last_token]
        self.prefix = tokens
        if last_start >= 0:
            self.resume = last_start
        return result, complete


def _parse_program(
    source: str, line_cache: dict[str, tuple] | None = None, tail: _TailLine | None = None
) -> _Program:
    """Parse every complete assignment; incomplete lines are skipped.

    An expression may span several physical lines while a bracket is still
    open (models write long ``@Each`` and ``Col`` calls across lines); the
    joined statement is parsed as one assignment. During streaming the last
    statement is routinely half-written (an open string or bracket), so
    skipping it -- instead of failing the whole program -- is what makes the
    progressive reveal possible. ``errors`` records the skipped statements;
    it is empty exactly when the program is complete.

    ``line_cache`` (optional) maps a line's text to its :func:`_parse_line`
    result so an unchanged prefix is not re-tokenized on every stream chunk;
    only lines new since the last call are actually parsed. ``tail`` keeps the
    tokenizer state for the last, still-growing single-line statement (see
    :class:`_TailLine`).
    """
    program = _Program()
    seen: set[str] = set()
    lines = source.splitlines()
    total = len(lines)
    index = 0
    while index < total:
        line = _strip_comment(lines[index])
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            index += 1
            continue
        start_line = index + 1
        end_index = index
        logical = line
        while _open_depth(logical) > 0 and end_index + 1 < total:
            end_index += 1
            logical += "\n" + _strip_comment(lines[end_index])
        is_tail = end_index == total - 1
        if logical == line:
            result = line_cache.get(line) if line_cache is not None else None
            if result is None:
                result = tail.parse(line) if tail is not None and is_tail else _parse_line(line)
                # Only memoize settled outcomes; a half-written streaming tail
                # changes text every frame and would just pile up one entry per
                # prefix that happens to parse (`$years = 3`, `$years = 35`, ...).
                if line_cache is not None and result[0] != "err":
                    if len(line_cache) >= _LINE_CACHE_MAX:
                        line_cache.clear()
                    line_cache[line] = result
        else:
            result = _parse_line(logical)
        index = end_index + 1
        kind = result[0]
        if kind == "skip":
            continue
        if kind == "err":
            program.errors.append(f"line {start_line}: {result[1]}")
            continue
        name, node = result[1], result[2]
        key = name if not name.startswith("$") else "$" + name[1:]
        if key in seen:
            program.duplicates.append((key, start_line))
        program.defs[key] = node
        if key not in seen:
            seen.add(key)
            program.order.append(key)
    return program
