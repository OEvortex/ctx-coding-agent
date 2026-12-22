"""Text modules: ``re``, ``string``, ``textwrap``, ``unicodedata``, ``html`` and friends.

Monty ships CPython's own Python for the pure-text modules (``colorsys``, ``difflib``, ``fnmatch``,
``html``, ``keyword``, ``quopri``, ``shlex``, ``string``, ``textwrap``, ``this``), applying the
patches in ``reff/crates/monty/stdlib/patches/`` where the vendored file imports something the
sandbox lacks. Those host implementations are the same code the reference runs, so the facades here
expose exactly the names ``docs/limitations/`` says are importable and nothing else.

``re`` and ``unicodedata`` are the two the reference hand-writes, so both are rebuilt: ``re`` runs
the host engine over sandbox ``str``/``bytes`` but hands back ``Pattern`` and ``Match`` objects of
its own, which is what keeps ``re.md``'s documented surface (and nothing host-side) reachable.
``docs/limitations/re.md`` names the engine-level differences that survive, since the host engine
is not ``fancy-regex``.
"""

from __future__ import annotations

import colorsys
import difflib
import fnmatch
import html
import html.entities
import importlib
import keyword
import quopri
import re
import shlex
import string
import textwrap
import unicodedata
from typing import Any

from pymonty.rt.classes import SandboxClass, SandboxFunction, SandboxInstance
from pymonty.rt.stdlib._facade import SandboxModule, expose, fn, klass, module

# ---------------------------------------------------------------------------
# re
# ---------------------------------------------------------------------------

#: The flag bits ``docs/limitations/re.md`` supports, under CPython's values.
_IGNORECASE = 2
_MULTILINE = 8
_DOTALL = 16
_VERBOSE = 64
_ASCII = 256
_SUPPORTED_FLAGS = _IGNORECASE | _MULTILINE | _DOTALL | _VERBOSE | _ASCII

#: ``sys.maxsize``, the default ``endpos`` of the ``pos``/``endpos`` methods.
_MAXSIZE = 2**63 - 1

#: Attribute names on ``textwrap.TextWrapper`` that hold a compiled host pattern.
_TEXTWRAP_PATTERNS = ("wordsep_re", "wordsep_simple_re", "sentence_end_re")


class PatternError(ValueError):
    """``re.PatternError``, aliased as ``re.error``: an invalid pattern."""


