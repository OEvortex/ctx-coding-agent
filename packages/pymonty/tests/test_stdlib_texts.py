"""The text seam: ``re``, ``string``, ``textwrap``, ``unicodedata``, ``html`` and friends.

Transcribed from ``reff/docs/limitations/{re,string,unicodedata,fnmatch}.md`` and from the
reference's own sources (``modules/re.rs``, ``types/re_pattern.rs``, ``types/re_match.rs``),
plus the vendored CPython behaviour
vendored CPython behaviour of the modules Monty runs from ``crates/monty/stdlib/Lib``. Where this
port keeps a host-side answer instead of the reference's, the case says so and quotes the
``docs/limitations`` line it departs from.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest
from conftest import RunMonty
from pymonty import MontyRuntimeError


def script(*lines: str) -> str:
    return "\n".join(lines)


def run(monty_run: RunMonty, module: str, code: str) -> object:
    return monty_run(f"import {module}\n{code}")


def fails(monty_run: RunMonty, module: str, code: str, exc_type: str, message: str) -> None:
    with pytest.raises(MontyRuntimeError) as caught:
        run(monty_run, module, code)
    assert caught.value.exc_type == exc_type, str(caught.value)
    assert message in str(caught.value), str(caught.value)


# ---------------------------------------------------------------------------
# re — the module surface
# ---------------------------------------------------------------------------

#: ``re.md``: "Implemented: compile, search, match, fullmatch, findall, sub, split,
#: finditer, escape."
RE_FUNCTIONS = [
    "compile",
    "search",
    "match",
    "fullmatch",
    "findall",
    "sub",
    "split",
    "finditer",
    "escape",
]

#: ``re.md``: "Not implemented: subn, purge, template" and no LOCALE/DEBUG/UNICODE flag.
RE_ABSENT = ["subn", "purge", "template", "_compile", "T", "U", "UNICODE", "L", "LOCALE", "DEBUG"]

#: ``re.md``: "Supported: NOFLAG, IGNORECASE/I, MULTILINE/M, DOTALL/S, VERBOSE/X, ASCII/A."
RE_FLAGS = {
    "NOFLAG": 0,
    "I": 2,
    "IGNORECASE": 2,
    "M": 8,
    "MULTILINE": 8,
    "S": 16,
    "DOTALL": 16,
    "X": 64,
    "VERBOSE": 64,
    "A": 256,
    "ASCII": 256,
}


def test_re_exports_the_documented_functions(monty_run: RunMonty):
    code = f"[(name, hasattr(re, name)) for name in {RE_FUNCTIONS!r}]"
    assert run(monty_run, "re", code) == [(name, True) for name in RE_FUNCTIONS]


def test_re_exports_the_documented_flags(monty_run: RunMonty):
    code = f"[(name, getattr(re, name, None)) for name in {list(RE_FLAGS)!r}]"
    expected = [(name, value) for name, value in RE_FLAGS.items()]
    assert run(monty_run, "re", code) == expected


def test_re_aliases_name_one_value(monty_run: RunMonty):
    code = (
        "(re.I is re.IGNORECASE, re.M is re.MULTILINE, re.S is re.DOTALL, "
        "re.X is re.VERBOSE, re.A is re.ASCII)"
    )
    assert run(monty_run, "re", code) == (True, True, True, True, True)


def test_re_refuses_what_monty_leaves_out(monty_run: RunMonty):
    code = f"[(name, hasattr(re, name)) for name in {RE_ABSENT!r}]"
    assert run(monty_run, "re", code) == [(name, False) for name in RE_ABSENT]


# ---------------------------------------------------------------------------
# re — flags
# ---------------------------------------------------------------------------


def test_re_ascii_has_no_effect_on_str_patterns(monty_run: RunMonty):
    """``re.md``: "`ASCII` is accepted but has no effect on `str` patterns"."""
    assert run(monty_run, "re", r"re.search(r'\w+', 'héllo', re.A).group(0)") == "héllo"
    assert run(monty_run, "re", r"re.match(r'^\w+$', 'héllo') is not None") is True


def test_re_rejects_out_of_range_flags_with_montys_wording(monty_run: RunMonty):
    """``re.md``: a negative or ``> 0xFFFF`` integer ``flags`` raises Monty's own message."""
    fails(
        monty_run, "re", "re.compile('a', -1)", "TypeError", "flags must be a non-negative integer"
    )
    fails(
        monty_run,
        "re",
        "re.compile('a', 2 ** 16)",
        "TypeError",
        "flags must be a non-negative integer",
    )


def test_re_rejects_a_non_integer_flags_value_as_cpython_does(monty_run: RunMonty):
    """``modules/re.rs``: a non-int ``flags`` keeps CPython's incidental ``&`` error."""
    fails(
        monty_run,
        "re",
        "re.compile('a', 'i')",
        "TypeError",
        "unsupported operand type(s) for &: 'str' and 'int'",
    )


