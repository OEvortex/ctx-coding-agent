"""The ASCII fallback: what it renders, and that it does not walk every character.

The fallback runs over a whole message part, so a mostly-ASCII 50 KB reply used
to spend most of a cold dumb-terminal render looking at characters that were
already ASCII. The expected strings below were recorded before the run scan and
the memoisation went in, and must not change.
"""

import timeit

import pytest

from ctx.term.latex import ascii as lascii

CASES = [
    ("", ""),
    ("all ascii only", "all ascii only"),
    ("Café — “quoted” … naïve", 'Cafe - "quoted" ... naive'),
    ("日本語 stays put", "日本語 stays put"),
    ("a\u200bb 1\u200b2", "ab 12"),
    ("\u00a0\u2007\u2009\u200a\u202f", "     "),
    ("ﬁ", "fi"),
    ("e\u0301 x\u0323", "e x"),
    ("z\u20d0 \u1ab0", "z "),
    ("ℂ𝕏𝟘", "CX0"),
    ("∑Ω∫∂√±×÷≠≤≥≈≡∞∅∈∉", "sumOmegaintdsqrt+/-x/!=<=>=~===inf{}innot in"),
    ("αᵢ x¹²³ y₁₂₃", "alpha_i x^(123) y_(123)"),
    ("←→↑↓↔↕", "<-->^v<-><->"),
    ("\x1b[1mbold\x1b[0m ∑ \x1b[31mred\x1b[0m", "bold sum red"),
    ("ο Ο ↽ ∢", "o O <- angle"),
    ("--- ||||====", "--- ||||===="),
]


@pytest.mark.parametrize(("source", "expected"), CASES)
def test_fallback_output_is_unchanged(source: str, expected: str) -> None:
    assert lascii._ascii_fallback(source) == expected


def test_fallback_is_memoised_per_part() -> None:
    """A resize repaint re-renders the same part: the second call is a hit."""
    part = "The gain is $\\alpha \\ge 0$ — over 50 %." * 3
    lascii._ascii_fallback.cache_clear()
    first = lascii._ascii_fallback(part)
    hits = lascii._ascii_fallback.cache_info().hits
    assert lascii._ascii_fallback(part) == first
    assert lascii._ascii_fallback.cache_info().hits == hits + 1


def test_fallback_caches_nothing_that_changes_the_result() -> None:
    """Clearing the cache must reproduce the same string, character for character."""
    text = "Ω ∑ √ é 日 \u200b \u0301 𝕏 \x1b[2mdim\x1b[0m"
    cached = lascii._ascii_fallback(text)
    lascii._ascii_fallback.cache_clear()
    lascii._ascii_run.cache_clear()
    lascii._map_char.cache_clear()
    assert lascii._ascii_fallback(text) == cached


def test_fallback_only_visits_non_ascii_runs() -> None:
    """A 50 KB part with a few symbols is milliseconds, not the old ~40 ms per-char walk."""
    part = ("The quick brown fox jumps over the lazy dog. " * 1150) + " — ∑ Ω\n"
    assert len(part) > 50_000
    lascii._ascii_fallback.cache_clear()
    lascii._ascii_run.cache_clear()

    started = timeit.default_timer()
    out = lascii._ascii_fallback(part)
    elapsed_ms = (timeit.default_timer() - started) * 1000

    assert out.endswith(" - sum Omega\n")
    assert elapsed_ms < 8.0, f"cold fallback over {len(part)} chars took {elapsed_ms:.1f} ms"