class Pattern:
    """A compiled pattern: ``pattern`` and ``flags`` plus the methods ``re.md`` lists."""

    __slots__ = ("_compiled", "_flags", "_interp", "_meter", "_source")

    def __init__(
        self,
        compiled: Any,
        interp: Any,
        source: Any = None,
        flags: int | None = None,
        meter: Any = None,
    ) -> None:
        self._compiled = compiled
        self._interp = interp
        self._source = compiled.pattern if source is None else source
        self._flags = compiled.flags if flags is None else flags
        self._meter = meter

    # -- attributes
    @property
    def pattern(self) -> Any:
        return self._source

    @property
    def flags(self) -> int:
        return self._flags

    # -- identity
    def __repr__(self) -> str:
        return repr(self._compiled)

    def __eq__(self, other: Any) -> Any:
        if not isinstance(other, Pattern):
            return NotImplemented
        return (self.pattern, self.flags) == (other.pattern, other.flags)

    def __hash__(self) -> int:
        return hash((self.pattern, self.flags))

    # -- searching
    def search(self, string: Any, pos: Any = 0, endpos: Any = _MAXSIZE) -> Any:
        return self._find(string, pos, endpos, "search")

    def match(self, string: Any, pos: Any = 0, endpos: Any = _MAXSIZE) -> Any:
        return self._find(string, pos, endpos, "match")

    def fullmatch(self, string: Any, pos: Any = 0, endpos: Any = _MAXSIZE) -> Any:
        return self._find(string, pos, endpos, "fullmatch")

    def _find(self, string: Any, pos: Any, endpos: Any, how: str) -> Any:
        # CPython converts ``pos`` and ``endpos`` before it looks at the subject.
        start = _position(self._interp, pos)
        stop = _position(self._interp, endpos)
        subject = self._subject(string)
        span = _clamped(start, stop, len(subject))
        if span is None:
            return None
        begin, finish = span
        self._guard(subject, begin, finish, how)
        found = getattr(self._compiled, how)(subject, begin, finish)
        return None if found is None else Match(found, self, string)

    # -- scanning
    def findall(self, string: Any) -> Any:
        subject = self._subject(string)
        self._guard_scan(subject)
        return self._compiled.findall(subject)

    def finditer(self, string: Any) -> Any:
        subject = self._subject(string)
        self._guard_scan(subject)
        return [Match(found, self, string) for found in self._compiled.finditer(subject)]

    def split(self, string: Any, maxsplit: Any = 0) -> Any:
        subject = self._subject(string)
        limit = _count(self._interp, maxsplit)
        self._guard_scan(subject)
        return self._compiled.split(subject, limit)

    def sub(self, repl: Any, string: Any, count: Any = 0) -> Any:
        return self._substitute(repl, string, count)

    def _substitute(self, repl: Any, string: Any, count: Any) -> Any:
        limit = _count(self._interp, count)
        template = bytes(repl) if isinstance(repl, bytearray) else repl
        if isinstance(template, str | bytes):
            subject = self._subject(string)
            self._guard_scan(subject)
            return _host_call(self._compiled.sub, template, subject, limit)
        if not _is_callable(self._interp, template):
            raise TypeError(_need_bytes(self._interp, template))
        subject = self._subject(string)
        self._guard_scan(subject)
        empty = b"" if isinstance(self.pattern, bytes) else ""

        def replace(found: Any) -> Any:
            value = self._interp.call(template, (Match(found, self, string),), {}, None)
            return empty if value is None else value

        return _host_call(self._compiled.sub, replace, subject, limit)

    # -- the backtrack guard
    def _guard(self, subject: Any, start: int, stop: int, how: str) -> None:
        """Meter one search, for the patterns the reference's engine would backtrack on."""
        if self._meter is not None:
            self._meter.search(
                subject, start, stop, anchored=how != "search", whole=how == "fullmatch"
            )

    def _guard_scan(self, subject: Any) -> None:
        """Meter a whole ``findall``/``finditer``/``split``/``sub`` scan."""
        if self._meter is not None:
            self._meter.scan_all(subject)

    # -- coercion
    def _subject(self, string: Any) -> Any:
        """The subject bytes or text, checked against the pattern's own kind."""
        if isinstance(string, str):
            if isinstance(self._source, bytes):
                raise TypeError("cannot use a bytes pattern on a string-like object")
            return string
        if isinstance(string, bytes | bytearray):
            if not isinstance(self._source, bytes):
                raise TypeError("cannot use a string pattern on a bytes-like object")
            return bytes(string)
        raise TypeError(
            f"expected string or bytes-like object, got '{self._interp.type_name(string)}'"
        )


class Match:
    """One match: ``re`` and ``string`` plus the group accessors ``re.md`` documents."""

    __slots__ = ("_match", "_pattern", "_subject")

    def __init__(self, match: Any, pattern: Pattern, subject: Any) -> None:
        self._match = match
        self._pattern = pattern
        self._subject = subject

    @property
    def re(self) -> Pattern:
        return self._pattern

    @property
    def string(self) -> Any:
        return self._subject

    def group(self, *groups: Any) -> Any:
        if not groups:
            return self._match.group(0)
        if len(groups) == 1:
            return self._match.group(groups[0])
        return tuple(self._match.group(group) for group in groups)

    def groups(self, default: Any = None) -> Any:
        return self._match.groups(default)

    def groupdict(self, default: Any = None) -> Any:
        return self._match.groupdict(default)

    def start(self, group: Any = 0) -> Any:
        return self._match.start(group)

    def end(self, group: Any = 0) -> Any:
        return self._match.end(group)

    def span(self, group: Any = 0) -> Any:
        return self._match.span(group)

    def __getitem__(self, group: Any) -> Any:
        return self._match.group(group)

    def __repr__(self) -> str:
        return repr(self._match)


def _clamped(pos: int, endpos: int, length: int) -> tuple[int, int] | None:
    """``pos``/``endpos`` clamped into ``0..length``; ``None`` when ``pos`` is past ``endpos``."""

    def clamp(offset: int) -> int:
        return min(max(offset, 0), length)

    start, stop = clamp(pos), clamp(endpos)
    return None if start > stop else (start, stop)


def _flags_value(interp: Any, flags: Any) -> int:
    """The integer ``flags`` argument, under Monty's ``u16`` range check."""
    if isinstance(flags, bool):
        return int(flags)
    if isinstance(flags, int):
        if flags < 0 or flags > 0xFFFF:
            raise TypeError("flags must be a non-negative integer")
        return flags
    raise TypeError(f"unsupported operand type(s) for &: '{interp.type_name(flags)}' and 'int'")


def _position(interp: Any, value: Any) -> int:
    """A ``pos``/``endpos`` argument: anything with ``__index__``, as CPython accepts."""
    if isinstance(value, bool | int):
        return int(value)
    if isinstance(value, SandboxInstance):
        return interp.index_of(value)
    raise TypeError(f"'{interp.type_name(value)}' object cannot be interpreted as an integer")


