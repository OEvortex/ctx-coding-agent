"""`ctx.term.table`: cell-accurate widths, proportional shrink, alignment."""

from __future__ import annotations

import random
from typing import Any, cast

import pytest
from ctx.term import ansi, table


def plain(rows: list[str]) -> list[str]:
    return [ansi.strip_ansi(row) for row in rows]


def widths(rows: list[str]) -> list[int]:
    return [ansi.width(row) for row in rows]


class TestBasics:
    def test_empty_input_is_no_rows(self):
        assert table.render([], 40) == []

    def test_rows_without_cells_are_no_rows(self):
        assert table.render([[], []], 40) == []

    def test_ascii_columns_are_exact(self):
        rows = [["name", "ms"], ["pytest", "812"], ["ruff", "41"]]
        assert plain(table.render(rows, 40, headers=True, style="ascii")) == [
            "name  |ms ",
            "------+---",
            "pytest|812",
            "ruff  |41 ",
        ]

    def test_light_is_the_default_style(self):
        rows = [["a", "b"]]
        assert plain(table.render(rows, 20)) == ["a│b"]

    def test_no_header_rule_without_headers(self):
        rows = [["name", "ms"], ["pytest", "812"]]
        assert table.render(rows, 40) == table.render(rows, 40, headers=False)
        assert len(table.render(rows, 40)) == 2

    def test_header_row_is_bold_and_ruled(self):
        out = table.render([["h"], ["v"]], 20, headers=True)
        assert len(out) == 3
        assert out[0].startswith(ansi.BOLD) or "\x1b[" in out[0]
        assert ansi.strip_ansi(out[1]) == "─"

    def test_short_rows_are_padded_with_empty_cells(self):
        out = table.render([["a", "b", "c"], ["d"]], 20, style="ascii")
        assert plain(out) == ["a|b|c", "d| | "]

    def test_numbers_are_accepted_as_cells(self):
        out = table.render(cast(Any, [["n", 1], ["x", 2.5]]), 20, style="ascii")
        assert plain(out) == ["n|1  ", "x|2.5"]

    def test_rows_never_grow_past_their_natural_width(self):
        out = table.render([["a", "b"]], 80, style="ascii")
        assert widths(out) == [3]

    def test_unknown_style_raises(self):
        with pytest.raises(ValueError, match="Unknown table style"):
            table.render([["a"]], 20, style="double")


class TestAlignment:
    def test_left_right_center(self):
        rows = [["a", "bbbb", "c"], ["x", "y", "zz"]]
        out = plain(table.render(rows, 30, align=["l", "c", "r"], style="ascii"))
        assert out == ["a|bbbb| c", "x| y  |zz"]

    def test_a_short_spec_cycles(self):
        rows = [["a", "bbbb", "c"], ["x", "y", "zz"]]
        out = plain(table.render(rows, 30, align="rc", style="ascii"))
        assert out == ["a|bbbb| c", "x| y  |zz"]

    def test_full_words_are_accepted(self):
        rows = [["a", "bbbb", "c"], ["x", "y", "zz"]]
        out = plain(table.render(rows, 30, align=["left", "center", "right"], style="ascii"))
        assert out == ["a|bbbb| c", "x| y  |zz"]

    def test_unknown_alignment_raises(self):
        with pytest.raises(ValueError, match="Unknown alignment"):
            table.render([["a", "b"]], 20, align="lx")


class TestWidths:
    def test_a_narrow_table_stays_narrow(self):
        out = table.render([["ab", "cd"], ["e", "f"]], 80, style="ascii")
        assert widths(out) == [5, 5]

    def test_the_wide_column_gives_up_more(self):
        rows = [["a" * 10, "b" * 30]]
        out = table.render(rows, 20, style="ascii")
        assert set(widths(out)) == {20}
        first, second = plain(out)[0].split("|")
        # Proportional: 10:30 of 19 cells is a quarter vs three quarters.
        assert len(first) / len(second) == pytest.approx(10 / 30, abs=0.2)
        assert len(first) > 1 and len(second) > 1

    def test_every_column_keeps_one_cell(self):
        rows = [["a" * 40, "b" * 40, "c" * 40]]
        out = table.render(rows, 10, style="ascii")
        assert ansi.width(out[0]) == 10
        cells = plain(out)[0].split("|")
        assert len(cells) == 3
        assert all(ansi.width(cell) >= 1 for cell in cells)

    def test_a_shrunk_cell_wraps_instead_of_losing_text(self):
        out = table.render([["pytest-is-fine", "812"]], 12, style="ascii")
        assert plain(out) == ["pytest-is|81", "-fine    |2 "]
        assert "…" not in "".join(plain(out))
        assert all(ansi.width(row) == 12 for row in out)

    def test_a_long_word_is_hard_split_on_a_glyph_boundary(self):
        out = table.render([["abcdefghijk", "x"]], 8, style="ascii")
        assert plain(out) == ["abcdef|x", "ghijk | "]
        assert all(ansi.width(row) == 8 for row in out)

    def test_wrap_off_cuts_the_cell_with_an_ellipsis(self):
        out = table.render([["pytest-is-fine", "812"]], 12, style="ascii", wrap=False)
        cells = plain(out)[0].split("|")
        assert len(out) == 1
        assert cells[0].endswith("…")
        assert ansi.width(out[0]) <= 12

    def test_a_one_cell_column_cuts_a_wide_glyph_with_an_ellipsis(self):
        # A two-cell glyph cannot fit a one-cell column, so wrapping cannot
        # help: the cell is cut with the mark rather than the glyph halved.
        # One row per glyph, with no blank row in front: a row that holds no
        # cell is not a break point, so the glyph is not pushed behind one.
        out = table.render([["你好", "ab", "cd"]], 5, style="ascii")
        assert plain(out) == ["…|a|c", "…|b|d"]
        assert all(ansi.width(row) == 5 for row in out)

    def test_a_wide_glyph_is_never_halved(self):
        out = table.render([["你好，世界", "x"]], 8, style="ascii")
        assert plain(out) == ["你好，|x", "世界  | "]
        assert all(ansi.width(row) == 8 for row in out)

    def test_cjk_and_emoji_measure_in_cells(self):
        rows = [["表", "値"], ["🐕 dog", "12"], ["你好，世界", "345"]]
        out = table.render(rows, 16)
        assert widths(out) == [14, 14, 14]
        assert plain(out)[2] == "你好，世界│345"

    def test_cols_of_one_does_not_raise(self):
        out = table.render([["abc"], ["de"]], 1)
        assert plain(out) == ["a", "b", "c", "d", "e"]
        assert all(ansi.width(row) <= 1 for row in out)

    def test_cols_of_zero_is_treated_as_one(self):
        out = table.render([["abc"]], 0)
        assert plain(out) == ["a", "b", "c"]
        assert all(ansi.width(row) <= 1 for row in out)

    def test_one_cell_floors_never_push_the_row_past_cols(self):
        rows = [
            ["Name", "Description", "Value"],
            ["alpha", "first item with long description", "100"],
        ]
        for cols in range(3, 12):
            out = table.render(rows, cols, headers=True)
            for row in out:
                assert ansi.width(row) <= cols, (cols, row)

    def test_a_cols_too_narrow_for_every_column_drops_the_tail(self):
        rows = [["aaa", "bbb", "ccc"]]
        out = table.render(rows, 4, style="ascii")
        assert len(plain(out)[0].split("|")) == 2
        assert ansi.width(out[0]) <= 4

    def test_a_tab_does_not_desync_the_row(self):
        out = table.render([["a\tb", "c"], ["dd", "e"]], 30, style="ascii")
        assert len(set(widths(out))) == 1
        assert "\t" not in out[0]