def test_re_accepts_unknown_bits_inside_the_u16_range(monty_run: RunMonty):
    """``re.md``: "Unknown flag bits within the accepted ``u16`` range are silently accepted"."""
    assert run(monty_run, "re", "re.compile('a', 4096).search('a') is not None") is True


def test_re_accepts_bool_flags_as_zero_or_one(monty_run: RunMonty):
    """``modules/re.rs``: ``bool`` is accepted as 0/1, and reported as the value given."""
    code = "(re.compile('a', True).flags, re.compile('a', False).flags)"
    assert run(monty_run, "re", code) == (1, 0)


# ---------------------------------------------------------------------------
# re — compiling
# ---------------------------------------------------------------------------


def test_re_compile_of_a_compiled_pattern_returns_it(monty_run: RunMonty):
    """``re.md``: "`re.compile(p) is p`"."""
    code = script(
        "compiled = re.compile('a')",
        "(re.compile(compiled) is compiled, re.search(compiled, 'a') is not None)",
    )
    assert run(monty_run, "re", code) == (True, True)


def test_re_flags_with_a_compiled_pattern_are_a_value_error(monty_run: RunMonty):
    """``re.md``: the "cannot process flags argument with a compiled pattern" ``ValueError``."""
    code = script(
        "compiled = re.compile('a')",
        "try:",
        "    re.search(compiled, 'a', re.I)",
        "except ValueError as exc:",
        "    out = str(exc)",
        "out",
    )
    assert run(monty_run, "re", code) == "cannot process flags argument with a compiled pattern"


def test_re_rejects_a_non_string_pattern(monty_run: RunMonty):
    fails(
        monty_run,
        "re",
        "re.compile(5)",
        "TypeError",
        "first argument must be string or compiled pattern",
    )


def test_re_pattern_equality_is_by_source_and_flags(monty_run: RunMonty):
    """``types/re_pattern.rs``: ``py_eq`` compares the source and the flags."""
    code = "(re.compile('a') == re.compile('a'), re.compile('a') == re.compile('a', re.I))"
    assert run(monty_run, "re", code) == (True, False)


def test_re_pattern_repr_lists_the_flags(monty_run: RunMonty):
    """``types/re_pattern.rs``: ``re.compile(<source>[, re.<FLAG>|...])``."""
    assert run(monty_run, "re", "repr(re.compile('a'))") == "re.compile('a')"
    assert run(monty_run, "re", "repr(re.compile('a', re.I | re.M))") == (
        "re.compile('a', re.IGNORECASE|re.MULTILINE)"
    )


def test_re_pattern_attributes_are_pattern_and_flags_only(monty_run: RunMonty):
    """``re.md``: "Attributes: `pattern`, `flags`" — ``groups``/``groupindex`` are not there."""
    names = "('pattern', 'flags', 'groups', 'groupindex', 'scanner')"
    code = script("p = re.compile('a', re.I)", f"[(name, hasattr(p, name)) for name in {names}]")
    assert run(monty_run, "re", code) == [
        ("pattern", True),
        ("flags", True),
        ("groups", False),
        ("groupindex", False),
        ("scanner", False),
    ]


def test_re_pattern_hides_the_host_engine(monty_run: RunMonty):
    """Nothing host-side may be reachable through a compiled pattern."""
    code = "[(name, hasattr(re.compile('a'), name)) for name in ('_compiled', '_interp')]"
    assert run(monty_run, "re", code) == [("_compiled", False), ("_interp", False)]


# ---------------------------------------------------------------------------
# re — Pattern methods
# ---------------------------------------------------------------------------


def test_re_pattern_methods(monty_run: RunMonty):
    code = script(
        "p = re.compile(r'(?P<word>\\w+)')",
        "found = p.search('!ab')",
        "spans = [m.span() for m in p.finditer('ab cd')]",
        "(",
        "    found.group(0), p.match('ab').group(1), p.fullmatch('ab') is not None,",
        "    p.findall('ab cd'), spans, p.split('ab cd'), p.sub('x', 'ab cd'),",
        ")",
    )
    assert run(monty_run, "re", code) == (
        "ab",
        "ab",
        True,
        ["ab", "cd"],
        [(0, 2), (3, 5)],
        ["", "ab", " ", "cd", ""],
        "x x",
    )


def test_re_pattern_findall_finditer_split_take_no_pos_or_endpos(monty_run: RunMonty):
    """``re.md``: "`findall`, `finditer` and `split` do not" accept ``pos``/``endpos``."""
    for call in ("findall('aa', 0)", "finditer('aa', 0)", "split('aa', 0, 1)"):
        with pytest.raises(MontyRuntimeError) as caught:
            run(monty_run, "re", f"re.compile('a').{call}")
        assert caught.value.exc_type == "TypeError", str(caught.value)