def _count(interp: Any, value: Any) -> int:
    """A ``count``/``maxsplit`` argument: an ``int`` or ``bool``, as Monty accepts."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    raise TypeError(f"'{interp.type_name(value)}' object cannot be interpreted as an integer")


def _need_bytes(interp: Any, value: Any) -> str:
    return f"decoding to str: need a bytes-like object, {interp.type_name(value)} found"


def _is_callable(interp: Any, value: Any) -> bool:
    if isinstance(value, SandboxFunction | SandboxClass):
        return True
    if isinstance(value, SandboxInstance):
        found, _ = value.cls.lookup("__call__")
        return found
    return callable(value)


def _host_call(method: Any, *args: Any) -> Any:
    """Run a host ``re`` operation, reporting its pattern errors as ``re.PatternError``."""
    try:
        return method(*args)
    except re.error as exc:
        raise PatternError(str(exc)) from None


#: Unicode's ``White_Space`` property as a character-class body, which is what ``\s`` means in the
#: reference (``re.md``: it does not match ``\x1c``-``\x1f``, which CPython's ``\s`` does).
_SPACE_BODY = "\\t\\n\\v\\f\\r \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000"

#: The same set as characters, for the backtrack meter's ``CATEGORY_SPACE``.
_SPACE_CHARS = frozenset(
    "\t\n\x0b\x0c\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008"
    "\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)

#: Longest subject the backtrack meter runs over: past this a Python recursion would reach the host
#: recursion limit before the backtrack limit, so the guard stands down (see the report).
_METER_MAX_SUBJECT = 512

#: ``re.md``: "When the backtracking engine exceeds its limit of 1,000,000 backtracks in one
#: search". The meter below spends one unit per failed alternative, as the engine does.
_MAX_BACKTRACKS = 1_000_000


def _rewrite_whitespace(source: str) -> str:
    r"""Replace ``\s``/``\S`` with the reference's ``White_Space`` set.

    Monty's engine reads ``\s`` as Unicode's ``White_Space`` property; the host engine adds the
    file separators ``\x1c``-``\x1f``. Rewriting the class is what closes that gap, and
    character classes are rewritten too, since ``[\s]`` is the same set in brackets.
    """
    out: list[str] = []
    index = 0
    while index < len(source):
        char = source[index]
        if char == "\\" and index + 1 < len(source):
            escape = source[index + 1]
            if escape == "s":
                out.append(f"[{_SPACE_BODY}]")
            elif escape == "S":
                out.append(f"[^{_SPACE_BODY}]")
            else:
                out.append(source[index : index + 2])
            index += 2
            continue
        if char == "[":
            end = _class_end(source, index)
            if end is None:
                out.append(source[index:])
                break
            out.append(_rewrite_class(source[index + 1 : end]))
            index = end + 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _class_end(source: str, start: int) -> int | None:
    """The index of the ``]`` closing the class at ``start``, or ``None`` if it never closes."""
    index = start + 1
    if index < len(source) and source[index] == "^":
        index += 1
    if index < len(source) and source[index] == "]":
        index += 1
    while index < len(source):
        if source[index] == "\\":
            index += 2
            continue
        if source[index] == "]":
            return index
        index += 1
    return None


def _rewrite_class(body: str) -> str:
    """Rewrite one bracket expression's body, keeping its negation and membership."""
    negated = body.startswith("^")
    if negated:
        body = body[1:]
    pieces: list[str] = []
    has_nonspace = False
    index = 0
    while index < len(body):
        char = body[index]
        if char == "\\" and index + 1 < len(body):
            escape = body[index + 1]
            if escape == "s":
                pieces.append(_SPACE_BODY)
            elif escape == "S":
                has_nonspace = True
            else:
                pieces.append(body[index : index + 2])
            index += 2
            continue
        pieces.append(char)
        index += 1
    other = "".join(pieces)
    other_class = f"[{other}]" if other else None
    if not has_nonspace:
        return ("[^" if negated else "[") + other + "]"
    if negated:
        # ``[^other\S]`` is the White_Space characters ``other`` does not name.
        if other_class is None:
            return f"[{_SPACE_BODY}]"
        return f"(?:(?!{other_class})[{_SPACE_BODY}])"
    if other_class is None:
        return f"[^{_SPACE_BODY}]"
    return f"(?:[^{_SPACE_BODY}]|{other_class})"


class _Budget:
    """The backtrack budget of one search."""

    __slots__ = ("left",)

    def __init__(self) -> None:
        self.left = _MAX_BACKTRACKS

    def spend(self) -> None:
        self.left -= 1
        if self.left < 0:
            raise PatternError("backtrack limit exceeded")


