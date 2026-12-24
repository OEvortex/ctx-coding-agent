"""``ctx.term.formatting``: the humanisers a row prints its numbers with.

The expected strings are literal on purpose: these conventions are a public
contract, and changing one should be an edit to a test plus the docstring.
"""

from __future__ import annotations

import pytest
from ctx.term import ansi, formatting


class TestDuration:
    @pytest.mark.parametrize(
        ("seconds", "text"),
        [
            (0, "0s"),
            (-5, "0s"),
            (0.44, "0.4s"),
            (1, "1.0s"),
            (9.9, "9.9s"),
            (9.95, "10s"),
            (12, "12s"),
            (59.6, "1m 0s"),
            (83.2, "1m 23s"),
            (3600, "1h 00m"),
            (7500, "2h 05m"),
            (86400, "1d 0h"),
            (3 * 86400 + 4 * 3600, "3d 4h"),
        ],
    )
    def test_the_documented_shapes(self, seconds, text):
        assert formatting.duration(seconds) == text

    def test_an_enormous_span_stays_in_days(self):
        assert formatting.duration(1e9) == "11574d 1h"

    def test_seconds_are_not_padded_but_minutes_are(self):
        assert formatting.duration(65) == "1m 5s"
        assert formatting.duration(3900) == "1h 05m"


class TestBytes:
    @pytest.mark.parametrize(
        ("size", "text"),
        [
            (0, "0 B"),
            (940, "940 B"),
            (1024, "1 KB"),
            (1536, "1.5 KB"),
            (10240, "10 KB"),
            (1 << 20, "1 MB"),
            (1572864, "1.5 MB"),
            (5 << 40, "5 TB"),
            (-1536, "-1.5 KB"),
        ],
    )
    def test_sizes_drop_a_zero_decimal(self, size, text):
        assert formatting.bytes(size) == text

    def test_the_bare_unit_can_be_renamed(self):
        assert formatting.bytes(12, suffix="B") == "12 B"


class TestPercent:
    @pytest.mark.parametrize(
        ("fraction", "digits", "text"),
        [
            (0, 0, "0%"),
            (0.423, 0, "42%"),
            (0.423, 1, "42.3%"),
            (1, 0, "100%"),
            (1.5, 0, "150%"),
            (-0.2, 0, "0%"),
            (0.999, 0, "100%"),
            (0.005, 2, "0.50%"),
        ],
    )
    def test_readings(self, fraction, digits, text):
        assert formatting.percent(fraction, digits) == text

    def test_a_non_finite_fraction_never_leaks_nan(self):
        assert formatting.percent(float("nan")) == "0%"
        assert formatting.percent(float("inf")) == "100%"
        assert formatting.percent(float("-inf")) == "0%"


class TestRelativeTime:
    @pytest.mark.parametrize(
        ("then", "now", "text"),
        [
            (1000.0, 1000.4, "now"),
            (1000.6, 1000.0, "now"),
            (995, 1000, "5s ago"),
            (700, 1000, "5m ago"),
            (1000 - 7200, 1000, "2h ago"),
            (1000 - 3 * 86400, 1000, "3d ago"),
            (1000 + 600, 1000, "in 10m"),
        ],
    )
    def test_phrases(self, then, now, text):
        assert formatting.relative_time(then, now) == text

    def test_units_floor_rather_than_round_up(self):
        assert formatting.relative_time(1000 - 119, 1000) == "1m ago"
        assert formatting.relative_time(1000 - 3599, 1000) == "59m ago"

    def test_a_long_span_reads_in_weeks(self):
        assert formatting.relative_time(0, 30 * 86400) == "4w ago"


class TestOrdinal:
    @pytest.mark.parametrize(
        ("n", "text"),
        [
            (0, "0th"),
            (1, "1st"),
            (2, "2nd"),
            (3, "3rd"),
            (4, "4th"),
            (11, "11th"),
            (12, "12th"),
            (13, "13th"),
            (21, "21st"),
            (22, "22nd"),
            (101, "101st"),
            (111, "111th"),
            (-1, "-1st"),
        ],
    )
    def test_suffixes(self, n, text):
        assert formatting.ordinal(n) == text