def test_re_search_accepts_pos_and_endpos(monty_run: RunMonty):
    code = script(
        "p = re.compile('a')",
        "(",
        "    p.search('abc', 0).span(), p.search('abc', 1), p.search('abc', 0, 1).span(),",
        "    re.compile('bc').fullmatch('abc', 1).span(),",
        "    re.compile('bc').search('abc', 1).span(),",
        ")",
    )
    assert run(monty_run, "re", code) == ((0, 1), None, (0, 1), (1, 3), (1, 3))


def test_re_match_method_anchors_at_pos(monty_run: RunMonty):
    """``Pattern.match(string, pos)`` anchors at ``pos``; there is no ``a`` at index 1."""
    code = "(re.compile('b').match('abc', 1).span(), re.compile('a').match('abc', 1))"
    assert run(monty_run, "re", code) == ((1, 2), None)


def test_re_search_clamps_negative_and_oversized_positions(monty_run: RunMonty):
    code = (
        "(re.compile('a').search('abc', -5).span(), re.compile('a').search('abc', 0, 99).span())"
    )
    assert run(monty_run, "re", code) == ((0, 1), (0, 1))


def test_re_pos_past_endpos_returns_none(monty_run: RunMonty):
    """``re.md``: "When `pos` is past `endpos` all three return `None`"."""
    code = "(p.search('abc', 2, 1), p.match('abc', 2, 1), p.fullmatch('abc', 2, 1))"
    code = script("p = re.compile('')", code)
    assert run(monty_run, "re", code) == (None, None, None)


def test_re_pos_and_endpos_reject_non_integers(monty_run: RunMonty):
    fails(
        monty_run,
        "re",
        "re.compile('a').search('abc', 'x')",
        "TypeError",
        "'str' object cannot be interpreted as an integer",
    )


def test_re_pattern_sub_and_split_counts(monty_run: RunMonty):
    code = script(
        "p = re.compile('a')",
        "(",
        "    p.sub('b', 'aaa', 2), p.sub('b', 'aaa', 0), p.sub('b', 'aaa', -1),",
        "    p.split('aaa', 1), p.split('aaa', 0), p.split('aaa', -1),",
        ")",
    )
    assert run(monty_run, "re", code) == (
        "bba",
        "bbb",
        "aaa",
        ["", "aa"],
        ["", "", "", ""],
        ["aaa"],
    )


def test_re_pattern_count_and_maxsplit_reject_non_integers(monty_run: RunMonty):
    for call in ("sub('b', 'aaa', 'x')", "split('aaa', 'x')"):
        fails(
            monty_run,
            "re",
            f"re.compile('a').{call}",
            "TypeError",
            "'str' object cannot be interpreted as an integer",
        )


# ---------------------------------------------------------------------------
# re — module functions
# ---------------------------------------------------------------------------


def test_re_module_searching(monty_run: RunMonty):
    code = script(
        "(",
        "    re.search(r'b', 'abc').span(), re.match(r'a', 'abc').group(0),",
        "    re.fullmatch(r'a|ab', 'ab').group(0),",
        "    re.findall(r'\\d+', 'a1b22'), re.split(r',', 'a,b'), re.sub(r'a', 'b', 'aa'),",
        "    [m.group(0) for m in re.finditer(r'\\d', 'a1b2')],",
        ")",
    )
    assert run(monty_run, "re", code) == (
        (1, 2),
        "a",
        "ab",
        ["1", "22"],
        ["a", "b"],
        "bb",
        ["1", "2"],
    )


def test_re_module_functions_accept_keywords(monty_run: RunMonty):
    code = "(re.search(pattern='a', string='a') is not None, re.findall(pattern='a', string='aa'))"
    assert run(monty_run, "re", code) == (True, ["a", "a"])
    code = script(
        "(re.sub(pattern='a', repl='b', string='a'),",
        " re.split(pattern=',', string='a,b', maxsplit=1))",
    )
    assert run(monty_run, "re", code) == ("b", ["a", "b"])


def test_re_finditer_returns_a_list(monty_run: RunMonty):
    """``re.md``: ``finditer`` returns "a `list` of matches, not CPython's lazy iterator"."""
    code = script(
        "found = re.finditer('a', 'aa')",
        "(type(found).__name__, len(found),",
        " [m.group(0) for m in found], [m.group(0) for m in found])",
    )
    assert run(monty_run, "re", code) == ("list", 2, ["a", "a"], ["a", "a"])


def test_re_finditer_result_is_not_an_iterator(monty_run: RunMonty):
    """``re.md``: ``next(re.finditer(...))`` raises
    ``TypeError: 'list' object is not an iterator``."""
    fails(
        monty_run,
        "re",
        "next(re.finditer('a', 'a'))",
        "TypeError",
        "'list' object is not an iterator",
    )