class BacktrackMeter:
    """Counts the backtracking work of one search and refuses at ``re.md``'s limit.

    The host engine has no limit of its own, so this port meters the patterns the reference's
    backtracking engine actually runs (lookarounds, backreferences and conditionals — everything
    else goes to its DFA) and raises before the host engine is asked to run them.
    """

    __slots__ = ("budget", "dotall", "ignorecase", "multiline", "ops", "tree")

    def __init__(self, ops: Any, flags: int) -> None:
        self.ops = ops
        self.ignorecase = bool(flags & _IGNORECASE)
        self.multiline = bool(flags & _MULTILINE)
        self.dotall = bool(flags & _DOTALL)
        self.budget = _Budget()
        self.tree: Any = None

    # -- the scans
    def search(self, subject: Any, start: int, stop: int, *, anchored: bool, whole: bool) -> None:
        text = _meter_text(subject)
        if len(text) > _METER_MAX_SUBJECT:
            return
        limit = min(stop, len(text))
        starts = (min(start, limit),) if anchored or whole else range(min(start, limit), limit + 1)
        for pos in starts:
            end = self.sequence(self.tree, 0, text, pos, limit, {})
            if end is not None and not whole:
                return
            if end is not None and end == limit:
                return

    def scan_all(self, subject: Any) -> None:
        text = _meter_text(subject)
        if len(text) > _METER_MAX_SUBJECT:
            return
        limit = len(text)
        pos = 0
        while pos <= limit:
            end = self.sequence(self.tree, 0, text, pos, limit, {})
            if end is None:
                pos += 1
                continue
            self.budget.spend()
            pos = end if end > pos else end + 1

    # -- the matcher
    def sequence(
        self, tokens: Any, index: int, text: str, pos: int, stop: int, groups: dict[int, Any]
    ) -> int | None:
        for end in self.ends(tokens, index, text, pos, stop, groups):
            return end
        return None

    def ends(self, tokens: Any, index: int, text: str, pos: int, stop: int, groups: Any) -> Any:
        """Every end position the token list can reach from ``pos``, spending a unit each try."""
        if index == len(tokens):
            yield pos
            return
        op, av = tokens[index]
        for end in self.token(op, av, text, pos, stop, groups):
            yield from self.ends(tokens, index + 1, text, end, stop, groups)
            self.budget.spend()

    def token(self, op: Any, av: Any, text: str, pos: int, stop: int, groups: Any) -> Any:
        ops = self.ops
        if op is ops.LITERAL:
            if pos < stop and self.same(text[pos], av):
                yield pos + 1
            return
        if op is ops.NOT_LITERAL:
            if pos < stop and not self.same(text[pos], av):
                yield pos + 1
            return
        if op is ops.ANY:
            if pos < stop and (self.dotall or text[pos] != "\n"):
                yield pos + 1
            return
        if op is ops.IN:
            if pos < stop and self.in_set(av, text[pos]):
                yield pos + 1
            return
        if op is ops.BRANCH:
            for branch in av[1]:
                yield from self.ends(branch, 0, text, pos, stop, groups)
            return
        if op is ops.SUBPATTERN:
            group, _add, _drop, sub = av
            for end in self.ends(sub, 0, text, pos, stop, groups):
                groups[group] = (pos, end)
                yield end
            return
        if op is ops.MAX_REPEAT or op is ops.MIN_REPEAT:
            low, high, sub = av
            yield from self.repeats(sub, 0, low, high, text, pos, stop, groups)
            return
        if op is ops.AT:
            if self.anchor(av, text, pos, stop):
                yield pos
            return
        if op is ops.GROUPREF:
            span = groups.get(av)
            if span is not None:
                start, end = span
                if self.equal(text, pos, text[start:end], stop):
                    yield pos + (end - start)
            return
        if op is ops.ASSERT:
            if self.sequence(av[1], 0, text, pos, stop, groups) is not None:
                yield pos
            return
        if op is ops.ASSERT_NOT:
            if self.sequence(av[1], 0, text, pos, stop, groups) is None:
                yield pos
            return

    def repeats(
        self,
        sub: Any,
        count: int,
        low: int,
        high: int,
        text: str,
        pos: int,
        stop: int,
        groups: Any,
    ) -> Any:
        """Every end position of ``sub`` repeated ``low..high`` times from ``pos``."""
        if count >= low:
            yield pos
        if count == high:
            return
        for end in self.ends(sub, 0, text, pos, stop, groups):
            if end == pos:
                continue
            yield from self.repeats(sub, count + 1, low, high, text, end, stop, groups)

    # -- character and anchor predicates
    def same(self, char: str, literal: Any) -> bool:
        if self.ignorecase:
            return char.casefold() == literal_char(literal).casefold()
        return char == literal_char(literal)

    def equal(self, text: str, pos: int, target: str, stop: int) -> bool:
        chunk = text[pos : pos + len(target)]
        if self.ignorecase:
            return chunk.casefold() == target.casefold()
        return chunk == target

    def in_set(self, items: Any, char: str) -> bool:
        ops = self.ops
        negated = False
        matched = False
        for op, av in items:
            if op is ops.NEGATE:
                negated = True
            elif op is ops.LITERAL:
                matched = matched or self.same(char, av)
            elif op is ops.RANGE:
                code = ord(char)
                folded = ord(char.casefold()) if self.ignorecase else code
                matched = matched or av[0] <= code <= av[1] or av[0] <= folded <= av[1]
            elif op is ops.CATEGORY:
                matched = matched or self.category(av, char)
        return matched != negated

    def category(self, kind: Any, char: str) -> bool:
        ops = self.ops
        if kind is ops.CATEGORY_SPACE:
            return char in _SPACE_CHARS
        if kind is ops.CATEGORY_NOT_SPACE:
            return char not in _SPACE_CHARS
        if kind is ops.CATEGORY_DIGIT:
            return char.isdigit()
        if kind is ops.CATEGORY_NOT_DIGIT:
            return not char.isdigit()
        if kind is ops.CATEGORY_WORD:
            return char.isalnum() or char == "_"
        if kind is ops.CATEGORY_NOT_WORD:
            return not (char.isalnum() or char == "_")
        if kind is ops.CATEGORY_LINEBREAK:
            return char == "\n"
        return char != "\n"

    def anchor(self, kind: Any, text: str, pos: int, stop: int) -> bool:
        ops = self.ops
        if kind is ops.AT_BEGINNING:
            return pos == 0 or (self.multiline and text[pos - 1] == "\n")
        if kind is ops.AT_BEGINNING_STRING:
            return pos == 0
        if kind is ops.AT_END:
            if self.multiline:
                return pos == stop or text[pos] == "\n"
            return pos == stop or (pos == stop - 1 and text[pos] == "\n")
        if kind is ops.AT_END_STRING:
            return pos == stop
        before = pos > 0 and _is_word(text[pos - 1])
        after = pos < stop and _is_word(text[pos])
        if kind is ops.AT_BOUNDARY:
            return before != after
        return before == after