class TestSanitizing:
    def test_screen_clearing_escape_is_dropped(self):
        out = table.render([["\x1b[2Jgone", "x"]], 30, style="ascii")
        assert "\x1b[2J" not in out[0]
        assert plain(out)[0].startswith("gone")

    def test_sgr_colour_is_kept_and_does_not_leak(self):
        out = table.render([["\x1b[31mred", "x"]], 30, style="ascii")
        assert out[0].startswith("\x1b[31mred" + ansi.RESET)
        assert ansi.width(out[0]) == 5

    def test_a_newline_in_a_cell_is_a_hard_break(self):
        out = table.render([["a\nb", "c"]], 30, style="ascii")
        assert plain(out) == ["a|c", "b| "]

    def test_hyperlink_is_kept(self):
        link = ansi.osc8("https://example.com", "docs")
        out = table.render([[link, "x"]], 30, style="ascii")
        assert "https://example.com" in out[0]
        assert ansi.width(out[0]) == 6


class TestAmbiguousWidth:
    def test_separators_are_measured_in_a_wide_ambiguous_terminal(self, monkeypatch):
        ansi.set_ambiguous(True)
        try:
            out = table.render([["a", "b"], ["c", "d"]], 12, style="ascii")
        finally:
            ansi.set_ambiguous(None)
        assert all(ansi.width(row) <= 12 for row in out)
        assert plain(out)[0].startswith("a")


CELL_POOL = [
    "ok",
    "pytest",
    "812",
    "  padded  ",
    "表",
    "你好，世界",
    "🐕 dog",
    "a\tb",
    "\x1b[31mred\x1b[0m",
    "\x1b[2Jclear",
    "\x1b]0;title\x07titled",
    "e\u0301\u0301",
    "👨\u200d👩\u200d👧",
    "x" * 30,
    "",
    "🏳️‍🌈",
    "🇮🇳",
]


class TestWidthFuzz:
    """Every returned row measures at most ``cols`` cells, for every style."""

    @pytest.mark.parametrize("style", table.STYLES)
    def test_every_row_fits_every_width(self, style):
        rng = random.Random(20251220)
        for cols in range(20, 120):
            for _ in range(3):
                ncols = rng.randint(1, 6)
                rows = [
                    [rng.choice(CELL_POOL) for _ in range(rng.randint(1, ncols))]
                    for _ in range(rng.randint(1, 6))
                ]
                align = rng.choice(["l", "r", "c", "lr", "rcl", ["c", "l"], ["right", "left"]])
                out = table.render(
                    rows, cols, headers=rng.random() < 0.5, align=align, style=style
                )
                assert out, rows
                for row in out:
                    assert ansi.width(row) <= cols, (cols, style, rows, row)
                    assert "\n" not in row

    @pytest.mark.parametrize("style", table.STYLES)
    def test_every_row_fits_with_wide_ambiguous_glyphs(self, style):
        ansi.set_ambiguous(True)
        try:
            rng = random.Random(7)
            for cols in range(20, 120):
                rows = [[rng.choice(CELL_POOL) for _ in range(4)] for _ in range(3)]
                out = table.render(rows, cols, headers=True, style=style)
                for row in out:
                    assert ansi.width(row) <= cols, (cols, style, row)
        finally:
            ansi.set_ambiguous(None)

    def test_fuzz_rows_keep_the_same_width_per_table(self):
        rng = random.Random(99)
        for _ in range(50):
            cols = rng.randint(20, 119)
            rows = [[rng.choice(CELL_POOL) for _ in range(4)] for _ in range(3)]
            out = table.render(rows, cols, style="light")
            assert len(set(widths(out))) == 1, rows