def test_re_findall_group_shapes(monty_run: RunMonty):
    """No group returns strings, one group returns strings, several return tuples."""
    code = "(re.findall('a', 'aa'), re.findall('(a)', 'aa'), re.findall('(a)(b)?', 'ab a'))"
    assert run(monty_run, "re", code) == (["a", "a"], ["a", "a"], [("a", "b"), ("a", "")])


def test_re_split_keeps_captures_and_none_for_unmatched(monty_run: RunMonty):
    assert run(monty_run, "re", "re.split('(,)|(;)', 'a,b;c')") == [
        "a",
        ",",
        None,
        "b",
        None,
        ";",
        "c",
    ]


def test_re_sub_with_a_sandbox_function(monty_run: RunMonty):
    assert run(monty_run, "re", r"re.sub(r'\d', lambda m: m.group(0) * 2, 'a1b2')") == "a11b22"


def test_re_sub_callable_receives_sandbox_match_objects(monty_run: RunMonty):
    code = script(
        "seen = []",
        "def repl(m):",
        "    seen.append((type(m).__name__, m.group(0), m.span()))",
        "    return m.group(0).upper()",
        "out = re.sub('a', repl, 'aba')",
        "(out, seen)",
    )
    assert run(monty_run, "re", code) == ("AbA", [("Match", "a", (0, 1)), ("Match", "a", (2, 3))])


def test_re_sub_callable_returning_none_adds_nothing(monty_run: RunMonty):
    """``modules/re.rs``' ``SUB_SOURCE``: a ``None`` return appends no piece."""
    assert run(monty_run, "re", "re.sub('a', lambda m: None, 'aba')") == "b"


def test_re_sub_accepts_a_bytearray_template(monty_run: RunMonty):
    """``types/re_text.rs``: subjects *and replacements* accept a ``bytearray``."""
    assert run(monty_run, "re", "re.sub(b'a', bytearray(b'b'), b'aa')") == b"bb"


def test_re_sub_rejects_an_unusable_replacement(monty_run):
    """``re.md``: a ``repl`` that is not str/bytes/callable is Monty's "decoding" ``TypeError``."""
    fails(
        monty_run,
        "re",
        "re.sub('a', 5, 'a')",
        "TypeError",
        "decoding to str: need a bytes-like object, int found",
    )


def test_re_escape_matches_cpythons_character_set(monty_run):
    code = "(re.escape('a.b c'), re.escape(b'a.b'), re.escape('-_'))"
    assert run(monty_run, "re", code) == ("a\\.b\\ c", b"a\\.b", "\\-_")


def test_re_escape_rejects_a_non_string(monty_run):
    fails(
        monty_run,
        "re",
        "re.escape(5)",
        "TypeError",
        "decoding to str: need a bytes-like object, int found",
    )


# ---------------------------------------------------------------------------
# re — subjects and kind mismatches
# ---------------------------------------------------------------------------


def test_re_subject_type_error(monty_run: RunMonty):
    fails(
        monty_run,
        "re",
        "re.match('a', 5)",
        "TypeError",
        "expected string or bytes-like object, got 'int'",
    )


def test_re_subject_kind_mismatch(monty_run: RunMonty):
    """``exception_private.rs``: the two kind-mismatch messages, worded as CPython's."""
    fails(
        monty_run,
        "re",
        "re.match('a', b'a')",
        "TypeError",
        "cannot use a string pattern on a bytes-like object",
    )
    fails(
        monty_run,
        "re",
        "re.match(b'a', 'a')",
        "TypeError",
        "cannot use a bytes pattern on a string-like object",
    )


def test_re_bytes_patterns(monty_run: RunMonty):
    code = script(
        "m = re.match(b'(a)(b)?', b'ab')",
        "(",
        "    m.group(0), m.group(1), m.groups(), m.span(), m.string,",
        "    re.findall(b'a', b'aba'), re.split(b',', b'a,b'), re.sub(b'a', b'x', b'aa'),",
        ")",
    )
    assert run(monty_run, "re", code) == (
        b"ab",
        b"a",
        (b"a", b"b"),
        (0, 2),
        b"ab",
        [b"a", b"a"],
        [b"a", b"b"],
        b"xx",
    )


def test_re_bytearray_subject_keeps_the_original_as_string(monty_run: RunMonty):
    """``types/re_match.rs``: ``.string`` is the subject the snippet passed, not a copy."""
    code = script(
        "subject = bytearray(b'aba')",
        "m = re.search(b'b', subject)",
        "(type(m.string).__name__, bytes(m.string), m.group(0), m.span())",
    )
    assert run(monty_run, "re", code) == ("bytearray", b"aba", b"b", (1, 2))


# ---------------------------------------------------------------------------
# re — Match objects
# ---------------------------------------------------------------------------