def literal_char(literal: Any) -> str:
    return chr(literal) if isinstance(literal, int) else literal


def _is_word(char: str) -> bool:
    return char.isalnum() or char == "_"


def _meter_text(subject: Any) -> str:
    return subject.decode("latin-1") if isinstance(subject, bytes) else subject


def _meter_for(source: Any, flags: int) -> Any:
    """A :class:`BacktrackMeter` for a pattern the reference's engine would backtrack on."""
    try:
        constants = importlib.import_module("re._constants")
        parser = importlib.import_module("re._parser")
    except ImportError:  # pragma: no cover - ``re._parser`` has existed since 3.11
        return None
    try:
        tree = parser.parse(source, flags & (re.I | re.M | re.S | re.X | re.U))
    except Exception:  # the host engine reports the pattern error itself
        return None
    if not _meterable(tree, constants):
        return None
    meter = BacktrackMeter(constants, flags)
    meter.tree = tree
    return meter


def _meterable(tree: Any, ops: Any) -> bool:
    """Whether the meter can follow this pattern, and whether it can blow up on it.

    The reference guards the patterns its backtracking engine runs (lookarounds, backreferences,
    conditionals); everything else goes to its DFA, which cannot explode. This port's host engine
    has no DFA, so the same nested-repeat shapes would run unbounded here — the meter covers both
    cases and the report records the difference.
    """
    nodes = list(_nodes(tree, ops))
    kinds = {op for op, _ in nodes}
    supported = {
        ops.LITERAL,
        ops.NOT_LITERAL,
        ops.ANY,
        ops.IN,
        ops.BRANCH,
        ops.SUBPATTERN,
        ops.MAX_REPEAT,
        ops.MIN_REPEAT,
        ops.AT,
        ops.GROUPREF,
        ops.ASSERT,
        ops.ASSERT_NOT,
        ops.CATEGORY,
        ops.RANGE,
        ops.NEGATE,
    }
    if kinds - supported:
        return False
    if any(op is ops.ASSERT and av[0] < 0 for op, av in nodes):
        return False
    anchors = {av for op, av in nodes if op is ops.AT}
    allowed_anchors = {
        ops.AT_BEGINNING,
        ops.AT_BEGINNING_STRING,
        ops.AT_END,
        ops.AT_END_STRING,
        ops.AT_BOUNDARY,
        ops.AT_NON_BOUNDARY,
    }
    if anchors - allowed_anchors:
        return False
    repeats = {ops.MAX_REPEAT, ops.MIN_REPEAT}
    return any(op in repeats and _nests(av, ops) for op, av in nodes)


