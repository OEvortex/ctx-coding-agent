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

import hashlib
import json
import random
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