def test_re_match_attributes_are_re_and_string(monty_run: RunMonty):
    """``re.md``: "Attributes: `re`, `string`" — ``pos``/``expand``/``regs`` are not."""
    names = "('re', 'string', 'lastindex', 'lastgroup', 'expand', 'pos', 'endpos', 'regs')"
    code = script(
        "m = re.compile('(?P<x>a)').match('a')", f"[(name, hasattr(m, name)) for name in {names}]"
    )
    assert run(monty_run, "re", code) == [
        ("re", True),
        ("string", True),
        ("lastindex", False),
        ("lastgroup", False),
        ("expand", False),
        ("pos", False),
        ("endpos", False),
        ("regs", False),
    ]


def test_re_match_re_is_the_pattern_and_string_is_the_subject(monty_run: RunMonty):
    code = script("p = re.compile('a')", "m = p.match('a')", "(m.re is p, m.string)")
    assert run(monty_run, "re", code) == (True, "a")


def test_re_match_group_accessors(monty_run: RunMonty):
    code = script(
        "m = re.match(r'(?P<x>a)(b)?', 'a')",
        "(",
        "    m.group(), m.group(0), m.group(1), m.group('x'), m.group(2), m.group(1, 2),",
        "    m.groups(), m.groups('-'), m.groupdict(), m.groupdict('-'),",
        "    m[0], m[1], m['x'], m[2],",
        ")",
    )
    assert run(monty_run, "re", code) == (
        "a",
        "a",
        "a",
        "a",
        None,
        ("a", None),
        ("a", None),
        ("a", "-"),
        {"x": "a"},
        {"x": "a"},
        "a",
        "a",
        "a",
        None,
    )


def test_re_match_positions(monty_run: RunMonty):
    code = script(
        "m = re.match(r'(a)(b)?', 'a')",
        "(m.start(), m.end(), m.span(), m.start(1), m.end(1), m.span(1))",
    )
    assert run(monty_run, "re", code) == (0, 1, (0, 1), 0, 1, (0, 1))
    code = "(m.start(2), m.end(2), m.span(2))"
    assert run(monty_run, "re", "m = re.match(r'(a)(b)?', 'a')\n" + code) == (-1, -1, (-1, -1))


def test_re_match_unknown_group_is_an_index_error(monty_run):
    """``exception_private.rs``: ``IndexError: no such group`` for every bad group."""
    for call in ("group(5)", "group(-1)", "group('nope')", "start(5)", "end('nope')", "span(1.5)"):
        fails(monty_run, "re", f"re.match('(a)', 'a').{call}", "IndexError", "no such group")


def test_re_match_repr_matches_cpython(monty_run):
    assert run(monty_run, "re", "repr(re.match('a', 'abc'))") == (
        "<re.Match object; span=(0, 1), match='a'>"
    )


def test_re_match_hides_the_host_engine(monty_run: RunMonty):
    names = "('_match', '_pattern', '_subject')"
    code = f"[(name, hasattr(re.match('a', 'a'), name)) for name in {names}]"
    assert run(monty_run, "re", code) == [
        ("_match", False),
        ("_pattern", False),
        ("_subject", False),
    ]


# ---------------------------------------------------------------------------
# re — errors
# ---------------------------------------------------------------------------


def test_re_pattern_error_is_a_value_error(monty_run: RunMonty):
    """``re.md``: ``re.PatternError`` / ``re.error`` is the exception type for invalid patterns."""
    code = script(
        "try:",
        "    re.compile('(')",
        "except re.error as exc:",
        "    out = (type(exc).__name__, isinstance(exc, ValueError), str(exc))",
        "out",
    )
    assert run(monty_run, "re", code) == (
        "PatternError",
        True,
        "missing ), unterminated subpattern at position 0",
    )


def test_re_error_and_pattern_error_are_one_class(monty_run: RunMonty):
    assert run(monty_run, "re", "re.error is re.PatternError") is True


def test_re_pattern_error_carries_no_position(monty_run: RunMonty):
    """``re.md``: "Monty does not populate `pattern`, `pos`, `lineno`, or `colno`"."""
    code = script(
        "try:",
        "    re.compile('(')",
        "except re.error as exc:",
        "    out = [hasattr(exc, name) for name in ('pattern', 'pos', 'lineno', 'colno')]",
        "out",
    )
    assert run(monty_run, "re", code) == [False, False, False, False]


def test_re_bad_replacement_reference_is_a_pattern_error(monty_run):
    code = script(
        "try:",
        "    re.sub('(a)', r'\\2', 'a')",
        "except re.error as exc:",
        "    out = type(exc).__name__",
        "out",
    )
    assert run(monty_run, "re", code) == "PatternError"


# ---------------------------------------------------------------------------
# re — the reference's engine answers this port reproduces
# ---------------------------------------------------------------------------