def _nests(repeat: Any, ops: Any) -> bool:
    """Whether a repetition's body repeats again, or branches, which is what lets it blow up."""
    inner = list(_nodes(repeat[2], ops))
    repeats = {ops.MAX_REPEAT, ops.MIN_REPEAT}
    return any(op in repeats or op is ops.BRANCH for op, _ in inner)


def _nodes(tree: Any, ops: Any) -> Any:
    for op, av in tree:
        yield op, av
        if op is ops.SUBPATTERN:
            yield from _nodes(av[3], ops)
        elif op is ops.MAX_REPEAT or op is ops.MIN_REPEAT:
            yield from _nodes(av[2], ops)
        elif op is ops.BRANCH:
            for branch in av[1]:
                yield from _nodes(branch, ops)
        elif op is ops.ASSERT or op is ops.ASSERT_NOT:
            yield from _nodes(av[1], ops)
        elif op is ops.GROUPREF_EXISTS:
            yield from _nodes(av[1], ops)
            yield from _nodes(av[2], ops)
        elif op is ops.ATOMIC_GROUP:
            yield from _nodes(av, ops)


def _compile_source(interp: Any, source: Any, flags: int) -> Pattern:
    keep = flags & _SUPPORTED_FLAGS
    if isinstance(source, str):
        # ``re.md``: ``ASCII`` is accepted but has no effect on a str pattern, and host ``re``
        # refuses to combine it with the UNICODE bit every str pattern carries.
        keep = (keep & ~_ASCII) | re.UNICODE
        prepared = _rewrite_whitespace(source)
    else:
        prepared = source
    try:
        compiled = re.compile(prepared, keep)
    except re.error as exc:
        raise PatternError(str(exc)) from None
    return Pattern(compiled, interp, source, flags, _meter_for(prepared, keep))


def _resolve(interp: Any, pattern: Any, flags: Any) -> Pattern:
    """The ``_compile`` rules: a source compiles, a pattern passes through unflagged."""
    if isinstance(pattern, Pattern):
        if _flags_value(interp, flags):
            raise ValueError("cannot process flags argument with a compiled pattern")
        return pattern
    if not isinstance(pattern, str | bytes):
        raise TypeError("first argument must be string or compiled pattern")
    return _compile_source(interp, pattern, _flags_value(interp, flags))


def build_re(interp: Any) -> SandboxModule:
    klass(interp, "Pattern", Pattern)
    klass(interp, "Match", Match)

    def compile(pattern: Any, flags: Any = 0) -> Pattern:
        return _resolve(interp, pattern, flags)

    def search(pattern: Any, string: Any, flags: Any = 0) -> Any:
        return _resolve(interp, pattern, flags).search(string)

    def match(pattern: Any, string: Any, flags: Any = 0) -> Any:
        return _resolve(interp, pattern, flags).match(string)

    def fullmatch(pattern: Any, string: Any, flags: Any = 0) -> Any:
        return _resolve(interp, pattern, flags).fullmatch(string)

    def findall(pattern: Any, string: Any, flags: Any = 0) -> Any:
        return _resolve(interp, pattern, flags).findall(string)

    def finditer(pattern: Any, string: Any, flags: Any = 0) -> Any:
        return _resolve(interp, pattern, flags).finditer(string)

    def split(pattern: Any, string: Any, maxsplit: Any = 0, flags: Any = 0) -> Any:
        return _resolve(interp, pattern, flags).split(string, maxsplit)

    def sub(pattern: Any, repl: Any, string: Any, count: Any = 0, flags: Any = 0) -> Any:
        return _resolve(interp, pattern, flags).sub(repl, string, count)

    def escape(pattern: Any) -> Any:
        source = bytes(pattern) if isinstance(pattern, bytearray) else pattern
        if not isinstance(source, str | bytes):
            raise TypeError(_need_bytes(interp, pattern))
        return re.escape(source)

    #: ``re.error`` is the historical alias of ``re.PatternError``; both name one class.
    attrs: dict[str, Any] = {
        "A": _ASCII,
        "ASCII": _ASCII,
        "DOTALL": _DOTALL,
        "I": _IGNORECASE,
        "IGNORECASE": _IGNORECASE,
        "M": _MULTILINE,
        "MULTILINE": _MULTILINE,
        "NOFLAG": 0,
        "S": _DOTALL,
        "VERBOSE": _VERBOSE,
        "X": _VERBOSE,
        "compile": fn("compile", compile),
        "escape": fn("escape", escape),
        "error": PatternError,
        "PatternError": PatternError,
        "findall": fn("findall", findall),
        "finditer": fn("finditer", finditer),
        "fullmatch": fn("fullmatch", fullmatch),
        "match": fn("match", match),
        "search": fn("search", search),
        "split": fn("split", split),
        "sub": fn("sub", sub),
        "Pattern": interp.native_classes[Pattern],
        "Match": interp.native_classes[Match],
    }
    return module("re", attrs)


