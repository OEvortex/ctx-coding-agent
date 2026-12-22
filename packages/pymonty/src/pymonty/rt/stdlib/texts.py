"""Text modules: ``re``, ``string``, ``textwrap``, ``unicodedata``, ``html`` and friends.

Monty ships CPython's own Python for the pure-text modules (``colorsys``, ``difflib``, ``fnmatch``,
``html``, ``keyword``, ``quopri``, ``shlex``, ``string``, ``textwrap``, ``this``), so the host
implementations behind these facades are the same code the reference runs.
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

from pymonty.rt.stdlib._facade import SandboxModule, expose, fn, module

_RE_NAMES = [
    "compile",
    "match",
    "search",
    "fullmatch",
    "findall",
    "finditer",
    "split",
    "escape",
    "purge",
    "error",
    "Pattern",
    "Match",
    "A",
    "ASCII",
    "I",
    "IGNORECASE",
    "M",
    "MULTILINE",
    "S",
    "DOTALL",
    "U",
    "UNICODE",
    "X",
    "VERBOSE",
    "NOFLAG",
]

_STRING_NAMES = [
    "ascii_letters",
    "ascii_lowercase",
    "ascii_uppercase",
    "digits",
    "hexdigits",
    "octdigits",
    "punctuation",
    "printable",
    "whitespace",
    "capwords",
    "Template",
    "Formatter",
]

_TEXTWRAP_NAMES = ["wrap", "fill", "shorten", "dedent", "indent", "TextWrapper"]

_UNICODEDATA_NAMES = [
    "normalize",
    "category",
    "combining",
    "decimal",
    "decomposition",
    "digit",
    "east_asian_width",
    "is_normalized",
    "lookup",
    "mirrored",
    "name",
    "numeric",
    "unidata_version",
    "bidirectional",
]

_COLORSYS_NAMES = [
    "rgb_to_hls",
    "hls_to_rgb",
    "rgb_to_hsv",
    "hsv_to_rgb",
    "rgb_to_yiq",
    "yiq_to_rgb",
]

_DIFFLIB_NAMES = [
    "SequenceMatcher",
    "Differ",
    "HtmlDiff",
    "unified_diff",
    "context_diff",
    "ndiff",
    "get_close_matches",
    "IS_LINE_JUNK",
    "IS_CHARACTER_JUNK",
]

_FNMATCH_NAMES = ["fnmatch", "fnmatchcase", "filter", "translate"]

_SHLEX_NAMES = ["split", "quote", "join", "shlex"]

_QUOPRI_NAMES = ["encode", "decode", "encodestring", "decodestring"]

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


def build_re(interp: Any) -> SandboxModule:
    attrs = expose(interp, re, _RE_NAMES)
    attrs["sub"] = fn("sub", _sub(interp))
    attrs["subn"] = fn("subn", _subn(interp))
    return module("re", attrs)


def _replacement(interp: Any, repl: Any) -> Any:
    """A callable replacement may be a sandbox function, which the host cannot invoke."""
    if isinstance(repl, str):
        return repl
    if callable(repl) and not _is_sandbox_callable(interp, repl):
        return repl
    return lambda match: interp.call(repl, (match,), {}, None)


def _is_sandbox_callable(interp: Any, value: Any) -> bool:
    from pymonty.rt.classes import SandboxClass, SandboxFunction, SandboxInstance

    if isinstance(value, SandboxFunction | SandboxClass):
        return True
    return isinstance(value, SandboxInstance)


def _sub(interp: Any) -> Any:
    def sub_(pattern: Any, repl: Any, string: Any, count: int = 0) -> Any:
        compiled = re.compile(pattern) if isinstance(pattern, str) else pattern
        return compiled.sub(_replacement(interp, repl), string, count)

    return sub_


def _subn(interp: Any) -> Any:
    def subn_(pattern: Any, repl: Any, string: Any, count: int = 0) -> Any:
        compiled = re.compile(pattern) if isinstance(pattern, str) else pattern
        return compiled.subn(_replacement(interp, repl), string, count)

    return subn_


def build_string(interp: Any) -> SandboxModule:
    return module("string", expose(interp, string, _STRING_NAMES))


def build_textwrap(interp: Any) -> SandboxModule:
    return module("textwrap", expose(interp, textwrap, _TEXTWRAP_NAMES))


def build_unicodedata(interp: Any) -> SandboxModule:
    return module("unicodedata", expose(interp, unicodedata, _UNICODEDATA_NAMES))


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
    attrs = expose(interp, keyword, ["iskeyword", "issoftkeyword", "kwlist", "softkwlist"])
    return module("keyword", attrs)


def build_colorsys(interp: Any) -> SandboxModule:
    return module("colorsys", expose(interp, colorsys, _COLORSYS_NAMES))


def build_difflib(interp: Any) -> SandboxModule:
    return module("difflib", expose(interp, difflib, _DIFFLIB_NAMES))


def build_fnmatch(interp: Any) -> SandboxModule:
    return module("fnmatch", expose(interp, fnmatch, _FNMATCH_NAMES))


def build_shlex(interp: Any) -> SandboxModule:
    return module("shlex", expose(interp, shlex, _SHLEX_NAMES))


def build_quopri(interp: Any) -> SandboxModule:
    return module("quopri", expose(interp, quopri, _QUOPRI_NAMES))


def build_this(interp: Any) -> SandboxModule:
    del interp
    return module("this", {"s": _ZEN, "d": {}, "c": {}, "i": 0})
