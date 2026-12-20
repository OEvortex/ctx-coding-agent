"""The line-diff algorithm on its own: alignment parity and the corpus it is held to.

``ctx.term.diff`` renders through one seam, ``_diff_lines(old_lines, new_lines)``
-- ``(op, old_number, new_number)`` triples with ``None`` on the side a row is
absent from -- and the rows the renderer paints are a pure function of what that
seam returns. So identity is two claims, both made here:

* the algorithm agrees with :mod:`difflib` on the alignment a caller can see
  (the same rows, not necessarily the same opcode tags), over the corpus below;
* the rendered rows of every case in that corpus are byte-identical to the
  implementation that used ``difflib.SequenceMatcher`` directly, frozen in
  ``data/diff_parity.json`` before the algorithm was replaced.

The fixtures are a recording of the old renderer, never a recomputation: the
suite only ever reads them.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import random
import time
from pathlib import Path

import pytest
from ctx.term import diff

FIXTURES = Path(__file__).with_name("data") / "diff_parity.json"

_WORDS = [
    "alpha",
    "beta",
    "gamma",
    "delta",
    "epsilon",
    "zeta",
    "eta",
    "theta",
    "iota",
    "kappa",
    "lambda",
    "sigma",
]


def _sentence(rng: random.Random, words: int) -> str:
    return " ".join(rng.choice(_WORDS) for _ in range(words))


def _unique_file(lines: int, *, seed: int = 0) -> list[str]:
    """``lines`` realistic rows, none of them equal to another."""
    rng = random.Random(seed)
    return [
        f"    result_{index} = transform(record, {index})  # {_sentence(rng, 4)}"
        for index in range(lines)
    ]


def _block(start: int, count: int, *, seed: int = 99) -> list[str]:
    rng = random.Random(seed + start)
    return [
        f"    inserted_{start + offset} = build({offset})  # {_sentence(rng, 3)}"
        for offset in range(count)
    ]


def _cases() -> dict[str, tuple[str, str]]:
    """Every shape the renderer is held to, as ``(old, new)`` file texts."""
    cases: dict[str, tuple[str, str]] = {}
    base = _unique_file(60)

    def add(name: str, old_lines: list[str], new_lines: list[str]) -> None:
        cases[name] = (
            "\n".join(old_lines) + "\n" if old_lines else "",
            "\n".join(new_lines) + "\n" if new_lines else "",
        )

    add("identical", base, list(base))
    cases["empty_both"] = ("", "")
    cases["empty_old"] = ("", "\n".join(base) + "\n")
    cases["empty_new"] = ("\n".join(base) + "\n", "")
    add("one_line_same", ["only = 1"], ["only = 1"])
    add("one_line_changed", ["only = 1"], ["only = 2"])

    grown = base[:20] + _block(20, 5) + base[20:]
    add("pure_add", base, grown)
    add("pure_del", grown, base)

    add("no_shared", _unique_file(30, seed=1), [f"other_{i} = {i}" for i in range(30)])

    # The benchmark's shape: 800 rows with every second one rewritten, so the
    # alignment is long and every match is a single row.
    bench_old = _unique_file(800, seed=5)
    bench_new = list(bench_old)
    for index in range(0, 800, 2):
        bench_new[index] = bench_old[index] + " (revised)"
    add("change_400", bench_old, bench_new)

    # 5 000 rows with scattered edits: the size a large file reaches.
    wide = _unique_file(5000, seed=11)
    edited = list(wide)
    rng = random.Random(12)
    for start in sorted(rng.sample(range(10, 4990), 37), reverse=True):
        kind = rng.random()
        if kind < 0.34:
            edited[start:start] = _block(start, rng.randint(1, 4))
        elif kind < 0.68:
            del edited[start : start + rng.randint(1, 4)]
        else:
            edited[start : start + rng.randint(1, 3)] = _block(start, rng.randint(1, 3))
    add("scattered_5000", wide, edited)

    # The classic adversarial case: a file of one repeated row everywhere.
    add(
        "repeated_lines",
        ["}"] * 40 + ["alpha = 1"] + ["}"] * 40,
        ["}"] * 41 + ["beta = 1"] + ["}"] * 40,
    )
    add("repeated_blank", ["", ""] * 20 + ["x = 1"], [""] * 41 + ["x = 2"])

    add("crlf_vs_lf", [line + "\r" for line in base], list(base))
    cases["trailing_newline"] = ("a = 1\nb = 2\nc = 3\n", "a = 1\nb = 2\nc = 3")
    cases["whitespace_only"] = ("a = 1\nb = 2\n", "a = 1  \nb\t= 2  \n")

    # Alignment ambiguity on purpose: two equally short scripts exist.
    add("swap", ["first = 1", "second = 2"], ["second = 2", "first = 1"])
    add("duplicate_shuffle", ["a", "b", "c", "a", "b", "b", "a"], ["c", "b", "a", "b", "a", "c"])

    # 200 seeded random mutations of one file: insert, delete and rewrite runs.
    source = _unique_file(80, seed=21)
    for index in range(200):
        rng = random.Random(index)
        lines = list(source)
        for _ in range(rng.randint(1, 6)):
            start = rng.randrange(len(lines))
            span = rng.randint(1, 4)
            roll = rng.random()
            if roll < 0.35:
                lines[start:start] = _block(start, rng.randint(1, 3), seed=index)
            elif roll < 0.7:
                del lines[start : start + span]
            else:
                lines[start : start + span] = [
                    f"rewritten_{start + n} = {rng.randrange(9)}" for n in range(span)
                ]
        if lines:
            cases[f"random/{index:03d}"] = ("\n".join(source) + "\n", "\n".join(lines) + "\n")
        else:
            cases[f"random/{index:03d}"] = ("\n".join(source) + "\n", "")
    return cases


CORPUS = _cases()

#: Views rendered for every case, and the extra shapes a few cases get.
_VIEWS = {"unified@100": dict(cols=100)}
_EXTRA_VIEWS = {
    "change_400": {
        "card@70": dict(cols=70, style="card"),
        "split@100": dict(cols=100, style="split"),
        "soft@100": dict(cols=100, style="soft"),
    },
    "repeated_lines": {
        "card@60": dict(cols=60, style="card"),
        "bar@100": dict(cols=100, style="bar"),
    },
    "scattered_5000": {"split@100": dict(cols=100, style="split")},
    "pure_add": {"unified@40": dict(cols=40), "path@100": dict(cols=100, path="src/app.py")},
    "random/007": {"emphasis@100": dict(cols=100, emphasis=True)},
}


def views(name: str) -> dict[str, dict]:
    """The renders recorded for ``name``: view label -> ``render`` keyword arguments."""
    return {**_VIEWS, **_EXTRA_VIEWS.get(name, {})}


def render_view(old: str, new: str, options: dict) -> list[str]:
    return diff.render(old, new, **options)


def rows_of(opcodes, old_lines: list[str], new_lines: list[str]) -> list[tuple[str, str]]:
    """The ``(op, text)`` rows an opcode list paints, which is what a caller sees."""
    out: list[tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            out.extend((" ", old_lines[i1 + offset]) for offset in range(i2 - i1))
            continue
        out.extend(("-", old_lines[i1 + offset]) for offset in range(i2 - i1))
        out.extend(("+", new_lines[j1 + offset]) for offset in range(j2 - j1))
    return out


def seam_rows(triples, old_lines: list[str], new_lines: list[str]) -> list[tuple[str, str]]:
    """The ``(op, text)`` rows ``_diff_lines`` triples paint."""
    return [
        (op, new_lines[new_number - 1] if op == "+" else old_lines[old_number - 1])
        for op, old_number, new_number in triples
    ]


@pytest.fixture(scope="module")
def frozen() -> dict:
    return json.loads(FIXTURES.read_text())


def _digest(rows: list[str]) -> str:
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


class TestFrozenRenders:
    """The rows of every corpus case, recorded before the algorithm changed."""

    @pytest.mark.parametrize("name", sorted(CORPUS))
    def test_render_is_byte_identical(self, frozen: dict, name: str) -> None:
        old, new = CORPUS[name]
        for label, options in views(name).items():
            record = frozen["renders"][name][label]
            rows = render_view(old, new, options)
            where = f"{name} / {label}"
            assert len(rows) == record["rows"], f"{where}: row count"
            assert _digest(rows) == record["sha256"], f"{where}: rows are not the frozen ones"
            if "text" in record:
                expected = record["text"].split("\n") if record["text"] else []
                assert rows == expected, where

    def test_the_fixture_covers_the_corpus(self, frozen: dict) -> None:
        assert sorted(frozen["renders"]) == sorted(CORPUS)
        for name in CORPUS:
            assert set(frozen["renders"][name]) == set(views(name))


class TestAlignmentParity:
    """The seam's own opcodes, against difflib's, for every corpus case."""

    @pytest.mark.parametrize("name", sorted(CORPUS))
    def test_rows_match_difflib(self, name: str) -> None:
        old, new = CORPUS[name]
        before = [diff._clean(line) for line in diff._lines(old)]
        after = [diff._clean(line) for line in diff._lines(new)]
        expected = difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
        mine = seam_rows(diff._diff_lines(before, after), before, after)
        assert mine == rows_of(expected, before, after)


class TestSeam:
    """The triples ``_diff_lines`` promises: one per painted row, numbered 1-based."""

    def test_numbers_and_sides(self) -> None:
        triples = diff._diff_lines(["a", "b"], ["a", "x", "b"])
        assert triples == [(" ", 1, 1), ("+", None, 2), (" ", 2, 3)]

    def test_a_removal_carries_no_new_number(self) -> None:
        assert diff._diff_lines(["a", "b"], ["a"]) == [(" ", 1, 1), ("-", 2, None)]

    def test_identical_text_is_all_context(self) -> None:
        assert diff._diff_lines(["a", "b"], ["a", "b"]) == [(" ", 1, 1), (" ", 2, 2)]

    def test_empty_sides(self) -> None:
        assert diff._diff_lines([], []) == []
        assert diff._diff_lines([], ["a"]) == [("+", None, 1)]
        assert diff._diff_lines(["a"], []) == [("-", 1, None)]


# -- budgets -----------------------------------------------------------------

#: A generous multiple of what the render costs on an idle machine, in
#: microseconds. On this machine they measure 5 900 / 25 700 / 33 000 us, and
#: the first two were 53 000 and 30 000 us while the diff came from
#: ``difflib``: these notice an order of magnitude, not a busy box.
BUDGETS = (
    ("diff.render 400-line change", 40_000.0),
    ("diff.render 5 000 rows, one edit", 90_000.0),
    ("diff.render 2 000 rows of repeated braces", 150_000.0),
)


def _adversarial(rows: int, edits: int) -> tuple[str, str]:
    old = ["}" if index % 9 == 0 else f"    step_{index} = run(x)" for index in range(rows)]
    new = list(old)
    rng = random.Random(rows)
    for start in sorted(rng.sample(range(1, rows - 1), edits), reverse=True):
        new[start : start + 2] = [f"    rewritten_{start} = run(y)", "}"]
    return "\n".join(old) + "\n", "\n".join(new) + "\n"


def _per_call_us(fn, iterations: int = 3) -> float:
    """The fastest single call, in microseconds, after two warm-up calls."""
    fn()
    fn()
    best = float("inf")
    for _ in range(iterations):
        started = time.perf_counter_ns()
        fn()
        best = min(best, time.perf_counter_ns() - started)
    return best / 1000.0


_FIXTURES = {
    "diff.render 400-line change": lambda: diff.render(*CORPUS["change_400"], cols=100),
    "diff.render 5 000 rows, one edit": lambda: diff.render(*_single_edit(), cols=100),
    "diff.render 2 000 rows of repeated braces": lambda: diff.render(
        *_adversarial(2000, 40), cols=100
    ),
}


@pytest.mark.parametrize(("name", "budget_us"), BUDGETS, ids=[item[0] for item in BUDGETS])
def test_budget(name: str, budget_us: float) -> None:
    measured = _per_call_us(_FIXTURES[name])
    assert measured < budget_us, (
        f"{name} took {measured:.1f} us per call (budget {budget_us:.0f} us); "
        f"see packages/term/docs/performance.md"
    )


def _single_edit() -> tuple[str, str]:
    old = _unique_file(5000, seed=17)
    new = list(old)
    new[2501] = "    result_2501 = transform(record, 2501)  # edited"
    return "\n".join(old) + "\n", "\n".join(new) + "\n"


class TestBoundedSearch:
    """The search has a ceiling, and past it the diff stays a diff."""

    def _assert_valid(self, triples, old_lines, new_lines) -> None:
        seen_old = [number for op, number, _ in triples if op != "+"]
        seen_new = [number for op, _, number in triples if op != "-"]
        assert seen_old == list(range(1, len(old_lines) + 1))
        assert seen_new == list(range(1, len(new_lines) + 1))

    def test_a_tiny_budget_still_paints_every_line_once(self) -> None:
        old, new = _adversarial(400, 40)
        old_lines = [diff._clean(line) for line in diff._lines(old)]
        new_lines = [diff._clean(line) for line in diff._lines(new)]
        triples = diff._diff_lines(old_lines, new_lines, max_cost=64)
        self._assert_valid(triples, old_lines, new_lines)

    def test_the_budget_does_not_change_a_small_alignment(self) -> None:
        old = ["a", "b", "c", "b", "a"]
        new = ["a", "c", "b", "a", "d"]
        assert diff._diff_lines(old, new, max_cost=10_000) == diff._diff_lines(
            old, new, max_cost=64
        )

    def test_the_corpus_keeps_the_budget_it_ships_with(self) -> None:
        """Every case in the corpus is inside the default ceiling: parity holds."""
        for name, (old, new) in CORPUS.items():
            blocks_a = diff._matching_blocks(
                [diff._clean(line) for line in diff._lines(old)],
                [diff._clean(line) for line in diff._lines(new)],
                diff._MAX_COST,
            )
            blocks_b = diff._matching_blocks(
                [diff._clean(line) for line in diff._lines(old)],
                [diff._clean(line) for line in diff._lines(new)],
                10**9,
            )
            assert blocks_a == blocks_b, name