def test_re_whitespace_class_is_unicode_white_space(monty_run: RunMonty):
    """``re.md``: "`\\s` follows Unicode's `White_Space` property, so it does not match `\\x1c` to
    `\\x1f`, which CPython's `\\s` does." The pattern is rewritten to that set."""
    code = script(
        "(",
        "    re.match(r'\\s', '\\x1c'), re.match(r'\\s', '\\x1f'),",
        "    re.match(r'\\s', ' ').group(0), re.match(r'\\s', '\\u2028').group(0),",
        "    re.match(r'\\S', '\\x1c').group(0), re.match(r'\\S', ' '),",
        ")",
    )
    assert run(monty_run, "re", code) == (None, None, " ", "\u2028", "\x1c", None)


def test_re_whitespace_class_inside_a_class(monty_run: RunMonty):
    """``[\\s]`` and ``[^\\S]`` are the same set spelled inside brackets."""
    code = script(
        "(",
        "    re.findall(r'[\\s]+', 'a\\x1cb c'), re.findall(r'[^\\S]+', 'a\\x1cb c'),",
        "    re.findall(r'[\\S]+', 'a\\x1cb c'), re.findall(r'[\\d\\S]+', 'a1\\x1c'),",
        ")",
    )
    assert run(monty_run, "re", code) == ([" "], [" "], ["a\x1cb", "c"], ["a1\x1c"])


def test_re_backtrack_limit(monty_run: RunMonty):
    """``re.md``: "When the backtracking engine exceeds its limit of 1,000,000 backtracks in one
    search, Monty raises `re.PatternError`." The host engine has no limit, so this port meters the
    patterns that can blow up and raises the message itself.

    ``exc_type`` reads ``ValueError`` here because ``rt/exceptions.py``, which names exceptions for
    the error surface, has no entry for this class — see the core change in the report.
    """
    for pattern in (r"(?=(a+)+b)", r"(a+)+b"):
        fails(
            monty_run,
            "re",
            f"re.match(r'{pattern}', 'a' * 18)",
            "ValueError",
            "backtrack limit exceeded",
        )


def test_re_backtrack_boundary(monty_run: RunMonty):
    """The boundary of the report's departures 1-2, in executable form.

    ``(a+)+b`` has no lookaround and no backreference, so the reference's DFA walks it once and
    answers ``None`` on a long non-matching subject; this port's host engine has no DFA and would
    explore every split, so the meter refuses first. The same pattern on a subject that satisfies
    it immediately gives the reference's answer: the search never explores alternatives.
    """
    fails(
        monty_run, "re", "re.match(r'(a+)+b', 'a' * 40)", "ValueError", "backtrack limit exceeded"
    )
    assert run(monty_run, "re", "re.match(r'(a+)+b', 'aaaab').span()") == (0, 5)


def test_re_backtrack_meter_leaves_an_ordinary_search_alone(monty_run: RunMonty):
    """A pattern that matches without exploring alternatives is never near the limit."""
    code = script(
        "(",
        "    re.match(r'(a+)+b', 'aaaab').span(), re.findall(r'(\\d+)', 'a1b22'),",
        "    re.sub(r'(\\d+)', r'<\\1>', 'a1b22'), re.match(r'(a|b)+c', 'abc').span(),",
        ")",
    )
    assert run(monty_run, "re", code) == ((0, 5), ["1", "22"], "a<1>b<22>", (0, 3))


def test_re_flags_attribute_is_the_value_given(monty_run: RunMonty):
    """``types/re_pattern.rs`` stores the flags it was handed: no ``re.UNICODE`` for ``str``."""
    code = "(re.compile('a').flags, re.compile('a', re.I).flags, re.compile(b'a', re.I).flags)"
    assert run(monty_run, "re", code) == (0, 2, 2)


# ---------------------------------------------------------------------------
# string
# ---------------------------------------------------------------------------


def test_string_constants_and_capwords(monty_run: RunMonty):
    code = "(string.digits, string.hexdigits, string.capwords('a b'), string.capwords('a-b', '-'))"
    assert run(monty_run, "string", code) == ("0123456789", "0123456789abcdefABCDEF", "A B", "A-B")
    code = "(string.printable[:5], string.whitespace, string.punctuation[:2])"
    assert run(monty_run, "string", code) == ("01234", " \t\n\r\v\f", '!"')


def test_string_leaves_out_template_and_formatter(monty_run: RunMonty):
    """``string.md``: "`string.Formatter`, `string.Template` ... are not available"."""
    names = "('Template', 'Formatter', '_string', 'templatelib')"
    code = f"[(name, hasattr(string, name)) for name in {names}]"
    assert run(monty_run, "string", code) == [
        ("Template", False),
        ("Formatter", False),
        ("_string", False),
        ("templatelib", False),
    ]


# ---------------------------------------------------------------------------
# unicodedata
# ---------------------------------------------------------------------------

UNICODEDATA_PRESENT = [
    "category",
    "name",
    "lookup",
    "combining",
    "normalize",
    "is_normalized",
    "unidata_version",
]

