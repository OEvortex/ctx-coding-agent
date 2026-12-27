"""Cell layout: flex distribution/justification and grid tracks/placement."""

from __future__ import annotations

import pytest
from ctx.term import canvas
from ctx.term.layout import (
    Item,
    Rect,
    flex,
    flex_column,
    flex_row,
    grid,
    grid_tracks,
    measure,
    modal_layers,
    split,
)


class TestFlexRow:
    def test_ints_are_widths(self):
        assert flex_row([2, 3], 10, gap=1) == [Rect(0, 0, 2, 1), Rect(3, 0, 3, 1)]

    def test_grow_absorbs_leftover(self):
        rects = flex_row([Item(2, 1), Item(2, 1, grow=1)], 10, gap=1)
        assert rects == [Rect(0, 0, 2, 1), Rect(3, 0, 7, 1)]

    def test_grow_respects_max_width(self):
        rects = flex_row([Item(2, 1, grow=1, max_width=4), Item(2, 1)], 10)
        assert rects[0].width == 4
        assert rects[1].width == 2

    def test_shrink_is_weighted_and_floored(self):
        rects = flex_row([Item(8, 1), Item(8, 1, min_width=6)], 10)
        assert [r.width for r in rects] == [4, 6]
        assert rects[1].x == 4

    def test_justify_modes(self):
        items = [2, 2, 2]
        assert [r.x for r in flex_row(items, 10)] == [0, 2, 4]
        assert [r.x for r in flex_row(items, 10, justify="flex-end")] == [4, 6, 8]
        assert [r.x for r in flex_row(items, 10, justify="center")] == [2, 4, 6]
        assert [r.x for r in flex_row(items, 10, justify="space-between")] == [0, 4, 8]
        assert [r.x for r in flex_row(items, 10, justify="space-evenly")] == [1, 4, 7]

    def test_wrap_lines_and_row_gap(self):
        rects = flex_row([4, 4, 4], 10, gap=1, wrap=True)
        assert rects == [Rect(0, 0, 4, 1), Rect(5, 0, 4, 1), Rect(0, 2, 4, 1)]

    def test_align_within_line(self):
        rects = flex_row([Item(2, 1), Item(2, 3)], 10, align="flex-end")
        assert (rects[0].y, rects[0].height) == (2, 1)
        assert (rects[1].y, rects[1].height) == (0, 3)
        stretched = flex_row([Item(2, 1), Item(2, 3)], 10)
        assert stretched[0].height == 3

    def test_order_places_but_returns_input_order(self):
        rects = flex_row([Item(2, 1, order=2), Item(3, 1, order=1)], 10)
        assert rects[0].x == 3 and rects[1].x == 0

    def test_empty(self):
        assert flex_row([], 10) == []


class TestFlexColumn:
    def test_stacks_with_gap(self):
        assert flex_column([Item(3, 1), Item(5, 2)], 10, gap=1) == [
            Rect(0, 0, 10, 1),
            Rect(0, 2, 10, 2),
        ]

    def test_fixed_height_justify_and_align(self):
        rects = flex_column(
            [Item(2, 1), Item(4, 1)], 10, height=10, gap=1, justify="flex-end", align="center"
        )
        assert [r.y for r in rects] == [7, 9]
        assert [r.x for r in rects] == [4, 3]


class TestFlexDispatch:
    def test_row_reverse(self):
        rects = flex([1, 2], 10, direction="row-reverse")
        assert rects[0].x == 2 and rects[1].x == 0

    def test_column_reverse(self):
        rects = flex([Item(1, 1), Item(1, 3)], 5, direction="column-reverse")
        assert rects[0].y == 3 and rects[1].y == 0

    def test_unknown_direction_rejected(self):
        with pytest.raises(ValueError, match="direction"):
            flex([1], 10, direction="diagonal")


class TestGridTracks:
    def test_fixed_percent_and_fr(self):
        assert grid_tracks("10ch 1fr 2fr", 40) == [10, 10, 20]
        assert grid_tracks("50% 1fr", 40) == [20, 20]

    def test_repeat(self):
        assert grid_tracks("repeat(3, 1fr)", 30) == [10, 10, 10]
        assert grid_tracks("repeat(2, 5ch 1fr)", 20) == [5, 5, 5, 5]

    def test_fr_remainder_is_deterministic(self):
        assert grid_tracks("1fr 1fr 1fr", 10) == [4, 3, 3]

    def test_auto_uses_measured_widths(self):
        assert grid_tracks("auto 1fr", 20, auto_widths=[8]) == [8, 12]


