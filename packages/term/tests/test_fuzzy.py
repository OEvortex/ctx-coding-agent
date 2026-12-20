"""Contract tests for `ctx.term.fuzzy`: ranking order, folding, tie stability."""

from __future__ import annotations

import math

from ctx.term import fuzzy


class TestExactAndPrefix:
    def test_exact_match_outscores_a_gapped_subsequence(self):
        exact, _ = fuzzy.fuzzy_match("abc", "abc")
        gapped, _ = fuzzy.fuzzy_match("abc", "axbxc")
        assert exact > gapped

    def test_word_boundary_outscores_mid_word(self):
        at_boundary, _ = fuzzy.fuzzy_match("b", "a-b")
        mid_word, _ = fuzzy.fuzzy_match("b", "ab")
        assert at_boundary > mid_word

    def test_whole_token_beats_the_same_run_inside_a_longer_name(self):
        whole, _ = fuzzy.fuzzy_match("opus", "models/opus")
        embedded, _ = fuzzy.fuzzy_match("opus", "models/opusx")
        assert whole > embedded

    def test_documented_opus_anchor(self):
        # The contiguous-run fast path anchors on the real run, not the first
        # stray 'c' in "anthropic".
        assert fuzzy.fuzzy_match("opus", "anthropic/claude-opus-5") == (32.6, (17, 18, 19, 20))


class TestCaseFolding:
    def test_query_and_text_fold_to_the_same_score(self):
        lower = fuzzy.fuzzy_match("opus", "models/Opus")
        upper = fuzzy.fuzzy_match("OPUS", "models/opus")
        assert lower == upper

    def test_positions_index_the_original_text(self):
        score, positions = fuzzy.fuzzy_match("OP", "Opacity")
        assert score != fuzzy.NO_MATCH
        assert [("Opacity"[i]).lower() for i in positions] == ["o", "p"]


class TestNonMatch:
    def test_missing_letter_is_no_match(self):
        assert fuzzy.fuzzy_match("zzz", "hello") == (fuzzy.NO_MATCH, ())

    def test_out_of_order_letters_are_no_match(self):
        assert fuzzy.fuzzy_match("ba", "ab") == (fuzzy.NO_MATCH, ())

    def test_query_longer_than_text_is_no_match(self):
        assert fuzzy.fuzzy_match("ab", "a") == (fuzzy.NO_MATCH, ())

    def test_no_match_has_no_positions(self):
        score, positions = fuzzy.fuzzy_match("q", "abc")
        assert score == fuzzy.NO_MATCH
        assert positions == ()


class TestEmptyQuery:
    def test_empty_query_matches_with_a_neutral_score(self):
        assert fuzzy.fuzzy_match("", "anything") == (1.0, [])


class TestScoreContract:
    def test_non_match_is_exactly_the_sentinel(self):
        assert fuzzy.NO_MATCH == 0.0

    def test_a_match_is_finite_and_not_the_sentinel(self):
        score, positions = fuzzy.fuzzy_match("hl", "hello")
        assert math.isfinite(score)
        assert score != fuzzy.NO_MATCH
        assert len(positions) == 2

    def test_positions_are_strictly_increasing(self):
        _, positions = fuzzy.fuzzy_match("hl", "hello")
        assert list(positions) == sorted(positions)
        assert len(set(positions)) == len(positions)

    def test_positions_length_matches_a_contiguous_run(self):
        _score, positions = fuzzy.fuzzy_match("ell", "hello")
        assert positions == (1, 2, 3)


class TestFilter:
    def test_empty_query_preserves_input_order(self):
        items = ["b", "a", "c"]
        assert fuzzy.fuzzy_filter(items, "   ", str) == ["b", "a", "c"]

    def test_returns_a_new_list(self):
        items = ["a"]
        out = fuzzy.fuzzy_filter(items, "", str)
        assert out == items
        assert out is not items

    def test_ranks_by_descending_score(self):
        items = ["xopus", "opus", "opusx"]
        ranked = fuzzy.fuzzy_filter(items, "opus", str)
        scores = [fuzzy.fuzzy_match("opus", text)[0] for text in ranked]
        assert scores == sorted(scores, reverse=True)

    def test_ties_keep_incoming_order(self):
        items = ["alpha", "alphabet", "alpine"]
        # "alp" prefixes all three, so `get_text` returning a constant makes
        # every score identical and the order must survive.
        ranked = fuzzy.fuzzy_filter(items, "alp", lambda _item: "alp")
        assert ranked == items

    def test_every_token_must_match(self):
        items = ["red apple", "red car", "blue car"]
        assert fuzzy.fuzzy_filter(items, "red car", str) == ["red car"]

    def test_query_splits_on_slash_too(self):
        items = ["anthropic claude", "openai gpt"]
        assert fuzzy.fuzzy_filter(items, "anthropic/claude", str) == ["anthropic claude"]

    def test_non_matching_items_are_dropped(self):
        assert fuzzy.fuzzy_filter(["abc", "xyz"], "abc", str) == ["abc"]