UNICODEDATA_ABSENT = [
    "decimal",
    "digit",
    "numeric",
    "bidirectional",
    "east_asian_width",
    "mirrored",
    "decomposition",
    "ucd_3_2_0",
]


def test_unicodedata_surface(monty_run: RunMonty):
    """``unicodedata.md``: six queries plus ``unidata_version``; the value tables are not there."""
    code = f"[(name, hasattr(unicodedata, name)) for name in {UNICODEDATA_PRESENT!r}]"
    assert run(monty_run, "unicodedata", code) == [(name, True) for name in UNICODEDATA_PRESENT]
    code = f"[(name, hasattr(unicodedata, name)) for name in {UNICODEDATA_ABSENT!r}]"
    assert run(monty_run, "unicodedata", code) == [(name, False) for name in UNICODEDATA_ABSENT]


def test_unicodedata_queries(monty_run: RunMonty):
    code = script(
        "(",
        "    unicodedata.category('A'), unicodedata.combining('a'), unicodedata.name('A'),",
        "    unicodedata.lookup('LATIN SMALL LETTER A'),",
        "    unicodedata.normalize('NFC', 'e\\u0301'),",
        "    unicodedata.is_normalized('NFC', '\\u00e9'),",
        ")",
    )
    assert run(monty_run, "unicodedata", code) == (
        "Lu",
        0,
        "LATIN CAPITAL LETTER A",
        "a",
        "é",
        True,
    )


def test_unicodedata_lookup_requires_a_string(monty_run):
    """``unicodedata.md``: a non-``str`` raises ``TypeError: "expected string, not <type>"``."""
    fails(
        monty_run, "unicodedata", "unicodedata.lookup(5)", "TypeError", "expected string, not int"
    )


def test_unicodedata_lookup_raises_key_error_for_an_unknown_name(monty_run):
    fails(monty_run, "unicodedata", "unicodedata.lookup('NO SUCH CHARACTER')", "KeyError", "")


def test_unicodedata_version_is_a_string(monty_run: RunMonty):
    assert run(monty_run, "unicodedata", "isinstance(unicodedata.unidata_version, str)") is True


# ---------------------------------------------------------------------------
# textwrap
# ---------------------------------------------------------------------------


def test_textwrap_functions(monty_run: RunMonty):
    code = script(
        "(",
        "    textwrap.wrap('one two three four', width=9), textwrap.fill('hello world', 6),",
        "    textwrap.shorten('a b c d', 5), textwrap.dedent('  a\\n  b'),",
        "    textwrap.indent('a', '> '),",
        ")",
    )
    assert run(monty_run, "textwrap", code) == (
        ["one two", "three", "four"],
        "hello\nworld",
        "[...]",
        "a\nb",
        "> a",
    )


def test_textwrap_wrapper_exposes_its_documented_attributes(monty_run: RunMonty):
    code = script(
        "wrapper = textwrap.TextWrapper(width=8, initial_indent='- ')",
        "(wrapper.wrap('hello world foo'), wrapper.fill('hello world foo'), wrapper.width)",
    )
    assert run(monty_run, "textwrap", code) == (
        ["- hello", "world", "foo"],
        "- hello\nworld\nfoo",
        8,
    )


def test_textwrap_wrapper_patterns_are_sandbox_patterns(monty_run: RunMonty):
    """The wrapper's compiled patterns must be sandbox ``re.Pattern`` objects, not host ones."""
    code = script(
        "import re",
        "import textwrap",
        "w = textwrap.TextWrapper()",
        "(isinstance(w.wordsep_re, re.Pattern), isinstance(w.sentence_end_re, re.Pattern))",
    )
    assert monty_run(code) == (True, True)


# ---------------------------------------------------------------------------
# html, keyword, this
# ---------------------------------------------------------------------------


def test_html_escape_and_unescape(monty_run: RunMonty):
    code = "(html.escape('<a & b>'), html.unescape('&lt;x&gt; &amp; &#65;'), html.escape(\"'\"))"
    assert run(monty_run, "html", code) == ("&lt;a &amp; b&gt;", "<x> & A", "&#x27;")


def test_html_entities_are_copies(monty_run: RunMonty):
    code = script(
        "import html.entities",
        "(",
        "    html.entities.name2codepoint['amp'], html.entities.html5['amp;'],",
        "    len(html.entities.html5) > 2000,",
        ")",
    )
    assert monty_run(code) == (38, "&", True)


def test_keyword_module(monty_run: RunMonty):
    code = script(
        "(",
        "    keyword.iskeyword('if'), keyword.iskeyword('match'),",
        "    keyword.issoftkeyword('match'), 'if' in keyword.kwlist,",
        ")",
    )
    assert run(monty_run, "keyword", code) == (True, False, True, True)


def test_keyword_lists_are_per_session(monty_run: RunMonty):
    """A session that edits ``kwlist`` must not reach another session's copy."""
    monty_run("import keyword\nkeyword.kwlist.append('notakw')")
    assert run(monty_run, "keyword", "'notakw' in keyword.kwlist") is False