class TestPlural:
    @pytest.mark.parametrize(
        ("n", "word", "expected"),
        [
            (0, "turn", "turns"),
            (1, "turn", "turn"),
            (2, "turn", "turns"),
            (2, "box", "boxes"),
            (2, "match", "matches"),
            (2, "entry", "entries"),
            (2, "day", "days"),
            (1.0, "turn", "turn"),
        ],
    )
    def test_regular_inflection(self, n, word, expected):
        assert formatting.plural(n, word) == expected

    def test_an_irregular_plural_is_passed_in(self):
        assert formatting.plural(2, "person", "people") == "people"
        assert formatting.plural(1, "person", "people") == "person"

    def test_count_puts_the_number_in_front(self):
        assert formatting.count(0, "line") == "0 lines"
        assert formatting.count(1, "line") == "1 line"
        assert formatting.count(1000, "token") == "1000 tokens"
        assert formatting.count(2.5, "second") == "2.5 seconds"


class TestShortenPath:
    PATH = "/home/u/projects/vtx/packages/term/src/ctx/term/diff.py"

    def test_a_short_path_is_unchanged(self):
        assert formatting.shorten_path("a/b.py", 10) == "a/b.py"

    def test_home_becomes_a_tilde(self):
        assert formatting.shorten_path("/home/u/a.py", 40, home="/home/u") == "~/a.py"

    def test_windows_home_becomes_a_tilde(self):
        path = r"C:\Users\u\projects\main.py"
        assert formatting.shorten_path(path, 40, home=r"C:\Users\u") == r"~\projects\main.py"

    def test_a_fitting_home_path_keeps_its_tilde(self):
        assert formatting.shorten_path("/home/u/a.py", 6, home="/home/u") == "~/a.py"

    def test_leading_segments_go_behind_an_ellipsis(self):
        assert formatting.shorten_path(self.PATH, 24, home="/home/u") == "…/src/ctx/term/diff.py"

    def test_the_filename_survives_until_it_cannot(self):
        assert formatting.shorten_path(self.PATH, 12, home="/home/u") == "…/diff.py"

    def test_a_name_too_wide_keeps_its_tail(self):
        assert formatting.shorten_path(self.PATH, 6, home="/home/u") == "…ff.py"

    def test_one_cell_is_just_the_ellipsis(self):
        assert formatting.shorten_path(self.PATH, 1, home="/home/u") == "…"

    def test_zero_width_is_empty(self):
        assert formatting.shorten_path(self.PATH, 0) == ""

    def test_an_empty_path_stays_empty(self):
        assert formatting.shorten_path("", 10) == ""

    def test_never_splits_a_wide_glyph(self):
        short = formatting.shorten_path("中文路径/文件.txt", 6)
        assert short == "….txt"
        assert ansi.width(short) <= 6

    def test_the_result_always_fits_every_width(self):
        for width in range(1, 40):
            assert ansi.width(formatting.shorten_path(self.PATH, width, home="/home/u")) <= width

    def test_windows_paths_split_on_backslashes(self):
        assert formatting.shorten_path(r"C:\work\src\app.py", 12) == r"…\src\app.py"


class TestTruncateWords:
    def test_text_that_fits_is_untouched(self):
        assert formatting.truncate_words("hi there", 10) == "hi there"

    def test_it_cuts_between_words(self):
        assert formatting.truncate_words("hello wonderful world", 14) == "hello…"

    def test_the_ellipsis_costs_a_cell(self):
        cut = formatting.truncate_words("hello wonderful world", 6)
        assert cut == "hello…"
        assert ansi.width(cut) == 6

    def test_a_first_word_too_wide_is_clipped_inside_itself(self):
        assert formatting.truncate_words("supercalifragilistic", 6) == "super…"

    def test_narrow_and_empty_inputs(self):
        assert formatting.truncate_words("hi", 0) == ""
        assert formatting.truncate_words("hi", 1) == "…"
        assert formatting.truncate_words("", 5) == ""

    def test_wide_glyphs_are_measured_in_cells(self):
        assert formatting.truncate_words("短 語 測試 文字", 5) == "短…"