# ---------------------------------------------------------------------------
# string
# ---------------------------------------------------------------------------

#: ``docs/limitations/string.md``: no ``Formatter``, no ``Template``, no ``templatelib``.
_STRING_NAMES = [
    "ascii_letters",
    "ascii_lowercase",
    "ascii_uppercase",
    "capwords",
    "digits",
    "hexdigits",
    "octdigits",
    "printable",
    "punctuation",
    "whitespace",
]


def build_string(interp: Any) -> SandboxModule:
    return module("string", expose(interp, string, _STRING_NAMES))


# ---------------------------------------------------------------------------
# textwrap
# ---------------------------------------------------------------------------

_TEXTWRAP_NAMES = ["wrap", "fill", "shorten", "dedent", "indent"]


def _text_wrapper_type(interp: Any) -> type:
    """``textwrap.TextWrapper`` with its compiled host patterns replaced by sandbox ones."""
    patterns = {
        name: Pattern(getattr(textwrap.TextWrapper, name), interp) for name in _TEXTWRAP_PATTERNS
    }
    return type("TextWrapper", (textwrap.TextWrapper,), patterns)


def build_textwrap(interp: Any) -> SandboxModule:
    attrs = expose(interp, textwrap, _TEXTWRAP_NAMES)
    wrapper = _text_wrapper_type(interp)
    attrs["TextWrapper"] = klass(interp, "TextWrapper", wrapper)
    return module("textwrap", attrs)


# ---------------------------------------------------------------------------
# unicodedata
# ---------------------------------------------------------------------------

#: ``docs/limitations/unicodedata.md``: the six functions and the version string, nothing else.
_UNICODEDATA_NAMES = [
    "category",
    "combining",
    "is_normalized",
    "name",
    "normalize",
    "unidata_version",
]


def build_unicodedata(interp: Any) -> SandboxModule:
    attrs = expose(interp, unicodedata, _UNICODEDATA_NAMES)

    def lookup(name: Any) -> Any:
        if not isinstance(name, str):
            raise TypeError(f"expected string, not {interp.type_name(name)}")
        return unicodedata.lookup(name)

    attrs["lookup"] = fn("lookup", lookup)
    return module("unicodedata", attrs)


# ---------------------------------------------------------------------------
# html, keyword, this
# ---------------------------------------------------------------------------


def build_html(interp: Any) -> SandboxModule:
    return module("html", {name: fn(name, getattr(html, name)) for name in ("escape", "unescape")})


def build_html_entities(interp: Any) -> SandboxModule:
    del interp
    return module(
        "html.entities",
        {
            "name2codepoint": dict(html.entities.name2codepoint),
            "html5": dict(html.entities.html5),
            "codepoint2name": dict(html.entities.codepoint2name),
            "entitydefs": dict(html.entities.entitydefs),
        },
    )


def build_keyword(interp: Any) -> SandboxModule:
    attrs = expose(interp, keyword, ["iskeyword", "issoftkeyword"])
    # Fresh lists per module: a session that mutates ``kwlist`` cannot reach another's.
    attrs["kwlist"] = list(keyword.kwlist)
    attrs["softkwlist"] = list(keyword.softkwlist)
    return module("keyword", attrs)


_ZEN = """\
Beautiful is better than ugly.
Explicit is better than implicit.
Simple is better than complex.
Complex is better than complicated.
Flat is better than nested.
Sparse is better than dense.
Readability counts.
Special cases aren't special enough to break the rules.
Although practicality beats purity.
Errors should never pass silently.
Unless explicitly silenced.
In the face of ambiguity, refuse the temptation to guess.
There should be one-- and preferably only one --obvious way to do it.
Although that way may not be obvious at first unless you're Dutch.
Now is better than never.
Although never is often better than *right* now.
If the implementation is hard to explain, it's a bad idea.
If the implementation is easy to explain, it may be a good idea.
Namespaces are one honking great idea -- let's do more of those!
"""