def test_this_module(monty_run: RunMonty):
    code = "(this.s.splitlines()[0], this.s.splitlines()[-1], isinstance(this.d, dict))"
    assert run(monty_run, "this", code) == (
        "Beautiful is better than ugly.",
        "Namespaces are one honking great idea -- let's do more of those!",
        True,
    )


# ---------------------------------------------------------------------------
# difflib, fnmatch, shlex, quopri, colorsys
# ---------------------------------------------------------------------------

DIFF = "--- \n+++ \n@@ -1 +1 @@\n-a\n+b\n"


def test_difflib_unified_diff(monty_run: RunMonty):
    code = "''.join(difflib.unified_diff(['a\\n'], ['b\\n']))"
    assert run(monty_run, "difflib", code) == DIFF


def test_difflib_never_colours(monty_run: RunMonty):
    """``patches/0010-difflib-no-colorize.patch``: "color=True is ignored"."""
    code = "''.join(difflib.unified_diff(['a\\n'], ['b\\n'], color=True))"
    assert run(monty_run, "difflib", code) == DIFF


def test_difflib_helpers(monty_run: RunMonty):
    code = script(
        "(",
        "    difflib.get_close_matches('appel', ['ape', 'apple', 'peach']),",
        "    difflib.SequenceMatcher(None, 'ab', 'b').ratio(),",
        ")",
    )
    assert run(monty_run, "difflib", code) == (["apple", "ape"], 0.6666666666666666)


def test_fnmatch_module(monty_run: RunMonty):
    code = script(
        "(",
        "    fnmatch.fnmatch('a.py', '*.py'), fnmatch.fnmatch('A.PY', '*.py'),",
        "    fnmatch.fnmatchcase('A.PY', '*.py'),",
        "    fnmatch.filter(['a.py', 'b.txt'], '*.py'),",
        "    fnmatch.filterfalse(['a.py', 'b.txt'], '*.py'),",
        ")",
    )
    assert run(monty_run, "fnmatch", code) == (True, False, False, ["a.py"], ["b.txt"])


def test_fnmatch_translate_returns_a_pattern(monty_run: RunMonty):
    assert run(monty_run, "fnmatch", "fnmatch.translate('*.py')") == "(?s:.*\\.py)\\Z"


def test_shlex_module(monty_run: RunMonty):
    code = "(shlex.split('a \"b c\"'), shlex.quote('a b'), shlex.join(['a', 'b c']))"
    assert run(monty_run, "shlex", code) == (["a", "b c"], "'a b'", "a 'b c'")


def test_shlex_instance_tokens_and_hidden_stream(monty_run: RunMonty):
    """The lexer keeps CPython's behaviour; its host ``instream`` is not reachable."""
    code = script(
        "lexer = shlex.shlex(\"a 'b c'\", posix=True)",
        "tokens = [lexer.get_token() for _ in range(3)]",
        "(tokens, hasattr(lexer, 'instream'), hasattr(lexer, 'infile'), lexer.lineno)",
    )
    assert run(monty_run, "shlex", code) == (["a", "b c", None], False, False, 1)
    code = "list(shlex.shlex(\"a 'b c'\", posix=True))"
    assert run(monty_run, "shlex", code) == ["a", "b c"]


def test_quopri_module(monty_run: RunMonty):
    code = "(quopri.encodestring(b'hello=world'), quopri.decodestring(b'a=3Db'))"
    assert run(monty_run, "quopri", code) == (b"hello=3Dworld", b"a=b")


def test_colorsys_module(monty_run: RunMonty):
    code = "(colorsys.rgb_to_hsv(1.0, 0.0, 0.0), colorsys.hls_to_rgb(0.0, 0.5, 1.0))"
    assert run(monty_run, "colorsys", code) == ((0.0, 1.0, 1.0), (1.0, 0.0, 0.0))


# ---------------------------------------------------------------------------
# the seam pulls in nothing third-party
# ---------------------------------------------------------------------------


def test_text_modules_import_nothing_third_party():
    """Importing ``pymonty`` and every module in this seam adds stdlib names only."""
    # fmt: off
    script = textwrap.dedent(
        """
        import sys

        before = set(sys.modules)
        import pymonty

        names = [
            "re", "string", "textwrap", "unicodedata", "html", "html.entities", "keyword",
            "difflib", "fnmatch", "shlex", "quopri", "colorsys", "this",
        ]
        session = pymonty.Monty().checkout()
        for name in names:
            session.feed_run(f"import {name}")
        added = set(sys.modules) - before
        stdlib = set(sys.stdlib_module_names)
        print(sorted(
            name
            for name in added
            if name.split(".")[0] not in stdlib
            and not name.startswith("pymonty")
            and name != "_distutils_hack"
        ))
        """
    )
    # fmt: on
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "[]", completed.stdout
