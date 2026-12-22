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

    __slots__ = ("_compiled", "_interp")

    def __init__(self, compiled: Any, interp: Any) -> None:
        self._compiled = compiled
        self._interp = interp

    # -- attributes
    @property
    def pattern(self) -> Any:
        return self._compiled.pattern

    @property
    def flags(self) -> int:
        return self._compiled.flags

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
        start, stop = _clamped(start, stop, len(subject))
        if start is None:
            return None
        found = getattr(self._compiled, how)(subject, start, stop)
        return None if found is None else Match(found, self, string)

    # -- scanning
    def findall(self, string: Any) -> Any:
        return self._compiled.findall(self._subject(string))

    def finditer(self, string: Any) -> Any:
        subject = self._subject(string)
        return [Match(found, self, string) for found in self._compiled.finditer(subject)]

    def split(self, string: Any, maxsplit: Any = 0) -> Any:
        subject = self._subject(string)
        return self._compiled.split(subject, _count(self._interp, maxsplit))

    def sub(self, repl: Any, string: Any, count: Any = 0) -> Any:
        return self._substitute(repl, string, count)

    def _substitute(self, repl: Any, string: Any, count: Any) -> Any:
        limit = _count(self._interp, count)
        template = bytes(repl) if isinstance(repl, bytearray) else repl
        if isinstance(template, str | bytes):
            subject = self._subject(string)
            return _host_call(self._compiled.sub, template, subject, limit)
        if not _is_callable(self._interp, template):
            raise TypeError(_need_bytes(self._interp, template))
        subject = self._subject(string)
        empty = b"" if isinstance(self.pattern, bytes) else ""

        def replace(found: Any) -> Any:
            value = self._interp.call(template, (Match(found, self, string),), {}, None)
            return empty if value is None else value

        return _host_call(self._compiled.sub, replace, subject, limit)

    # -- coercion
    def _subject(self, string: Any) -> Any:
        """The subject bytes or text, checked against the pattern's own kind."""
        if isinstance(string, str):
            if isinstance(self.pattern, bytes):
                raise TypeError("cannot use a bytes pattern on a string-like object")
            return string
        if isinstance(string, bytes | bytearray):
            if not isinstance(self.pattern, bytes):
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


def _clamped(pos: int, endpos: int, length: int) -> tuple[int, int] | tuple[None, None]:
    """``pos``/``endpos`` clamped into ``0..length``; ``None`` when ``pos`` is past ``endpos``."""

    def clamp(offset: int) -> int:
        return min(max(offset, 0), length)

    start, stop = clamp(pos), clamp(endpos)
    if start > stop:
        return None, None
    return start, stop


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


def _compile_source(interp: Any, source: Any, flags: int) -> Pattern:
    keep = flags & _SUPPORTED_FLAGS
    if isinstance(source, str):
        # ``re.md``: ``ASCII`` is accepted but has no effect on a str pattern, and host ``re``
        # refuses to combine it with the UNICODE bit every str pattern carries.
        keep = (keep & ~_ASCII) | re.UNICODE
    try:
        compiled = re.compile(source, keep)
    except re.error as exc:
        raise PatternError(str(exc)) from None
    return Pattern(compiled, interp)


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


_SHLEX_NAMES = ["split", "quote", "join", "shlex"]


def build_shlex(interp: Any) -> SandboxModule:
    return module("shlex", expose(interp, shlex, _SHLEX_NAMES))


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
