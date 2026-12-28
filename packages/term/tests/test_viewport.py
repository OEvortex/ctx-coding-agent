"""The neutral viewport: caching, spacing, pinned blocks, scrolling, search."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from ctx.term import ansi, cache
from ctx.term.viewport import Block, Viewport


def _hit(v: Viewport, row: int) -> Block:
    """The block under visible ``row`` at column 0, for the text-only fixtures."""
    hit = v.hit_test(row, 0)
    assert hit is not None
    return hit[0]


def _painted_row(v: Viewport, row: int) -> int:
    """The transcript row behind visible ``row``, which these paints fill."""
    doc = v.doc_row(row)
    assert doc is not None
    return doc


@dataclass
class StubBlock(cache.Revisioned):
    lines: list[str] = field(default_factory=lambda: ["x"])
    kind: str = "notice"

    def rows(self, width: int) -> list[str]:
        return list(self.lines)

    def parts(self) -> tuple:
        return ()

    def cacheable(self) -> bool:
        return True


@dataclass
class ClockBlock(StubBlock):
    """A block whose rows follow a clock, so its rows are never cached."""

    kind: str = "clock"

    def cacheable(self) -> bool:
        return False


@dataclass
class _Fold:
    dropped: int = 0
    kind: str = "fold"

    def rows(self, width: int) -> list[str]:
        return [f"dropped {self.dropped}"]

    def parts(self) -> tuple:
        return ()

    def cacheable(self) -> bool:
        return True

    def signature(self) -> tuple:
        return (self.dropped,)


class TestBasics:
    def test_empty_viewport(self):
        v = Viewport()
        assert v.lines(80) == []
        assert v.total(80) == 0
        assert v.tail() is None

    def test_add_and_tail(self):
        v = Viewport()
        b = StubBlock(lines=["hello"])
        v.add(b)
        assert v.tail() is b
        assert v.lines(80) == ["hello"]

    def test_remove_by_identity(self):
        v = Viewport()
        first, second = StubBlock(lines=["a"]), StubBlock(lines=["a"])
        v.add(first)
        v.add(second)
        assert v.remove(first) is True
        assert v.remove(first) is False
        assert v.blocks == [second]
        assert v.lines(80) == ["a"]

    def test_clear(self):
        v = Viewport()
        v.add(StubBlock())
        v.clear()
        assert v.lines(80) == []
        assert v.tail() is None


class TestCache:
    def test_rows_change_when_the_block_mutates(self):
        v = Viewport()
        b = StubBlock(lines=["one"])
        v.add(b)
        assert v.lines(80) == ["one"]
        b.lines = ["two"]
        v.touch()
        assert v.lines(80) == ["two"]

    def test_uncached_blocks_rerender_every_frame(self):
        v = Viewport()
        b = ClockBlock(lines=["tick"])
        v.add(b)
        first = v.lines(80)
        b.lines = ["tock"]
        v.touch()
        assert v.lines(80) == ["tock"]
        assert first == ["tick"]

    def test_invalidate_forces_a_rebuild(self):
        v = Viewport()
        v.add(StubBlock(lines=["a"]))
        assert v.lines(80) == ["a"]
        before = cache.generation()
        v.invalidate()
        assert cache.generation() == before + 1


class TestSpacing:
    def test_default_has_no_gap(self):
        v = Viewport()
        v.add(StubBlock(lines=["a"]))
        v.add(StubBlock(lines=["b"]))
        assert v.lines(80) == ["a", "b"]

    def test_host_spacing_is_applied(self):
        v = Viewport(spacing=lambda previous, kind: 2 if previous else 0)
        v.add(StubBlock(lines=["a"]))
        v.add(StubBlock(lines=["b"]))
        assert v.lines(80) == ["a", "", "", "b"]


class TestVisible:
    def test_short_content_padded(self):
        v = Viewport()
        v.add(StubBlock(lines=["a", "b"]))
        rows = v.visible(80, 6)
        assert len(rows) == 6
        assert rows[0] == "a" and rows[1] == "b"
        assert rows[-1] == ""

    def test_overflow_keeps_pinned_head(self):
        v = Viewport(pinned=lambda block: block.kind == "banner")
        v.add(StubBlock(kind="banner", lines=["banner"]))
        for i in range(30):
            v.add(StubBlock(lines=[f"row{i}"]))
        rows = v.visible(80, 8)
        assert len(rows) == 8
        assert rows[0] == "banner"


class TestHistoryLimit:
    def test_limit_prunes_and_inserts_a_fold(self):
        v = Viewport(fold=_Fold)
        v.limit_history(5)
        for i in range(20):
            v.add(StubBlock(lines=[f"row{i}"]))
        rows = v.lines(80)
        assert len(rows) <= 6
        assert v.dropped_rows > 0
        assert isinstance(v.blocks[0], _Fold)

    def test_zero_keeps_everything(self):
        v = Viewport(fold=_Fold)
        v.limit_history(0)
        for i in range(20):
            v.add(StubBlock(lines=[f"row{i}"]))
        assert v.total(80) >= 20

    def test_pinned_block_is_never_pruned(self):
        v = Viewport(pinned=lambda block: block.kind == "banner", fold=_Fold)
        v.limit_history(3)
        v.add(StubBlock(kind="banner", lines=["banner"]))
        for i in range(20):
            v.add(StubBlock(lines=[f"row{i}"]))
        assert v.blocks[0].kind == "banner"

    def test_without_a_factory_nothing_is_inserted(self):
        v = Viewport()
        v.limit_history(5)
        for i in range(20):
            v.add(StubBlock(lines=[f"row{i}"]))
        v.lines(80)
        assert v.fold is None
        assert v.dropped_rows > 0


class TestScroll:
    def test_scroll_moves_window(self):
        v = Viewport()
        for i in range(30):
            v.add(StubBlock(lines=[f"row{i}"]))
        before = v.visible(80, 8)
        v.scroll.by(5, 80, 8)
        assert v.visible(80, 8) != before

    def test_scroll_clamped(self):
        v = Viewport()
        for i in range(10):
            v.add(StubBlock(lines=[f"r{i}"]))
        v.scroll.by(-999, 80, 6)
        assert v.scroll >= 0
        v.scroll.by(999, 80, 6)
        assert v.scroll <= v._max_scroll(80, 6)

    def test_page_steps_a_screen_at_a_time(self):
        v = Viewport()
        for i in range(60):
            v.add(StubBlock(lines=[f"row{i}"]))
        v.visible(80, 10)
        v.scroll.page.up(80, 10)
        assert v.scroll == 8

    def test_new_rows_do_not_yank_the_reader(self):
        v = Viewport()
        for i in range(40):
            v.add(StubBlock(lines=[f"row{i}"]))
        v.scroll.page.up(80, 10)
        v.visible(80, 10)
        seen = v.visible(80, 10)
        v.add(StubBlock(lines=["late1", "late2", "late3"]))
        assert v.visible(80, 10) == seen

    def test_follows_at_the_bottom(self):
        v = Viewport()
        for i in range(40):
            v.add(StubBlock(lines=[f"row{i}"]))
        v.visible(80, 10)
        v.add(StubBlock(lines=["late"]))
        v.visible(80, 10)
        assert v.follow and v.scroll == 0 and v.unseen == 0

    def test_bottom_resets_follow_and_unseen(self):
        v = Viewport()
        for i in range(40):
            v.add(StubBlock(lines=[f"row{i}"]))
        v.visible(80, 10)
        v.scroll.page.up(80, 10)
        v.add(StubBlock(lines=["late"]))
        v.visible(80, 10)
        v.scroll.bottom()
        assert v.follow and v.scroll == 0 and v.unseen == 0


class TestSearch:
    def test_matches_are_case_insensitive_plain_spans(self):
        v = Viewport()
        v.add(StubBlock(lines=["Hello world"]))
        v.set_search("WORLD", 80)
        assert v.search_matches == [(0, 6, 11)]

    def test_highlight_marks_without_changing_text(self):
        v = Viewport()
        v.add(StubBlock(lines=["\x1b[31mHello world\x1b[0m"]))
        v.set_search("world", 80)
        out = v.highlight(v.visible(80, 6))
        assert "\x1b[7m" in out[0] and "\x1b[27m" in out[0]
        assert ansi.strip_ansi(out[0]) == "Hello world"

    def test_next_cycles_matches(self):
        v = Viewport()
        v.add(StubBlock(lines=["alpha", "alpha"]))
        v.set_search("alpha", 80)
        assert len(v.search_matches) == 2
        v.search_next(1, 80, 10)
        assert v.search_index == 1
        v.search_next(1, 80, 10)
        assert v.search_index == 0

    def test_empty_query_clears_matches(self):
        v = Viewport()
        v.add(StubBlock(lines=["alpha"]))
        v.set_search("alpha", 80)
        v.set_search("", 80)
        assert v.search_matches == []


class TestHitTest:
    def _vp(self, height: int = 8):
        v = Viewport()
        first = StubBlock(lines=["alpha", "beta"])
        second = StubBlock(lines=["gamma"])
        v.add(first)
        v.add(second)
        v.visible(40, height)
        return v, first, second

    def test_first_row_and_column(self):
        v, first, _ = self._vp()
        assert v.hit_test(0, 0) == (first, 0, 0)
        assert v.hit_test(0, 4) == (first, 0, 4)

    def test_second_row_of_a_block(self):
        v, first, _ = self._vp()
        assert v.hit_test(1, 2) == (first, 1, 2)

    def test_last_content_row(self):
        v, _, second = self._vp()
        assert v.hit_test(2, 4) == (second, 0, 4)

    def test_blank_padding_under_short_content(self):
        v, _, _ = self._vp()
        assert v.hit_test(3, 0) is None
        assert v.hit_test(7, 0) is None

    def test_out_of_range_both_directions(self):
        v, _, _ = self._vp()
        assert v.hit_test(-1, 0) is None
        assert v.hit_test(8, 0) is None
        assert v.hit_test(99, 99) is None

    def test_negative_column(self):
        v, _, _ = self._vp()
        assert v.hit_test(0, -1) is None

    def test_column_past_the_line_clamps_to_its_end(self):
        v, first, _ = self._vp()
        assert v.hit_test(0, 999) == (first, 0, 5)

    def test_wrapped_rows_are_local_rows(self):
        v = Viewport()
        block = StubBlock(lines=["0123456789", "abcdefghij"])
        v.add(block)
        v.visible(10, 6)
        assert v.hit_test(0, 1) == (block, 0, 1)
        assert v.hit_test(1, 3) == (block, 1, 3)

    def test_scrolled_to_the_middle(self):
        v = Viewport()
        blocks = [StubBlock(lines=[f"row{i}"]) for i in range(30)]
        for block in blocks:
            v.add(block)
        v.visible(40, 8)
        v.scroll.by(5, 40, 8)
        v.visible(40, 8)
        top = v.window[2]  # row 0 and 1 stay pinned above the scrolling tail
        assert top is not None and top > 0
        assert v.hit_test(2, 0) == (blocks[top], 0, 0)

    def test_blank_row_inside_a_block_is_still_the_block(self):
        v = Viewport()
        block = StubBlock(lines=["a", "", "b"])
        v.add(block)
        v.visible(20, 6)
        assert v.hit_test(1, 0) == (block, 1, 0)

    def test_spacing_gap_has_no_block(self):
        v = Viewport(spacing=lambda previous, kind: 1 if previous else 0)
        v.add(StubBlock(lines=["a"]))
        v.add(StubBlock(lines=["b"]))
        v.visible(20, 6)
        assert v.hit_test(1, 0) is None

    def test_hit_test_needs_no_size_after_a_paint(self):
        v, first, _ = self._vp()
        assert v.hit_test(0, 1) == (first, 0, 1)

    def test_size_arguments_repaint_the_window(self):
        v, first, _ = self._vp()
        assert v.hit_test(0, 1, width=40, height=8) == (first, 0, 1)


class TestWindow:
    def test_window_maps_visible_rows_to_transcript_rows(self):
        v = Viewport()
        v.add(StubBlock(lines=["a", "b"]))
        v.visible(20, 6)
        assert v.window == (0, 1, None, None, None, None)
        assert v.doc_row(1) == 1
        assert v.doc_row(5) is None
        assert v.doc_row(6) is None
        assert v.doc_row(-1) is None

    def test_private_window_still_matches(self):
        v = Viewport()
        v.add(StubBlock(lines=["a"]))
        v.visible(20, 4)
        assert list(v.window) == v._window

    def test_window_follows_the_scroll(self):
        v = Viewport()
        for i in range(20):
            v.add(StubBlock(lines=[f"row{i}"]))
        v.visible(20, 8)
        assert v.window[0] == 0
        v.scroll.by(3, 20, 8)
        v.visible(20, 8)
        assert v.window[2] is not None and v.window[2] > 2

    def test_window_is_read_only(self):
        v = Viewport()
        v.add(StubBlock(lines=["a"]))
        v.visible(20, 4)
        assert isinstance(v.window, tuple)


def transcript(count: int = 60, *, width: int = 40, height: int = 10) -> Viewport:
    v = Viewport()
    for i in range(count):
        v.add(StubBlock(lines=[f"row{i}"]))
    v.visible(width, height)
    return v


class TestScrollHelpers:
    def test_page_up_and_down(self):
        v = transcript()
        v.page_up(40, 10)
        assert v.scroll == 8
        v.page_down(40, 10)
        assert v.scroll == 0

    def test_to_top_and_to_bottom(self):
        v = transcript()
        v.to_top(40, 10)
        assert v.scroll == v._max_scroll(40, 10)
        assert v.at_bottom is False
        v.to_bottom(40, 10)
        assert v.scroll == 0
        assert v.at_bottom is True and v.follow is True

    def test_scroll_to_block_top(self):
        v = transcript()
        assert v.scroll_to_block(30, "top", 40, 10) is True
        # The pinned head is frame: the block lands at the top of the part
        # that scrolls, directly under it.
        assert v.visible(40, 10)[v._pinned_rows].strip() == "row30"

    def test_scroll_to_block_center(self):
        v = transcript()
        v.scroll_to_block(30, "center", 40, 10)
        shown = [row.strip() for row in v.visible(40, 10)]
        tail = 9 - v._pinned_rows
        assert shown.index("row30") == v._pinned_rows + (tail - 1) // 2

    def test_scroll_to_block_bottom(self):
        v = transcript()
        v.scroll_to_block(30, "bottom", 40, 10)
        assert [row for row in v.visible(40, 10) if row][-1].strip() == "row30"

    def test_scroll_to_block_takes_the_block_and_negative_indexes(self):
        v = transcript()
        assert v.scroll_to_block(v.blocks[40], "top", 40, 10) is True
        assert v.visible(40, 10)[v._pinned_rows].strip() == "row40"
        assert v.scroll_to_block(-1, "bottom", 40, 10) is True
        assert v.scroll == 0

    def test_a_block_with_no_rows_cannot_be_scrolled_to(self):
        v = transcript()
        empty = StubBlock(lines=[])
        v.add(empty)
        v.visible(40, 10)
        assert v.scroll_to_block(empty, "top", 40, 10) is False

    def test_an_unknown_alignment_is_rejected(self):
        v = transcript()
        with pytest.raises(ValueError):
            v.scroll_to_block(10, "middle", 40, 10)

    def test_helpers_respect_the_size_remembered_from_visible(self):
        v = transcript()
        v.page_up()
        assert v.scroll == 8

    def test_hit_test_stays_correct_after_each_helper(self):
        v = transcript()
        v.page_up(40, 10)
        v.visible(40, 10)
        assert _hit(v, 0) is v.blocks[_painted_row(v, 0)]
        v.to_top(40, 10)
        v.visible(40, 10)
        assert _hit(v, 0) is v.blocks[_painted_row(v, 0)]
        v.scroll_to_block(20, "top", 40, 10)
        assert _hit(v, v._pinned_rows) is v.blocks[20]
        v.to_bottom(40, 10)
        v.visible(40, 10)
        painted = [row for row in v.window if row is not None]
        assert _hit(v, len(v.window) - 2) is v.blocks[painted[-1]]

    def test_selected_text_is_unchanged_by_a_scroll(self):
        v = transcript()
        v.selection.begin(0, 0)
        v.selection.extend_to(2, 2)
        picked = v.selection.selected_text()
        v.scroll_to_block(30, "top", 40, 10)
        v.page_up(40, 10)
        v.to_top(40, 10)
        assert v.selection.selected_text() == picked


class TestFollowFlag:
    def test_scrolling_up_turns_follow_off_and_returning_turns_it_on(self):
        v = transcript()
        assert v.at_bottom and v.follow
        v.page_up(40, 10)
        assert v.follow is False and v.at_bottom is False
        v.to_bottom(40, 10)
        assert v.follow is True and v.at_bottom is True

    def test_a_streaming_host_can_rely_on_follow(self):
        v = transcript()
        v.unfollow()
        assert v.follow is False
        v.add(StubBlock(lines=["streamed"]))
        assert "streamed" not in [row.strip() for row in v.visible(40, 10)]
        v.refollow()
        assert v.follow is True and "streamed" in [row.strip() for row in v.visible(40, 10)]

    def test_scrolling_back_to_the_tail_by_hand_restores_follow(self):
        v = transcript()
        v.scroll.up(3, 40, 10)
        assert v.follow is False
        v.scroll.down(3, 40, 10)
        assert v.follow is True

    def test_at_bottom_is_true_for_a_short_transcript(self):
        v = Viewport()
        v.add(StubBlock(lines=["only"]))
        v.visible(40, 10)
        assert v.at_bottom is True and v.follow is True

    def test_tiny_heights_keep_the_top_window_contiguous(self):
        v = Viewport()
        for i in range(10):
            v.add(StubBlock(lines=[f"r{i}"]))
        for height in (2, 3):
            v.scroll.up(99, 80, height)
            rows = [row.strip() for row in v.visible(80, height)]
            assert rows[: height - 1] == [f"r{i}" for i in range(height - 1)]
            assert rows[-1] == ""