def build_this(interp: Any) -> SandboxModule:
    del interp
    return module("this", {"s": _ZEN, "d": {}, "c": {}, "i": 0})


# ---------------------------------------------------------------------------
# colorsys, difflib, shlex, quopri, fnmatch
# ---------------------------------------------------------------------------

_COLORSYS_NAMES = [
    "rgb_to_hls",
    "hls_to_rgb",
    "rgb_to_hsv",
    "hsv_to_rgb",
    "rgb_to_yiq",
    "yiq_to_rgb",
]


def build_colorsys(interp: Any) -> SandboxModule:
    return module("colorsys", expose(interp, colorsys, _COLORSYS_NAMES))


_DIFFLIB_NAMES = [
    "SequenceMatcher",
    "Differ",
    "HtmlDiff",
    "get_close_matches",
    "IS_LINE_JUNK",
    "IS_CHARACTER_JUNK",
]


def build_difflib(interp: Any) -> SandboxModule:
    attrs = expose(interp, difflib, _DIFFLIB_NAMES)

    def unified_diff(
        a: Any,
        b: Any,
        fromfile: Any = "",
        tofile: Any = "",
        fromfiledate: Any = "",
        tofiledate: Any = "",
        n: Any = 3,
        lineterm: Any = "\n",
        *,
        color: Any = False,
    ) -> Any:
        # ``patches/0010-difflib-no-colorize.patch``: never colour, whatever ``color`` says.
        del color
        return difflib.unified_diff(a, b, fromfile, tofile, fromfiledate, tofiledate, n, lineterm)

    def context_diff(
        a: Any,
        b: Any,
        fromfile: Any = "",
        tofile: Any = "",
        fromfiledate: Any = "",
        tofiledate: Any = "",
        n: Any = 3,
        lineterm: Any = "\n",
        *,
        color: Any = False,
    ) -> Any:
        del color
        return difflib.context_diff(a, b, fromfile, tofile, fromfiledate, tofiledate, n, lineterm)

    def ndiff(
        a: Any, b: Any, linejunk: Any = None, charjunk: Any = difflib.IS_CHARACTER_JUNK
    ) -> Any:
        return difflib.ndiff(a, b, linejunk, charjunk)

    attrs["unified_diff"] = fn("unified_diff", unified_diff)
    attrs["context_diff"] = fn("context_diff", context_diff)
    attrs["ndiff"] = fn("ndiff", ndiff)
    return module("difflib", attrs)


#: Names on a ``shlex`` instance that hold the host stream it reads from.
_SHLEX_HIDDEN = frozenset({"infile", "instream", "source"})


class Shlex:
    """``shlex.shlex`` with the host stream it reads from kept out of reach.

    CPython's lexer holds an ``instream``: on the host that is a ``StringIO``, a host object. The
    tokenizer itself is the reference's own code, so only that attribute is cut.
    """

    __slots__ = ("_lexer",)

    def __init__(
        self,
        instream: Any = None,
        infile: Any = None,
        posix: Any = False,
        punctuation_chars: Any = False,
    ) -> None:
        object.__setattr__(
            self, "_lexer", shlex.shlex(instream, infile, bool(posix), punctuation_chars)
        )

    def __getattr__(self, name: str) -> Any:
        if name in _SHLEX_HIDDEN:
            raise AttributeError(name)
        return getattr(self._lexer, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _SHLEX_HIDDEN:
            raise AttributeError(name)
        setattr(self._lexer, name, value)

    def __iter__(self) -> Any:
        return iter(self._lexer)

    def __next__(self) -> Any:
        return next(self._lexer)

    def __repr__(self) -> str:
        return repr(self._lexer)


def build_shlex(interp: Any) -> SandboxModule:
    attrs = expose(interp, shlex, ["split", "quote", "join"])
    attrs["shlex"] = klass(interp, "shlex", Shlex)
    return module("shlex", attrs)


_QUOPRI_NAMES = ["encode", "decode", "encodestring", "decodestring"]


def build_quopri(interp: Any) -> SandboxModule:
    return module("quopri", expose(interp, quopri, _QUOPRI_NAMES))


def build_fnmatch(interp: Any) -> SandboxModule:
    attrs = expose(interp, fnmatch, ["filter", "fnmatch", "fnmatchcase", "translate"])

    def filterfalse(names: Any, pat: Any) -> Any:
        # CPython 3.15's fnmatch, which the reference vendors; the host's own is older.
        return [name for name in names if not fnmatch.fnmatchcase(name, pat)]

    attrs["filterfalse"] = fn("filterfalse", filterfalse)
    return module("fnmatch", attrs)
