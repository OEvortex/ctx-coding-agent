"""Layer composition: ordering, clipping, opaque/transparent cells, diffing."""

from __future__ import annotations

from ctx.term import ansi
from ctx.term.canvas import Layer, Painter, compose


def cells(rows: list[str]) -> list[int]:
    return [ansi.width(row) for row in rows]


class TestOrderAndSize:
    def test_layers_paint_in_order(self):
        frame = compose([Layer(["aaaa"]), Layer(["b"], x=1, y=0)])
        assert frame == ["abaa"]

    def test_frame_is_inferred_from_the_layer_boxes(self):
        frame = compose([Layer(["aa"]), Layer(["bb"], x=3, y=2)])
        assert frame == ["aa   ", "     ", "   bb"]

    def test_explicit_size_wins(self):
        frame = compose([Layer(["aa"])], 4, 2)
        assert frame == ["aa  ", "    "]

    def test_natural_width_is_the_widest_row(self):
        frame = compose([Layer(["a", "abc"])])
        assert frame == ["a  ", "abc"]

    def test_no_layers(self):
        assert compose([]) == []
        assert compose([], 3, 2) == ["   ", "   "]

    def test_every_row_is_exactly_the_frame_width(self):
        frame = compose([Layer(["日本語のテキスト"]), Layer(["┌─┐"], x=2, y=0)], 8, 1)
        assert cells(frame) == [8]


class TestOpaque:
    def test_blank_cells_clear_what_is_underneath(self):
        frame = compose([Layer(["base content"]), Layer(["+---+", "|ok |", "+---+"], x=2, y=0)])
        assert frame == ["ba+---+ntent", "  |ok |     ", "  +---+     "]

    def test_a_short_row_is_cleared_to_the_layer_width(self):
        frame = compose([Layer(["xxxxxxxxxx"]), Layer(["#"], width=4)], 10, 1)
        assert frame == ["#   xxxxxx"]

    def test_rows_past_the_layer_rows_are_blank_and_still_clear(self):
        tall = compose([Layer(["aaaaaaaaa", "bbbbbbbbb"]), Layer(["#"], width=4, height=2)])
        assert tall == ["#   aaaaa", "    bbbbb"]

    def test_an_opaque_layer_covering_the_row_replaces_it(self):
        frame = compose([Layer(["abcdef"]), Layer(["XY"], width=6)])
        assert frame == ["XY    "]


class TestTransparent:
    def test_spaces_are_skipped(self):
        frame = compose([Layer(["base content"]), Layer([". ."], x=0, y=0, opaque=False)], 12, 1)
        assert frame == [".a.e content"]

    def test_a_transparent_layer_on_a_blank_row(self):
        frame = compose([Layer(["."], x=2, y=0, opaque=False)], 4, 1)
        assert frame == ["  . "]

    def test_styles_of_a_transparent_run_do_not_reach_the_base(self):
        frame = compose(
            [Layer(["\x1b[2mabcdef\x1b[0m"]), Layer(["\x1b[1mX Y\x1b[0m"], opaque=False)], 6, 1
        )
        assert frame == ["\x1b[1mX\x1b[0m\x1b[2mb\x1b[0mY\x1b[2mdef\x1b[0m"]


class TestClipping:
    def test_a_layer_off_the_left_edge_shows_its_right_part(self):
        frame = compose([Layer(["abcdef"]), Layer(["XY"], x=-1, y=0)])
        assert frame == ["Ybcdef"]

    def test_a_layer_off_the_right_edge_is_cut(self):
        frame = compose([Layer(["abcdef"]), Layer(["XYZ"], x=4, y=0)], 6, 1)
        assert frame == ["abcdXY"]

    def test_a_layer_off_the_top_edge_drops_rows(self):
        frame = compose([Layer(["aaa", "bbb"]), Layer(["1", "2"], x=0, y=-1)], 3, 2)
        assert frame == ["2aa", "bbb"]

    def test_a_layer_off_the_bottom_edge_drops_rows(self):
        frame = compose([Layer(["aaa"]), Layer(["1", "2", "3"], x=0, y=0)], 3, 1)
        assert frame == ["1aa"]

    def test_a_wide_glyph_half_covered_on_the_left_becomes_a_space(self):
        # 中 is two cells; the layer starts in the middle of it.
        frame = compose([Layer(["中文中文"]), Layer(["#"], x=1, width=1)], 8, 1)
        assert frame == [" #文中文"]

    def test_a_wide_glyph_half_covered_on_the_right_becomes_a_space(self):
        frame = compose([Layer(["中文中文"]), Layer(["#"], x=0, width=1)], 8, 1)
        assert frame == ["# 文中文"]

    def test_a_wide_glyph_in_the_layer_is_not_split(self):
        frame = compose([Layer([".........."]), Layer(["中文"], x=1, width=3)], 10, 1)
        # One 中 fits the two-cell box; the 文 that would be halved is a space.
        assert frame == [".中 ......"]
        assert cells(frame) == [10]

    def test_emoji_clusters_survive_a_window(self):
        base = "👨‍👩‍👧 ok"
        frame = compose([Layer([base]), Layer(["."], x=ansi.width(base), y=0)], 20, 1)
        assert frame[0].startswith(base + ".")

    def test_offscreen_layers_do_not_change_the_frame(self):
        frame = compose([Layer(["abc"]), Layer(["zz"], x=9, y=9), Layer([], x=-5)], 3, 1)
        assert frame == ["abc"]


class TestStyles:
    def test_the_bases_style_does_not_colour_the_layer(self):
        frame = compose([Layer(["\x1b[31mabcdef\x1b[0m"]), Layer(["XY"], x=2, y=0)], 6, 1)
        assert frame == ["\x1b[31mab\x1b[0mXY\x1b[31mef\x1b[0m"]

    def test_the_layer_style_is_reopened_at_the_clip_edge(self):
        frame = compose([Layer(["abcdef"]), Layer(["\x1b[32mXYZ\x1b[0m"], x=-1, y=0)], 6, 1)
        assert frame == ["\x1b[32mYZ\x1b[0mcdef"]

    def test_an_unclosed_style_in_the_base_stays_contained(self):
        frame = compose([Layer(["\x1b[1mab"]), Layer(["X"], x=1, y=0)], 2, 1)
        assert frame == ["\x1b[1ma\x1b[0mX"]


class TestTabs:
    def test_a_tab_in_a_layer_expands_to_its_own_stop(self):
        assert compose([Layer(["a\tb"])], 9, 1) == ["a" + " " * 7 + "b"]
        offset = compose([Layer(["aaaaaa"]), Layer(["a\tb"], x=3, width=9)], 12, 1)
        assert offset == ["aaaa       b"]


class TestWithThePainter:
    def test_a_composed_frame_diffs_like_a_plain_one(self):
        painter = Painter()
        base = [f"row {index}" for index in range(5)]
        modal = ["┌──┐", "│ok│", "└──┘"]
        first = painter.paint(compose([Layer(base), Layer(modal, x=1, y=1)]), 12, cursor=(4, 0))
        assert "row 0" in first and "│ok│" in first

        same = painter.paint(compose([Layer(base), Layer(modal, x=1, y=1)]), 12, cursor=(4, 0))
        assert same == ""

        moved = painter.paint(compose([Layer(base), Layer(modal, x=1, y=2)]), 12, cursor=(4, 0))
        assert moved.count("\x1b[?2026h") == 1
        assert "│ok│" in moved