class TestGrid:
    def test_columns_count_and_gap(self):
        rects = grid([Item(1, 1)] * 3, 20, columns="1fr 1fr", gap=2)
        assert rects == [Rect(0, 0, 9, 1), Rect(11, 0, 9, 1), Rect(0, 3, 9, 1)]

    def test_row_height_is_tallest_item(self):
        rects = grid([Item(1, 2), Item(1, 3), Item(1, 1)], 20, columns=2)
        assert rects[0].height == 3
        assert rects[2].y == 3

    def test_col_span(self):
        rects = grid([Item(1, 1, col_span=2), Item(1, 1)], 15, columns="5ch 5ch 5ch")
        assert rects[0].width == 10
        assert rects[1].x == 10

    def test_explicit_col_start(self):
        rects = grid([Item(1, 1, col_start=3), Item(1, 1)], 15, columns="5ch 5ch 5ch")
        assert rects[0].x == 10
        assert rects[1].x == 0

    def test_auto_track_measures_items(self):
        rects = grid([Item(8, 1), Item(1, 1)], 20, columns="auto 1fr")
        assert rects[1].x == 8

    def test_align_items_non_stretch(self):
        rects = grid([Item(2, 1), Item(2, 3)], 20, columns=2, align_items="flex-end")
        assert (rects[0].y, rects[0].width, rects[0].height) == (2, 2, 1)


class TestMeasure:
    def test_plain_text(self):
        assert measure("abc") == 3

    def test_styled_text_is_measured_by_cells(self):
        assert measure("\x1b[1mabc\x1b[0m") == 3

    def test_wide_glyphs(self):
        assert measure("日本語") == 6

    def test_widest_line_of_many(self):
        assert measure("a\nbbbb\ncc") == 4

    def test_empty(self):
        assert measure("") == 0


class TestSplit:
    def track(self, cols, tracks, **kwargs):
        return [(name, rect.x, rect.width) for name, rect in split(cols, tracks, **kwargs)]

    def test_percentage_is_of_what_is_left(self):
        tracks = [("a", 30), ("b", "50%"), ("c", None)]
        assert self.track(80, tracks) == [("a", 0, 30), ("b", 30, 25), ("c", 55, 25)]
        assert self.track(40, tracks) == [("a", 0, 30), ("b", 30, 5), ("c", 35, 5)]
        assert self.track(20, tracks) == [("a", 0, 20), ("b", 20, 0), ("c", 20, 0)]
        assert self.track(1, tracks) == [("a", 0, 1), ("b", 1, 0), ("c", 1, 0)]

    def test_percentages_past_one_hundred_are_scaled_down(self):
        assert self.track(10, [("a", "70%"), ("b", "70%")]) == [("a", 0, 5), ("b", 5, 5)]

    def test_a_percentage_of_zero_leaves_the_fill_work(self):
        assert self.track(10, [("a", "0%"), ("b", None)]) == [("a", 0, 0), ("b", 0, 10)]

    def test_one_column(self):
        assert self.track(7, [("only", None)]) == [("only", 0, 7)]

    def test_a_fixed_track_is_clipped_to_the_window(self):
        assert self.track(5, [("a", 30), ("b", None)]) == [("a", 0, 5), ("b", 5, 0)]

    def test_without_a_fill_the_rest_stays_empty(self):
        assert self.track(10, [("a", "60%")]) == [("a", 0, 6)]

    def test_gaps_come_out_of_the_space(self):
        assert self.track(10, [("x", 4), ("y", None), ("z", None)], gap=1) == [
            ("x", 0, 4),
            ("y", 5, 2),
            ("z", 8, 2),
        ]

    def test_unnamed_tracks_are_numbered(self):
        assert [name for name, _ in split(6, [2, None])] == ["0", "1"]

    def test_rounding_never_leaves_a_cell_over_or_short(self):
        for cols in range(4, 121):
            tracks = [("a", 3), ("b", "33%"), ("c", "17%"), ("d", None)]
            rects = split(cols, tracks, gap=1)
            assert sum(rect.width for _, rect in rects) + 3 == cols

    def test_y_and_height_place_the_rects(self):
        ((_, rect),) = split(4, [("a", None)], y=2, height=3)
        assert rect == Rect(0, 2, 4, 3)


class TestOverlay:
    def test_a_modal_is_centred(self):
        base = ["x" * 20 for _ in range(6)]
        layers = modal_layers(base, ["┌──┐", "│ok│", "└──┘"])
        frame = canvas.compose(layers)
        assert [rect for rect in (layer.y for layer in layers)] == [0, 1]
        assert frame[0] == "x" * 20
        assert frame[1] == "x" * 8 + "┌──┐" + "x" * 8
        assert frame[2] == "x" * 8 + "│ok│" + "x" * 8
        assert frame[5] == "x" * 20

    def test_placement_can_be_given(self):
        layers = modal_layers(["a" * 10], ["[]"], x=0, y=0)
        assert canvas.compose(layers) == ["[]aaaaaaaa"]

    def test_a_modal_bigger_than_the_base_keeps_its_top_left(self):
        layers = modal_layers(["ab"], ["@@@@@@", "@@@@@@"], cols=4, rows=1)
        assert canvas.compose(layers, 4, 1) == ["@@@@"]
        assert (layers[1].x, layers[1].y) == (0, 0)

    def test_a_transparent_overlay_leaves_the_base_visible(self):
        layers = modal_layers(["abcdefgh"], ["  ──  "], opaque=False)
        assert canvas.compose(layers) == ["abc──fgh"]
